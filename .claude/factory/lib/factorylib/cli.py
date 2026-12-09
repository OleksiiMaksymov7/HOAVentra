"""The `factory` command line. Every command prints one JSON document and exits 0, or 1 on a reported error."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import (audit, backlog, discovery, guard, install, lifecycle, mapping, migrate, models, policy as policy_mod,
               sync, util)
from .core import Factory
from .items import BUG_FIELDS, LIST_FIELDS, SEVERITIES, SPIKE_FIELDS, TEST_LEVELS, TEXT_FIELDS, baseline_hash, completeness
from .project import PACKAGE_DIR, Project, factory_version
from .util import FactoryError, new_id, now_iso

GATE_FOR_KIND = {"baseline": "requirements_baseline", "design": "design", "architecture": "architecture",
                 "plan": "implementation_plan", "acceptance": "final_acceptance", "merge": "merge",
                 "deploy": "deploy", "next_item": "next_item"}
SETTABLE = ("budgets.", "completion.", "sync.", "continuous.scope.", "audit.", "models.", "hook_auto_allow",
            "protected_branches")


def A(*names, **kwargs):
    return names, kwargs


def _split(value):
    return [v.strip() for v in value.split("|") if v.strip()]


def _ids(value):
    """Identifier lists (item keys, environments, branches...) may be separated by commas or by '|'."""
    return [v.strip() for v in (value or "").replace(",", "|").split("|") if v.strip()]


def _pairs(values):
    out = {}
    for value in values or []:
        if "=" not in value:
            raise FactoryError("Expected NAME=VALUE, got '%s'." % value, code="bad_argument")
        name, text = value.split("=", 1)
        out[name.strip()] = text
    return out


def _coerce(text):
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if text.lstrip("-").isdigit():
        return int(text)
    if text.startswith("[") or text.startswith("{"):
        return json.loads(text)
    return text


def _item_view(f, item):
    return {"key": item["key"], "type": item["type"], "title": item["title"], "phase": item["phase"],
            "status": lifecycle.effective_status(f, item), "flags": sorted(item["flags"]),
            "tracker": item["tracker"].get("url") or item["tracker"].get("id"),
            "next": f.next_action(item), "workflow": _workflow(item)}


# The procedure that governs each phase: a session that resumes reads this file before it acts.
PHASE_WORKFLOWS = {
    "proposed": "feature-discovery", "needs_clarification": "feature-discovery",
    "ready": "implementation", "in_progress": "implementation", "validation": "testing", "review": "review",
    "awaiting_approval": "delivery", "ready_to_merge": "delivery", "merged": "delivery", "released": "delivery",
}


def _workflow(item):
    if item.get("disposition") or item["phase"] not in PHASE_WORKFLOWS:
        return None
    return ".claude/factory/workflows/%s.md" % PHASE_WORKFLOWS[item["phase"]]


# ------------------------------------------------------------------ setup
def cmd_version(f, a):
    return {"factory_version": factory_version(), "package": str(PACKAGE_DIR), "project_root": str(f.project.root)}


def cmd_doctor(f, a):
    checks = [{"check": "python >= 3.9", "ok": sys.version_info >= (3, 9), "detail": sys.version.split()[0]}]
    for rel in ("VERSION", "settings.fragment.json", "hooks/pre_tool_use.py", "hooks/session_start.py",
                "schemas/item.schema.json", "workflows", "templates"):
        checks.append({"check": "package file %s" % rel, "ok": (PACKAGE_DIR / rel).exists()})
    modified = install.modified_files(PACKAGE_DIR.parent)
    checks.append({"check": "package matches its manifest", "ok": modified is not None and not any(modified.values()),
                   "detail": modified if modified is not None else "no MANIFEST.json"})
    settings = f.project.root / ".claude" / "settings.json"
    wired = settings.exists() and install.HOOK_MARK in settings.read_text(encoding="utf-8", errors="replace")
    checks.append({"check": "hooks wired in .claude/settings.json", "ok": wired,
                   "detail": None if wired else "run `factory install`"})
    checks.append({"check": "factory initialized", "ok": f.project.initialized})
    if f.project.initialized:
        checks.append({"check": "state identity", "ok": install.verify_identity(f.project) is None,
                       "detail": install.verify_identity(f.project)})
        checks.append({"check": "state schema current", "ok": not migrate.status(f.project)["needed"]})
    return {"ok": all(c["ok"] for c in checks[:2]), "checks": checks}


def cmd_detect(f, a):
    return discovery.detect(f.project.root, probe=not a.no_probe)


def cmd_install(f, a):
    report = install.install(f.project, dry_run=a.dry_run)
    if not a.dry_run:
        audit.record(f.project, "install", "ok", after={"created": report["created"]})
    return report


def cmd_init_status(f, a):
    if not f.project.initialized:
        return {"initialized": False, "status": "not installed"}
    config = f.project.load("factory")
    return {"initialized": config["init"]["status"] == "initialized", "init": config["init"],
            "project": config["project"], "identity_warning": install.verify_identity(f.project)}


def cmd_init_complete(f, a):
    config = f.project.load("factory")
    if f.policy.get("pending_approval"):
        raise FactoryError("Approve an autonomy mode first: `factory policy set-mode <mode> --by <name>`.",
                           code="policy_pending")
    config["init"].update(status="initialized", approved_by=a.by, approved_at=now_iso())
    config["project"]["kind"] = a.kind
    if a.docs_dir:
        config["docs_dir"] = a.docs_dir
    f.project.save("factory", config)
    audit.record(f.project, "init_complete", "ok", actor=a.by)
    return {"initialized": True, "init": config["init"]}


def cmd_init_rebind(f, a):
    return install.rebind(f.project, a.by)


def cmd_config_show(f, a):
    return f.project.load("factory")


def cmd_decision_add(f, a):
    config = f.project.load("factory")
    entry = {"id": new_id("dec"), "title": a.title, "class": a.cls, "decision": a.decision, "by": a.by,
             "at": now_iso(), "alternatives": a.alternatives, "consequences": a.consequences, "item": a.item}
    config["decisions"].append({k: v for k, v in entry.items() if v is not None})
    f.project.save("factory", config)
    audit.record(f.project, "decision", "ok", item=a.item, reason=a.title, actor=a.by)
    return entry


def cmd_assumption_add(f, a):
    config = f.project.load("factory")
    entry = {"id": new_id("asm"), "text": a.text, "impact": a.impact, "validation": a.validation, "status": "open",
             "at": now_iso()}
    config["assumptions"].append(entry)
    f.project.save("factory", config)
    return entry


def cmd_assumption_resolve(f, a):
    config = f.project.load("factory")
    for entry in config["assumptions"]:
        if entry["id"] == a.id:
            entry.update(status=a.status, resolved_by=a.by, resolved_at=now_iso())
            f.project.save("factory", config)
            return entry
    raise FactoryError("No assumption '%s'." % a.id, code="not_found")


# ------------------------------------------------------------------ policy
def cmd_policy_show(f, a):
    return f.policy


def _save_policy(f, action, by, detail):
    f.save_policy()
    audit.record(f.project, "policy:%s" % action, "ok", actor=by, after=detail)
    return f.policy


def cmd_policy_set_mode(f, a):
    policy_mod.set_mode(f.policy, a.mode, a.by)
    _save_policy(f, "set-mode", a.by, {"mode": a.mode})
    return {"mode": a.mode, "gates": {g: v["mode"] for g, v in f.policy["gates"].items()},
            "permissions": {p: v["decision"] for p, v in f.policy["permissions"].items()},
            "note": "This affects future actions immediately. History is kept in mode_history."}


def cmd_policy_grant(f, a):
    scope = {k: _ids(v) for k, v in (("providers", a.providers), ("repositories", a.repositories),
                                       ("projects", a.projects), ("environments", a.environments),
                                       ("branches", a.branches)) if v}
    perm = policy_mod.grant(f.policy, a.action, a.by, a.decision, scope, a.valid_until)
    _save_policy(f, "grant", a.by, {a.action: perm})
    return {a.action: perm}


def cmd_policy_revoke(f, a):
    perm = policy_mod.revoke(f.policy, a.action, a.by)
    _save_policy(f, "revoke", a.by, {a.action: "deny"})
    return {a.action: perm}


def cmd_policy_gate(f, a):
    entry = policy_mod.set_gate(f.policy, a.gate, a.mode, a.by, _ids(a.items), _ids(a.parents), a.all)
    _save_policy(f, "gate", a.by, {a.gate: entry})
    return {a.gate: entry}


def cmd_policy_set(f, a):
    if not any(a.key == p or a.key.startswith(p) for p in SETTABLE):
        raise FactoryError("Only these settings can be changed here: %s" % ", ".join(SETTABLE), code="bad_key")
    target, parts = f.policy, a.key.split(".")
    if parts[0] == "models" and (len(parts) != 3 or parts[1] not in ("tiers", "roles", "escalation")):
        raise FactoryError("Use models.tiers.<tier>, models.roles.<role> or models.escalation.<setting>.", code="bad_key")
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = _coerce(a.value)
    if parts[0] == "models":
        models.validate(f.policy)   # an invalid table is refused before anything is saved
    _save_policy(f, "set", a.by, {a.key: a.value})
    return {a.key: target[parts[-1]]}


def cmd_policy_check(f, a):
    ctx = {k: v for k, v in (("environment", a.environment), ("branch", a.branch), ("provider", a.provider),
                             ("repository", a.repository)) if v}
    decision, reason, ref = f.authorize(a.action, **ctx)
    return {"action": a.action, "decision": decision, "reason": reason, "policy_ref": ref}


def cmd_policy_pause(f, a):
    policy_mod.pause(f.policy, a.by or f.project.actor, a.reason or "")
    _save_policy(f, "pause", a.by, {"paused": True})
    f.checkpoint(paused_at=now_iso())
    return {"paused": True, "resume_condition": "the user runs `factory policy resume --by <name>`",
            "checkpoint": f.run_state()}


def cmd_policy_resume(f, a):
    policy_mod.resume(f.policy, a.by)
    _save_policy(f, "resume", a.by, {"paused": False})
    return {"paused": False, "next": "run `factory resume` to reconcile before continuing"}


# ------------------------------------------------------------------ bindings / tracker
def cmd_bind(f, a):
    bindings = f.bindings
    if a.kind == "show":
        return bindings
    entry = {"provider": a.provider, "bound_by": a.by, "bound_at": now_iso()}
    if a.url:
        parsed = discovery.parse_remote(a.url)
        entry.update({k: v for k, v in parsed.items() if k in ("owner", "repo", "organization_url", "project", "url")})
    for key in ("owner", "repo", "organization_url", "project", "team"):
        if getattr(a, key, None):
            entry[key] = getattr(a, key)
    needed = {"github": ("owner", "repo"), "azure": ("organization_url", "project") + (("repo",) if a.kind == "repo" else ()),
              "mock": (), "local": (), "none": ()}[a.provider]
    missing = [k for k in needed if not entry.get(k)]
    if missing:
        raise FactoryError("Binding %s to %s needs: %s" % (a.kind, a.provider, ", ".join(missing)), code="incomplete_binding")
    if a.provider == "none":
        entry["provider"] = None
    bindings[a.kind] = entry
    f.project.save("bindings", bindings)
    out = {"bound": a.kind, "binding": entry}
    if a.kind == "repo" and not a.no_discover:
        result = f.repo().discover()
        if result.ok:
            entry.update(default_branch=result.data.get("default_branch"), ci=bool(result.data.get("ci")),
                         required_reviews=int(result.data.get("required_reviews") or 0))
            bindings["repo"] = entry
            f.project.save("bindings", bindings)
            branch = result.data.get("default_branch")
            if branch and branch not in f.policy["protected_branches"]:
                f.policy["protected_branches"].append(branch)
                f.save_policy()
            out["discovered"] = result.data
        else:
            out["discovery_warning"] = "%s: %s" % (result.status, result.message)
    audit.record(f.project, "bind:%s" % a.kind, "ok", actor=a.by, provider=a.provider, after=entry)
    return out


def cmd_tracker_discover(f, a):
    meta = f.tracker_metadata(refresh=True)
    stored = f.mappings.get("tracker")
    out = {"metadata": meta}
    if stored:
        out["mapping_problems"] = mapping.problems(stored, meta)
        out["mapping_fingerprint_changed"] = stored.get("fingerprint") != mapping.fingerprint(meta)
    return out


def cmd_map(f, a):
    mappings = f.mappings
    if a.op == "show":
        return mappings.get("tracker") or {"message": "no mapping yet; run `factory tracker map propose`"}
    meta = f.tracker_metadata()
    if a.op == "propose":
        mappings["tracker"] = mapping.propose(meta)
    elif a.op == "set":
        if not mappings.get("tracker"):
            raise FactoryError("Run `factory tracker map propose` first.", code="no_mapping")
        if not (a.type and a.phase and a.state):
            raise FactoryError("map set needs --type, --phase and --state.", code="bad_argument")
        mapping.set_state(mappings["tracker"], meta, a.type, a.phase, a.state, a.reason)
    elif a.op == "approve":
        if not mappings.get("tracker"):
            raise FactoryError("Run `factory tracker map propose` first.", code="no_mapping")
        if not a.by:
            raise FactoryError("Approval needs --by.", code="missing_actor")
        found = mapping.problems(mappings["tracker"], meta)
        if found:
            raise FactoryError("The mapping does not fit the tracker: %s" % "; ".join(found), code="mapping_invalid")
        mapping.approve(mappings["tracker"], a.by, a.accept_proposals)
        audit.record(f.project, "mapping_approve", "ok", actor=a.by)
    f.project.save("mappings", mappings)
    return mappings["tracker"]


def cmd_tracker_search(f, a):
    result = f.tracker().search(a.text, include_closed=not a.open_only)
    return result.to_dict()


def cmd_tracker_ensure(f, a):
    return sync.ensure(f, a.item, a.decide)


def cmd_tracker_reconcile(f, a):
    """Compare every source of truth and report contradictions instead of picking a silent winner."""
    report = {"flush": sync.flush(f, a.item), "items": []}
    keys = [a.item] if a.item else f.items.keys()
    for key in keys:
        item = f.items.get(key)
        entry = {"key": key, "phase": item["phase"], "contradictions": list(item["tracker"].get("conflicts", []))}
        if f.tracker_bound() and item["tracker"].get("id"):
            f.outbox.enqueue(key, "sync", dedupe_key="sync")
        if item.get("prs"):
            entry["prs"] = sync.pr_sync(f, key)
        item = f.items.get(key)
        if item["phase"] in ("merged", "released", "done") and any(p.get("state") != "merged" for p in item["prs"]):
            entry["contradictions"].append({"kind": "phase_vs_provider", "detail": "phase says merged but a PR is not"})
        if not f.approvals.valid("baseline", item) and lifecycle.PHASES.index(item["phase"]) >= 2:
            entry["contradictions"].append({"kind": "phase_vs_spec", "detail": "work is past 'ready' but the baseline "
                                            "is not approved for the current scope"})
        report["items"].append(entry)
    report["flush_after"] = sync.flush(f, a.item)
    return report


def cmd_tracker_resolve(f, a):
    item = f.items.get(a.item)
    resolved = item["tracker"]["conflicts"]
    item["tracker"]["conflicts"] = []
    item["tracker"]["state_override"] = None
    for flag in ("needs_attention",) + (("paused",) if a.action != "keep-paused" else ()):
        item["flags"].pop(flag, None)
    item["history"].append({"at": now_iso(), "event": "conflict_resolved", "actor": a.by, "note": a.note,
                            "action": a.action, "conflicts": resolved})
    f.items.save(item)
    audit.record(f.project, "conflict_resolved", "ok", item=a.item, actor=a.by, reason=a.note, before=resolved)
    if a.action == "cancel":
        lifecycle.close_as(f, a.item, "cancelled", a.by, a.note)
    elif a.action == "reopen":
        lifecycle.reopen(f, a.item, a.note, a.by)
    else:
        f.changed(f.items.get(a.item), "phase")
    return {"item": a.item, "resolved": resolved, "action": a.action}


# ------------------------------------------------------------------ items
def cmd_item_new(f, a):
    fields = json.loads(Path(a.json).read_text()) if a.json else {}
    item = f.items.create(a.type, a.title, fields)
    for text in a.ac or []:
        f.items.add_ac(item["key"], text)
    audit.record(f.project, "item_new", "ok", item=item["key"], after={"title": a.title, "type": a.type})
    f.checkpoint(active_item=item["key"])
    return f.items.get(item["key"])


def cmd_item_show(f, a):
    item = f.items.get(a.item)
    return {"item": item, "status": lifecycle.effective_status(f, item), "next": f.next_action(item),
            "workflow": _workflow(item), "missing_for_ready": completeness(item), "baseline_hash": baseline_hash(item),
            "ac_coverage": f.evidence.ac_coverage(item), "pending_sync": len(f.outbox.pending(a.item))}


def cmd_item_list(f, a):
    return {"items": [_item_view(f, i) for i in f.items.all()]}


def _after_scope_change(f, key, changed):
    out = {"scope_changed": changed, "invalidated_approvals": []}
    if changed:
        out["invalidated_approvals"] = f.approvals.invalidate_item(
            key, ("baseline", "design", "plan", "acceptance", "merge"), "scope changed after approval")
        out["note"] = ("Scope changed: the baseline needs re-approval, and affected estimates, tests and reviews "
                       "must be revalidated.") if out["invalidated_approvals"] else None
        audit.record(f.project, "scope_change", "ok", item=key, after=out)
    f.changed(f.items.get(key), "phase")
    return out


def cmd_item_set(f, a):
    changes = json.loads(Path(a.json).read_text()) if a.json else {}
    for name, value in _pairs(a.field).items():
        if name not in TEXT_FIELDS and name not in ("type", "dependencies_reviewed"):
            raise FactoryError("'%s' is not a text field. Text fields: %s" % (name, ", ".join(TEXT_FIELDS)), code="bad_field")
        changes[name] = _coerce(value) if name == "dependencies_reviewed" else value
    for name, value in _pairs(a.list).items():
        if name not in LIST_FIELDS:
            raise FactoryError("'%s' is not a list field. List fields: %s" % (name, ", ".join(LIST_FIELDS)), code="bad_field")
        changes[name] = _split(value)
    for group, allowed, values in (("bug", BUG_FIELDS, a.bug), ("spike", SPIKE_FIELDS, a.spike)):
        pairs = _pairs(values)
        bad = [k for k in pairs if k not in allowed]
        if bad:
            raise FactoryError("Unknown %s field(s): %s. Known: %s" % (group, ", ".join(bad), ", ".join(allowed)),
                               code="bad_field")
        if pairs:
            changes[group] = pairs
    if a.tracker_field:
        changes["tracker_fields"] = _pairs(a.tracker_field)
    if not changes:
        raise FactoryError("Nothing to change.", code="bad_argument")
    item, changed = f.items.update(a.item, changes)
    return dict(_after_scope_change(f, a.item, changed), item=a.item, updated=sorted(changes))


def cmd_item_matrix(f, a):
    matrix = {}
    for level, value in _pairs(a.levels).items():
        verdict, _, reason = value.partition(":")
        if verdict not in ("yes", "no"):
            raise FactoryError("Use LEVEL=yes or LEVEL=no:reason (levels: %s)." % ", ".join(TEST_LEVELS), code="bad_argument")
        matrix[level] = {"applicable": verdict == "yes", "reason": reason}
    f.items.update(a.item, {"test_matrix": matrix})
    item = f.items.get(a.item)
    return {"item": a.item, "test_matrix": item["test_matrix"],
            "unassessed": [l for l in TEST_LEVELS if l not in item["test_matrix"]]}


def cmd_item_ac(f, a):
    if a.op == "add":
        result = f.items.add_ac(a.item, a.text)
    elif a.op == "set":
        f.items.change_ac(a.item, a.id, a.text)
        result = {"id": a.id, "text": a.text}
    else:
        f.items.change_ac(a.item, a.id, None)
        result = {"id": a.id, "removed": True}
    return dict(_after_scope_change(f, a.item, True), ac=result)


def cmd_item_link(f, a):
    if a.parent:
        f.items.set_parent(a.item, None if a.parent == "none" else a.parent)
    for key in a.depends_on or []:
        f.items.add_dependency(a.item, key)
    if a.related:
        item = f.items.get(a.item)
        item["related"] = sorted(set(item["related"] + a.related))
        f.items.save(item)
    item = f.items.get(a.item)
    sync.enqueue_links(f, item)
    f.changed(item, "phase")
    return {"item": a.item, "parent": item["parent"], "depends_on": item["depends_on"], "related": item["related"]}


def cmd_item_branch(f, a):
    item = f.items.get(a.item)
    if a.name not in item["branches"]:
        item["branches"].append(a.name)
    if a.worktree and a.worktree not in item["worktrees"]:
        item["worktrees"].append(a.worktree)
    if a.base and not item.get("base_commit"):
        item["base_commit"] = a.base
    if a.implementer:
        item["implementer"] = a.implementer
    f.items.save(item)
    return {"item": a.item, "branches": item["branches"], "base_commit": item["base_commit"]}


def cmd_item_head(f, a):
    item, stale = lifecycle.set_head(f, a.item, a.commit, a.base)
    return {"item": a.item, "head_commit": item["head_commit"], "invalidated_approvals": stale,
            "note": "Evidence recorded for earlier commits no longer counts toward gates." if stale else None}


def cmd_item_pr(f, a):
    item = f.items.get(a.item)
    known = {ac["id"] for ac in item["acceptance_criteria"]}
    acs = _split((a.acs or "").replace(",", "|"))
    unknown = [x for x in acs if x not in known]
    if unknown:
        raise FactoryError("Unknown acceptance criteria: %s" % ", ".join(unknown), code="ac_not_found")
    existing = [p for p in item["prs"] if str(p["number"]) == str(a.number)]
    entry = existing[0] if existing else {"number": str(a.number), "state": None}
    entry.update(url=a.url or entry.get("url"), acs=acs or entry.get("acs") or [])
    if not existing:
        item["prs"].append(entry)
    f.items.save(item)
    f.changed(item, "pr")
    return {"item": a.item, "prs": item["prs"], "next": "run `factory pr sync %s` to verify it with the provider" % a.item}


def cmd_item_finding(f, a):
    item = f.items.get(a.item)
    if a.op == "add":
        if a.severity not in SEVERITIES:
            raise FactoryError("Severity must be one of: %s" % ", ".join(SEVERITIES), code="bad_severity")
        entry = {"id": "FND-%d" % (len(item["findings"]) + 1), "severity": a.severity, "title": a.title,
                 "detail": a.detail, "evidence": a.evidence, "remediation": a.remediation, "status": "open",
                 "source": a.source, "at": now_iso()}
        item["findings"].append(entry)
    else:
        match = [x for x in item["findings"] if x["id"] == a.id]
        if not match:
            raise FactoryError("No finding '%s' on %s." % (a.id, a.item), code="not_found")
        entry = match[0]
        if a.op == "resolve":
            entry.update(status="resolved", resolution=a.note, resolved_at=now_iso())
        else:
            approval = f.approvals.valid("risk_acceptance", item, subject=a.id)
            if not approval or approval.get("actor_type") != "human":
                raise FactoryError(
                    "Risk acceptance must come from an authorized person. Record it first: "
                    "`factory approval record %s --kind risk_acceptance --subject %s --by <name>`." % (a.item, a.id),
                    code="risk_acceptance_missing")
            entry.update(status="accepted", accepted_by=approval["actor"], residual_risk=a.note)
    f.items.save(item)
    audit.record(f.project, "finding:%s" % a.op, "ok", item=a.item, after=entry)
    return entry


def cmd_item_flag(f, a):
    if a.op in ("block", "pause", "fail"):
        flag = {"block": "blocked", "pause": "paused", "fail": "failed"}[a.op]
        item = lifecycle.set_flag(f, a.item, flag, a.reason)
    else:
        flag = {"unblock": "blocked", "unpause": "paused", "unfail": "failed"}[a.op]
        item = lifecycle.clear_flag(f, a.item, flag)
    return _item_view(f, item)


def cmd_item_close(f, a):
    item = lifecycle.close_as(f, a.item, a.op if a.op == "duplicate" else "cancelled", a.by, a.reason,
                              getattr(a, "of", None))
    if a.op == "duplicate":
        sync.enqueue_links(f, item)
    return _item_view(f, item)


def cmd_item_reopen(f, a):
    return _item_view(f, lifecycle.reopen(f, a.item, a.reason))


def cmd_gate(f, a):
    item = f.items.get(a.item)
    unmet = lifecycle.check(f, item, a.phase)
    return {"item": a.item, "from": item["phase"], "to": a.phase, "passes": not unmet, "unmet": unmet}


def cmd_transition(f, a):
    item = lifecycle.transition(f, a.item, a.phase, a.reason)
    if a.phase == "done":
        run = f.run_state()
        f.checkpoint(items_completed=sorted(set(run.get("items_completed", []) + [a.item])))
    return _item_view(f, item)


# ------------------------------------------------------------------ evidence / approvals
def cmd_evidence_add(f, a):
    item = f.items.get(a.item)
    extra = {"version": a.version} if a.version else None
    record = f.evidence.add(
        item, a.kind, a.result, commit=a.commit, level=a.level, ac_ids=_split((a.ac or "").replace(",", "|")),
        command=a.command, environment=a.environment, versions=a.versions, ref=a.ref, actor=a.actor,
        independent=a.independent, summary=a.summary, pre_existing=a.pre_existing, flaky_note=a.flaky_note,
        max_reruns=f.policy["budgets"]["max_test_reruns"], extra=extra)
    audit.record(f.project, "evidence", a.result, item=a.item, evidence=record["id"],
                 after={"kind": a.kind, "level": a.level, "commit": record.get("commit")})
    f.changed(f.items.get(a.item), "phase")
    return record


def cmd_evidence_list(f, a):
    item = f.items.get(a.item)
    records = f.evidence.list(a.item)
    for record in records:
        record["current"] = record.get("commit") == item.get("head_commit") or record["kind"] == "deploy"
    return {"item": a.item, "head_commit": item.get("head_commit"), "evidence": records,
            "ac_coverage": f.evidence.ac_coverage(item)}


def cmd_approval_record(f, a):
    item = f.items.get(a.item)
    record = f.approvals.record(a.kind, item, a.by, "denied" if a.deny else "approved", "human", a.commit,
                                a.scope, None, a.note, a.subject)
    audit.record(f.project, "approval:%s" % a.kind, record["decision"], item=a.item, actor=a.by, reason=a.note,
                 after={"baseline_hash": record["baseline_hash"], "commit": record["commit"]})
    f.changed(f.items.get(a.item), "phase")
    return record


def cmd_approval_delegate(f, a):
    """Apply a delegated approval. Only possible when a person delegated this gate for this item."""
    item = f.items.get(a.item)
    gate = GATE_FOR_KIND.get(a.kind)
    if not gate:
        raise FactoryError("'%s' approvals cannot be delegated." % a.kind, code="not_delegable")
    if policy_mod.gate_mode(f.policy, gate, item) != "delegated":
        raise FactoryError(
            "Gate '%s' is not delegated for %s in mode '%s'. A person must approve, or delegate it with "
            "`factory policy gate %s delegated --by <name> --items %s`." % (gate, a.item, f.policy["mode"], gate, a.item),
            code="not_delegated")
    if a.kind == "acceptance":
        unmet = lifecycle._tests(f, item) + lifecycle._review(f, item)
        if unmet:
            raise FactoryError("Delegated acceptance needs complete evidence first: %s" % "; ".join(unmet),
                               code="evidence_incomplete", details={"unmet": unmet})
    entry = f.policy["gates"][gate]
    ref = "policy:gate:%s@%s by %s" % (gate, entry.get("approved_at"), entry.get("approved_by"))
    record = f.approvals.record(a.kind, item, "policy", "approved", "delegated", None, None, ref, a.note)
    audit.record(f.project, "approval:%s" % a.kind, "approved-delegated", item=a.item, policy_ref=ref)
    f.changed(f.items.get(a.item), "phase")
    return record


def cmd_approval_list(f, a):
    return {"approvals": [r for r in f.approvals.all() if not a.item or r["item"] == a.item]}


def cmd_pr_sync(f, a):
    return sync.pr_sync(f, a.item)


def cmd_pr_merge_evidence(f, a):
    record = sync.local_merge_evidence(f, a.item)
    item = f.items.get(a.item)
    if not item["prs"]:
        return record
    raise FactoryError("This item has pull requests; merge evidence comes from `factory pr sync`.", code="use_pr_sync")


# ------------------------------------------------------------------ outbox / run / reporting
def cmd_outbox(f, a):
    if a.op == "list":
        return {"operations": f.outbox.pending(a.item)}
    if a.op == "retry":
        return {"reset": f.outbox.retry(a.item, a.op_id), "flush": sync.flush(f, a.item, force=True)}
    return sync.flush(f, a.item, force=a.force)


def _warnings(f):
    warnings = []
    identity = install.verify_identity(f.project)
    if identity:
        warnings.append(identity)
    state = migrate.status(f.project)
    if state["interrupted"]:
        warnings.append("A migration was interrupted. Run `factory migrate run` to restore and finish it.")
    elif state["needed"]:
        warnings.append("State schema v%s differs from v%s. Run `factory migrate run`."
                        % (state["stored_schema"], state["target_schema"]))
    if f.policy.get("pending_approval"):
        warnings.append("The autonomy policy is an unapproved default; external actions will ask for confirmation.")
    if f.tracker_bound() and not (f.mappings.get("tracker") or {}).get("valid"):
        warnings.append("The tracker workflow mapping is not approved or no longer valid.")
    for entry in util.RECOVERIES:
        warnings.append("Recovered corrupt file %s from backup." % entry["path"])
    return warnings


def cmd_status(f, a):
    if not f.project.initialized:
        return {"initialized": False, "message": "Run /factory-init to set the factory up in this project."}
    config = f.project.load("factory")
    a.item = a.item or a.item_option
    if a.item:
        return cmd_item_show(f, a)
    ops = f.outbox.pending()
    run = f.run_state()
    bindings = f.bindings
    return {
        "factory_version": factory_version(), "init": config["init"]["status"], "mode": f.policy["mode"],
        "paused": f.policy["paused"] if policy_mod.is_paused(f.policy) else False,
        "repo": {k: bindings["repo"].get(k) for k in ("provider", "owner", "repo", "project", "default_branch")},
        "tracker": {k: bindings["tracker"].get(k) for k in ("provider", "owner", "repo", "project")},
        "active_item": run.get("active_item"), "run_notes": run.get("notes", [])[-5:],
        "items": [_item_view(f, i) for i in f.items.all()],
        "unsynchronized": {"pending": len([o for o in ops if o["status"] == "pending"]),
                           "unknown_outcome": len([o for o in ops if o["status"] == "unknown"]),
                           "blocked": [{"item": o["item"], "kind": o["kind"], "reason": o["last_error"]}
                                       for o in ops if o["status"] == "blocked"]},
        "warnings": _warnings(f),
    }


def cmd_resume(f, a):
    """Reconcile reality before continuing: outcomes, PRs, CI, tracker, stale approvals."""
    f.project.require_initialized()
    report = {"warnings": _warnings(f), "reconciled": {}, "items": []}
    if policy_mod.is_paused(f.policy):
        report["stopped"] = "The factory is paused. Resume condition: `factory policy resume --by <name>`."
    if f.tracker_bound():
        report["reconciled"]["outbox"] = sync.flush(f)
    for item in f.items.all():
        if item.get("disposition") or item["phase"] in ("proposed", "done"):
            continue
        if item.get("prs"):
            report["reconciled"].setdefault("prs", []).append(sync.pr_sync(f, item["key"]))
        for branch in item.get("branches", []):
            if f.project.git("rev-parse", "--git-dir") and not f.project.git_ok("rev-parse", "--verify", "--quiet",
                                                                                 "refs/heads/" + branch):
                report["warnings"].append("%s: recorded branch '%s' no longer exists locally." % (item["key"], branch))
    if f.tracker_bound():
        report["reconciled"]["outbox_after"] = sync.flush(f)
    dirty = f.project.git("status", "--porcelain")
    if dirty:
        report["warnings"].append("The working tree has %d uncommitted change(s); inspect them before editing."
                                  % len(dirty.splitlines()))
    run = f.run_state()
    report["active_item"] = run.get("active_item")
    report["run_notes"] = run.get("notes", [])[-10:]
    report["items"] = [_item_view(f, i) for i in f.items.all() if i["phase"] != "done" and not i.get("disposition")]
    active = [i for i in report["items"] if i["key"] == run.get("active_item")]
    report["workflow"] = active[0]["workflow"] if active else None
    report["next_safe_action"] = active[0]["next"] if active else (
        "no active item; run `factory backlog next`" if not report.get("stopped") else report["stopped"])
    audit.record(f.project, "resume", "ok", after={"active_item": run.get("active_item")})
    return report


def cmd_run(f, a):
    if a.op == "start":
        f.project.new_run()
        return f.checkpoint(started_at=now_iso(), items_completed=[], notes=[], max_tier_uses=[])
    if a.op == "note":
        run = f.run_state()
        notes = run.get("notes", []) + [{"at": now_iso(), "note": util.redact_text(a.text)}]
        return f.checkpoint(notes=notes[-50:])
    return f.run_state()


def cmd_backlog(f, a):
    if a.op == "next":
        return backlog.next_item(f)
    eligible, skipped, cycles = backlog.evaluate(f)
    return {"eligible": [i["key"] for i in eligible], "skipped": skipped, "cycles": cycles}


def cmd_audit(f, a):
    if a.op == "prune":
        return {"removed": audit.prune(f.project, f.policy.get("audit", {}).get("retention_days", 365))}
    return {"records": audit.tail(f.project, a.n, a.item)}


def cmd_trace(f, a):
    """Traceability index: requirement -> item -> acceptance criterion -> evidence -> commit -> PR -> release."""
    config = f.project.load("factory")
    index = {"generated_at": now_iso(), "decisions": config.get("decisions", []), "items": []}
    for item in f.items.all():
        records = f.evidence.list(item["key"])
        index["items"].append({
            "key": item["key"], "title": item["title"], "type": item["type"], "status": lifecycle.effective_status(f, item),
            "specifications": item.get("spec_refs", []), "tracker": item["tracker"].get("url") or item["tracker"].get("id"),
            "parent": item.get("parent"), "depends_on": item.get("depends_on", []),
            "acceptance_criteria": [{
                "id": ac["id"], "text": ac["text"],
                "evidence": [{"id": r["id"], "kind": r["kind"], "level": r.get("level"), "result": r["result"],
                              "commit": r.get("commit"), "command": r.get("command"), "ref": r.get("ref")}
                             for r in records if ac["id"] in r.get("ac_ids", [])]} for ac in item["acceptance_criteria"]],
            "commits": {"base": item.get("base_commit"), "head": item.get("head_commit")},
            "pull_requests": [{k: p.get(k) for k in ("number", "url", "state", "merge_commit", "acs")} for p in item["prs"]],
            "releases": item.get("releases", []) + [r.get("version") for r in records if r["kind"] == "deploy"],
            "approvals": [{k: r.get(k) for k in ("id", "kind", "actor", "actor_type", "decision", "at", "commit")}
                          for r in f.approvals.all() if r["item"] == item["key"]],
        })
    if a.write:
        util.write_json(f.project.state_dir / "traceability.json", index)
        index["written_to"] = ".factory/state/traceability.json"
    return index


# ------------------------------------------------------------------ maintenance
def cmd_migrate(f, a):
    return migrate.status(f.project) if a.op == "status" else migrate.run(f.project)


def cmd_upgrade(f, a):
    return install.upgrade(f.project, a.source, a.on_modified, a.allow_downgrade)


def cmd_export(f, a):
    return install.export(PACKAGE_DIR.parent, a.destination, a.overwrite)


def cmd_portability(f, a):
    return install.portability_check(PACKAGE_DIR.parent)


def cmd_manifest(f, a):
    if a.op == "write":
        return install.write_manifest(PACKAGE_DIR.parent)
    return install.modified_files(PACKAGE_DIR.parent) or {"message": "no MANIFEST.json"}


def cmd_guard(f, a):
    tool_input = {"command": a.input} if a.tool == "Bash" else {"file_path": a.input}
    found = guard.classify(a.input) if a.tool == "Bash" else guard.classify_path(a.input, f.project.root, a.tool != "Read")
    decision, reason = guard.evaluate(f, a.tool, tool_input) if f.project.initialized else (None, "factory not initialized")
    return {"tool": a.tool, "findings": found, "decision": decision or "no opinion", "reason": reason}


def cmd_selftest(f, a):
    runner = PACKAGE_DIR / "tests" / "run_validation.py"
    args = [sys.executable, str(runner)] + (["--report", a.report] if a.report else [])
    proc = subprocess.run(args)
    raise SystemExit(proc.returncode)


def cmd_models_show(f, a):
    cfg = models.validate(f.policy)
    run = f.run_state()
    settings = install.read_settings(f.project)
    return {"tiers": cfg["tiers"], "roles": cfg["roles"], "escalation": cfg["escalation"],
            "max_tier_uses_this_run": models.max_uses(run), "session_default_model": settings.get("model"),
            "how": "Before delegating, run `factory models route <agent> [--item KEY]` and pass its `model` to the agent call."}


def cmd_models_route(f, a):
    run = f.run_state()
    failed = a.failed
    if failed is None:
        failed = models.failures(f.evidence.list(a.item)) if a.item else 0
    out = models.route(f.policy, a.role, failed, run)
    if out["max_tier"].pop("auto", False):
        f.checkpoint(max_tier_uses=models.record_auto_max(run, a.role, a.item))
        audit.record(f.project, "model:max_tier", "allowed-by-policy", item=a.item, reason=a.role)
    out["item"] = a.item
    return out


def cmd_models_approve_max(f, a):
    run = f.run_state()
    model, uses = models.approve_max(f.policy, run, a.role, a.item, a.by)
    f.checkpoint(max_tier_uses=uses)
    audit.record(f.project, "model:max_tier", "approved", item=a.item, actor=a.by, reason=a.role)
    return {"role": a.role, "item": a.item, "tier": "max", "model": model, "approved_by": a.by,
            "used_this_run": len(uses), "note": "Valid for this one delegation. Route normally afterwards."}


def cmd_models_session(f, a):
    report = install.set_session_model(f.project, None if a.model == "none" else a.model)
    audit.record(f.project, "model:session_default", "ok", actor=a.by, after={"model": report["model"]})
    return report


def cmd_demo(f, a):
    runner = PACKAGE_DIR / "tests" / "demo_lifecycle.py"
    proc = subprocess.run([sys.executable, str(runner)] + (["--keep"] if a.keep else []))
    raise SystemExit(proc.returncode)


# ------------------------------------------------------------------ parser
def build():
    parser = argparse.ArgumentParser(prog="factory", description="Software Factory control CLI")
    parser.add_argument("--root", help="project root (default: the project that contains this .claude folder)")
    top = parser.add_subparsers(dest="_command")
    top.required = True

    def leaf(sub, name, func, help_text, *arguments, **defaults):
        p = sub.add_parser(name, help=help_text)
        for names, kwargs in arguments:
            p.add_argument(*names, **kwargs)
        p.set_defaults(func=func, **defaults)
        return p

    def group(name, help_text):
        p = top.add_parser(name, help=help_text)
        sub = p.add_subparsers(dest="_sub")
        sub.required = True
        return sub

    item_arg, by_req = A("item"), A("--by", required=True, help="the person approving or deciding")
    item_arg_opt = A("--item", help="work item key; failed rounds are counted from its evidence")
    leaf(top, "version", cmd_version, "show versions and paths")
    leaf(top, "doctor", cmd_doctor, "check the package and its wiring")
    leaf(top, "detect", cmd_detect, "non-destructive project and capability discovery",
         A("--no-probe", action="store_true", help="skip CLI authentication probes"))
    leaf(top, "install", cmd_install, "create .factory/ and merge hooks into settings (idempotent)",
         A("--dry-run", action="store_true"))
    init = group("init", "initialization record")
    leaf(init, "status", cmd_init_status, "is the factory initialized here")
    leaf(init, "complete", cmd_init_complete, "record the approved baseline of the initialization", by_req,
         A("--kind", choices=["new", "existing"], required=True), A("--docs-dir"))
    leaf(init, "rebind", cmd_init_rebind, "archive state copied from another repository", by_req)
    config = group("config", "project configuration, decisions and assumptions")
    leaf(config, "show", cmd_config_show, "show factory.json")
    leaf(config, "decision", cmd_decision_add, "record a decision", A("--title", required=True),
         A("--decision", required=True), by_req, A("--class", dest="cls", required=True,
                                                   choices=["business", "architecture", "technical", "optional", "blocking"]),
         A("--alternatives"), A("--consequences"), A("--item"))
    leaf(config, "assumption", cmd_assumption_add, "record an assumption", A("--text", required=True),
         A("--impact", required=True), A("--validation", required=True))
    leaf(config, "assumption-resolve", cmd_assumption_resolve, "confirm or reject an assumption", A("id"),
         A("--status", choices=["confirmed", "rejected"], required=True), by_req)

    pol = group("policy", "autonomy mode, permissions, gates, pause")
    leaf(pol, "show", cmd_policy_show, "show the policy")
    leaf(pol, "set-mode", cmd_policy_set_mode, "choose an autonomy mode", A("mode", choices=policy_mod.MODES), by_req)
    leaf(pol, "grant", cmd_policy_grant, "grant or restrict one action", A("action", choices=policy_mod.ACTIONS), by_req,
         A("--decision", default="allow", choices=["allow", "ask", "deny"]), A("--providers"), A("--repositories"),
         A("--projects"), A("--environments"), A("--branches"), A("--valid-until"))
    leaf(pol, "revoke", cmd_policy_revoke, "deny one action", A("action", choices=policy_mod.ACTIONS), by_req)
    leaf(pol, "gate", cmd_policy_gate, "make a gate human or delegated", A("gate", choices=policy_mod.GATES),
         A("mode", choices=["human", "delegated"]), by_req, A("--all", action="store_true"), A("--items"), A("--parents"))
    leaf(pol, "set", cmd_policy_set, "change a budget or completion setting", A("key"), A("value"), by_req)
    leaf(pol, "check", cmd_policy_check, "ask the policy about an action", A("action"), A("--environment"),
         A("--branch"), A("--provider"), A("--repository"))
    leaf(pol, "pause", cmd_policy_pause, "stop new consequential actions", A("--reason"), A("--by"))
    leaf(pol, "resume", cmd_policy_resume, "lift the pause", by_req)

    leaf(top, "bind", cmd_bind, "bind the repository or the tracker (separately)",
         A("kind", choices=["repo", "tracker", "show"]), A("--provider", choices=["github", "azure", "mock", "local", "none"]),
         A("--url"), A("--owner"), A("--repo"), A("--organization-url", dest="organization_url"), A("--project"),
         A("--team"), A("--by"), A("--no-discover", action="store_true"))
    trk = group("tracker", "work tracking")
    leaf(trk, "discover", cmd_tracker_discover, "discover provider workflow metadata")
    leaf(trk, "map", cmd_map, "propose, edit or approve the lifecycle mapping",
         A("op", choices=["propose", "show", "set", "approve"]), A("--type"), A("--phase"), A("--state"), A("--reason"),
         A("--by"), A("--accept-proposals", action="store_true"))
    leaf(trk, "search", cmd_tracker_search, "search the bound tracker", A("text"), A("--open-only", action="store_true"))
    leaf(trk, "ensure", cmd_tracker_ensure, "discover before create: link, reuse or create the tracker item", item_arg,
         A("--decide", help="new | reuse:<id>"))
    leaf(trk, "reconcile", cmd_tracker_reconcile, "reconcile tracker, PRs and local state", A("item", nargs="?"))
    leaf(trk, "resolve", cmd_tracker_resolve, "record a human decision on a tracker conflict", item_arg, by_req,
         A("--note", required=True), A("--action", default="continue", choices=["continue", "keep-paused", "cancel", "reopen"]))

    it = group("item", "work items")
    leaf(it, "new", cmd_item_new, "create a local work item", A("--type", required=True), A("--title", required=True),
         A("--ac", action="append"), A("--json"))
    leaf(it, "show", cmd_item_show, "show one item with gates and coverage", item_arg)
    leaf(it, "list", cmd_item_list, "list items")
    leaf(it, "set", cmd_item_set, "change item fields", item_arg, A("--field", action="append"),
         A("--list", action="append", help="NAME=a|b|c"), A("--bug", action="append"), A("--spike", action="append"),
         A("--tracker-field", action="append"), A("--json"))
    leaf(it, "matrix", cmd_item_matrix, "assess test levels", item_arg, A("levels", nargs="+", help="LEVEL=yes | LEVEL=no:reason"))
    ac = leaf(it, "ac", cmd_item_ac, "manage acceptance criteria", A("op", choices=["add", "set", "remove"]), item_arg,
              A("--id"), A("--text"))
    leaf(it, "link", cmd_item_link, "hierarchy and dependencies", item_arg, A("--parent"),
         A("--depends-on", action="append"), A("--related", action="append"))
    leaf(it, "branch", cmd_item_branch, "record the working branch", item_arg, A("name"), A("--base"), A("--worktree"),
         A("--implementer"))
    leaf(it, "head", cmd_item_head, "record the commit under test", item_arg, A("commit"), A("--base"))
    leaf(it, "pr", cmd_item_pr, "link a pull request", item_arg, A("number"), A("--url"), A("--acs"))
    leaf(it, "finding", cmd_item_finding, "review and security findings", A("op", choices=["add", "resolve", "accept"]),
         item_arg, A("--id"), A("--severity"), A("--title"), A("--detail"), A("--evidence"), A("--remediation"),
         A("--source"), A("--note"))
    for op in ("block", "unblock", "pause", "unpause", "fail", "unfail"):
        leaf(it, op, cmd_item_flag, "%s an item" % op, item_arg, A("--reason", default=""), op=op)
    leaf(it, "cancel", cmd_item_close, "cancel (keeps the true disposition)", item_arg, by_req,
         A("--reason", required=True), op="cancel")
    leaf(it, "duplicate", cmd_item_close, "mark as duplicate of another item", item_arg, by_req, A("--of", required=True),
         A("--reason", default="duplicate"), op="duplicate")
    leaf(it, "reopen", cmd_item_reopen, "reopen delivered or closed work", item_arg, A("--reason", required=True))

    leaf(top, "gate", cmd_gate, "check a transition without performing it", item_arg, A("phase"))
    leaf(top, "transition", cmd_transition, "move an item; refused unless the gate passes", item_arg, A("phase"),
         A("--reason"))
    ev = group("evidence", "test, review and delivery evidence")
    leaf(ev, "add", cmd_evidence_add, "record evidence for the commit under test", item_arg,
         A("--kind", required=True), A("--result", required=True), A("--level"), A("--ac"), A("--command"),
         A("--environment"), A("--versions"), A("--ref"), A("--actor"), A("--independent", action="store_true"),
         A("--summary"), A("--pre-existing", action="store_true"), A("--flaky-note"), A("--version"), A("--commit"))
    leaf(ev, "list", cmd_evidence_list, "list evidence", item_arg)
    ap = group("approval", "human and delegated approvals")
    leaf(ap, "record", cmd_approval_record, "record a person's decision", item_arg, A("--kind", required=True), by_req,
         A("--deny", action="store_true"), A("--note"), A("--subject"), A("--commit"), A("--scope"))
    leaf(ap, "delegate", cmd_approval_delegate, "apply an approval the policy delegates", item_arg,
         A("--kind", required=True), A("--note"))
    leaf(ap, "list", cmd_approval_list, "list approvals", A("item", nargs="?"))
    pr = group("pr", "pull request facts from the provider")
    leaf(pr, "sync", cmd_pr_sync, "collect PR, CI, review and merge evidence", item_arg)
    leaf(pr, "merge-evidence", cmd_pr_merge_evidence, "prove a local merge by git ancestry", item_arg)

    leaf(top, "outbox", cmd_outbox, "pending tracker operations", A("op", choices=["list", "flush", "retry"]),
         A("item", nargs="?"), A("--force", action="store_true"), A("--op-id", dest="op_id"))
    leaf(top, "status", cmd_status, "where things stand", A("item", nargs="?"),
         A("--item", dest="item_option", metavar="KEY", help="same as the positional item"))
    leaf(top, "resume", cmd_resume, "reconcile and report the next safe action")
    leaf(top, "run", cmd_run, "run checkpoint", A("op", choices=["start", "note", "show"]), A("text", nargs="?"))
    leaf(top, "backlog", cmd_backlog, "eligible work", A("op", choices=["next", "list"]))
    leaf(top, "audit", cmd_audit, "audit trail", A("op", choices=["tail", "prune"]), A("-n", type=int, default=20),
         A("--item"))
    leaf(top, "trace", cmd_trace, "traceability index", A("--write", action="store_true"))
    leaf(top, "migrate", cmd_migrate, "state schema migration", A("op", choices=["status", "run"]))
    leaf(top, "upgrade", cmd_upgrade, "upgrade the factory from another .claude folder", A("--from", dest="source", required=True),
         A("--on-modified", default="abort", choices=["abort", "overwrite", "keep"]),
         A("--allow-downgrade", action="store_true"))
    leaf(top, "export", cmd_export, "copy only the factory package into another project", A("destination"),
         A("--overwrite", action="store_true"))
    leaf(top, "portability", cmd_portability, "check the package carries nothing project-specific")
    leaf(top, "manifest", cmd_manifest, "package checksums", A("op", choices=["write", "check"]))
    leaf(top, "guard", cmd_guard, "explain how the hook would treat a command or path", A("input"),
         A("--tool", default="Bash", choices=["Bash", "Write", "Edit", "Read"]))
    mdl = group("models", "model routing: cheapest model that does the job, top tier only by approval")
    leaf(mdl, "show", cmd_models_show, "show tiers, roles, escalation and top-tier use")
    leaf(mdl, "route", cmd_models_route, "which model to use for a role", A("role"), item_arg_opt,
         A("--failed", type=int, help="failed rounds so far (default: counted from the item's evidence)"))
    leaf(mdl, "approve-max", cmd_models_approve_max, "a person approves one use of the top tier", A("role"), by_req,
         A("--item"))
    leaf(mdl, "session", cmd_models_session, "set or clear the project's default session model",
         A("model", help="a model alias such as sonnet or opusplan, or 'none' to clear"), by_req)
    leaf(top, "selftest", cmd_selftest, "run the factory's own validation suite", A("--report"))
    leaf(top, "demo", cmd_demo, "run one feature from setup to done in a throwaway project (mock provider)",
         A("--keep", action="store_true", help="keep the demo project for inspection"))
    return parser


def main(argv=None):
    sys.dont_write_bytecode = True
    args = build().parse_args(argv)
    try:
        factory = Factory(Project(args.root) if args.root else Project())
        if args.func in (cmd_item_ac,) and args.op in ("add", "set") and not args.text:
            raise FactoryError("--text is required.", code="bad_argument")
        out = args.func(factory, args)
    except FactoryError as exc:
        print(json.dumps(exc.to_dict(), indent=2))
        return 1
    if isinstance(out, dict) and util.RECOVERIES and "recovered_files" not in out:
        out["recovered_files"] = util.RECOVERIES
    print(json.dumps(out, indent=2, default=str))
    return 0
