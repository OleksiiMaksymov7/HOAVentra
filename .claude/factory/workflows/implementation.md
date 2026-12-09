# Workflow: implementation

Goal: the approved change, committed on its own branch, with tests, ready for validation.
Precondition: the item is `ready` (`factory item show <KEY>`).

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Plan

For anything beyond a small change, `factory-architect` writes the implementation outline: components
touched, data and interface changes, migration, order of work, risks.
`factory item set <KEY> --field implementation_outline="..."`. The outline is technical: it does not
need the person unless the `implementation_plan` gate is `human` in `factory policy show`; then
present it and record `factory approval record <KEY> --kind plan --by <name>`. When delegated:
`factory approval delegate <KEY> --kind plan`.

Fill the test matrix now, before code (see `testing.md`, step 1). Tests are designed from the
acceptance criteria, not from the implementation.

## 2. Branch

Follow the repository's branch naming if it has one; otherwise `<type>/<KEY>-<short-slug>`,
for example `feature/FAC-0007-export-orders`.

```
git fetch --quiet                      # when a remote exists
git switch -c <branch> <default branch>
factory item branch <KEY> <branch> --base "$(git rev-parse HEAD)" --implementer <agent name>
factory transition <KEY> in_progress
```

- Never work on a protected branch. The hook asks or denies writes there.
- Uncommitted changes that are not yours: stop and ask. Do not stash, reset or overwrite them.
- Dependencies of the item must be delivered; the gate lists the ones that are not.
- Parallel items: one worktree per item (start the implementing agent with worktree isolation, or
  `git worktree add`), and record it: `factory item branch <KEY> <branch> --worktree <path>`. Factory
  state stays in the main checkout whichever worktree runs the CLI.

## 3. Implement

Delegate to the implementing agent for the layer: `factory-backend`, `factory-web`, `factory-mobile`
(and `factory-devops` for pipeline or infrastructure changes, `factory-docs` for documentation).
Choose the model with `factory models route <agent> --item <KEY>` and pass it to the agent call: the
first attempts run on the standard tier, and repeated failed rounds on the item move it up by itself.
Give the agent: the item key, the branch, the acceptance criteria, the outline, the conventions
recorded in `factory config show`. A change across layers is split by layer and integrated by you;
keep within `budgets.max_parallel_agents`.

Rules for the change:

- Scope is the acceptance criteria. Anything else becomes a new item.
- Follow the conventions of the code base. No new dependency without need; a new dependency needs
  the policy to allow `install_dependencies` and a line in the pull request explaining why.
- Tests are written with the code, in the same commits.
- No secrets in code, configuration, tests, fixtures or commit messages.
- Commits are small and coherent, with the item key in the message, in the repository's style.
- Generated files, lock files and formatting-only changes are committed separately from logic.

When the person's intent turns out to be unclear mid-way: stop, `factory transition <KEY> needs_clarification --reason "..."`,
ask, update the item, get the baseline approved again if scope changed.

## 4. Self-check before handing over

Run what the project runs: formatter, linter, type checker, build, the tests for the changed area.
Read your own diff once as a reviewer would (`git diff <base>..HEAD`): leftover debugging, unrelated
edits, missing error handling, missing tests for a criterion. Fix what you find.

## 5. Record the commit under test

```
factory item head <KEY> "$(git rev-parse HEAD)"
factory transition <KEY> validation
factory run note "<KEY> implemented on <branch> at <short sha>; next: test matrix evidence"
```

Every later commit must be recorded again with `factory item head`. A new head invalidates acceptance
and merge approvals and makes earlier test and review evidence stale: evidence counts only for the
commit it was produced on.

## 6. Push

`factory policy check push --branch <branch>`; when allowed, `git push -u origin <branch>`. Pushing a
feature branch is not delivery; the pull request is opened in `delivery.md`.

## When implementation fails

- Cannot make it work within the approach: record what was tried in `factory run note`, return to
  step 1 with the architect, or ask the person when the requirement itself is the obstacle.
- Environment or tooling broken: `factory item block <KEY> --reason "..."` and report the fix needed.
- Never report partial work as complete, and never delete or disable a failing test to move on.
