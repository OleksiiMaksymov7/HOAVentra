"""Work items, approvals and evidence: the durable facts gates are computed from."""
from . import schema
from .util import FactoryError, append_jsonl, new_id, now_iso, read_json, read_jsonl, stable_hash, write_json

TYPES = ("epic", "feature", "story", "task", "bug", "debt", "spike")
TEST_LEVELS = ("unit", "component", "integration", "database", "api", "e2e", "regression",
               "security", "accessibility", "performance", "smoke", "experiential")
# Fields that define approved business scope. Changing any of them invalidates approvals.
BASELINE_FIELDS = ("title", "type", "problem", "scope", "non_goals", "actors", "scenarios",
                   "acceptance_criteria", "business_rules", "nfr", "data_api_effects")
TEXT_FIELDS = ("title", "problem", "context", "implementation_outline", "test_plan", "definition_of_done",
               "owner", "priority", "estimate", "milestone", "iteration", "implementer")
LIST_FIELDS = ("scope", "non_goals", "actors", "scenarios", "business_rules", "nfr", "data_api_effects",
               "design_refs", "spec_refs", "open_questions", "related", "components", "branches", "worktrees")
BUG_FIELDS = ("reproduction", "expected", "actual", "environment", "impact")
SPIKE_FIELDS = ("question", "timebox", "deliverable")
SEVERITIES = ("blocker", "critical", "high", "medium", "low", "info")
BLOCKING_SEVERITIES = ("blocker", "critical", "high")


def new_item(item_type, title):
    stamp = now_iso()
    item = {
        "schema_version": 1, "key": "", "correlation_id": new_id("fac"), "type": item_type, "title": title,
        "problem": "", "context": "", "acceptance_criteria": [], "ac_seq": 0,
        "implementation_outline": "", "test_plan": "", "test_matrix": {}, "definition_of_done": "",
        "dependencies_reviewed": False, "depends_on": [], "parent": None,
        "owner": None, "priority": None, "estimate": None, "milestone": None, "iteration": None,
        "implementer": None, "bug": {}, "spike": {}, "tracker_fields": {},
        "phase": "proposed", "flags": {}, "disposition": None, "duplicate_of": None, "reopen_count": 0,
        "base_commit": None, "head_commit": None, "prs": [], "releases": [], "findings": [],
        "tracker": {"provider": None, "id": None, "url": None, "revision": None, "snapshot": None,
                    "synced_at": None, "verified_phase": None, "dedup": "pending", "conflicts": []},
        "done_verified": False, "history": [], "created_at": stamp, "updated_at": stamp,
    }
    for field in LIST_FIELDS:
        item[field] = []
    return item


def baseline_hash(item):
    view = {}
    for field in BASELINE_FIELDS:
        value = item.get(field)
        if field == "acceptance_criteria":
            value = [[ac["id"], ac["text"]] for ac in value or []]
        view[field] = value
    return stable_hash(view)


def completeness(item):
    """Essential content an item needs before it may be called Ready. Returns the missing pieces."""
    missing = []
    for field, label in (("title", "title"), ("problem", "problem or user value"),
                         ("test_plan", "test and validation plan"), ("definition_of_done", "Definition of Done")):
        if not (item.get(field) or "").strip():
            missing.append(label)
    for field, label in (("scope", "scope"), ("non_goals", "explicit non-goals (write 'None identified' if so)"),
                         ("actors", "actors")):
        if not item.get(field):
            missing.append(label)
    if not item.get("acceptance_criteria"):
        missing.append("at least one acceptance criterion")
    if not item.get("dependencies_reviewed"):
        missing.append("dependency review (set dependencies_reviewed after checking depends_on)")
    if item.get("open_questions"):
        missing.append("%d unresolved question(s)" % len(item["open_questions"]))
    if item.get("type") == "bug":
        missing.extend("bug %s" % f for f in BUG_FIELDS if not (item.get("bug", {}).get(f) or "").strip())
    if item.get("type") == "spike":
        missing.extend("spike %s" % f for f in SPIKE_FIELDS if not (item.get("spike", {}).get(f) or "").strip())
    return missing


class ItemStore(object):
    def __init__(self, project):
        self.project = project

    def _path(self, key):
        return self.project.items_dir / (key + ".json")

    def keys(self):
        if not self.project.items_dir.exists():
            return []
        return sorted(p.stem for p in self.project.items_dir.glob("*.json"))

    def all(self):
        return [self.get(key) for key in self.keys()]

    def get(self, key):
        path = self._path(key)
        if not path.exists():
            raise FactoryError("No work item '%s'. Known: %s" % (key, ", ".join(self.keys()) or "none"),
                               code="item_not_found")
        return schema.validate(read_json(path), "item")

    def save(self, item):
        item["updated_at"] = now_iso()
        schema.validate(item, "item")
        write_json(self._path(item["key"]), item)
        return item

    def create(self, item_type, title, fields=None):
        if item_type not in TYPES:
            raise FactoryError("Unknown item type '%s'. Choose one of: %s" % (item_type, ", ".join(TYPES)),
                               code="bad_type")
        if not (title or "").strip():
            raise FactoryError("An item needs a title.", code="missing_title")
        with self.project.lease("items"):
            numbers = [int(k.split("-")[1]) for k in self.keys() if k.startswith("FAC-") and k[4:].isdigit()]
            item = new_item(item_type, title.strip())
            item["key"] = "FAC-%04d" % (max(numbers or [0]) + 1)
            self._apply(item, fields or {})
            return self.save(item)

    def _apply(self, item, changes):
        for field, value in changes.items():
            if field in TEXT_FIELDS:
                item[field] = value
            elif field in LIST_FIELDS:
                if not isinstance(value, list):
                    raise FactoryError("Field '%s' takes a list." % field, code="bad_value")
                item[field] = value
            elif field == "dependencies_reviewed":
                item[field] = bool(value)
            elif field in ("bug", "spike", "test_matrix", "tracker_fields"):
                if not isinstance(value, dict):
                    raise FactoryError("Field '%s' takes an object." % field, code="bad_value")
                if field == "test_matrix":
                    for level, entry in value.items():
                        if level not in TEST_LEVELS:
                            raise FactoryError("Unknown test level '%s'. Known: %s" % (level, ", ".join(TEST_LEVELS)),
                                               code="bad_level")
                        if not entry.get("applicable") and not (entry.get("reason") or "").strip():
                            raise FactoryError("Level '%s' is marked not applicable without a reason." % level,
                                               code="missing_reason")
                item[field].update(value)
            elif field == "type":
                if value not in TYPES:
                    raise FactoryError("Unknown item type '%s'." % value, code="bad_type")
                item[field] = value
            else:
                raise FactoryError("Field '%s' cannot be set directly." % field, code="bad_field")

    def update(self, key, changes):
        """Apply field changes. Returns (item, scope_changed)."""
        item = self.get(key)
        before = baseline_hash(item)
        self._apply(item, changes)
        changed = baseline_hash(item) != before
        if changed:
            item["history"].append({"at": now_iso(), "event": "scope_changed", "actor": self.project.actor,
                                    "fields": sorted(changes)})
        return self.save(item), changed

    def add_ac(self, key, text):
        item = self.get(key)
        if not (text or "").strip():
            raise FactoryError("An acceptance criterion needs text.", code="bad_value")
        item["ac_seq"] += 1  # ids are never reused, so evidence keeps pointing at the right criterion
        ac = {"id": "AC-%d" % item["ac_seq"], "text": text.strip()}
        item["acceptance_criteria"].append(ac)
        item["history"].append({"at": now_iso(), "event": "scope_changed", "actor": self.project.actor,
                                "fields": ["acceptance_criteria"]})
        self.save(item)
        return ac

    def change_ac(self, key, ac_id, text=None):
        item = self.get(key)
        acs = item["acceptance_criteria"]
        match = [ac for ac in acs if ac["id"] == ac_id]
        if not match:
            raise FactoryError("No acceptance criterion '%s' on %s." % (ac_id, key), code="ac_not_found")
        if text is None:
            acs.remove(match[0])
        else:
            match[0]["text"] = text.strip()
        item["history"].append({"at": now_iso(), "event": "scope_changed", "actor": self.project.actor,
                                "fields": ["acceptance_criteria"]})
        return self.save(item)

    def children(self, key):
        return [i for i in self.all() if i.get("parent") == key]

    def set_parent(self, key, parent):
        item = self.get(key)
        if parent is not None:
            if parent == key:
                raise FactoryError("An item cannot be its own parent.", code="cycle")
            cursor, seen = parent, set()
            while cursor:
                if cursor == key or cursor in seen:
                    raise FactoryError("Parent link %s -> %s would create a cycle." % (key, parent), code="cycle")
                seen.add(cursor)
                cursor = self.get(cursor).get("parent")
            if item.get("parent") and item["parent"] != parent:
                raise FactoryError(
                    "%s already has parent %s. Clear it first; an item has exactly one parent." % (key, item["parent"]),
                    code="duplicate_parent")
        item["parent"] = parent
        return self.save(item)

    def add_dependency(self, key, other):
        item = self.get(key)
        self.get(other)
        if other == key:
            raise FactoryError("An item cannot depend on itself.", code="cycle")
        stack, seen = [other], set()
        while stack:
            cursor = stack.pop()
            if cursor == key:
                raise FactoryError("Dependency %s -> %s would create a cycle." % (key, other), code="cycle")
            if cursor in seen:
                continue
            seen.add(cursor)
            stack.extend(self.get(cursor).get("depends_on", []))
        if other not in item["depends_on"]:
            item["depends_on"].append(other)
        return self.save(item)

    def find_by_tracker(self, provider_id):
        for item in self.all():
            if str(item["tracker"].get("id")) == str(provider_id):
                return item
        return None

    def find_by_pr(self, number):
        return [i for i in self.all() if any(str(pr.get("number")) == str(number) for pr in i.get("prs", []))]


class Approvals(object):
    KINDS = ("baseline", "design", "architecture", "plan", "acceptance", "merge", "deploy",
             "risk_acceptance", "next_item", "cancel")
    COMMIT_BOUND = ("acceptance", "merge")

    def __init__(self, project):
        self.project = project
        self.path = project.state_dir / "approvals.jsonl"

    def all(self):
        records, by_id = [], {}
        for raw in read_jsonl(self.path):
            if raw.get("event") == "invalidate":
                target = by_id.get(raw.get("approval_id"))
                if target is not None and not target.get("invalidated"):
                    target["invalidated"] = {"at": raw.get("at"), "reason": raw.get("reason")}
                continue
            records.append(raw)
            by_id[raw.get("id")] = raw
        return records

    def record(self, kind, item, actor, decision="approved", actor_type="human", commit=None, scope=None,
               policy_ref=None, note=None, subject=None):
        if kind not in self.KINDS:
            raise FactoryError("Unknown approval kind '%s'. Known: %s" % (kind, ", ".join(self.KINDS)),
                               code="bad_kind")
        if decision not in ("approved", "denied"):
            raise FactoryError("Decision must be approved or denied.", code="bad_decision")
        if not (actor or "").strip():
            raise FactoryError("An approval needs the approving actor.", code="missing_actor")
        if kind in self.COMMIT_BOUND and decision == "approved" and not (commit or item.get("head_commit")):
            raise FactoryError("A %s approval must name the commit it covers." % kind, code="missing_commit")
        record = {
            "id": new_id("apr"), "kind": kind, "item": item["key"], "actor": actor, "actor_type": actor_type,
            "decision": decision, "baseline_hash": baseline_hash(item),
            "commit": commit or item.get("head_commit"), "scope": scope, "policy_ref": policy_ref,
            "note": note, "subject": subject, "at": now_iso(),
        }
        append_jsonl(self.path, record)
        return record

    def invalidate(self, approval_id, reason):
        append_jsonl(self.path, {"event": "invalidate", "approval_id": approval_id, "reason": reason, "at": now_iso()})

    def invalidate_item(self, item_key, kinds, reason):
        ids = []
        for record in self.all():
            if record["item"] == item_key and record["kind"] in kinds and not record.get("invalidated") \
                    and record["decision"] == "approved":
                self.invalidate(record["id"], reason)
                ids.append(record["id"])
        return ids

    def latest(self, kind, item_key, subject=None):
        found = None
        for record in self.all():
            if record["kind"] == kind and record["item"] == item_key and (subject is None or record.get("subject") == subject):
                found = record
        return found

    def valid(self, kind, item, subject=None):
        """The latest decision of this kind, if it is an approval that still covers the item as it is now."""
        record = self.latest(kind, item["key"], subject)
        if not record or record.get("invalidated") or record["decision"] != "approved":
            return None
        if record.get("baseline_hash") != baseline_hash(item):
            return None
        if kind in self.COMMIT_BOUND and record.get("commit") != item.get("head_commit"):
            return None
        return record


class Evidence(object):
    KINDS = ("test", "browser", "review", "security", "ci", "provider_review", "merge", "deploy")
    PROVIDER_KINDS = ("ci", "provider_review", "merge")  # facts only a provider or git can attest
    RESULTS = ("pass", "fail", "skipped", "blocked")
    AC_KINDS = ("test", "browser")

    def __init__(self, project):
        self.project = project

    def _path(self, item_key):
        return self.project.evidence_dir / (item_key + ".jsonl")

    def list(self, item_key):
        return read_jsonl(self._path(item_key))

    def add(self, item, kind, result, commit=None, level=None, ac_ids=None, command=None, environment=None,
            versions=None, ref=None, actor=None, independent=False, summary=None, pre_existing=False,
            source="agent", flaky_note=None, max_reruns=2, extra=None):
        if kind not in self.KINDS:
            hint = " A test level is given as `--kind test --level %s`." % kind if kind in TEST_LEVELS else ""
            raise FactoryError("Unknown evidence kind '%s'. Known: %s.%s" % (kind, ", ".join(self.KINDS), hint),
                               code="bad_kind")
        if result not in self.RESULTS:
            raise FactoryError("Result must be one of: %s" % ", ".join(self.RESULTS), code="bad_result")
        if kind in self.PROVIDER_KINDS and source not in ("provider", "git"):
            raise FactoryError(
                "'%s' evidence cannot be asserted by an agent. It is collected from the provider with "
                "`factory pr sync`." % kind, code="provider_evidence_only")
        commit = commit or item.get("head_commit")
        if kind != "deploy" and not commit:
            raise FactoryError("Evidence must name the commit under test (set the item head first).",
                               code="missing_commit")
        if kind in ("test", "browser"):
            if level not in TEST_LEVELS:
                raise FactoryError("Test evidence needs --level, one of: %s" % ", ".join(TEST_LEVELS), code="bad_level")
            if not (command or "").strip():
                raise FactoryError("Test evidence needs the exact command or tool action that was run.",
                                   code="missing_command")
        else:
            level = None  # a level describes a test; reviews, CI and delivery records have none
        if kind in ("review", "security") and not (actor or "").strip():
            raise FactoryError("Review evidence needs the reviewing actor.", code="missing_actor")
        if kind == "deploy" and not (environment and (extra or {}).get("version")):
            raise FactoryError("Deploy evidence needs --environment and --version.", code="missing_environment")
        known = {ac["id"] for ac in item.get("acceptance_criteria", [])}
        unknown = [a for a in (ac_ids or []) if a not in known]
        if unknown:
            raise FactoryError("Unknown acceptance criteria: %s" % ", ".join(unknown), code="ac_not_found")
        if kind in ("test", "browser"):
            same = [e for e in self.list(item["key"]) if e["kind"] == kind and e.get("level") == level
                    and e.get("commit") == commit]
            if len(same) > max_reruns:
                raise FactoryError(
                    "Retry budget exhausted: %s/%s already ran %d times on %s. Investigate instead of rerunning."
                    % (kind, level, len(same), commit[:10]), code="retry_budget_exhausted")
            if result == "pass" and any(e["result"] == "fail" for e in same) and not (flaky_note or "").strip():
                raise FactoryError(
                    "This check failed earlier on the same commit. Passing on a rerun needs --flaky-note "
                    "describing what was investigated.", code="flaky_unexplained")
        record = {
            "id": new_id("ev"), "item": item["key"], "kind": kind, "result": result, "commit": commit,
            "level": level, "ac_ids": ac_ids or [], "command": command, "environment": environment,
            "versions": versions, "ref": ref, "actor": actor or self.project.actor, "independent": bool(independent),
            "summary": summary, "pre_existing": bool(pre_existing), "source": source,
            "flaky_note": flaky_note, "at": now_iso(),
        }
        record.update(extra or {})
        append_jsonl(self._path(item["key"]), {k: v for k, v in record.items() if v is not None})
        return record

    def latest(self, item, kind, commit=None, level=None, environment=None):
        """Latest evidence of a kind for the item's head commit (or the given commit)."""
        commit = commit or item.get("head_commit")
        found = None
        for record in self.list(item["key"]):
            if record["kind"] != kind:
                continue
            if kind != "deploy" and record.get("commit") != commit:
                continue
            if level and record.get("level") != level:
                continue
            if environment and record.get("environment") != environment:
                continue
            found = record
        return found

    def ac_coverage(self, item):
        """Map each acceptance criterion to its latest result at the head commit (None if untested there)."""
        coverage = {ac["id"]: None for ac in item.get("acceptance_criteria", [])}
        for record in self.list(item["key"]):
            if record["kind"] in self.AC_KINDS and record.get("commit") == item.get("head_commit"):
                for ac_id in record.get("ac_ids", []):
                    if ac_id in coverage:
                        coverage[ac_id] = record["result"]
        return coverage
