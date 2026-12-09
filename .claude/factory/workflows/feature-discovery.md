# Workflow: feature discovery and requirement baseline

Goal: a specification a person has approved, precise enough to implement and to test, and no
larger than the request. Applies to features, changes, bugs, debt and spikes.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

Input may be a title, a short description, a complete specification, a bug report or a work item
reference. Whatever arrives, the output is the same complete baseline.

## 1. Find out whether it already exists

- `factory item list` and, with a tracker bound, `factory tracker search "<key words>"` (closed items
  included). If the work exists, continue that item instead of creating a new one.
- Read the code and documents the request touches. Establish what the product does today.

## 2. Understand the request

State back in two or three sentences: the problem, who has it, the outcome wanted. Then separate:

| Kind | Examples | Who decides |
|---|---|---|
| business | who may do it, rules, limits, wording, priority, what is out | the person: ask |
| architecture | new component, data ownership, public interface change | architect, recorded as a decision; ask when cost, vendor or compliance is involved |
| technical | library, structure, naming, test approach | you: decide and record |
| optional | nice-to-have behaviour | state a default, mention it |
| blocking | anything without which work cannot start | ask before anything else |

Ask business and blocking questions together, in plain language, each with a recommended answer.
Do not ask what the code base or the documents already answer. Do not ask technical questions.
A small, clear request may need no questions at all: say what you understood and proceed to approval.

## 3. Write the specification

Create the item first so everything has a home:

```
factory item new --type <feature|story|task|bug|debt|spike|epic> --title "<outcome-oriented title>"
```

Then fill it (repeat `--field` and `--list` as needed; list values are separated by `|`):

```
factory item set <KEY> --field problem="..." --field context="..." \
  --list scope="...|..." --list non_goals="...|..." --list actors="...|..." \
  --list scenarios="...|..." --list business_rules="...|..." --list nfr="...|..." \
  --list data_api_effects="...|..."
factory item ac add <KEY> --text "Given ..., when ..., then ..."
```

- Acceptance criteria are observable: an actor, a trigger, a checkable result. Include the important
  failure and permission cases. Three to eight per item; more means the item should be split.
- Non-goals are explicit. Write "None identified" rather than leaving them empty.
- Bugs: `--bug reproduction="..." --bug expected="..." --bug actual="..." --bug environment="..." --bug impact="..."`.
  Reproduce the defect before specifying the fix; a bug you cannot reproduce is a spike.
- Spikes: `--spike question="..." --spike timebox="..." --spike deliverable="..."`. A spike delivers
  knowledge, not production code.
- For a larger feature also write `templates/feature-spec.md` in the project's specification folder
  and reference it: `--list spec_refs="specs/<name>.md"`.
- Unanswered questions stay on the item (`--list open_questions="..."`); it cannot become ready
  while any remain.

Design, for a change with a user interface: offer the options and record the choice.

1. use an existing link or attached HTML (verify you can open it);
2. reuse the project design system (recommended when one exists);
3. create a proposed design for approval (`factory-designer`);
4. delegate design decisions to the factory (only when the `design` gate is delegated).

Cover loading, empty, error, success, disabled, responsive, keyboard and accessibility states. For
work without a user interface, record visual design as not applicable.

Delegate the drafting to `factory-product-analyst` for anything beyond a small change, and to
`factory-designer` when the change has a user interface.

## 4. Baseline approval

Present one package: problem, scope, non-goals, acceptance criteria, rules, assumptions, and what you
decided on the technical side. Ask for approval of exactly this.

```
factory approval record <KEY> --kind baseline --by <name> [--note "..."]
factory approval record <KEY> --kind baseline --by <name> --deny --note "<what must change>"
```

Only when the `requirements_baseline` gate is delegated for this item:
`factory approval delegate <KEY> --kind baseline`.

The approval is bound to a hash of the scope fields. Any later change to title, type, problem, scope,
non-goals, actors, scenarios, acceptance criteria, business rules, non-functional requirements or
data and interface effects invalidates it; the CLI says so, and you ask again.

## 5. Continue

`work-items.md` takes the item to `ready`.
