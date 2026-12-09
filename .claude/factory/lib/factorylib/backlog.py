"""Backlog eligibility and ordering for continuous operation."""
import re

from . import lifecycle, policy as policy_mod
from .util import now, parse_iso

DELIVERED = ("merged", "released", "done")


def find_cycles(items):
    """Return dependency cycles as lists of keys."""
    graph = {i["key"]: [d for d in i.get("depends_on", [])] for i in items}
    cycles, state = [], {}

    def visit(node, path):
        state[node] = 1
        for nxt in graph.get(node, []):
            if state.get(nxt) == 1:
                cycles.append(path[path.index(nxt):] + [nxt] if nxt in path else [node, nxt])
            elif state.get(nxt) is None and nxt in graph:
                visit(nxt, path + [nxt])
        state[node] = 2

    for key in sorted(graph):
        if state.get(key) is None:
            visit(key, [key])
    return cycles


def _priority(item):
    match = re.search(r"\d+", str(item.get("priority") or ""))
    return int(match.group()) if match else 10 ** 6


def _in_scope(policy, item):
    if policy["mode"] != "continuous":
        return True
    scope = policy.get("continuous", {}).get("scope", {})
    return bool(scope.get("all_ready") or item["key"] in scope.get("items", [])
                or (item.get("parent") and item["parent"] in scope.get("parents", [])))


def evaluate(f):
    """Split the backlog into an ordered eligible list and reasons for everything else."""
    items = f.items.all()
    by_key = {i["key"]: i for i in items}
    cyclic = {key for cycle in find_cycles(items) for key in cycle}
    eligible, skipped = [], {}
    for item in items:
        reasons = []
        if item.get("disposition"):
            reasons.append("is %s" % item["disposition"])
        elif item["phase"] != "ready":
            reasons.append("is in phase '%s', not ready" % item["phase"])
        reasons += lifecycle._baseline(f, item) if item["phase"] == "ready" else []
        reasons += ["is %s" % flag for flag in lifecycle.STOP_FLAGS if item["flags"].get(flag)]
        if item["key"] in cyclic:
            reasons.append("is part of a dependency cycle")
        for dep in item.get("depends_on", []):
            other = by_key.get(dep)
            if not other or other.get("disposition") or other["phase"] not in DELIVERED:
                reasons.append("depends on %s, which is not delivered" % dep)
        if not _in_scope(f.policy, item):
            reasons.append("is outside the approved continuous-mode scope")
        if reasons:
            skipped[item["key"]] = reasons
        else:
            eligible.append(item)
    eligible.sort(key=lambda i: (_priority(i), i["key"]))
    return eligible, skipped, find_cycles(items)


def next_item(f):
    """Pick the next item, or explain precisely why the factory must stop."""
    policy = f.policy
    eligible, skipped, cycles = evaluate(f)
    result = {"item": None, "stop_reason": None, "resume_condition": None, "eligible": [i["key"] for i in eligible],
              "skipped": skipped, "cycles": cycles}
    run = f.run_state()
    budgets = policy["budgets"]
    if policy_mod.is_paused(policy):
        result.update(stop_reason="the factory is paused", resume_condition="the user runs `factory policy resume`")
    elif not eligible:
        result.update(stop_reason="the backlog has no eligible work",
                      resume_condition="an item reaches 'ready' with an approved baseline and delivered dependencies")
    elif len(run.get("items_completed", [])) >= budgets["max_items_per_run"]:
        result.update(stop_reason="the per-run item budget (%d) is used up" % budgets["max_items_per_run"],
                      resume_condition="start a new run (`factory run start`) or raise budgets.max_items_per_run")
    elif run.get("started_at") and (now() - parse_iso(run["started_at"])).total_seconds() > budgets["max_run_minutes"] * 60:
        result.update(stop_reason="the run time budget (%d minutes) is used up" % budgets["max_run_minutes"],
                      resume_condition="start a new run (`factory run start`)")
    else:
        candidate = eligible[0]
        if policy_mod.gate_mode(policy, "next_item", candidate) != "delegated":
            result.update(stop_reason="starting the next item needs human approval in mode '%s'" % policy["mode"],
                          resume_condition="the user approves starting %s" % candidate["key"],
                          recommended=candidate["key"])
        else:
            result["item"] = candidate["key"]
    return result
