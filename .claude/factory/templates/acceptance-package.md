# Acceptance package: <FAC-0000> <title>

Commit: <full sha> | Branch: <branch> | Pull request: <link> | Tracker: <link>
You are asked to: accept this change for merge | accept and release to <environment>

## What was asked

<Problem and scope from the approved baseline, in two or three sentences. Baseline approved by <name> on <date>.>

## What was built

<What the change does, in plain language. What was deliberately not done.>

## Evidence per acceptance criterion

| Criterion | Result | Evidence |
|---|---|---|
| AC-1 <text> | pass | <test name or validation, level, reference> |

## Test matrix

| Level | Applicable | Result | Reference or reason |
|---|---|---|---|
| unit | | | |
| component | | | |
| integration | | | |
| database | | | |
| api | | | |
| e2e | | | |
| regression | | | |
| security | | | |
| accessibility | | | |
| performance | | | |
| smoke | | | |
| experiential | | | |

## Independent review

Reviewer: <agent or person>, independent of the implementer <name>. Verdict: <pass> on <sha>.

| Finding | Severity | Status |
|---|---|---|

## CI and provider checks

<Result on this commit, with link. "No CI configured" if so.>

## Known limitations and risks

- <anything the person should know before deciding>

## Not verified

- <what could not be checked and why; what to check by hand>

## Rollback

<How this change is reverted if it misbehaves.>

## Decision

Accept: `factory approval record <KEY> --kind acceptance --by <name>`
Reject: `factory approval record <KEY> --kind acceptance --by <name> --deny --note "<what must change>"`
