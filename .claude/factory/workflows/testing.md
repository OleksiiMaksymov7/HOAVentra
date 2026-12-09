# Workflow: testing and evidence

Goal: for the exact commit under test, passing evidence at every applicable level and for every
acceptance criterion. The review gate reads this evidence; nothing else counts.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Test matrix

Assess all twelve levels. A level is either applicable or not applicable with a reason a reviewer
would accept.

```
factory item matrix <KEY> unit=yes component=yes integration=yes api=yes e2e=yes regression=yes \
  security=yes smoke=yes experiential=yes \
  database="no:no schema or query change" accessibility="no:no user interface" \
  performance="no:no hot path touched"
```

| Level | Proves |
|---|---|
| unit | logic of one unit in isolation |
| component | one module or UI component with its collaborators faked |
| integration | modules working together, real adapters where practical |
| database | migrations, queries, constraints, data integrity |
| api | the contract at the service boundary, including errors and permissions |
| e2e | a user scenario through the real stack |
| regression | existing behaviour around the change still holds (the existing suite) |
| security | authorization, input handling, secrets, dependency advisories for this change |
| accessibility | keyboard, screen reader, contrast, scaling for changed UI |
| performance | the change meets its stated limits and does not regress a hot path |
| smoke | the built artefact starts and its critical path works |
| experiential | a person-like walk through the feature in the browser or app |

The matrix lives on the item and can be corrected; unassessed levels block the review gate.

## 2. Write and run

`factory-qa` designs and runs the tests on the head commit; implementers have already written unit
and component tests with the code. Use the project's commands and tooling (recorded in
`factory config show` or found in the manifests). Run the full existing suite for the regression level.

## 3. Record evidence

One record per level, on the commit that was tested:

```
factory evidence add <KEY> --kind test --level unit --result pass \
  --command "<exact command>" --ac AC-1,AC-2 --summary "<counts, duration>" \
  --environment "<local | ci | staging>" --versions "<runtime and tool versions>" --ref "<log or report path>"
```

- `--ac` names the acceptance criteria the run proves. Every criterion needs passing evidence on the
  head commit; `factory evidence list <KEY>` shows `ac_coverage`.
- Results are `pass`, `fail`, `skipped` or `blocked`. Record failures too: the history is the proof
  that the fix worked.
- A failure that also occurs on the base commit: prove it there, then record with `--pre-existing` and
  a summary that says so. It does not block this item and becomes a `bug` item of its own.
- Experiential validation with a browser or device tool:
  `factory evidence add <KEY> --kind browser --level experiential --result pass --ac AC-1 --command "<the tool actions performed, in order>" --ref "<screenshot or trace>" --summary "<what was exercised>"`.
  Test and browser evidence is refused without `--command`: the exact command or tool action that ran.
  Without such a tool record the level as `blocked` with the reason and tell the person what to check
  by hand; do not record `pass` from reading code.
- Evidence references point to files or run records, never to pasted secrets or personal data.

## 4. Failures

1. A failing test is true until shown otherwise. Read the failure, find the cause, fix the code (or
   the test when the test is wrong, and say which in the commit message).
2. After a fix: new commit, `factory item head <KEY> <sha>`, rerun every applicable level. Evidence from
   the previous commit is stale by design.
3. Flaky test: a rerun needs `--flaky-note "<what is flaky and why this rerun is valid>"` and is
   limited by `budgets.max_test_reruns`; beyond that the CLI refuses. Open a `bug` item for the flake.
4. Never weaken an assertion, mark a test skipped, lower a threshold or exclude a file to get a pass.
5. Cannot run a level (missing service, credentials, device): record `blocked` with the reason. The
   gate stays closed until the level passes or the matrix is honestly corrected with a reason.

## 5. Gate

```
factory gate <KEY> review
factory transition <KEY> review
```

Then `/factory-review`. CI results are not recorded here: they come from the provider through
`factory pr sync` during delivery.
