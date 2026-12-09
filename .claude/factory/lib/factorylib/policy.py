"""Autonomy modes, granular permissions, human gates and the single `authorize` decision point.

Credentials prove capability, never authority. Authority exists only as a record in policy.json
that names who approved it. Every hook and CLI path that performs a consequential action asks
`authorize` first.
"""
from .util import FactoryError, now, now_iso, parse_iso

from .models import defaults as models_defaults

MODES = ("guided", "autonomous-development", "autonomous-delivery", "continuous")
DEFAULT_MODE = "autonomous-development"
ACTIONS = (
    "research", "design", "install_dependencies", "infrastructure", "local_edit", "commit", "push",
    "tracker_write", "pr_create", "pr_approve", "merge", "release_create", "deploy", "rollback",
)
# Actions with effects outside the working tree. A pause stops all of them.
EXTERNAL_ACTIONS = (
    "install_dependencies", "infrastructure", "push", "tracker_write", "pr_create", "pr_approve",
    "merge", "release_create", "deploy", "rollback",
)
ENVIRONMENT_ACTIONS = ("deploy", "rollback", "infrastructure")
GATES = (
    "requirements_baseline", "design", "architecture", "implementation_plan",
    "final_acceptance", "merge", "deploy", "next_item",
)
SCOPE_KEYS = ("providers", "repositories", "projects", "environments", "branches")

_PRESETS = {
    "guided": {
        "allow": ("research", "design", "local_edit", "commit", "tracker_write"),
        "ask": ("install_dependencies", "push", "pr_create"),
        "delegated": (),
    },
    "autonomous-development": {
        "allow": ("research", "design", "install_dependencies", "local_edit", "commit", "push",
                  "tracker_write", "pr_create"),
        "ask": (),
        "delegated": ("design", "implementation_plan"),
    },
    "autonomous-delivery": {
        "allow": ("research", "design", "install_dependencies", "local_edit", "commit", "push",
                  "tracker_write", "pr_create", "merge", "release_create", "deploy", "rollback"),
        "ask": (),
        "delegated": ("design", "implementation_plan", "merge", "deploy"),
    },
    "continuous": {
        "allow": ("research", "design", "install_dependencies", "local_edit", "commit", "push",
                  "tracker_write", "pr_create"),
        "ask": (),
        "delegated": ("design", "implementation_plan", "next_item"),
    },
}

DEFAULT_BUDGETS = {
    "max_run_minutes": 240,
    "max_items_per_run": 1,
    "max_parallel_agents": 3,
    "max_review_rounds": 3,
    "max_ci_attempts": 3,
    "max_test_reruns": 2,
    "max_poll_minutes": 30,
    "poll_interval_seconds": 30,
    "paid_tools": "ask",
}
DEFAULT_COMPLETION = {
    "requires_release": False,
    "release_environments": [],
    "requires_independent_review": True,
    "requires_pr": "auto",
    "requires_ci": "auto",
    "allow_closing_keywords": False,
    "on_premature_close": "reopen",
    "deploy_evidence": "recorded",
}
DEFAULT_SYNC = {
    "offline_development": True,
    "auto_close_duplicates": False,
    "max_attempts": 5,
    "backoff_base_seconds": 2,
    "backoff_cap_seconds": 300,
    "comment_events": ["start", "blocked", "unblocked", "pr", "review", "merged", "released",
                       "done", "cancelled", "reopened"],
}


def _permission(decision, by, source):
    return {
        "decision": decision,
        "scope": {key: [] for key in SCOPE_KEYS},
        "limits": {},
        "valid_until": None,
        "approved_by": by,
        "approved_at": now_iso(),
        "source": source,
    }


def _gate(mode, by):
    return {"mode": mode, "scope": {"all": mode == "delegated", "items": [], "parents": []},
            "approved_by": by, "approved_at": now_iso(), "source": "mode-preset"}


def default_policy(mode=DEFAULT_MODE, by="unapproved-default"):
    policy = {
        "schema_version": 1,
        "mode": mode,
        "mode_history": [],
        "paused": {"active": False},
        "permissions": {},
        "gates": {},
        "budgets": dict(DEFAULT_BUDGETS),
        "completion": dict(DEFAULT_COMPLETION),
        "sync": dict(DEFAULT_SYNC),
        "protected_branches": ["main", "master"],
        "hook_auto_allow": False,
        "self_approval": "forbidden",
        "continuous": {"scope": {"all_ready": False, "items": [], "parents": []}},
        "audit": {"retention_days": 365},
        "models": models_defaults(),
    }
    return set_mode(policy, mode, by)


def set_mode(policy, mode, by):
    """Apply a mode preset. Explicit grants and gate overrides survive; history is appended."""
    if mode not in MODES:
        raise FactoryError("Unknown mode '%s'. Choose one of: %s" % (mode, ", ".join(MODES)), code="bad_mode")
    preset = _PRESETS[mode]
    for action in ACTIONS:
        current = policy["permissions"].get(action)
        if current and current.get("source") == "grant":
            continue
        decision = "allow" if action in preset["allow"] else ("ask" if action in preset["ask"] else "deny")
        policy["permissions"][action] = _permission(decision, by, "mode-preset")
    for gate in GATES:
        current = policy["gates"].get(gate)
        if current and current.get("source") == "override":
            continue
        policy["gates"][gate] = _gate("delegated" if gate in preset["delegated"] else "human", by)
    policy["mode_history"].append({"mode": mode, "by": by, "at": now_iso(), "previous": policy.get("mode")})
    policy["mode"] = mode
    if by != "unapproved-default":
        policy.pop("pending_approval", None)
    return policy


def grant(policy, action, by, decision="allow", scope=None, valid_until=None, limits=None):
    if action not in ACTIONS:
        raise FactoryError("Unknown action '%s'. Known: %s" % (action, ", ".join(ACTIONS)), code="bad_action")
    if decision not in ("allow", "ask", "deny"):
        raise FactoryError("Decision must be allow, ask or deny.", code="bad_decision")
    if not by:
        raise FactoryError("A grant needs the approving actor (--by).", code="missing_actor")
    perm = _permission(decision, by, "grant")
    for key, values in (scope or {}).items():
        if key not in SCOPE_KEYS:
            raise FactoryError("Unknown scope '%s'. Known: %s" % (key, ", ".join(SCOPE_KEYS)), code="bad_scope")
        perm["scope"][key] = sorted(set(values))
    if valid_until:
        parse_iso(valid_until)
        perm["valid_until"] = valid_until
    perm["limits"] = limits or {}
    policy["permissions"][action] = perm
    return perm


def revoke(policy, action, by):
    if action not in ACTIONS:
        raise FactoryError("Unknown action '%s'." % action, code="bad_action")
    policy["permissions"][action] = _permission("deny", by, "grant")
    return policy["permissions"][action]


def set_gate(policy, gate, mode, by, items=None, parents=None, all_items=False):
    if gate not in GATES:
        raise FactoryError("Unknown gate '%s'. Known: %s" % (gate, ", ".join(GATES)), code="bad_gate")
    if mode not in ("human", "delegated"):
        raise FactoryError("Gate mode must be human or delegated.", code="bad_gate_mode")
    if mode == "delegated" and not (all_items or items or parents):
        raise FactoryError(
            "Delegating a gate needs an explicit scope: --all, --items or --parents.", code="missing_scope")
    policy["gates"][gate] = {
        "mode": mode,
        "scope": {"all": bool(all_items), "items": sorted(items or []), "parents": sorted(parents or [])},
        "approved_by": by, "approved_at": now_iso(), "source": "override",
    }
    return policy["gates"][gate]


def gate_mode(policy, gate, item=None):
    """Return 'delegated' only when the gate is delegated and this item is inside the delegated scope."""
    entry = policy.get("gates", {}).get(gate)
    if not entry or entry.get("mode") != "delegated":
        return "human"
    scope = entry.get("scope", {})
    if scope.get("all"):
        return "delegated"
    if item is not None:
        if item.get("key") in scope.get("items", []):
            return "delegated"
        if item.get("parent") and item.get("parent") in scope.get("parents", []):
            return "delegated"
    return "human"


def pause(policy, by, reason=""):
    policy["paused"] = {"active": True, "by": by, "at": now_iso(), "reason": reason}
    return policy


def resume(policy, by):
    previous = policy.get("paused", {})
    policy["paused"] = {"active": False, "resumed_by": by, "resumed_at": now_iso(),
                        "previous": {k: previous.get(k) for k in ("by", "at", "reason") if previous.get(k)}}
    return policy


def is_paused(policy):
    return bool(policy.get("paused", {}).get("active"))


def authorize(policy, action, ctx=None):
    """Decide allow / ask / deny for one action. Returns (decision, reason, policy_ref).

    'ask' means a human must confirm this instance; it is never silently upgraded to allow.
    """
    ctx = ctx or {}
    if action not in ACTIONS:
        return "ask", "Action '%s' is not covered by the policy; a human must decide." % action, None
    if is_paused(policy) and action in EXTERNAL_ACTIONS:
        return ("deny", "The factory is paused (%s). Resume condition: the user runs `factory policy resume`."
                % (policy["paused"].get("reason") or "no reason given"), "policy:paused")
    if policy.get("pending_approval") and action in EXTERNAL_ACTIONS:
        return ("ask", "The autonomy policy is still an unapproved default. Resume condition: the user approves a "
                "mode with `factory policy set-mode <mode> --by <name>` (done during /factory-init).", "policy:pending")
    if action == "pr_approve":
        author, actor = ctx.get("pr_author"), ctx.get("actor_identity")
        if author and actor and author.lower() == actor.lower():
            return "deny", "Self-approval is prohibited: the PR author and the approving identity are the same.", \
                "policy:self_approval"
    if action == "push" and ctx.get("force") and ctx.get("branch") in policy.get("protected_branches", []):
        return "deny", "Force-pushing protected branch '%s' is never allowed." % ctx.get("branch"), \
            "policy:protected_branches"
    perm = policy.get("permissions", {}).get(action)
    if not perm:
        return "ask", "No permission is recorded for '%s'." % action, None
    ref = "policy:%s@%s" % (action, perm.get("approved_at"))
    decision = perm.get("decision", "ask")
    if decision != "allow":
        if decision == "deny":
            return "deny", ("'%s' is not authorized in mode '%s'. Resume condition: the user grants it with "
                            "`factory policy grant %s` or changes the mode." % (action, policy.get("mode"), action)), ref
        return "ask", "'%s' requires human confirmation in mode '%s'." % (action, policy.get("mode")), ref
    if perm.get("valid_until") and now() > parse_iso(perm["valid_until"]):
        return "ask", "The grant for '%s' expired at %s." % (action, perm["valid_until"]), ref
    scope = perm.get("scope", {})
    for key, ctx_key in (("providers", "provider"), ("repositories", "repository"), ("projects", "project")):
        allowed = scope.get(key) or []
        value = ctx.get(ctx_key)
        if allowed and value and value not in allowed:
            return "ask", "'%s' on %s '%s' is outside the granted scope %s." % (action, ctx_key, value, allowed), ref
    if action in ENVIRONMENT_ACTIONS:
        envs = scope.get("environments") or []
        env = ctx.get("environment")
        if not envs:
            return "ask", ("'%s' is allowed by mode but no environment is granted yet. Resume condition: "
                           "`factory policy grant %s --environments <name>`." % (action, action)), ref
        if not env:
            return "ask", "The target environment of this '%s' could not be determined." % action, ref
        if env not in envs:
            return "ask", "Environment '%s' is outside the granted environments %s." % (env, envs), ref
    if action == "push":
        branch = ctx.get("branch")
        if branch and branch in policy.get("protected_branches", []) and branch not in (scope.get("branches") or []):
            return "ask", "Direct push to protected branch '%s' is not granted; use a pull request." % branch, ref
    if action == "pr_approve" and not (ctx.get("pr_author") and ctx.get("actor_identity")):
        return "ask", "Cannot prove the approving identity differs from the PR author.", ref
    return "allow", "Granted by %s." % perm.get("approved_by"), ref
