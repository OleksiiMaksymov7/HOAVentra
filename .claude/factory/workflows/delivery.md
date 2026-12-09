# Workflow: delivery

Goal: take a reviewed change through pull request, acceptance, merge, release and done, each step
proven by a provider fact or a person's recorded decision.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

The phases are distinct facts. Report the true one:

`review` -> `awaiting_approval` -> `ready_to_merge` -> `merged` -> `released` -> `done`

## 1. Pull request

Skip when no hosting provider is bound (`factory bind show`); then merge evidence comes from git
(step 5, local variant).

1. `factory policy check push --branch <branch>` and `factory policy check pr_create`.
2. Discover first: is there already a pull request for this branch (`gh pr list --head <branch>`,
   or `az repos pr list --source-branch <branch>`)? Reuse it.
3. Otherwise create it with the provider CLI, from the item's branch to the default branch, with the
   body from `templates/pr-description.md`: summary, item key and tracker link, acceptance criteria
   with evidence, test matrix, risks, rollback. Open as draft until review has passed.
   **No closing keywords** ("Fixes", "Closes", "Resolves" followed by an item reference): the factory
   closes tracker items itself when `done` is proven. Use "Refs" instead.
4. Link it: `factory item pr <KEY> <number> --url <url> [--acs AC-1,AC-2]`.
5. `factory pr sync <KEY>` reads state, head commit, CI result, review decision and merge state from
   the provider and records them as provider evidence.

## 2. CI

`factory pr sync <KEY>` until CI reports. On failure: read the log, fix the cause on the branch, new
commit, `factory item head`, tests and review again for the new commit. Do not rerun without a
reason, do not disable checks. Stop at `budgets.max_ci_attempts` and report. Waiting is bounded by
`budgets.max_poll_minutes`; when it is exceeded, checkpoint with `factory run note` and stop: a later
`factory resume` picks the result up.

## 3. Acceptance

```
factory gate <KEY> ready_to_merge      # shows what is still open
factory transition <KEY> awaiting_approval    # only when a real approval is outstanding
```

Present the acceptance package and ask for a decision on this exact commit:

```
factory approval record <KEY> --kind acceptance --by <name>
factory approval record <KEY> --kind acceptance --by <name> --deny --note "<what is wrong>"
```

Delegated acceptance (`factory approval delegate <KEY> --kind acceptance`) works only when the person
delegated `final_acceptance` for this item and the evidence is complete. A denial returns the item
to implementation with the note as the new input. A new commit after approval voids the approval.

Required provider reviews (branch protection) are people's approvals on the pull request; wait for
them. Never approve the factory's own pull request with the same identity that authored it.

## 4. Ready to merge

Mark the pull request ready for review, then `factory pr sync <KEY>` and
`factory transition <KEY> ready_to_merge`. The gate needs: tests, independent review, acceptance,
an open non-draft pull request whose head is the validated commit, passing provider CI where CI
exists, and satisfied required reviews.

## 5. Merge

`factory policy check merge --branch <default branch>`:

- `allow` (autonomous-delivery, or an explicit grant): merge with the provider CLI using the
  repository's merge method. The hook verifies the item is `ready_to_merge` before it lets the
  command through.
- `ask`: present the merge and wait for the person to confirm this one.
- `deny` (the default in guided, autonomous-development and continuous mode: merging is the
  person's step): tell the person the pull request is ready to merge, with the acceptance package.
  They merge it at the provider, or grant it (`factory policy grant merge --by <name> --branches <branch>`).
  Do not attempt the merge another way. Checkpoint with `factory run note` and stop this item here;
  a later `factory resume` picks up the merge fact.

Then `factory pr sync <KEY>` (the provider must say merged, with a merge commit) and
`factory transition <KEY> merged`.

Local variant, no hosting provider: merge with git following the repository's practice, then
`factory pr merge-evidence <KEY>` proves by ancestry that the head commit is in the default branch.

Never: force-push or rewrite a protected branch, bypass protection or required checks, merge with
failing or missing CI, merge a commit other than the validated one.

## 6. Release and deployment

Only when the completion policy or the person asks for it (`factory policy show`, `completion`).

1. `factory policy check release_create` / `factory policy check deploy --environment <env>`.
2. `factory-devops` uses the project's pipeline. Know the rollback before deploying. Release notes
   from `templates/release-notes.md` (`factory-docs`).
3. Verify with health and smoke checks, then record:
   `factory evidence add <KEY> --kind deploy --result pass --environment <env> --version <version> --ref <run or release reference>`.
4. `factory transition <KEY> released`.

Failed deployment: record `--result fail`, roll back when the policy allows `rollback` (otherwise
ask at once), `factory item fail <KEY> --reason "..."`, write `templates/incident-report.md`.
Production deployment is a human gate unless `deploy` is delegated for that environment.

## 7. Done

```
factory transition <KEY> done
factory outbox flush <KEY>
factory status <KEY>
```

`done` requires: every acceptance criterion with passing evidence, valid acceptance, no open
blocking finding, children done, release evidence when the policy requires it, and the tracker
verifiably showing the item in its final state with no pending update or conflict. If the tracker
is unreachable the item stays short of `done` and says why; report that, not completion.

Parents: when the last child is done, check and close the parent the same way.

## 8. After delivery

Delete the merged branch and worktree if the repository's practice says so. `factory run note` the
outcome. Follow-ups found on the way become new items. Regressions reported later:
`factory item reopen <KEY> --reason "..."` or a new `bug` item linked with `--related`.
