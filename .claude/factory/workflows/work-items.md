# Workflow: work items and the tracker

Goal: work items that are complete, correctly related, free of duplicates, and mirrored to the
bound tracker in the tracker's own workflow.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Shape

| Type | Use for | Parent |
|---|---|---|
| epic | a capability spanning several deliverables | none |
| feature | a user-visible capability | epic |
| story | one slice of user value, reviewable in one sitting | feature or epic |
| task | technical work that serves a story or feature | story or feature |
| bug | behaviour that contradicts an approved requirement | optional |
| debt | improvement with no behaviour change | optional |
| spike | time-boxed investigation ending in a decision | optional |

Split until each leaf item fits one branch and one pull request. Parents carry the outcome; leaves
carry the acceptance criteria that get tested.

```
factory item link <KEY> --parent <PARENT>
factory item link <KEY> --depends-on <OTHER> [--depends-on <ANOTHER>]
factory item link <KEY> --related <OTHER>
```

Cycles in hierarchy or dependencies are refused. After checking dependencies, even when there are
none: `factory item set <KEY> --field dependencies_reviewed=true`.

## 2. Complete the item

An item needs, before it is ready: title, problem, scope, non-goals, actors, at least one acceptance
criterion, a test plan, a Definition of Done, reviewed dependencies, no open questions, and (bug or
spike) its specific fields. `factory item show <KEY>` lists `missing_for_ready`.

```
factory item set <KEY> --field test_plan="..." --field definition_of_done="..." \
  --field implementation_outline="..." --field priority="..." --field estimate="..." \
  --list components="...|..." --list design_refs="...|..."
```

Use `templates/work-item.md`, `templates/bug.md` and `templates/spike.md` as the content checklist.
Owner, priority, estimate, milestone and iteration are set only from what the person or the tracker
says; never invent them.

## 3. Tracker item: discover before create

Skip this section when no tracker is bound; the item stays local and that is recorded.

```
factory tracker ensure <KEY>
```

The command searches by correlation identifier, by recorded link, and by title similarity (open and
closed), then reports one of:

| Status | Meaning | Next |
|---|---|---|
| `linked` | already linked to a tracker item | nothing |
| `created` | a new tracker item was created and verified | nothing |
| `queued` | creation is queued (tracker unreachable or rate limited) | `factory outbox flush` later; work may continue |
| `needs_decision` | similar items exist | show the candidates to the person; then `--decide reuse:<id>` or `--decide new` |
| `blocked` | permission, authentication or validation failure | report the exact reason and the fix; do not retry blindly |
| `unknown_outcome` | the provider did not confirm the write | run `factory tracker ensure <KEY>` again: it searches before it writes |
| `local_only` | no tracker bound | nothing |

Never create tracker items with `gh`, `az` or a provider tool directly: that bypasses deduplication
and the hook will stop it.

Required custom fields of the tracker are supplied with
`factory item set <KEY> --tracker-field "<Field reference>=<value>"`; ask the person for values that
carry business meaning.

## 4. Ready

```
factory gate <KEY> ready        # lists anything unmet
factory transition <KEY> ready
```

The tracker follows automatically: each change queues an update that writes only the factory's
managed section and moves the native state along the approved mapping. Text people wrote in the
tracker item is preserved.

## 5. Keeping items true

- Changes during work go through `factory item set` and `factory item ac add|set|remove`. A scope change
  returns `scope_changed: true` with the `invalidated_approvals`: stop and get the baseline approved again.
- People may edit the tracker directly. Synchronization detects it, keeps their change, and raises a
  conflict when it contradicts recorded state: `factory tracker reconcile`, then decide with the
  person (`factory tracker resolve`).
- Not doing the work: `factory item cancel <KEY> --by <name> --reason "..."`. Duplicate:
  `factory item duplicate <KEY> --of <OTHER> --by <name>`. Both keep the true disposition; neither is
  reported as done.
- Blocked from outside: `factory item block <KEY> --reason "..."`; later `factory item unblock <KEY>`.
- Delivered work that proves wrong: `factory item reopen <KEY> --reason "..."`.
- Traceability index for the whole project: `factory trace --write`.
