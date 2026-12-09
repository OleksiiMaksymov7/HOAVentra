"""Model routing: use the cheapest model that does the job, and keep the top tier rare.

Work is routed by role to one of four tiers. A role moves up one tier only after repeated failures
on the same item, never past the ceiling on its own. The top tier is used only when a person
approved that one use (or the policy explicitly allows it), within a small per-run budget.

The routing table lives in the policy (`models`), so a project can change it. Agent definitions carry
the default tier as their `model`, so the defaults hold even when routing is not consulted.
"""
from .util import FactoryError, now_iso

TIERS = ("fast", "standard", "deep", "max")
ALIASES = ("haiku", "sonnet", "opus", "fable")
DEFAULT_TIERS = {"fast": "haiku", "standard": "sonnet", "deep": "opus", "max": "fable"}
DEFAULT_ROLES = {
    "orchestrator": "standard",
    "factory-product-analyst": "standard",
    "factory-researcher": "fast",
    "factory-architect": "deep",
    "factory-designer": "standard",
    "factory-backend": "standard",
    "factory-web": "standard",
    "factory-mobile": "standard",
    "factory-qa": "standard",
    "factory-security": "deep",
    "factory-reviewer": "deep",
    "factory-devops": "standard",
    "factory-docs": "fast",
}
DEFAULT_ESCALATION = {
    "after_failures": 2,          # failed rounds on an item before a role moves up one tier
    "ceiling": "deep",            # highest tier reachable without a person
    "max_tier": "ask",            # never | ask | allow: how the top tier may be used
    "max_tier_uses_per_run": 1,   # budget for top-tier uses in one run
}
MAX_POLICIES = ("never", "ask", "allow")
FAILING_KINDS = ("review", "security", "ci", "test")


def defaults():
    return {"tiers": dict(DEFAULT_TIERS), "roles": dict(DEFAULT_ROLES), "escalation": dict(DEFAULT_ESCALATION)}


def config(policy):
    """The effective routing table: recorded values over defaults, so older policies keep working."""
    stored = policy.get("models") or {}
    merged = defaults()
    for part in ("tiers", "roles", "escalation"):
        merged[part].update(stored.get(part) or {})
    return merged


def validate(policy):
    cfg = config(policy)
    problems = []
    for tier, model in cfg["tiers"].items():
        if tier not in TIERS:
            problems.append("unknown tier '%s' (tiers: %s)" % (tier, ", ".join(TIERS)))
        elif not isinstance(model, str) or not model.strip():
            problems.append("tier '%s' has no model" % tier)
    for role, tier in cfg["roles"].items():
        if tier not in TIERS:
            problems.append("role '%s' uses unknown tier '%s'" % (role, tier))
        elif tier == "max":
            problems.append("role '%s' cannot default to the top tier; the top tier is for approved escalation only" % role)
    esc = cfg["escalation"]
    if esc.get("ceiling") not in TIERS[:3]:
        problems.append("escalation.ceiling must be one of: %s" % ", ".join(TIERS[:3]))
    if esc.get("max_tier") not in MAX_POLICIES:
        problems.append("escalation.max_tier must be one of: %s" % ", ".join(MAX_POLICIES))
    for key in ("after_failures", "max_tier_uses_per_run"):
        if not isinstance(esc.get(key), int) or isinstance(esc.get(key), bool) or esc[key] < 0:
            problems.append("escalation.%s must be a non-negative whole number" % key)
    if isinstance(esc.get("after_failures"), int) and esc["after_failures"] < 1:
        problems.append("escalation.after_failures must be at least 1")
    if problems:
        raise FactoryError("Invalid model routing: %s" % "; ".join(problems), code="bad_models", details={"problems": problems})
    return cfg


def failures(evidence_records, head_commit=None):
    """Failed rounds recorded for an item: failing review, security, CI and test evidence."""
    return len([r for r in evidence_records if r.get("kind") in FAILING_KINDS and r.get("result") == "fail"
                and not r.get("pre_existing")])


def max_uses(run):
    return list(run.get("max_tier_uses") or [])


def route(policy, role, failed=0, run=None):
    """Pick the model for `role`. Returns the model alias to pass to the agent call, and why."""
    cfg = validate(policy)
    run = run or {}
    known = role in cfg["roles"]
    base = cfg["roles"].get(role, "standard")
    esc = cfg["escalation"]
    steps = failed // esc["after_failures"]
    wanted = min(TIERS.index(base) + steps, len(TIERS) - 1)
    ceiling = max(TIERS.index(esc["ceiling"]), TIERS.index(base))
    index = min(wanted, ceiling)
    used, budget = len(max_uses(run)), esc["max_tier_uses_per_run"]
    out = {"role": role, "base_tier": base, "failed_rounds": failed, "known_role": known,
           "max_tier": {"policy": esc["max_tier"], "used_this_run": used, "budget_per_run": budget}}
    if wanted > ceiling and ceiling == TIERS.index("deep"):
        # Everything below the top tier has been tried. The top tier is never taken silently.
        if esc["max_tier"] == "allow" and used < budget:
            index = TIERS.index("max")
            out["max_tier"]["auto"] = True
        elif esc["max_tier"] == "ask" and used < budget:
            out["top_tier_available"] = ("The top tier (%s) may help here but needs a person: "
                                         "`factory models approve-max %s --item <KEY> --by <name>`."
                                         % (cfg["tiers"]["max"], role))
    tier = TIERS[index]
    out.update(tier=tier, model=cfg["tiers"][tier], escalated=index > TIERS.index(base))
    if not known:
        out["note"] = "unknown role; routed to the standard tier"
    out["reason"] = ("%s tier is the default for %s" % (base, role) if not out["escalated"] else
                     "%d failed round(s) on this item moved %s from %s to %s" % (failed, role, base, tier))
    return out


def approve_max(policy, run, role, item, by):
    """Record one person-approved use of the top tier. Returns (model, updated uses)."""
    cfg = validate(policy)
    esc = cfg["escalation"]
    if esc["max_tier"] == "never":
        raise FactoryError("The policy forbids the top tier (models.escalation.max_tier is 'never').", code="max_tier_forbidden")
    uses = max_uses(run)
    if len(uses) >= esc["max_tier_uses_per_run"]:
        raise FactoryError(
            "The top-tier budget for this run is used up (%d of %d). Resume condition: start a new run "
            "(`factory run start`) or raise models.escalation.max_tier_uses_per_run."
            % (len(uses), esc["max_tier_uses_per_run"]), code="max_tier_budget")
    uses.append({"role": role, "item": item, "by": by, "at": now_iso()})
    return cfg["tiers"]["max"], uses


def record_auto_max(run, role, item):
    uses = max_uses(run)
    uses.append({"role": role, "item": item, "by": "policy", "at": now_iso()})
    return uses


def session_advice(policy, session_model):
    """One line for the session summary when the session runs on a costlier model than orchestration needs."""
    cfg = config(policy)
    want = cfg["tiers"].get(cfg["roles"].get("orchestrator", "standard"), "sonnet")
    name = (session_model or "").lower()
    if not name:
        return None
    order = [cfg["tiers"][t].lower() for t in TIERS]
    current = [i for i, alias in enumerate(order) if alias and alias in name]
    if current and max(current) > order.index(want.lower()):
        return ("This session runs on %s. Orchestration needs only %s; `/model %s` saves limits. "
                "The factory routes heavier work to stronger models by itself." % (session_model, want, want))
    return None
