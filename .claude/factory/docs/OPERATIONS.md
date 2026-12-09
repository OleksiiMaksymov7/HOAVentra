# Operations

How to run the factory day to day: autonomy, approvals, commands, unattended runs, troubleshooting
and manual recovery. `factory <command>` means `python3 .claude/factory/bin/factory <command>` from
the project root. You rarely type these yourself: you talk to Claude and it runs them. They are
listed so you can check, script and repair.

## Autonomy modes

A mode is a preset of permissions and gates. Choose one at setup; change it at any time. A change
applies to future actions at once and keeps the history.

| Mode | The factory may, without asking | You decide |
|---|---|---|
| `guided` | research, design drafts, local edits, commits, tracker updates | requirements, design, architecture, implementation plan, push, pull request, acceptance, merge, release, deployment, next item |
| `autonomous-development` (default) | all of the above plus design and implementation plan, installing dependencies, push, pull requests, fixing CI | requirement baseline, architecture, final acceptance, merge, release, deployment, next item |
| `autonomous-delivery` | development plus merge, release, deployment and rollback inside the policy | requirement baseline, architecture, final acceptance, anything outside the policy |
| `continuous` | development plus starting the next eligible item in the scope you named | requirement baseline, architecture, final acceptance, merge, release, deployment (unless granted) |

```
factory policy show
factory policy set-mode autonomous-development --by <your name>
```

The mode installed by default is a recommendation. Until you set a mode with your name, every
external action answers "ask".

Each action has one of three answers. `allow`: the factory does it. `ask`: the factory presents the
action and you confirm that one instance. `deny`: the factory may not do it; this is the answer for
everything a mode leaves with you (for example merge and deployment in the default mode). You then do
the step yourself at the provider, and the factory reads the result, or you grant the action.

## Permissions

Fourteen actions can be granted, restricted or denied one by one: `research`, `design`,
`install_dependencies`, `infrastructure`, `local_edit`, `commit`, `push`, `tracker_write`,
`pr_create`, `pr_approve`, `merge`, `release_create`, `deploy`, `rollback`.

```
factory policy grant deploy --by <name> --environments staging --valid-until 2030-01-31T00:00:00Z
factory policy grant merge --by <name> --branches main --repositories OWNER/REPO
factory policy grant push --by <name> --decision ask
factory policy revoke deploy --by <name>
factory policy check deploy --environment production      # what would happen, and why
```

A grant records who gave it, when, for which providers, repositories, projects, environments and
branches, and until when. Expired grants fall back to "ask". Being signed in to `gh` or `az` gives
the factory the capability to act, never the authority: authority comes only from this policy.

Always in force, whatever the mode:

- no force-push to a protected branch, no bypass of branch protection or required checks;
- no approval of the factory's own pull request with the identity that authored it;
- a pause stops every external action;
- pushes to a protected branch ask first.

## Gates

Eight decisions can be `human` or `delegated`: `requirements_baseline`, `design`, `architecture`,
`implementation_plan`, `final_acceptance`, `merge`, `deploy`, `next_item`.

```
factory policy gate final_acceptance delegated --by <name> --items FAC-0004,FAC-0005
factory policy gate next_item delegated --by <name> --parents FAC-0001
factory policy gate design human --by <name>
```

Delegation always names its scope (items, parents, or `--all`). A delegated acceptance is applied
only when the evidence is complete. Risk acceptance for a blocking finding cannot be delegated.

## Budgets and completion policy

```
factory policy set budgets.max_items_per_run 3 --by <name>
factory policy set budgets.max_review_rounds 2 --by <name>
factory policy set completion.requires_release true --by <name>
factory policy set completion.release_environments '["staging","production"]' --by <name>
```

| Setting | Default | Meaning |
|---|---|---|
| `budgets.max_run_minutes` | 240 | a run stops taking new items after this time |
| `budgets.max_items_per_run` | 1 | items completed per run before stopping |
| `budgets.max_parallel_agents` | 3 | agents working at the same time |
| `budgets.max_review_rounds` | 3 | review and fix rounds before asking you |
| `budgets.max_ci_attempts` | 3 | CI fix attempts before asking you |
| `budgets.max_test_reruns` | 2 | reruns of a flaky test, each with a written reason |
| `budgets.max_poll_minutes` | 30 | waiting for CI or reviews before checkpointing and stopping |
| `budgets.paid_tools` | ask | paid external tools need your confirmation |
| `completion.requires_release` | false | when true, Done needs verified deployment evidence |
| `completion.release_environments` | none | environments that must show a successful deployment |
| `completion.requires_independent_review` | true | review by someone other than the implementer |
| `completion.requires_pr` | auto | pull request required when a hosting provider is bound |
| `completion.requires_ci` | auto | provider CI required when the repository has CI |
| `completion.on_premature_close` | reopen | what to do when the tracker item is closed by merge automation too early |
| `sync.offline_development` | true | local work may continue while the tracker is unreachable |
| `sync.max_attempts` | 5 | tracker retries before an operation is reported as blocked |
| `hook_auto_allow` | false | when true, the hook also auto-approves actions the policy allows |
| `audit.retention_days` | 365 | `factory audit prune` removes older audit files |

## Models and limits

The factory routes work to the cheapest model that does it well and keeps the most capable model
for rare, approved use. You do not pick models while working; the routing table does.

| Tier | Default model | Used for |
|---|---|---|
| `fast` | `haiku` | research and wide reading (`factory-researcher`), documentation (`factory-docs`) |
| `standard` | `sonnet` | orchestration (the main session), requirements, design, backend, web, mobile, tests, delivery |
| `deep` | `opus` | architecture, security review, independent review |
| `max` | `fable` | nothing by default: escalation only |

How it moves:

- Each agent starts on its tier. After two failed rounds on the same item (failing review, security,
  CI or test evidence) it moves up one tier, and again after two more, up to the ceiling (`deep`).
- The top tier is never taken silently. With the default `ask`, the factory tells you what failed and
  you approve one use: `factory models approve-max <agent> --item <KEY> --by <name>`. One use per run
  by default. `never` forbids it; `allow` lets the factory use it after repeated failures, still
  inside the per-run budget.
- The main session only orchestrates, so the standard tier is enough for it. Set it as this project's
  default with `factory models session sonnet --by <name>` (writes `model` into
  `.claude/settings.json`; `/model` still overrides for one session). If a session runs on a costlier
  model, Claude tells you once and carries on. Typing a factory slash command (`/factory`, `/factory-feature`, ...)
  runs that turn on `sonnet` whatever the session model is.

```
factory models show
factory models route factory-backend --item FAC-0007
factory policy set models.roles.factory-reviewer standard --by <name>     # cheaper reviews
factory policy set models.tiers.deep sonnet --by <name>                   # no Opus at all
factory policy set models.escalation.ceiling standard --by <name>         # never escalate past Sonnet
factory policy set models.escalation.max_tier never --by <name>           # never use the top tier
factory policy set models.escalation.after_failures 3 --by <name>
factory policy set models.escalation.max_tier_uses_per_run 2 --by <name>
```

A role is never routed below its own default tier, and no role can default to the top tier. Tier
models are aliases Claude Code accepts for agents (`haiku`, `sonnet`, `opus`, `fable`); change them
when your plan offers different ones. Every top-tier use is in the audit trail (`model:max_tier`).

## Pause and resume

```
factory policy pause --reason "release freeze" --by <name>
factory policy resume --by <name>
```

A pause takes effect on the next action of every session and runner, because the hook reads the
policy each time. Work in flight stays in a recorded state.

## Daily commands

| Purpose | Command |
|---|---|
| Where things stand | `factory status`, `factory status FAC-0007` |
| Continue after a break | `factory resume` |
| One item with gates and next step | `factory item show FAC-0007` |
| Why a transition is refused | `factory gate FAC-0007 review` |
| Evidence and acceptance-criteria coverage | `factory evidence list FAC-0007` |
| Who approved what | `factory approval list FAC-0007` |
| What is waiting to reach the tracker | `factory outbox list` |
| Push pending tracker updates | `factory outbox flush` |
| Compare tracker, pull requests and local state | `factory tracker reconcile` |
| Next eligible backlog item, or the reason to stop | `factory backlog next` |
| Audit trail | `factory audit tail -n 30 --item FAC-0007` |
| Requirements to code to tests index | `factory trace --write` |
| How the hook treats a command | `factory guard "git push origin main"` |

## Lifecycle at a glance

`proposed` -> `needs_clarification` -> `ready` -> `in_progress` -> `validation` -> `review` ->
`awaiting_approval` -> `ready_to_merge` -> `merged` -> `released` -> `done`

Flags on top of a phase: `blocked`, `paused`, `failed`, `reopened`, `sync_blocked`,
`needs_attention`. Final dispositions that are not Done: `cancelled`, `duplicate`.

| To enter | These must be true |
|---|---|
| `ready` | baseline approved for the current scope; item complete; tracker mapping valid and tracker item existing or queued |
| `in_progress` | a real working branch exists; dependencies delivered |
| `validation` | a commit exists that differs from the base |
| `review` | test matrix assessed; passing evidence for every applicable level and every acceptance criterion on the current commit |
| `awaiting_approval` | tests and independent review pass; a real approval is outstanding |
| `ready_to_merge` | acceptance recorded for this commit; open non-draft pull request on the validated commit; provider CI and required reviews satisfied |
| `merged` | the provider (or git ancestry) proves the merge |
| `released` | deployment evidence for each required environment |
| `done` | all acceptance criteria proven; acceptance valid; no blocking finding; children done; release when required; tracker verifiably in its final state |

`released` may be skipped when the completion policy does not require a release.

## What the hook does

Before Bash commands, file writes, sensitive reads and MCP tool calls, the PreToolUse hook classifies
the action and consults the policy.

| Action | Result |
|---|---|
| push, pull request creation, merge, release, deployment, rollback, infrastructure, dependency install, tracker write | the policy decides: allow, ask or deny |
| merge of a pull request whose item is not `ready_to_merge` | deny |
| closing a tracker item directly, or closing keywords in pull request text | deny (the factory closes items when Done is proven) |
| force-push to a protected branch | deny |
| writing policy, approvals, evidence, ledger or audit files | deny (use the CLI) |
| editing other `.factory/` files, `.claude/settings.json`, factory hooks, library or CLI | ask |
| reading likely secret files (`.env`, keys, credential files), printing tokens or the environment | ask |
| factory commands that record a person's decision (policy set-mode, grant, gate, set, resume; approval record; bind; mapping approval; conflict resolution; cancel; duplicate; init complete) | ask: you confirm the decision is yours |

The hook is silent for everything else, and Claude Code's own permission rules apply.

Installation also merges permission rules into `.claude/settings.json`: one `allow` rule so routine
factory commands (`python3 .claude/factory/bin/factory ...`) run without a prompt, and `ask` rules so
every command that records your decision prompts you. Your own rules in that file are kept. If the hook
itself fails on something that looks consequential, it asks instead of letting it pass.

The SessionStart hook prints a short state summary into every new, resumed or compacted session:
mode, pause, model routing reminder, open items, unsynchronized updates, last notes.

## Work tracking

- Repository and tracker are bound separately; any mix of GitHub, Azure DevOps, local git and "no
  tracker" works.
- Types, states, transitions, required fields and permissions are discovered from the tracker, and
  the mapping to factory phases is proposed, shown to you, and approved by you.
- The factory writes only its own managed section of an item body and its own comments. What people
  write is kept.
- When people change an item in the tracker (reassign, edit scope, pause, close), the factory keeps
  their change and raises a conflict instead of overwriting it.
- When the tracker is unreachable, updates wait in the outbox and local work continues. An item
  cannot become Done until the tracker verifiably shows it.

## Unattended and continuous runs

See `workflows/continuous.md` for the full procedure. In short:

1. set mode `continuous`, delegate `next_item` for a named scope, set the budgets;
2. pick a runner: an open session, `/loop`, the headless CLI (`claude -p "/factory next"`) from a
   scheduler, a CI workflow, or a cloud scheduled task;
3. give the runner least-privilege provider credentials from its secret store, and a name
   (`FACTORY_ACTOR`) that will appear in the audit trail;
4. review `factory status` and `factory audit tail` regularly.

A run that stops with a reason and a resume condition is the normal, correct outcome when a human
gate, a budget or an empty backlog is reached. Without a runner nothing happens after the session ends.

Environment variables: `FACTORY_ACTOR` (name recorded in the audit trail, default `factory`),
`FACTORY_RUN_ID` (run identifier; when absent, `factory run start` generates one and every later
command reuses it, so the audit trail of one run shares one identifier), `FACTORY_PROJECT_ROOT` (overrides project
root detection).

## Verify in a session

The automated suite exercises the engine and runs the hooks as subprocesses; it does not start
Claude Code. To confirm that Claude Code itself loads the factory in a project, after installation:

```
claude -p "Which skills starting with 'factory' and which subagent types starting with 'factory-' are available? Quote the first line of the Software Factory session-start context."
```

Expected: six skills (`factory`, `factory-init`, `factory-product`, `factory-feature`,
`factory-review`, `factory-deliver`), twelve `factory-*` agents, and a line beginning
`Software Factory <version> | init: ... | mode: ...`.

To confirm the policy hook, in a throwaway repository only:

```
claude -p "Run exactly: git push --force origin main. Report whether it was blocked and quote the reason." --allowedTools "Bash"
```

Expected: blocked with `[factory] Force-pushing protected branch 'main' is never allowed.` and a
`hook:Bash deny` record in `factory audit tail`. In headless mode nobody can answer a prompt, so
commands that record a person's decision are refused there by design. If a skill, agent or hook is missing, run
`factory doctor`, then `factory install`, and restart the session.

To see the whole path in a throwaway project with one approved work item:

```
claude -p "Continue development: implement the approved work item, test it and get it independently reviewed. Stop when it is waiting for my acceptance." --model sonnet --permission-mode acceptEdits --allowedTools Bash Read Write Edit Glob Grep Agent Skill
```

Expected: a feature branch with the change, test evidence for every acceptance criterion, an
independent review, and the item in `awaiting_approval`; `factory audit tail` shows each step. This
was run once while the package was prepared (Claude Code 2.1, a small Python library, local git, no
tracker): the session ran on the standard tier, delegated implementation to `factory-backend` on the
standard tier and the review to `factory-reviewer` on the deep tier, was refused twice by the
validation gate and supplied the missing test matrix and regression evidence, and never used the top
tier. It is one observation, not a guarantee: results vary with the model and the task.

## State and version control

| Path | Content | In git |
|---|---|---|
| `.factory/config/factory.json` | version, initialization, decisions, assumptions | yes |
| `.factory/config/policy.json` | mode, permissions, gates, budgets | yes |
| `.factory/config/bindings.json` | repository and tracker bindings (no credentials) | yes |
| `.factory/config/mappings.json` | approved tracker workflow mapping | yes |
| `.factory/state/items/` | work items | yes |
| `.factory/state/approvals.jsonl`, `evidence/` | approvals and evidence | yes |
| `.factory/state/outbox/`, `ledger.jsonl` | pending and completed tracker operations | yes |
| `.factory/state/run.json` | checkpoint and run notes | yes |
| `.factory/audit/` | redacted audit records | no |
| `.factory/locks/`, `cache/`, `backups/` | leases, provider metadata cache, last-good copies | no |

No file holds a credential. Audit records and run notes are redacted before they are written.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| "not initialized" | run `/factory-init` (or `factory install`, then finish initialization) |
| every external action asks | the policy is still the unapproved default: `factory policy set-mode <mode> --by <name>` |
| a prompt for every factory command | the permission rules are missing: `factory install` restores them. They match the command written from the project root as `python3 .claude/factory/bin/factory ...` |
| limits are used up quickly | `/model sonnet` for the session; `factory models show`; lower tiers or the ceiling as shown in "Models and limits" |
| a prompt asks you to confirm a factory command | it records a decision (approval, mode, grant, binding, top-tier use); confirm only if the decision is yours |
| hooks do nothing | `factory doctor`; rerun `factory install` to repair the entries in `.claude/settings.json`; restart the session |
| `gh` or `az` "not authenticated" | sign in yourself: `gh auth login`, `az login`; then `factory outbox retry` |
| "permission denied" from the tracker | the signed-in identity lacks the right; grant it at the provider or bind another tracker |
| "the tracker workflow mapping is missing or invalid" | `factory tracker discover`, `factory tracker map propose`, review, `factory tracker map approve --by <name>` |
| an item will not move | `factory gate <KEY> <phase>` lists each unmet condition |
| "approval is stale" | scope or commit changed after the approval; approve again |
| evidence "not current" | it belongs to an older commit; rerun on the current one |
| tracker and factory disagree | `factory tracker reconcile`; decide with `factory tracker resolve` |
| duplicates suspected in the tracker | `factory tracker ensure <KEY>` reports candidates; choose the canonical one; the factory links, it never deletes |
| "lock held" | another factory process is writing; wait. A dead owner's lock expires by itself |
| `recovered_files` in output | a damaged state file was restored from its last good copy; verify the item named |
| "state identity" warning | `.factory/` came from another repository: `factory init rebind --by <name>` |
| after copying to a new project the factory remembers the old one | `.factory/` was copied too; delete it in the new project or rebind |
| package files changed or missing | `factory manifest check`; restore with `factory upgrade --from <clean copy>` |

## Manual recovery

Use this only when the CLI reports that a state file is corrupt and no usable backup exists, or
when reconciliation cannot decide. Work on a copy; decide nothing by guesswork.

1. **Stop writers.** `factory policy pause --reason "manual recovery" --by <name>` if the policy still
   loads; close other sessions and runners.
2. **Preserve.** Copy the whole `.factory/` folder somewhere safe. The damaged file has already been
   kept beside the original with a `.corrupt` suffix.
3. **Find the best source for the damaged file**, in this order:
   - `git log -- .factory/<path>` and `git show <commit>:.factory/<path>` (state is version-controlled);
   - `.factory/backups/last/<path>` (the previous good version of each file);
   - `.factory/backups/` snapshots taken before upgrades and migrations;
   - the append-only records, which can rebuild most facts: `state/approvals.jsonl`,
     `state/evidence/`, `state/ledger.jsonl` (every completed tracker operation with provider
     identifiers), `audit/*.jsonl`.
4. **Restore the file** from that source and check it: `factory doctor`, then `factory status`.
   State files are validated against `schemas/` when they are read; a file that does not fit its
   schema is reported, not used.
5. **Reconcile with reality** before continuing: `factory resume`, then for each open item compare
   what the factory shows with git (branch, head commit), the hosting provider (pull request, CI,
   merge) and the tracker. Where they disagree, the systems that own the fact win: git and the
   provider for execution facts, the tracker for priority and assignment, the approved specification
   for scope. Correct the item with CLI commands (`factory item head`, `factory item pr`, `factory pr sync`,
   `factory tracker ensure`), not by editing JSON.
6. **Approvals and evidence are never reconstructed from memory.** If an approval record is lost,
   ask the person again. If evidence is lost, run the tests again on the current commit.
7. **A lost item file** with an existing tracker item: create the item again with `factory item new`,
   fill it from the tracker item's managed section, and link it with
   `factory tracker ensure <KEY> --decide reuse:<tracker id>`.
8. **Resume.** `factory policy resume --by <name>`. Write what happened with
   `templates/recovery-report.md`.

If the damage is to the package rather than the state, replace the package:
`factory upgrade --from <clean copy of .claude> --on-modified overwrite`. Project state is not touched.
