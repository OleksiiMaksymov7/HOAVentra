"""Tracker synchronization: durable outbox, discover-before-create, convergent sync, conflict handling.

Rules this module enforces:
  * intent is recorded before a remote write and the outcome is verified afterwards;
  * an unknown outcome is reconciled against the provider before anything is replayed;
  * human changes on the tracker are never overwritten by stale factory state;
  * a failed or pending write is reported as such, never as success.
"""
import datetime
import re

from . import audit, lifecycle, mapping as mapping_mod, policy as policy_mod
from .adapters import base
from .util import FactoryError, append_jsonl, new_id, now, now_iso, parse_iso, read_json, read_jsonl, stable_hash, write_json

OPEN = ("pending", "unknown", "blocked")
_WORD = re.compile(r"[a-z0-9]{3,}")
_STOP = {"the", "and", "for", "with", "from", "that", "this", "add", "new", "into", "when", "should"}


# ---------------------------------------------------------------------- outbox
class Outbox(object):
    def __init__(self, f):
        self.f = f
        self.dir = f.project.outbox_dir
        self.ledger_path = f.project.state_dir / "ledger.jsonl"

    def all(self):
        if not self.dir.exists():
            return []
        ops = [read_json(p) for p in self.dir.glob("*.json")]
        return sorted(ops, key=lambda op: (op["seq"], op["op_id"]))

    def pending(self, item_key=None):
        return [op for op in self.all() if item_key is None or op["item"] == item_key]

    def ledger(self):
        return read_jsonl(self.ledger_path)

    def enqueue(self, item_key, kind, payload=None, dedupe_key=None):
        """Record the intent durably. An equivalent open intent is reused, never duplicated."""
        with self.f.project.lease("outbox"):
            for op in self.pending(item_key):
                if op["kind"] == kind and op.get("dedupe_key") == dedupe_key:
                    return op
            seq = len([e for e in self.ledger() if e.get("event") == "intent"]) + 1
            op = {"op_id": new_id("op"), "seq": seq, "item": item_key, "kind": kind, "payload": payload or {},
                  "dedupe_key": dedupe_key, "status": "pending", "attempts": 0, "next_attempt_at": None,
                  "last_error": None, "created_at": now_iso(), "updated_at": now_iso(), "run_id": self.f.project.run_id}
            write_json(self.dir / (op["op_id"] + ".json"), op)
            append_jsonl(self.ledger_path, {"event": "intent", "op_id": op["op_id"], "seq": seq, "item": item_key,
                                            "kind": kind, "dedupe_key": dedupe_key, "at": now_iso()})
            return op

    def save(self, op):
        op["updated_at"] = now_iso()
        write_json(self.dir / (op["op_id"] + ".json"), op)

    def finish(self, op, outcome, detail=None):
        append_jsonl(self.ledger_path, {"event": "result", "op_id": op["op_id"], "item": op["item"], "kind": op["kind"],
                                        "outcome": outcome, "attempts": op["attempts"], "detail": detail, "at": now_iso()})
        path = self.dir / (op["op_id"] + ".json")
        if path.exists():
            path.unlink()

    def retry(self, item_key=None, op_id=None):
        reset = []
        for op in self.pending(item_key):
            if op_id and op["op_id"] != op_id:
                continue
            op.update(status="pending", attempts=0, next_attempt_at=None)
            self.save(op)
            reset.append(op["op_id"])
        return reset


# ---------------------------------------------------------------------- rendering
def _bullets(values):
    return "\n".join("- %s" % v for v in values) if values else "- (none recorded)"


def _ref(f, key):
    try:
        other = f.items.get(key)
    except FactoryError:
        return key
    return "%s %s" % (key, other["tracker"]["url"]) if other["tracker"].get("url") else "%s (not yet on the tracker)" % key


def render_managed(f, item):
    """The factory-owned section of the tracker item, rebuilt from local facts on every sync."""
    coverage = f.evidence.ac_coverage(item)
    baseline = f.approvals.valid("baseline", item)
    acceptance = f.approvals.valid("acceptance", item)
    status = lifecycle.effective_status(f, item)
    if item["phase"] == "done" and not item.get("disposition") and status.startswith("done locally"):
        status = "done"  # this text is what the tracker shows: once it is there, it is synchronized
    lines = [
        "## Factory work item %s" % item["key"],
        "- Correlation: %s" % item["correlation_id"],
        "- Type: %s" % item["type"],
        "- Factory phase: %s" % status,
        "- Baseline: %s" % ("approved by %s at %s" % (baseline["actor"], baseline["at"]) if baseline else "not approved"),
        "- Acceptance: %s" % ("approved by %s at %s" % (acceptance["actor"], acceptance["at"]) if acceptance
                              else "not recorded"),
        "", "### Problem and user value", item.get("problem") or "(not recorded)",
    ]
    if item.get("context"):
        lines += ["", "### Context", item["context"]]
    for title, field in (("Scope", "scope"), ("Non-goals", "non_goals"), ("Actors", "actors"),
                         ("Scenarios", "scenarios"), ("Business rules", "business_rules"),
                         ("Design references", "design_refs"), ("Data and API effects", "data_api_effects"),
                         ("Non-functional and security requirements", "nfr")):
        lines += ["", "### %s" % title, _bullets(item.get(field))]
    lines += ["", "### Acceptance criteria"]
    lines += ["- %s: %s (evidence on current commit: %s)" % (ac["id"], ac["text"], coverage.get(ac["id"]) or "none")
              for ac in item["acceptance_criteria"]] or ["- (none recorded)"]
    if item["type"] == "bug":
        lines += ["", "### Bug details"] + ["- %s: %s" % (k, v) for k, v in sorted(item.get("bug", {}).items())]
    if item["type"] == "spike":
        lines += ["", "### Spike"] + ["- %s: %s" % (k, v) for k, v in sorted(item.get("spike", {}).items())]
    links = []
    if item.get("parent"):
        links.append("Parent: %s" % _ref(f, item["parent"]))
    links += ["Child: %s" % _ref(f, c["key"]) for c in f.items.children(item["key"])]
    links += ["Depends on: %s" % _ref(f, k) for k in item.get("depends_on", [])]
    links += ["Related: %s" % r for r in item.get("related", [])]
    if item.get("duplicate_of"):
        links.append("Duplicate of: %s" % _ref(f, item["duplicate_of"]))
    blocked = item["flags"].get("blocked")
    if blocked:
        links.append("Blocked: %s" % blocked.get("reason"))
    lines += ["", "### Hierarchy, dependencies and blockers", _bullets(links)]
    lines += ["", "### Implementation outline (a proposal until the design is approved)",
              item.get("implementation_outline") or "(not recorded)",
              "", "### Test and validation plan", item.get("test_plan") or "(not recorded)",
              "", "### Definition of Done", item.get("definition_of_done") or "(not recorded)"]
    refs = ["Specification: %s" % r for r in item.get("spec_refs", [])]
    refs += ["Branch: %s" % b for b in item.get("branches", [])]
    for pr in item.get("prs", []):
        refs.append("PR %s (%s) covers %s: %s" % (pr.get("number"), pr.get("state") or "unverified",
                                                  ", ".join(pr.get("acs") or []) or "all criteria", pr.get("url") or ""))
    refs += ["Release: %s" % r for r in item.get("releases", [])]
    lines += ["", "### References", _bullets(refs)]
    lines += ["", "### Unresolved questions", _bullets(item.get("open_questions"))]
    for label, field in (("Owner", "owner"), ("Priority", "priority"), ("Estimate", "estimate")):
        if item.get(field):
            lines.append("- %s (from tracker or user): %s" % (label, item[field]))
    return "\n".join(lines)


def _managed_body(f, tracker, item, existing_body=""):
    text = render_managed(f, item)
    if tracker.body_format == "html":
        text = base.markdown_to_html(text)
    return base.replace_managed(existing_body, text, tracker.body_format, item["correlation_id"])


def _snapshot(tracker, remote):
    return {"state": remote.get("state"), "closed": bool(remote.get("closed")), "title": remote.get("title"),
            "human_hash": stable_hash(base.human_part(remote.get("body"), tracker.body_format)),
            "assignees": sorted(remote.get("assignees") or []), "revision": remote.get("revision")}


def event_text(item, event):
    texts = {
        "start": "Work started on %s." % (", ".join(item.get("branches") or []) or "a working branch"),
        "blocked": "Blocked: %s" % (item["flags"].get("blocked") or {}).get("reason", ""),
        "unblocked": "No longer blocked; work resumes.",
        "pr": "Pull request linked: %s" % ", ".join(str(p.get("url") or p.get("number")) for p in item.get("prs", [])),
        "review": "Validation passed on %s; independent review started." % (item.get("head_commit") or "")[:10],
        "merged": "Merged. This is not completion: remaining gates are listed in the item description.",
        "released": "Deployment verified.",
        "done": "All completion gates are satisfied; closing.",
        "cancelled": "Closed as %s." % (item.get("disposition") or "cancelled"),
        "reopened": "Reopened: %s" % (item["flags"].get("reopened") or {}).get("reason", ""),
    }
    return "Factory update for %s: %s" % (item["key"], texts.get(event, event))


def enqueue_change(f, item, event):
    """Called after every meaningful local change. Queues a convergent sync and, for notable events, one comment."""
    if not f.tracker_bound():
        return
    has_create = any(op["kind"] == "create" for op in f.outbox.pending(item["key"]))
    if not item["tracker"].get("id") and not has_create:
        return
    f.outbox.enqueue(item["key"], "sync", dedupe_key="sync")
    if event in f.policy["sync"].get("comment_events", []):
        f.outbox.enqueue(item["key"], "comment", {"text": event_text(item, event), "event": event},
                         dedupe_key="%s:%d" % (event, len(item["history"])))


def enqueue_links(f, item):
    if not f.tracker_bound():
        return
    if item.get("parent"):
        f.outbox.enqueue(item["key"], "relate", {"other": item["parent"], "kind": "parent"},
                         dedupe_key="parent:%s" % item["parent"])
    for key in item.get("depends_on", []):
        f.outbox.enqueue(item["key"], "relate", {"other": key, "kind": "blocked_by"}, dedupe_key="blocked_by:%s" % key)
    if item.get("duplicate_of"):
        f.outbox.enqueue(item["key"], "relate", {"other": item["duplicate_of"], "kind": "duplicate_of"},
                         dedupe_key="duplicate_of:%s" % item["duplicate_of"])


# ---------------------------------------------------------------------- discover before create
def _tokens(text):
    return {w for w in _WORD.findall((text or "").lower()) if w not in _STOP}


def similarity(item, remote):
    mine, theirs = _tokens(item["title"]), _tokens(remote.get("title"))
    title = len(mine & theirs) / float(len(mine | theirs)) if mine | theirs else 0.0
    criteria = _tokens(" ".join(ac["text"] for ac in item["acceptance_criteria"]))
    body = _tokens(remote.get("body"))
    overlap = len(criteria & body) / float(len(criteria)) if criteria else 0.0
    component = 0.1 if any(c.lower() in (remote.get("body") or "").lower() for c in item.get("components", [])) else 0.0
    return round(0.6 * title + 0.3 * overlap + component, 3)


def _adopt(f, tracker, item, remote, how):
    item["tracker"].update(provider=tracker.provider, id=remote["id"], url=remote.get("url"),
                           revision=remote.get("revision"), snapshot=_snapshot(tracker, remote), dedup="verified",
                           synced_at=now_iso(), candidates=[])
    f.items.save(item)
    audit.record(f.project, "tracker_link", "ok", item=item["key"], provider=tracker.provider,
                 provider_id=remote["id"], reason=how)
    f.outbox.enqueue(item["key"], "sync", dedupe_key="sync")
    enqueue_links(f, item)


def _queue(f, item, reason, status="queued"):
    if item["tracker"].get("dedup") != "confirmed-new":
        item["tracker"]["dedup"] = "pending"
    item["tracker"]["queue_reason"] = reason
    f.items.save(item)
    f.outbox.enqueue(item["key"], "create", dedupe_key="create")
    return {"status": status, "item": item["key"], "reason": reason, "correlation_id": item["correlation_id"]}


def _mark_duplicates(f, tracker, item, canonical, extras):
    """Never delete. Link and explain; close only when policy says so."""
    for extra in extras:
        marker = "factory:dup:%s:%s" % (item["correlation_id"], extra["id"])
        tracker.comment(extra["id"], "Duplicate of %s, created by a concurrent factory worker. Kept for review."
                        % (canonical.get("url") or canonical["id"]), marker)
        tracker.relate(extra["id"], canonical["id"], "duplicate_of")
        if f.policy["sync"].get("auto_close_duplicates"):
            where = mapping_mod.target(f.mappings.get("tracker") or {}, dict(item, disposition="duplicate"))
            if where:
                tracker.transition(extra["id"], where["state"], where.get("reason"))
        audit.record(f.project, "tracker_duplicate", "ok", item=item["key"], provider=tracker.provider,
                     provider_id=extra["id"], reason="duplicate of %s" % canonical["id"])
    item["tracker"]["duplicates"] = sorted(set(item["tracker"].get("duplicates", []) + [e["id"] for e in extras]))
    f.items.save(item)


def ensure(f, key, decide=None):
    """Make sure exactly one tracker item represents this work. Search first, create last."""
    item = f.items.get(key)
    if not f.tracker_bound():
        return {"status": "local_only", "item": key, "reason": "no tracker is bound"}
    tracker = f.tracker()
    with f.project.lease("create-" + item["correlation_id"], ttl=120, wait=30):
        item = f.items.get(key)  # another worker may have linked it while we waited
        if item["tracker"].get("id"):
            return {"status": "linked", "item": key, "id": item["tracker"]["id"], "url": item["tracker"].get("url")}
        if decide and decide.startswith("reuse:"):
            remote = tracker.read(decide.split(":", 1)[1])
            if not remote.ok:
                return {"status": "blocked", "item": key, "reason": "cannot read %s: %s (%s)"
                        % (decide, remote.message, remote.status)}
            _adopt(f, tracker, item, remote.data, "explicit reuse")
            return {"status": "linked", "item": key, "id": remote.data["id"], "url": remote.data.get("url"), "reused": True}
        existing = tracker.find_by_correlation(item["correlation_id"])
        if not existing.ok:
            return _queue(f, item, "correlation lookup failed (%s): %s" % (existing.status, existing.message))
        if existing.data["items"]:
            canonical = existing.data["items"][0]
            _adopt(f, tracker, item, canonical, "reconciled by correlation id")
            if len(existing.data["items"]) > 1:
                _mark_duplicates(f, tracker, f.items.get(key), canonical, existing.data["items"][1:])
            for op in f.outbox.pending(key):
                if op["kind"] == "create":
                    f.outbox.finish(op, "done", "reconciled to existing %s" % canonical["id"])
            return {"status": "linked", "item": key, "id": canonical["id"], "url": canonical.get("url"), "reconciled": True}
        if not existing.data.get("complete", True):
            return _queue(f, item, "correlation search is incomplete; not creating until deduplication is verified")
        if decide != "new":
            words = " ".join(sorted(_tokens(item["title"]), key=len, reverse=True)[:6])
            found = tracker.search(words, include_closed=True)
            if not found.ok:
                return _queue(f, item, "search failed (%s): %s" % (found.status, found.message))
            if not found.data.get("complete", True):
                return _queue(f, item, "search results are incomplete; not creating until deduplication is verified")
            candidates = []
            for remote in found.data["items"]:
                score = similarity(item, remote)
                if score >= 0.4:
                    candidates.append({"id": remote["id"], "title": remote["title"], "url": remote.get("url"),
                                       "state": remote.get("state"), "closed": bool(remote.get("closed")), "score": score,
                                       "class": "probable duplicate" if score >= 0.75 else "related"})
            if candidates:
                candidates.sort(key=lambda c: -c["score"])
                item["tracker"]["candidates"] = candidates[:10]
                item["tracker"]["dedup"] = "pending"
                f.items.save(item)
                return {"status": "needs_decision", "item": key, "candidates": candidates[:10],
                        "how": "Re-run with --decide reuse:<id> to enrich an existing item, or --decide new to create "
                               "a separate one (a new increment or a regression of closed work)."}
        else:
            item["tracker"]["dedup"] = "confirmed-new"  # a human decided this is separate work
            f.items.save(item)
        op = f.outbox.enqueue(key, "create", dedupe_key="create")
        return _create(f, tracker, f.items.get(key), op)


def _create(f, tracker, item, op):
    key = item["key"]
    decision, reason, ref = f.authorize("tracker_write", provider=tracker.provider)
    if decision != "allow":
        op["last_error"] = "awaiting authorization: %s" % reason
        f.outbox.save(op)
        return {"status": "queued", "item": key, "reason": op["last_error"]}
    metadata = f.tracker_metadata()
    caps = metadata.get("capabilities") or {}
    mapping = f.mappings.get("tracker") or {}
    if caps.get("issues") is False or caps.get("create") is False:
        return _block(f, op, item, "the destination does not allow creating work items (%s)"
                      % ("work items are disabled" if caps.get("issues") is False else "insufficient permission"))
    entry = (mapping.get("types") or {}).get(item["type"]) or {}
    required = ((metadata.get("types") or {}).get(entry.get("metadata_type")) or {}).get("required_fields") or []
    missing = [r for r in required if not item.get("tracker_fields", {}).get(r)]
    if missing:
        return _block(f, op, item, "required provider fields are unknown: %s (set them with `factory item set %s "
                                   "--tracker-field NAME=VALUE`)" % (", ".join(missing), key))
    labels = [item["correlation_id"]] if tracker.provider == "azure" else None
    op["attempts"] += 1
    f.outbox.save(op)
    result = tracker.create(item["title"], _managed_body(f, tracker, item), entry.get("native_type"), labels,
                            dict(item.get("tracker_fields") or {}))
    audit.record(f.project, "tracker_create", result.status, item=key, provider=tracker.provider, op_id=op["op_id"],
                 provider_id=(result.data or {}).get("id") if result.ok else None, reason=result.message,
                 policy_ref=ref, after={"title": item["title"]})
    if result.ok:
        _adopt(f, tracker, item, result.data, "created")
        f.outbox.finish(op, "done", "created %s" % result.data["id"])
        again = tracker.find_by_correlation(item["correlation_id"])
        if again.ok and len(again.data["items"]) > 1:  # a concurrent worker also created one
            canonical = again.data["items"][0]
            item = f.items.get(key)
            if canonical["id"] != item["tracker"]["id"]:
                _adopt(f, tracker, item, canonical, "switched to canonical after concurrent creation")
            _mark_duplicates(f, tracker, f.items.get(key), canonical,
                             [i for i in again.data["items"] if i["id"] != canonical["id"]])
        item = f.items.get(key)
        return {"status": "created", "item": key, "id": item["tracker"]["id"], "url": item["tracker"].get("url")}
    return _settle(f, op, item, result)


def _block(f, op, item, reason):
    op.update(status="blocked", last_error=reason)
    f.outbox.save(op)
    item = f.items.get(item["key"])
    item["flags"]["sync_blocked"] = {"reason": reason, "at": now_iso(), "by": f.project.actor}
    f.items.save(item)
    audit.record(f.project, "sync_blocked", "blocked", item=item["key"], op_id=op["op_id"], reason=reason)
    return {"status": "blocked", "item": item["key"], "reason": reason, "op": op["op_id"]}


def _backoff(f, op, retry_after=None):
    cfg = f.policy["sync"]
    delay = min(cfg["backoff_cap_seconds"], cfg["backoff_base_seconds"] * (2 ** max(0, op["attempts"] - 1)))
    delay += f.rng.uniform(0, cfg["backoff_base_seconds"])
    if retry_after is not None:
        delay = max(delay, float(retry_after))
    return (now() + datetime.timedelta(seconds=delay)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _settle(f, op, item, result):
    """Turn a non-ok Result into the op's next state. Only transient outcomes are retried automatically."""
    key = item["key"]
    op["last_error"] = "%s: %s" % (result.status, result.message)
    limit = f.policy["sync"]["max_attempts"]
    if result.status in (base.TRANSIENT, base.UNKNOWN, base.CONFLICT):
        if op["attempts"] >= limit:
            return _block(f, op, item, "retries exhausted after %d attempts (%s)" % (op["attempts"], op["last_error"]))
        op["status"] = "unknown" if result.status == base.UNKNOWN else "pending"
        op["next_attempt_at"] = None if result.status == base.CONFLICT else _backoff(f, op, result.retry_after)
        f.outbox.save(op)
        return {"status": "unknown_outcome" if result.status == base.UNKNOWN else "queued", "item": key,
                "reason": op["last_error"], "next_attempt_at": op["next_attempt_at"], "op": op["op_id"]}
    if result.status == base.VALIDATION and op["kind"] == "sync" and not op["payload"].get("remapped"):
        found = refresh_mapping(f)
        op["payload"]["remapped"] = True
        if not found:
            op.update(status="pending", next_attempt_at=None)
            f.outbox.save(op)
            return {"status": "queued", "item": key, "reason": "workflow metadata refreshed; retrying", "op": op["op_id"]}
        return _block(f, op, item, "the tracker workflow changed and the mapping is no longer valid: %s"
                      % "; ".join(found))
    hint = {base.AUTH: "re-authenticate or request permission; this is not retried automatically",
            base.VALIDATION: "the provider rejected the data; fix the item or the mapping",
            base.NOT_FOUND: "the remote item no longer exists or is not visible",
            base.UNSUPPORTED: "the provider does not support this operation"}.get(result.status, "")
    return _block(f, op, item, "%s (%s)" % (op["last_error"], hint))


def refresh_mapping(f):
    """Re-discover provider workflow metadata and re-check the stored mapping against it."""
    metadata = f.tracker_metadata(refresh=True)
    mappings = f.mappings
    stored = mappings.get("tracker")
    if not stored:
        return ["no mapping exists"]
    found = mapping_mod.revalidate(stored, metadata)
    f.project.save("mappings", mappings)
    audit.record(f.project, "mapping_revalidate", "invalid" if found else "ok", reason="; ".join(found) or None)
    return found


# ---------------------------------------------------------------------- convergent sync
def _conflict(item, kind, detail):
    entry = {"kind": kind, "detail": detail, "at": now_iso()}
    if not any(c["kind"] == kind and c["detail"] == detail for c in item["tracker"]["conflicts"]):
        item["tracker"]["conflicts"].append(entry)


def _remember(f, tracker, key, remote):
    """Persist what the factory just wrote, so its own partial progress is never mistaken for a human change."""
    item = f.items.get(key)
    item["tracker"].update(revision=remote["revision"], snapshot=_snapshot(tracker, remote))
    f.items.save(item)


def _sync_item(f, tracker, item):
    """Read the remote, respect what humans changed, then converge only factory-owned parts."""
    key = item["key"]
    tid = item["tracker"]["id"]
    read = tracker.read(tid)
    if not read.ok:
        return read
    remote = read.data
    snap = item["tracker"].get("snapshot")
    hold_state = False
    identity = (f.tracker_metadata(cached_only=True).get("identity") or "").lower()
    # A state the factory itself set (e.g. an interrupted multi-hop transition) is not a human change.
    own_write = bool(identity and (remote.get("changed_by") or "").lower() == identity and not remote["closed"])
    if snap:
        if remote["state"] != snap["state"] and not own_write:
            if remote["closed"] and not snap["closed"] and item["phase"] != "done" and not item.get("disposition"):
                who = tracker.last_close(tid)
                automation = who.ok and who.data.get("by_automation")
                if automation and f.policy["completion"].get("on_premature_close") == "reopen":
                    item["tracker"].setdefault("notes", []).append(
                        {"at": now_iso(), "note": "provider automation closed the item prematurely; reopened under policy"})
                    tracker.comment(tid, "This item was closed by merge automation before its completion gates were "
                                    "met. The factory reopened it under the completion policy.",
                                    "factory:premature:%s:%s" % (item["correlation_id"], remote["revision"]))
                    audit.record(f.project, "premature_close", "reopened", item=key, provider_id=tid)
                elif automation:
                    _conflict(item, "premature_close", "closed by provider automation while in phase %s" % item["phase"])
                    item["flags"]["needs_attention"] = {"reason": "tracker item closed early by automation",
                                                        "at": now_iso(), "by": "tracker"}
                    hold_state = True
                else:
                    actor = (who.data or {}).get("actor") if who.ok else remote.get("changed_by")
                    _conflict(item, "human_close", "closed on the tracker by %s" % (actor or "a person"))
                    item["flags"]["paused"] = {"reason": "closed on the tracker by %s; confirm cancel or resume"
                                               % (actor or "a person"), "at": now_iso(), "by": "tracker"}
                    hold_state = True
            elif not remote["closed"] and snap["closed"]:
                _conflict(item, "human_reopen", "reopened on the tracker (state %s)" % remote["state"])
                item["flags"]["needs_attention"] = {"reason": "tracker item was reopened by a person",
                                                    "at": now_iso(), "by": "tracker"}
                hold_state = True
            else:
                item["tracker"].setdefault("notes", []).append(
                    {"at": now_iso(), "note": "state set to '%s' on the tracker by a person; not overwritten"
                     % remote["state"]})
                item["tracker"]["state_override"] = remote["state"]
                hold_state = True
        elif item["tracker"].get("state_override") and item["tracker"]["state_override"] != remote["state"]:
            item["tracker"]["state_override"] = None
        human_now = stable_hash(base.human_part(remote["body"], tracker.body_format))
        if human_now != snap["human_hash"] or remote["title"] != snap["title"]:
            _conflict(item, "human_edit", "title or description was edited on the tracker; check for a scope change")
            item["flags"]["needs_attention"] = {"reason": "tracker content edited by a person; review for scope change",
                                                "at": now_iso(), "by": "tracker"}
        if sorted(remote.get("assignees") or []) != snap.get("assignees"):
            # The tracker governs assignment: pull it, never push it.
            item["owner"] = ", ".join(remote.get("assignees") or []) or None
            item["history"].append({"at": now_iso(), "event": "reassigned", "actor": "tracker", "to": item["owner"]})
    if item["tracker"].get("state_override") == remote["state"]:
        hold_state = True
    f.items.save(item)

    body = _managed_body(f, tracker, item, remote["body"])
    changes = {}
    if body != remote["body"]:
        changes["body"] = body
    if tracker.provider == "azure" and item["correlation_id"] not in remote.get("labels", []):
        changes["labels_add"] = [item["correlation_id"]]
    current = remote
    if changes:
        patched = tracker.patch(tid, changes, expected_revision=remote["revision"])
        if not patched.ok:
            return patched
        current = patched.data
        _remember(f, tracker, key, current)
    mapping = f.mappings.get("tracker") or {}
    want = mapping_mod.target(mapping, item)
    state_ok = True
    if want and not hold_state and current["state"] != want["state"]:
        path = mapping_mod.route(f.tracker_metadata(), mapping, item, current["state"], want["state"])
        if path is None:
            return base.Result(base.VALIDATION, message="no permitted transition path from '%s' to '%s'"
                               % (current["state"], want["state"]))
        for hop in path:
            moved = tracker.transition(tid, hop, want.get("reason") if hop == want["state"] else None,
                                       expected_revision=current["revision"])
            if not moved.ok:
                return moved
            current = moved.data
            _remember(f, tracker, key, current)
    elif want and hold_state:
        state_ok = False
    verify = tracker.read(tid)
    if not verify.ok:
        return verify
    final = verify.data
    _, managed = base.extract_managed(final["body"], tracker.body_format)
    _, expected = base.extract_managed(body, tracker.body_format)
    verified = managed == expected and (not want or not state_ok or final["state"] == want["state"])
    item = f.items.get(key)
    item["tracker"].update(revision=final["revision"], snapshot=_snapshot(tracker, final), synced_at=now_iso())
    if verified and state_ok and not item["tracker"]["conflicts"]:
        item["tracker"]["verified_phase"] = item["phase"]
        if item["phase"] == "done" or item.get("disposition"):
            item["done_verified"] = bool(final["closed"]) or not want
    f.items.save(item)
    audit.record(f.project, "tracker_sync", "ok" if verified else "unverified", item=key, provider=tracker.provider,
                 provider_id=tid, before={"state": remote["state"], "revision": remote["revision"]},
                 after={"state": final["state"], "revision": final["revision"], "held": hold_state})
    if not verified:
        return base.Result(base.CONFLICT, message="the tracker did not show the expected content after writing")
    return base.Result(base.OK, {"state": final["state"], "held": hold_state})


def _execute(f, tracker, item, op):
    tid = item["tracker"].get("id")
    if op["kind"] == "sync":
        return _sync_item(f, tracker, item)
    if op["kind"] == "comment":
        return tracker.comment(tid, op["payload"]["text"], "factory:evt:%s" % op["op_id"])
    if op["kind"] == "relate":
        other = f.items.get(op["payload"]["other"])
        if not other["tracker"].get("id"):
            return None  # the other side is not on the tracker yet; wait without spending a retry
        result = tracker.relate(tid, other["tracker"]["id"], op["payload"]["kind"])
        if result.status == base.UNSUPPORTED:
            # Fall back to the explicit URLs the managed section already carries on both items.
            f.outbox.enqueue(other["key"], "sync", dedupe_key="sync")
            return base.Result(base.OK, {"fallback": "explicit-links", "reason": result.message})
        return result
    return base.Result(base.UNSUPPORTED, message="unknown operation kind %s" % op["kind"])


def flush(f, item_key=None, force=False):
    """Deliver due outbox operations. Returns what was done, what waits and what is blocked."""
    summary = {"done": [], "waiting": [], "blocked": []}
    if not f.tracker_bound():
        return summary
    tracker = f.tracker()
    by_item = {}
    for op in f.outbox.pending(item_key):
        by_item.setdefault(op["item"], []).append(op)
    for key, ops in sorted(by_item.items()):
        lease = f.project.lease("sync-" + key, ttl=120, wait=0.5)
        try:
            lease.acquire()
        except FactoryError:
            summary["waiting"] += [{"op": op["op_id"], "reason": "another worker is syncing this item"} for op in ops]
            continue
        try:
            for op in ops:
                item = f.items.get(key)
                if op["status"] == "blocked" and not force:
                    summary["blocked"].append({"op": op["op_id"], "item": key, "kind": op["kind"], "reason": op["last_error"]})
                    continue
                if op.get("next_attempt_at") and not force and now() < parse_iso(op["next_attempt_at"]):
                    summary["waiting"].append({"op": op["op_id"], "item": key, "kind": op["kind"],
                                               "reason": "retry not due until %s" % op["next_attempt_at"]})
                    continue
                if op["kind"] == "create":
                    outcome = ensure(f, key, decide="new" if item["tracker"].get("dedup") == "confirmed-new" else None)
                    bucket = {"created": "done", "linked": "done", "blocked": "blocked"}.get(outcome["status"], "waiting")
                    summary[bucket].append({"op": op["op_id"], "item": key, "kind": "create",
                                            "reason": outcome.get("reason") or outcome["status"]})
                    continue
                if not item["tracker"].get("id"):
                    summary["waiting"].append({"op": op["op_id"], "item": key, "kind": op["kind"],
                                               "reason": "the tracker item does not exist yet"})
                    continue
                decision, reason, _ = f.authorize("tracker_write", provider=tracker.provider)
                if decision != "allow":
                    summary["waiting"].append({"op": op["op_id"], "item": key, "kind": op["kind"],
                                               "reason": "awaiting authorization: %s" % reason})
                    continue
                op["attempts"] += 1
                op["status"] = "pending"
                f.outbox.save(op)
                result = _execute(f, tracker, item, op)
                if result is None:
                    op["attempts"] -= 1
                    f.outbox.save(op)
                    summary["waiting"].append({"op": op["op_id"], "item": key, "kind": op["kind"],
                                               "reason": "waiting for the linked item to exist on the tracker"})
                elif result.ok:
                    f.outbox.finish(op, "done", result.data)
                    summary["done"].append({"op": op["op_id"], "item": key, "kind": op["kind"]})
                else:
                    outcome = _settle(f, op, f.items.get(key), result)
                    bucket = "blocked" if outcome["status"] == "blocked" else "waiting"
                    summary[bucket].append({"op": op["op_id"], "item": key, "kind": op["kind"], "reason": outcome["reason"]})
            item = f.items.get(key)
            still_blocked = [op for op in f.outbox.pending(key) if op["status"] == "blocked"]
            if not still_blocked and item["flags"].pop("sync_blocked", None):
                f.items.save(item)
        finally:
            lease.release()
    return summary


# ---------------------------------------------------------------------- pull requests and events
def pr_sync(f, key):
    """Collect PR, CI, review and merge facts from the provider. This is the only source of that evidence."""
    item = f.items.get(key)
    repo = f.repo()
    report = {"item": key, "prs": [], "warnings": []}
    budget = f.policy["budgets"]["max_ci_attempts"]
    for index in range(len(item.get("prs", []))):
        item = f.items.get(key)
        pr = item["prs"][index]
        result = repo.pr_read(pr["number"])
        if not result.ok:
            report["warnings"].append("PR %s could not be read (%s): %s. No evidence was recorded."
                                      % (pr["number"], result.status, result.message))
            continue
        data = result.data
        pr.update({k: data.get(k) for k in ("url", "state", "draft", "head", "merge_commit", "ci", "review",
                                            "author", "closes", "base")})
        pr["verified_at"] = now_iso()
        f.items.save(item)
        if data["state"] == "open" and data.get("head") and data["head"] != item.get("head_commit"):
            _, stale = lifecycle.set_head(f, key, data["head"])
            report["warnings"].append("PR %s has new commits; evidence and approvals for the previous commit are stale."
                                      % pr["number"])
            item = f.items.get(key)
        head = data.get("head") or item.get("head_commit")
        if data.get("ci") in ("pass", "fail"):
            last = f.evidence.latest(item, "ci", commit=head)
            if not last or last["result"] != data["ci"]:
                f.evidence.add(item, "ci", data["ci"], commit=head, ref=data.get("url"), source="provider",
                               summary="provider CI for PR %s" % pr["number"])
            failures = [e for e in f.evidence.list(key) if e["kind"] == "ci" and e["result"] == "fail"]
            if data["ci"] == "fail" and len(failures) >= budget and not item["flags"].get("blocked"):
                lifecycle.set_flag(f, key, "blocked", "CI attempt budget (%d) exhausted; needs a human decision" % budget)
                item = f.items.get(key)
        if data.get("review") in ("approved", "changes_requested"):
            outcome = "pass" if data["review"] == "approved" else "fail"
            last = f.evidence.latest(item, "provider_review", commit=head)
            if not last or last["result"] != outcome:
                f.evidence.add(item, "provider_review", outcome, commit=head, ref=data.get("url"), source="provider",
                               summary="provider review decision: %s" % data["review"])
        if data["state"] == "merged":
            merged = [e for e in f.evidence.list(key) if e["kind"] == "merge" and e.get("ref") == data.get("url")]
            if not merged:
                f.evidence.add(item, "merge", "pass", commit=head, ref=data.get("url"), source="provider",
                               summary="merged as %s" % data.get("merge_commit"),
                               extra={"merge_commit": data.get("merge_commit")})
        tid = str(item["tracker"].get("id"))
        if tid in [str(c) for c in data.get("closes") or []] and not f.policy["completion"].get("allow_closing_keywords"):
            report["warnings"].append(
                "PR %s will close tracker item %s when it merges. Completion needs more than a merge: remove the "
                "closing keyword or auto-transition option." % (pr["number"], tid))
        report["prs"].append({k: pr.get(k) for k in ("number", "state", "draft", "head", "ci", "review", "merge_commit")})
    if item.get("prs"):
        f.changed(f.items.get(key), "phase")
    return report


def local_merge_evidence(f, key):
    """For repositories without a provider: prove the merge with git ancestry."""
    item = f.items.get(key)
    branch = f.bindings.get("repo", {}).get("default_branch") or "main"
    head = item.get("head_commit")
    if not head or not f.project.git_ok("merge-base", "--is-ancestor", head, branch):
        raise FactoryError("Commit %s is not contained in '%s'; no merge evidence recorded." % (head, branch),
                           code="not_merged")
    return f.evidence.add(item, "merge", "pass", commit=head, source="git", ref="git:%s" % branch,
                          summary="%s is an ancestor of %s" % (head[:10], branch))


def accept_event(f, event):
    """Gate for event-driven sync (when a webhook runner exists): drop duplicates, echoes and stale events."""
    seen_path = f.project.state_dir / "events.jsonl"
    delivery = event.get("delivery_id")
    if not delivery:
        return {"accepted": False, "reason": "event has no delivery id"}
    if any(e.get("delivery_id") == delivery for e in read_jsonl(seen_path)):
        return {"accepted": False, "reason": "duplicate delivery"}
    append_jsonl(seen_path, {"delivery_id": delivery, "at": now_iso()})
    identity = (f.tracker_metadata().get("identity") or "").lower()
    if identity and (event.get("actor") or "").lower() == identity:
        return {"accepted": False, "reason": "event was caused by the factory itself (feedback loop)"}
    item = f.items.find_by_tracker(event.get("item_id"))
    if not item:
        return {"accepted": False, "reason": "no tracked item matches"}
    snap = item["tracker"].get("snapshot") or {}
    if event.get("revision") is not None and str(event["revision"]) == str(snap.get("revision")):
        return {"accepted": False, "reason": "stale event: revision already synchronized"}
    f.outbox.enqueue(item["key"], "sync", dedupe_key="sync")
    return {"accepted": True, "item": item["key"]}
