"""The normalized lifecycle and its gates.

A transition succeeds only when the facts required by the target phase exist as records
(approvals, evidence, provider state). Agent narration is never an input.
"""
from . import audit, policy as policy_mod
from .items import BLOCKING_SEVERITIES, TEST_LEVELS, completeness
from .util import FactoryError, now_iso

PHASES = ("proposed", "needs_clarification", "ready", "in_progress", "validation", "review",
          "awaiting_approval", "ready_to_merge", "merged", "released", "done")
FLAGS = ("blocked", "paused", "failed", "reopened", "sync_blocked", "needs_attention")
STOP_FLAGS = ("blocked", "paused", "failed")
DISPOSITIONS = ("cancelled", "duplicate")
ALLOWED = {
    "proposed": ("needs_clarification", "ready"),
    "needs_clarification": ("ready", "proposed"),
    "ready": ("in_progress", "needs_clarification"),
    "in_progress": ("validation", "needs_clarification", "ready"),
    "validation": ("review", "in_progress", "needs_clarification"),
    "review": ("awaiting_approval", "ready_to_merge", "in_progress", "needs_clarification"),
    "awaiting_approval": ("ready_to_merge", "in_progress", "needs_clarification"),
    "ready_to_merge": ("merged", "awaiting_approval", "in_progress", "needs_clarification"),
    "merged": ("released", "done"),
    "released": ("done",),
    "done": (),
}
REOPENABLE = ("merged", "released", "done")


class GateError(FactoryError):
    def __init__(self, item, target, unmet):
        super().__init__(
            "%s cannot move to '%s'. Unmet: %s" % (item["key"], target, "; ".join(unmet)),
            code="gate_unmet", details={"item": item["key"], "target": target, "unmet": unmet})


def is_forward(current, target):
    return PHASES.index(target) > PHASES.index(current)


# ------------------------------------------------------------------ gate parts
def _baseline(f, item):
    if f.approvals.valid("baseline", item):
        return []
    latest = f.approvals.latest("baseline", item["key"])
    if latest and latest["decision"] == "denied":
        return ["the requirement baseline was denied by %s" % latest["actor"]]
    if latest:
        return ["the approved baseline is stale: scope changed after approval and needs re-approval"]
    return ["the requirement baseline is not approved"]


def _tests(f, item):
    unmet = []
    matrix = item.get("test_matrix", {})
    unassessed = [level for level in TEST_LEVELS if level not in matrix]
    if unassessed:
        unmet.append("test matrix does not assess: %s" % ", ".join(unassessed))
    for level in TEST_LEVELS:
        entry = matrix.get(level)
        if not entry or not entry.get("applicable"):
            continue
        kind = "browser" if level == "experiential" and f.evidence.latest(item, "browser", level=level) else "test"
        latest = f.evidence.latest(item, kind, level=level)
        if not latest:
            unmet.append("no %s test evidence for the current commit" % level)
        elif latest["result"] != "pass" and not latest.get("pre_existing"):
            unmet.append("%s tests are '%s' on the current commit" % (level, latest["result"]))
    for ac_id, result in sorted(f.evidence.ac_coverage(item).items()):
        if result != "pass":
            unmet.append("%s has %s on the current commit" % (ac_id, "no passing evidence" if result is None
                                                               else "result '%s'" % result))
    return unmet


def _findings(f, item):
    unmet = []
    for finding in item.get("findings", []):
        if finding.get("severity") not in BLOCKING_SEVERITIES or finding.get("status") == "resolved":
            continue
        if finding.get("status") == "accepted":
            approval = f.approvals.valid("risk_acceptance", item, subject=finding["id"])
            if approval and approval.get("actor_type") == "human":
                continue
            unmet.append("finding %s is marked accepted without a valid human risk acceptance" % finding["id"])
        else:
            unmet.append("%s finding %s is open: %s" % (finding["severity"], finding["id"], finding.get("title", "")))
    return unmet


def _review(f, item):
    unmet = []
    if f.policy["completion"].get("requires_independent_review", True):
        review = f.evidence.latest(item, "review")
        if not review:
            unmet.append("no independent review exists for the current commit")
        elif not review.get("independent"):
            unmet.append("the review on the current commit is not independent")
        elif item.get("implementer") and review.get("actor") == item["implementer"]:
            unmet.append("the reviewer is the implementer (%s)" % review.get("actor"))
        elif review["result"] != "pass":
            unmet.append("the independent review result is '%s'" % review["result"])
    return unmet + _findings(f, item)


def _pr_required(f, item):
    setting = f.policy["completion"].get("requires_pr", "auto")
    if setting == "never":
        return False
    return setting == "always" or f.bindings.get("repo", {}).get("provider") in ("github", "azure", "mock")


def _ci_required(f):
    setting = f.policy["completion"].get("requires_ci", "auto")
    if setting == "never":
        return False
    return setting == "always" or bool(f.bindings.get("repo", {}).get("ci"))


def _acceptance(f, item):
    record = f.approvals.valid("acceptance", item)
    if record:
        return []
    latest = f.approvals.latest("acceptance", item["key"])
    if latest and latest["decision"] == "denied" and not latest.get("invalidated"):
        return ["acceptance was denied by %s" % latest["actor"]]
    if latest and latest["decision"] == "approved":
        return ["the acceptance approval is stale (scope or commit changed since it was given)"]
    return ["final acceptance is not recorded"]


def _outstanding_gates(f, item):
    """Real gates still open for this item; 'awaiting approval' is only truthful if one exists."""
    waiting = []
    if _acceptance(f, item):
        waiting.append("final acceptance")
    if f.bindings.get("repo", {}).get("required_reviews") and not _provider_review_ok(f, item):
        waiting.append("required provider review")
    return waiting


def _provider_review_ok(f, item):
    latest = f.evidence.latest(item, "provider_review")
    return bool(latest and latest["result"] == "pass")


def _tracker(f, item, need_verified):
    if not f.tracker_bound():
        return []
    unmet = []
    mapping = f.mappings.get("tracker") or {}
    if not mapping.get("valid"):
        unmet.append("the tracker workflow mapping is missing or invalid (run `factory tracker map`)")
    has_remote = bool(item["tracker"].get("id"))
    pending = f.outbox.pending(item["key"])
    if not has_remote and not any(op["kind"] == "create" for op in pending):
        unmet.append("no tracker item exists or is queued (run `factory tracker ensure %s`)" % item["key"])
    if need_verified:
        if not has_remote:
            unmet.append("the tracker item is not created yet")
        if pending:
            unmet.append("%d tracker update(s) are not synchronized yet" % len(pending))
        if item["tracker"].get("verified_phase") != item["phase"]:
            unmet.append("the tracker does not verifiably show phase '%s' yet" % item["phase"])
        if item["tracker"].get("conflicts"):
            unmet.append("%d unresolved tracker conflict(s)" % len(item["tracker"]["conflicts"]))
    return unmet


def unmet_for(f, item, target):
    """Everything that stops `item` from entering `target`. An empty list means the gate passes."""
    unmet = []
    if target in ("proposed", "needs_clarification"):
        return unmet
    unmet += _baseline(f, item)
    if target == "ready":
        unmet += ["missing %s" % m for m in completeness(item)]
        unmet += _tracker(f, item, need_verified=False)
    elif target == "in_progress":
        if not item.get("branches"):
            unmet.append("no working branch is recorded (execution has not actually started)")
        else:
            for branch in item["branches"]:
                if f.project.git("rev-parse", "--git-dir") and not f.project.git("rev-parse", "--verify", "--quiet",
                                                                                   "refs/heads/" + branch):
                    unmet.append("recorded branch '%s' does not exist in the repository" % branch)
        for key in item.get("depends_on", []):
            other = f.items.get(key)
            if other.get("disposition") or other["phase"] not in ("merged", "released", "done"):
                unmet.append("dependency %s is not delivered (%s)" % (key, other.get("disposition") or other["phase"]))
    elif target == "validation":
        if not item.get("head_commit"):
            unmet.append("no commit is recorded for the change")
        elif item.get("base_commit") and item["base_commit"] == item["head_commit"]:
            unmet.append("the head commit equals the base commit: there is no change to validate")
    elif target == "review":
        if not item.get("head_commit"):
            unmet.append("no reviewable change exists (no head commit)")
        unmet += _tests(f, item)
    elif target == "awaiting_approval":
        unmet += _tests(f, item) + _review(f, item)
        if _pr_required(f, item) and not item.get("prs"):
            unmet.append("no pull request is linked")
        if not _outstanding_gates(f, item):
            unmet.append("nothing is awaiting approval; move to ready_to_merge instead")
    elif target == "ready_to_merge":
        unmet += _tests(f, item) + _review(f, item) + _acceptance(f, item)
        if _pr_required(f, item):
            if not item.get("prs"):
                unmet.append("no pull request is linked")
            for pr in item.get("prs", []):
                if pr.get("state") == "merged":
                    continue
                if pr.get("state") != "open":
                    unmet.append("PR %s is %s" % (pr.get("number"), pr.get("state") or "not verified with the provider"))
                elif pr.get("draft"):
                    unmet.append("PR %s is still a draft" % pr.get("number"))
                elif pr.get("head") != item.get("head_commit"):
                    unmet.append("PR %s head differs from the validated commit" % pr.get("number"))
        if _ci_required(f):
            ci = f.evidence.latest(item, "ci")
            if not ci:
                unmet.append("no provider CI result exists for the current commit")
            elif ci["result"] != "pass":
                unmet.append("provider CI is '%s' on the current commit" % ci["result"])
        if f.bindings.get("repo", {}).get("required_reviews") and not _provider_review_ok(f, item):
            unmet.append("required provider reviews are not satisfied on the current commit")
    elif target == "merged":
        prs = item.get("prs", [])
        if _pr_required(f, item) and not prs:
            unmet.append("no pull request is linked")
        for pr in prs:
            if pr.get("state") != "merged" or not pr.get("merge_commit"):
                unmet.append("PR %s is not merged according to the provider" % pr.get("number"))
        merges = [e for e in f.evidence.list(item["key"]) if e["kind"] == "merge" and e["result"] == "pass"]
        if not merges:
            unmet.append("no merge evidence from the provider or git")
    elif target == "released":
        unmet += _release(f, item)
    elif target == "done":
        completion = f.policy["completion"]
        if completion.get("requires_release") and item["phase"] != "released":
            unmet.append("the completion policy requires a verified release before Done")
        if item["phase"] == "released" or completion.get("requires_release"):
            unmet += _release(f, item)
        unmet += ["%s has %s" % (ac, "no passing evidence" if r is None else "result '%s'" % r)
                  for ac, r in sorted(f.evidence.ac_coverage(item).items()) if r != "pass"]
        unmet += _acceptance(f, item) + _findings(f, item)
        for child in f.items.children(item["key"]):
            if child["phase"] != "done" and not child.get("disposition"):
                unmet.append("child %s is not done (%s)" % (child["key"], child["phase"]))
        unmet += _tracker(f, item, need_verified=True)
    return unmet


def _release(f, item):
    unmet = []
    environments = f.policy["completion"].get("release_environments") or []
    deploys = [e for e in f.evidence.list(item["key"]) if e["kind"] == "deploy"]
    if not environments:
        if not any(e["result"] == "pass" for e in deploys):
            unmet.append("no successful deployment evidence")
        return unmet
    for env in environments:
        latest = None
        for record in deploys:
            if record.get("environment") == env:
                latest = record
        if not latest:
            unmet.append("no deployment evidence for environment '%s'" % env)
        elif latest["result"] != "pass":
            unmet.append("deployment to '%s' is '%s'" % (env, latest["result"]))
    return unmet


# ------------------------------------------------------------------ operations
def check(f, item, target):
    if target not in PHASES:
        raise FactoryError("Unknown phase '%s'. Phases: %s" % (target, ", ".join(PHASES)), code="bad_phase")
    problems = []
    if item.get("disposition"):
        problems.append("the item is %s; its disposition is final" % item["disposition"])
    if target not in ALLOWED[item["phase"]]:
        problems.append("'%s' -> '%s' is not a permitted transition (allowed: %s)"
                        % (item["phase"], target, ", ".join(ALLOWED[item["phase"]]) or "none"))
        return problems
    if is_forward(item["phase"], target):
        if policy_mod.is_paused(f.policy):
            problems.append("the factory is paused")
        for flag in STOP_FLAGS:
            if item["flags"].get(flag):
                problems.append("the item is %s: %s" % (flag, item["flags"][flag].get("reason", "")))
        problems += unmet_for(f, item, target)
    return problems


def transition(f, key, target, reason=None, actor=None):
    item = f.items.get(key)
    problems = check(f, item, target)
    if problems:
        audit.record(f.project, "transition", "refused", item=key, reason="; ".join(problems),
                     before={"phase": item["phase"]}, after={"phase": target}, actor=actor)
        raise GateError(item, target, problems)
    before = item["phase"]
    item["phase"] = target
    item["done_verified"] = False
    item["history"].append({"at": now_iso(), "event": "transition", "from": before, "to": target,
                            "actor": actor or f.project.actor, "reason": reason})
    f.items.save(item)
    audit.record(f.project, "transition", "ok", item=key, reason=reason,
                 before={"phase": before}, after={"phase": target}, actor=actor)
    f.changed(item, _event_for(before, target))
    return item


def _event_for(before, target):
    return {"in_progress": "start", "merged": "merged", "released": "released", "done": "done",
            "review": "review"}.get(target, "phase")


def set_flag(f, key, flag, reason, actor=None):
    if flag not in FLAGS:
        raise FactoryError("Unknown flag '%s'. Known: %s" % (flag, ", ".join(FLAGS)), code="bad_flag")
    item = f.items.get(key)
    item["flags"][flag] = {"reason": reason or "", "at": now_iso(), "by": actor or f.project.actor}
    item["history"].append({"at": now_iso(), "event": "flag", "flag": flag, "reason": reason,
                            "actor": actor or f.project.actor})
    f.items.save(item)
    audit.record(f.project, "flag", "ok", item=key, reason=reason, after={flag: True}, actor=actor)
    f.changed(item, "blocked" if flag == "blocked" else "phase")
    return item


def clear_flag(f, key, flag, actor=None):
    item = f.items.get(key)
    if flag in item["flags"]:
        del item["flags"][flag]
        item["history"].append({"at": now_iso(), "event": "unflag", "flag": flag, "actor": actor or f.project.actor})
        f.items.save(item)
        audit.record(f.project, "unflag", "ok", item=key, after={flag: False}, actor=actor)
        f.changed(item, "unblocked" if flag == "blocked" else "phase")
    return item


def close_as(f, key, disposition, by, reason, duplicate_of=None):
    """Cancel or mark duplicate. The item keeps its true disposition; it is never relabelled 'done'."""
    if disposition not in DISPOSITIONS:
        raise FactoryError("Disposition must be one of: %s" % ", ".join(DISPOSITIONS), code="bad_disposition")
    item = f.items.get(key)
    if item["phase"] == "done":
        raise FactoryError("%s is already done; reopen it or create a follow-up instead." % key, code="already_done")
    if disposition == "duplicate":
        if not duplicate_of:
            raise FactoryError("A duplicate needs --of <canonical item>.", code="missing_canonical")
        f.items.get(duplicate_of)
    f.approvals.record("cancel", item, by, note=reason, subject=disposition)
    item["disposition"] = disposition
    item["duplicate_of"] = duplicate_of
    item["history"].append({"at": now_iso(), "event": disposition, "actor": by, "reason": reason})
    f.items.save(item)
    audit.record(f.project, disposition, "ok", item=key, reason=reason, actor=by)
    f.changed(item, "cancelled")
    return item


def reopen(f, key, reason, actor=None):
    item = f.items.get(key)
    if item.get("disposition"):
        item["disposition"], item["duplicate_of"] = None, None
    elif item["phase"] not in REOPENABLE:
        raise FactoryError("%s is in '%s'; only %s items can be reopened." % (key, item["phase"], ", ".join(REOPENABLE)),
                           code="not_reopenable")
    else:
        before = item["phase"]
        item["phase"] = "in_progress"
        item["history"].append({"at": now_iso(), "event": "transition", "from": before, "to": "in_progress",
                                "actor": actor or f.project.actor, "reason": "reopened: %s" % reason})
    item["reopen_count"] += 1
    item["done_verified"] = False
    item["flags"]["reopened"] = {"reason": reason or "", "at": now_iso(), "by": actor or f.project.actor}
    f.items.save(item)
    f.approvals.invalidate_item(key, ("acceptance", "merge"), "item reopened: %s" % reason)
    audit.record(f.project, "reopen", "ok", item=key, reason=reason, actor=actor)
    f.changed(item, "reopened")
    return item


def set_head(f, key, commit, base=None):
    """Record the commit under test. Evidence and commit-bound approvals for older commits become stale."""
    item = f.items.get(key)
    previous = item.get("head_commit")
    if base and not item.get("base_commit"):
        item["base_commit"] = base
    if previous == commit:
        return f.items.save(item), []
    item["head_commit"] = commit
    item["history"].append({"at": now_iso(), "event": "head", "from": previous, "to": commit,
                            "actor": f.project.actor})
    f.items.save(item)
    stale = []
    if previous:
        stale = f.approvals.invalidate_item(key, ("acceptance", "merge"), "new commit %s replaced %s" % (commit, previous))
        audit.record(f.project, "evidence_stale", "ok", item=key, reason="head moved",
                     before={"head": previous}, after={"head": commit, "invalidated_approvals": stale})
    return item, stale


def effective_status(f, item):
    """One honest label for reports, including milestones that are not Done."""
    if item.get("disposition"):
        return item["disposition"]
    for flag in STOP_FLAGS:
        if item["flags"].get(flag):
            return "%s (%s)" % (item["phase"], flag)
    if item["phase"] == "done":
        if f.tracker_bound() and not item.get("done_verified"):
            return "done locally, tracker synchronization pending"
        return "done"
    labels = {"awaiting_approval": "implementation complete, awaiting acceptance",
              "merged": "merged, awaiting %s" % ("deployment" if f.policy["completion"].get("requires_release")
                                                else "completion checks")}
    return labels.get(item["phase"], item["phase"])
