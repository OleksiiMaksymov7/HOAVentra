# Software Factory for Claude Code

A reusable factory that takes a product from idea to delivered, reviewed, tested change, and keeps
going: discovery, architecture, design, implementation, testing, independent review, delivery and
maintenance. It works on new and existing projects, with GitHub or Azure DevOps (or neither), and
it proves each step with evidence instead of describing it.

It is one folder. Copy `.claude/` into a project and run `/factory-init`.

## Install in a project

Requirements: Claude Code, Python 3.9 or newer, git. Optional: GitHub CLI (`gh`) and Azure CLI (`az`),
signed in, for pull requests and work tracking.

1. Copy the factory into the project. Either copy this whole `.claude/` folder, or, when the target
   already has a `.claude/` folder of its own, copy only the factory's files:

   ```
   python3 .claude/factory/bin/factory export /path/to/other/project
   ```

2. Open the project in Claude Code and say "set up the factory", or type `/factory-init`.
3. Approve the setup proposal, choose an autonomy mode, and start: "create a feature ...",
   "fix this bug ...", "continue", "what is next".

Nothing is installed until you approve the proposal. Installation creates `.factory/` (the project's
own state), merges its hook entries and permission rules into `.claude/settings.json` (existing
settings are kept and backed up), and adds a managed block to `.gitignore`. The package ships no `settings.json`, no
credentials and no project state, so copying it never carries anything from another project.

## What you say and what happens

| You say | The factory does |
|---|---|
| "Set up the factory here" | detects the project, proposes bindings and a mode, installs after approval |
| "I want to build a product that ..." | product brief, MVP requirements, architecture, design system, test strategy, backlog; each approved by you |
| "Audit this code base" | read-only audit with evidence, conventions recorded, risks listed |
| "Add ... / change ... / fix ..." | specification, your baseline approval, work item, branch, implementation, tests, independent review, pull request, acceptance package |
| "Review this" | independent reviewer in a fresh, read-only context; findings recorded and tracked to closure |
| "Release it" | merge, release, deployment and verification, as far as your policy allows |
| "Where are we? / Continue / Pause" | true status from recorded state; resume from the last safe step; stop everything consequential |
| "Work through the backlog" | one eligible item after another, inside the limits you set |

## What is in the folder

```
.claude/
  rules/factory-core.md        always-loaded rules: routing, principles, trust boundary
  skills/factory*/SKILL.md     six entry points: init, control, product, feature, review, deliver
  agents/factory/*.md          twelve role agents (analyst, architect, backend, reviewer, ...)
  factory/
    bin/factory                control CLI (Python standard library only)
    lib/factorylib/            engine: state, gates, policy, sync, adapters, guard, install
    hooks/                     PreToolUse policy guard, SessionStart state summary
    workflows/                 step-by-step procedures the skills load on demand
    templates/                 documents, work items, acceptance, pull request, reports
    schemas/                   JSON schemas of the state files
    config.example/            example configuration without secrets
    docs/                      architecture, operations, upgrade, requirements matrix, validation
    tests/                     validation suite (20 scenarios, adapter contract tests)
    settings.fragment.json     the hook entries that installation merges into settings.json
    VERSION, MANIFEST.json     version and checksums
```

Per project, created by installation and never copied: `.factory/config/` (policy, bindings,
mappings), `.factory/state/` (items, approvals, evidence, outbox, ledger, checkpoint) and the
git-ignored `.factory/audit/`, `locks/`, `cache/`, `backups/`.

## How it keeps its promises

- **Gates are code.** A work item moves only through `factory transition`, which checks recorded
  facts: approved baseline, test evidence on the current commit, independent review, acceptance,
  provider merge and CI results, verified tracker state. An agent saying "done" changes nothing.
- **Approvals are bound to what was approved.** Scope changes void the baseline approval; a new
  commit voids acceptance and makes earlier test and review evidence stale.
- **Policy is enforced by a hook.** Pushes, pull requests, merges, deployments, tracker writes and
  edits to factory state are checked against the recorded autonomy policy before they run.
- **Tracker writes are safe to repeat.** Discover before create, correlation identifiers, an outbox
  with retries and back-off, reconciliation after unknown outcomes, and a managed section that
  leaves human-written text alone.
- **Everything is resumable.** State lives in files with atomic writes, schema validation, backups
  and an audit trail. A new session reads it and continues.
- **Models are chosen for you, cheaply.** Reading and documentation run on the fast model,
  implementation and tests on the standard one, architecture and independent review on the deep one.
  A role moves up only after repeated failures, and the most capable model is used only when you
  approve that one use.

## Check it

```
python3 .claude/factory/bin/factory doctor        # package and wiring
python3 .claude/factory/bin/factory selftest      # the full validation suite, a few seconds
python3 .claude/factory/bin/factory portability   # nothing project-specific in the package
python3 .claude/factory/bin/factory demo          # one feature from setup to Done in a throwaway project
```

The demo uses a mock tracker and a mock hosting provider, prints every command it runs, including
the ones the factory refuses, and removes the project afterwards (`--keep` leaves it for inspection).

## Read next

- [docs/OPERATIONS.md](docs/OPERATIONS.md): modes, permissions, daily use, continuous runs, troubleshooting, manual recovery.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): components, state model, lifecycle, adapters, trust boundaries.
- [docs/UPGRADE-AND-EXTEND.md](docs/UPGRADE-AND-EXTEND.md): upgrading, migrations, adding providers, roles and workflows.
- [docs/REQUIREMENTS-MATRIX.md](docs/REQUIREMENTS-MATRIX.md): every requirement mapped to its component and test.
- [docs/VALIDATION.md](docs/VALIDATION.md): scenarios with observed results, and what was not tested.

## Limits to know

- Hooks and permission rules reduce mistakes; they are not a security boundary. Real protection
  comes from provider-side controls: branch protection, required reviews, environment approvals and
  least-privilege credentials. Keep them on.
- Unattended operation needs something that starts sessions (a scheduler, a CI job, a cloud task).
  Without one, continuous mode runs only while a session is open.
- The adapters were validated against fakes at the `gh` and `az` command boundary, not against live
  GitHub or Azure DevOps. Expect to confirm the first live run in a test repository or project.
- Synchronization happens at lifecycle steps and on resume. There is no webhook listener.
