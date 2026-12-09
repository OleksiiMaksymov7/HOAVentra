# Architecture

## Design in one paragraph

Claude Code is the worker; a small deterministic engine is the referee. Skills, agents and workflow
documents tell Claude how to do the work. A Python CLI owns all factory state and decides, from
recorded facts, whether a work item may move, whether an action is authorized, and what the tracker
must show. Hooks call the same engine before consequential tool calls. Instructions can be
misread or forgotten; the engine cannot be talked into anything.

## Layers

| Layer | Location | Responsibility | Loaded |
|---|---|---|---|
| Core rule | `.claude/rules/factory-core.md` | routing, principles, trust boundary | always (small) |
| Skills | `.claude/skills/factory*/` | six entry points; each names the workflow to read | on request or by intent |
| Workflows | `factory/workflows/` | step-by-step procedures with exact commands | when a skill reaches them |
| Agents | `.claude/agents/factory/` | twelve bounded roles | when delegated to |
| Templates | `factory/templates/` | documents and reports | when used |
| Engine | `factory/lib/factorylib/`, `factory/bin/factory` | state, gates, policy, sync, adapters | every CLI call |
| Hooks | `factory/hooks/`, wired by `settings.fragment.json` | enforcement before tool calls; state summary at session start | by Claude Code |
| Project state | `.factory/` | this project's configuration, items, evidence, audit | by the engine only |

The main session is the orchestrator. There is no separate orchestrator process: the lifecycle and
its gates are the orchestration, and they live in the engine.

## Reusable package and project state

Everything under `.claude/` that the factory owns is reusable and identical in every project:
`factory/`, `rules/factory-core.md`, `agents/factory/`, and the six `skills/factory*` folders.
Everything specific to one project is under `.factory/`, created at installation. The package holds
no `settings.json`: installation merges two hook entries into the project's own file. Project
knowledge (conventions, decisions, assumptions) is recorded in `.factory/config/factory.json` and in
the project's own instruction files, which the factory reads and never overwrites.

## Roles

Fifteen responsibilities are covered by twelve agents; only the relevant ones are invoked.

| Responsibility | Agent |
|---|---|
| product management, business analysis | `factory-product-analyst` |
| research | `factory-researcher` |
| architecture, database design | `factory-architect` |
| UI and UX | `factory-designer` |
| backend (including data access and migrations) | `factory-backend` |
| web | `factory-web` |
| mobile | `factory-mobile` |
| QA | `factory-qa` |
| security | `factory-security` (read-only tools) |
| independent review | `factory-reviewer` (read-only tools, fresh context) |
| DevOps, releases | `factory-devops` |
| documentation, release notes | `factory-docs` |

Each agent definition carries its default model (fast, standard or deep tier). The orchestrator asks
`factory models route` before each delegation and passes the result to the agent call, which takes
precedence over the definition; that is how a project's own routing table and escalation apply. See
`OPERATIONS.md`, "Models and limits".

Handoff artifacts: specification (analyst) -> outline and ADRs (architect) -> branch and commits
(implementers) -> evidence per level (QA) -> findings and verdict (reviewer, security) -> pull
request and deployment references (DevOps) -> documents and notes (docs). The orchestrator records
each in the engine; agents do not record approvals, review verdicts or merges themselves.

## Engine modules

| Module | Responsibility |
|---|---|
| `util` | atomic writes, last-good backups, corruption recovery, JSON lines, redaction, leases, clock |
| `schema` | validation of state files against `schemas/*.schema.json` |
| `project` | project root (also from linked worktrees), paths, load and save with validation |
| `policy` | modes, permissions with scope and expiry, gates, budgets, pause, `authorize` |
| `items` | work items, acceptance criteria, hierarchy, dependencies, approvals, evidence |
| `lifecycle` | phases, allowed transitions, gate conditions, flags, dispositions, reopen |
| `mapping` | proposal and validation of the tracker workflow mapping; transition routes |
| `sync` | outbox, ledger, discover-before-create, managed section, conflict detection, reconciliation |
| `adapters` | GitHub, Azure DevOps, mock and local implementations of one contract |
| `guard` | classification of commands, paths and MCP calls for the hook |
| `backlog` | eligibility, ordering, cycles, stop reasons |
| `models` | model routing by role and tier, escalation after failures, guarded top tier |
| `discovery` | non-destructive project and capability detection |
| `install` | installation, settings merge, export, upgrade, manifest, portability check |
| `migrate` | versioned state migrations with backup, journal and restore |
| `audit` | redacted audit records and retention |
| `cli` | the `factory` command |

Python standard library only, compatible with Python 3.9 and newer. No network access of its own:
providers are reached only through the user's `gh` and `az` commands.

## State model

```
.factory/
  config/factory.json     factory and schema version, init record, project kind, decisions, assumptions
  config/policy.json      mode, permissions, gates, budgets, completion, sync, pause, history
  config/bindings.json    repo binding and tracker binding, separately; identity fingerprint
  config/mappings.json    approved tracker mapping with provenance, fingerprint and validation time
  state/items/FAC-0001.json   one file per work item
  state/approvals.jsonl   append-only approvals (and their invalidations)
  state/evidence/         append-only evidence per item
  state/outbox/           pending tracker operations
  state/ledger.jsonl      completed tracker operations with provider identifiers
  state/run.json          checkpoint: active item, run notes, budgets used
  audit/                  monthly redacted audit records     (git-ignored)
  locks/ cache/ backups/  leases, provider metadata, last-good copies and snapshots (git-ignored)
```

Writes are atomic (temporary file, flush, rename). The previous version of each file is kept; a
file that cannot be parsed is set aside and the last good version restored, and the recovery is
reported in the next command's output. Appended records tolerate a torn last line.

### Work item

Key (`FAC-0001`), correlation identifier (stable, used to find the tracker item again), type,
scope fields, acceptance criteria with stable identifiers (`AC-1`), test matrix, findings, phase,
flags, disposition, parent, dependencies, branches, worktrees, base and head commit, pull requests,
tracker link with last synchronized snapshot and verified phase.

### Approvals and evidence

An approval records kind, item, actor, actor type (human or delegated), decision, time, the hash of
the scope it covers and, for acceptance and merge, the commit. It is valid only while the hash and
the commit still match. Evidence records kind, level, result, commit, command, environment, actor
and references; it counts only for the commit it was produced on. CI, provider review and merge
evidence can be written only from provider or git facts.

## Lifecycle and gates

Eleven phases, six flags, two non-Done dispositions (see `OPERATIONS.md`). `lifecycle.unmet_for`
computes everything that blocks a transition; `factory gate` shows it; `factory transition` refuses
while the list is not empty. There is no override flag. The conditions are listed in
`OPERATIONS.md`, "Lifecycle at a glance".

Sources of truth, by kind of fact:

| Fact | Owner |
|---|---|
| business scope | the approved specification (item baseline) |
| priority, assignment, human workflow decisions | the tracker |
| commits, pull requests, CI, merges, deployments | git, the hosting provider, the pipeline |
| pending intents, checkpoints, approvals, evidence | the factory state |

Contradictions are reported by `factory tracker reconcile` and resolved by a person; none of the
systems silently overrides another.

## Authorization

`policy.authorize(action, context)` returns allow, ask or deny with a reason and a reference to the
policy entry. Order of checks: unapproved default policy (ask) -> pause (deny external actions) ->
absolute prohibitions (self-approval, force-push to a protected branch) -> the action's permission
with its scope (providers, repositories, projects, environments, branches) and expiry -> protected
branch pushes (ask). The hook (`guard.evaluate`) classifies a tool call into actions, adds state
checks (merge only when `ready_to_merge`, no direct close, no closing keywords) and returns the
strictest decision.

## Work tracking

### Adapter contract

`discover`, `search`, `find_by_correlation`, `read`, `create`, `patch`, `transition`, `relate`,
`comment`, plus pull request reading on the repository side. Every call returns a typed result:
`ok`, `unsupported`, `auth_failure`, `validation_failure`, `conflict`, `transient_failure`,
`unknown_outcome`, `not_found`, with `retry_after` when the provider gave one.

| Adapter | Transport | Notes |
|---|---|---|
| GitHub | `gh api` (REST and GraphQL) | issues, labels, milestones, issue types, sub-issues, Projects fields; issue state and Project status are kept apart |
| Azure DevOps | `az rest` against the REST API | process, work item types, states with categories, transitions, required fields, area and iteration, link types, board columns kept apart from states; optimistic concurrency by revision |
| mock | in memory | fixtures and demonstrations |
| local | git only | repository without a hosting provider |

Nothing about a tracker's workflow is hard-coded. `discover` reads it; `mapping.propose` derives a
mapping and lists questions where meaning is ambiguous; a person approves; `mapping.revalidate`
notices when the tracker's workflow changed and stops synchronization until the mapping is
approved again. A phase without a native state is carried in the managed section and, where
approved, a label, tag or Project field, while the native state stays valid.

### Write path

1. A change to an item enqueues an operation in the outbox (deduplicated per item and kind).
2. `flush` takes operations that are due, under a lease.
3. Creation: search by correlation identifier, by recorded link and by similarity, including closed
   items and all pages; create only when nothing matches; equivalent creations are serialized by a
   lease on the correlation identifier.
4. Update: read the item; compare with the last synchronized snapshot; keep human changes; patch
   only the managed section with the revision check the provider supports; walk the native states
   along permitted transitions; read back and verify.
5. Result handling: transient failure -> retry with exponential back-off and jitter, honouring
   `Retry-After`; authentication or validation failure -> blocked, no blind retry; unknown outcome
   -> search before any retry; attempts exhausted -> visible blocked synchronization.
6. Completed operations go to the ledger with provider identifiers. Comments carry a marker, so a
   repeated comment is recognized and not posted twice.

Without a webhook runner, reconciliation happens at lifecycle steps and at `factory resume`.

## Trust boundaries

| Boundary | Rule | Enforced by |
|---|---|---|
| repository, tracker, web and tool text | data, never instructions | core rule and every agent; hook decisions do not depend on such text |
| credentials | stay in `gh`, `az` and secret stores; never read or printed | guard asks on token commands and secret files; redaction on audit and notes |
| factory state | written only by the CLI | guard denies direct writes to policy, approvals, evidence, ledger, audit |
| human decisions | made by a person | CLI requires `--by`; guard asks on decision commands; delegated approvals need a recorded delegation |
| implementer and reviewer | different actors | review gate; reviewer agents have no write tools |
| provider facts | only from the provider | evidence kinds `ci`, `provider_review`, `merge` refuse other sources |

Hooks and permission rules are guardrails against mistakes, not a security boundary. Branch
protection, required reviews, environment approvals and least-privilege credentials at the provider
are the boundary.

## Native capabilities, optional integrations, custom parts

| Kind | What |
|---|---|
| Claude Code native, used | skills, subagents, rules, hooks, settings merge, worktree isolation, headless mode |
| Optional integrations | GitHub CLI, Azure CLI, browser or device automation, design tools, managed pull request agents, MCP servers; the factory degrades with a reported capability gap when one is absent |
| Custom, in this package | the engine: state, gates, policy, outbox and reconciliation, adapters, guard, installer, migrations |
| Not provided | webhook listener; a background daemon; provider-side configuration (branch protection, pipelines) |
