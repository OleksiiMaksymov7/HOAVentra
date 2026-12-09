"""Map the normalized lifecycle onto whatever states the bound tracker actually has.

Nothing is hard-coded: the proposal is derived from discovered metadata, ambiguous choices become
questions for a human, and the mapping is re-checked when the provider's workflow changes.
"""
from collections import deque

from .lifecycle import PHASES
from .util import FactoryError, now_iso, stable_hash

_TYPE_HINTS = {
    "epic": ("epic",),
    "feature": ("feature", "user story", "product backlog item", "requirement", "issue"),
    "story": ("user story", "product backlog item", "requirement", "story", "issue", "feature"),
    "task": ("task", "issue"),
    "bug": ("bug", "defect", "issue", "impediment"),
    "debt": ("technical debt", "task", "issue"),
    "spike": ("spike", "research", "task", "issue"),
}
_NAME_HINTS = {
    "ready": ("ready", "approved", "committed", "to do", "todo"),
    "review": ("review", "in review", "code review", "testing", "test"),
    "done": ("done", "closed", "completed"),
}


def fingerprint(metadata):
    view = {name: {"states": entry.get("states"), "transitions": entry.get("transitions")}
            for name, entry in (metadata.get("types") or {}).items()}
    return stable_hash(view)


def _pick(states, hints):
    for hint in hints:
        for state in states:
            if state.lower() == hint:
                return state
    return None


def _native_type(metadata, internal):
    names = list((metadata.get("types") or {}).keys())
    if names == ["default"]:
        available = {t.lower(): t for t in metadata.get("issue_types") or []}
        for hint in _TYPE_HINTS[internal]:
            if hint in available:
                return "default", available[hint], False
        return "default", None, False
    lowered = {n.lower(): n for n in names}
    for hint in _TYPE_HINTS[internal]:
        if hint in lowered:
            return lowered[hint], lowered[hint], False
    return (sorted(names)[0] if names else None), (sorted(names)[0] if names else None), True


def _phases_for(type_entry, questions, label):
    by_category = {}
    for state in type_entry.get("states") or []:
        by_category.setdefault(state["category"], []).append(state["name"])
    result = {}

    def entry(state, ambiguous=False, reason=None):
        return {"state": state, "reason": reason, "provenance": "heuristic", "ambiguous": bool(ambiguous)}

    if set(by_category) <= {"open", "closed"}:
        opened, closed = by_category.get("open", [None])[0], by_category.get("closed", [None])[0]
        for phase in PHASES[:-1]:
            result[phase] = entry(opened)
        result["done"] = entry(closed, reason="completed")
        return result, {"cancelled": entry(closed, reason="not_planned"), "duplicate": entry(closed, reason="duplicate")}

    proposed = by_category.get("proposed") or []
    active = by_category.get("in_progress") or []
    resolved = by_category.get("resolved") or []
    completed = by_category.get("completed") or []
    removed = by_category.get("removed") or []
    first = (proposed or active or completed or [None])[0]
    result["proposed"] = entry(first)
    result["needs_clarification"] = entry(first)
    ready = _pick(proposed, _NAME_HINTS["ready"])
    result["ready"] = entry(ready or (proposed[-1] if proposed else first), ambiguous=not ready and len(proposed) > 1)
    work = active[0] if active else (proposed[-1] if proposed else first)
    result["in_progress"] = entry(work, ambiguous=not active)
    result["validation"] = entry(work, ambiguous=not active)
    review = _pick(active + resolved, _NAME_HINTS["review"])
    review_state = review or (active[-1] if active else work)
    for phase in ("review", "awaiting_approval", "ready_to_merge"):
        result[phase] = entry(review_state, ambiguous=not review and len(active) > 1)
    after = resolved[0] if resolved else review_state
    result["merged"] = entry(after)
    result["released"] = entry(after)
    done = _pick(completed, _NAME_HINTS["done"])
    result["done"] = entry(done or (completed[0] if completed else None), ambiguous=not done and len(completed) > 1)
    closed_other = removed[0] if removed else (completed[0] if completed else None)
    dispositions = {"cancelled": entry(closed_other, ambiguous=not removed),
                    "duplicate": entry(closed_other, ambiguous=not removed)}
    for phase, value in list(result.items()) + list(dispositions.items()):
        if value["state"] is None:
            questions.append("%s: no state can represent '%s'; choose one." % (label, phase))
        elif value["ambiguous"]:
            questions.append("%s: '%s' is proposed as state '%s' but the choice is ambiguous; confirm or change it."
                             % (label, phase, value["state"]))
    return result, dispositions


def propose(metadata):
    """Build a mapping proposal. It is not valid until a human approves it."""
    questions, types = [], {}
    for internal in _TYPE_HINTS:
        key, native, guessed = _native_type(metadata, internal)
        if key is None:
            questions.append("No work item type is available for '%s'." % internal)
            continue
        if guessed:
            questions.append("No obvious type for '%s'; proposed '%s'. Confirm or change it." % (internal, native))
        type_questions = []
        phases, dispositions = _phases_for(metadata["types"][key], type_questions, native or "issue")
        for question in type_questions:
            if question not in questions:
                questions.append(question)
        types[internal] = {"native_type": native, "metadata_type": key, "phases": phases, "dispositions": dispositions}
    return {
        "provider": metadata.get("provider"), "fingerprint": fingerprint(metadata), "proposed_at": now_iso(),
        "valid": False, "validated_at": None, "approved_by": None, "types": types,
        "aux": {"kind": "managed-section"}, "questions": questions,
    }


def problems(mapping, metadata):
    """Why a stored mapping no longer fits the provider. Empty means it still fits."""
    found = []
    for internal, entry in (mapping.get("types") or {}).items():
        type_entry = (metadata.get("types") or {}).get(entry.get("metadata_type"))
        if not type_entry:
            found.append("type '%s' (for %s) no longer exists" % (entry.get("metadata_type"), internal))
            continue
        names = {s["name"] for s in type_entry.get("states") or []}
        for phase, value in list(entry["phases"].items()) + list(entry["dispositions"].items()):
            if value.get("state") not in names:
                found.append("state '%s' (for %s/%s) no longer exists" % (value.get("state"), internal, phase))
    return found


def approve(mapping, by, accept_proposals=False):
    if mapping.get("questions") and not accept_proposals:
        raise FactoryError(
            "The mapping has %d open question(s). Resolve them with `factory tracker map set`, or approve the "
            "proposals explicitly with --accept-proposals." % len(mapping["questions"]),
            code="mapping_ambiguous", details={"questions": mapping["questions"]})
    for entry in mapping["types"].values():
        for value in list(entry["phases"].values()) + list(entry["dispositions"].values()):
            if value.get("state") is None:
                raise FactoryError("A phase has no state; set it before approving.", code="mapping_incomplete")
            if value.get("ambiguous"):
                value["ambiguous"] = False
                value["provenance"] = "user-approved"
    mapping.update(valid=True, validated_at=now_iso(), approved_by=by, questions=[])
    return mapping


def set_state(mapping, metadata, internal, phase, state, reason=None):
    entry = mapping["types"].get(internal)
    if not entry:
        raise FactoryError("Unknown item type '%s'." % internal, code="bad_type")
    names = [s["name"] for s in metadata["types"][entry["metadata_type"]]["states"]]
    if state not in names:
        raise FactoryError("State '%s' does not exist for %s. Available: %s"
                           % (state, entry["metadata_type"], ", ".join(names)), code="bad_state")
    bucket = entry["dispositions"] if phase in entry["dispositions"] else entry["phases"]
    if phase not in bucket:
        raise FactoryError("Unknown phase '%s'." % phase, code="bad_phase")
    bucket[phase] = {"state": state, "reason": reason, "provenance": "user", "ambiguous": False}
    mapping["questions"] = [q for q in mapping.get("questions", []) if "'%s'" % phase not in q]
    mapping.update(valid=False, validated_at=None)
    return mapping


def revalidate(mapping, metadata):
    """After the provider workflow changed: keep the mapping if every mapped state still exists."""
    found = problems(mapping, metadata)
    mapping["fingerprint"] = fingerprint(metadata)
    if found:
        mapping.update(valid=False, validated_at=None, questions=found)
    else:
        mapping["validated_at"] = now_iso()
    return found


def target(mapping, item):
    entry = (mapping.get("types") or {}).get(item["type"])
    if not entry:
        return None
    if item.get("disposition"):
        return entry["dispositions"].get(item["disposition"])
    return entry["phases"].get(item["phase"])


def native_type(mapping, item):
    return ((mapping.get("types") or {}).get(item["type"]) or {}).get("native_type")


def route(metadata, mapping, item, source, destination):
    """Shortest permitted path of native states from source to destination, or None if unreachable."""
    if source == destination:
        return []
    entry = (mapping.get("types") or {}).get(item["type"]) or {}
    type_entry = (metadata.get("types") or {}).get(entry.get("metadata_type")) or {}
    transitions = type_entry.get("transitions")
    if not transitions:
        return [destination]
    queue, seen = deque([(source, [])]), {source}
    while queue:
        state, path = queue.popleft()
        for nxt in transitions.get(state, []):
            if nxt in seen:
                continue
            if nxt == destination:
                return path + [nxt]
            seen.add(nxt)
            queue.append((nxt, path + [nxt]))
    return None
