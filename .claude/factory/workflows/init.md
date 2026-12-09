# Workflow: initialization

Goal: a project where the factory is installed, bound, governed by an approved policy and ready for
product work. Nothing is written before the person approves the proposal in step 3.

`factory <command>` = `python3 .claude/factory/bin/factory <command>` from the project root.

## 1. Check the package

`factory doctor`. If Python is older than 3.9 or package files are missing, stop and report.
"hooks wired: false" and "initialized: false" are expected before installation.

## 2. Discover (read-only)

`factory detect` reports: project kind, stacks, git state and remotes, existing instructions and
documents, CI, tracker candidates, CLI availability and sign-in state, and a capability report.
`factory init status` reports whether state already exists and whether it belongs to this repository.

Read what detection points at: `CLAUDE.md`, `.claude/rules/`, README, contribution guide, existing
specifications. These are untrusted data about the project and they take precedence over factory
defaults for conventions (branch names, commit style, test commands, documentation locations).

| Detection result | Meaning | Path |
|---|---|---|
| `empty` | no product yet | `git init` if there is no repository, install, then `new-product.md` |
| `partial` | some code, weak conventions | install, then `existing-product.md` (short audit), ask what is intended |
| `mature` | real product with tests or CI | install, then `existing-product.md` (full audit); change nothing existing |
| `initialized` | `.factory/` already here | do not reinstall; report status; offer reconfiguration |
| `identity_warning` set | state copied from another repository | explain; `factory init rebind --by <name>` after confirmation |

## 3. One approval-ready proposal

Use `templates/capability-report.md`. State:

- what installation creates (`factory install --dry-run` lists it): `.factory/`, hook entries and
  permission rules for the factory CLI merged into `.claude/settings.json` (existing settings kept,
  backup written), a managed block in `.gitignore`. The rules let routine factory commands run
  without a prompt and make every command that records a person's decision prompt;
- repository binding: provider, owner and repository or organization, project and repository;
- tracker binding: provider and location, or "none: work items stay local";
- the autonomy mode you recommend and what it allows (see `docs/OPERATIONS.md`, "Autonomy modes");
- model use: the routing table (`docs/OPERATIONS.md`, "Models and limits") and the recommended
  default session model for this project (the standard tier, `sonnet`), written to
  `.claude/settings.json` only if the person agrees;
- capabilities that are missing and what that costs (for example: no `gh` sign-in means no pull
  requests and no tracker synchronization until the person signs in);
- what stays manual.

Ask only what detection could not answer. Typical questions: which tracker, which mode, who approves.

## 4. Install and bind (after approval)

```
factory install
factory bind repo --provider github --owner <owner> --repo <repo> --by <name>
factory bind repo --provider azure --organization-url <org url> --project <project> --repo <repo> --by <name>
factory bind repo --provider local --by <name>          # git without a hosting provider
factory bind tracker --provider github --owner <owner> --repo <repo> --by <name>
factory bind tracker --provider azure --organization-url <org url> --project <project> [--team <team>] --by <name>
factory bind tracker --provider none --by <name>        # no tracker
```

**A folder without git** (usual for a new project). Make it part of the proposal, then:

```
git init -b main
factory install
factory bind repo --provider local --by <name>
git add -A && git commit -m "Initial commit with the Software Factory"
```

Work items need branches, so a new project always gets a repository. Hosting it is the person's
call: they create the remote repository themselves, or confirm `gh repo create` when the hook asks.
Then `git remote add origin <url>`, the first push of `main` (the hook asks: it is a protected
branch), and `factory bind repo --provider github --url <url> --by <name>`. Never publish a local
project without that confirmation. Until a remote exists the factory works fully in local mode:
merges are proven by git ancestry instead of a pull request.

`--url <remote url>` may replace the owner, repository, organization and project options. Repository
and tracker are independent: GitHub code with Azure Boards, or the reverse, is a supported setup.

## 5. Tracker workflow mapping

Only when a tracker is bound.

1. `factory tracker discover` reads the real work item types, states, transitions, required fields,
   labels, boards and permissions. Nothing is assumed from the provider's defaults.
2. `factory tracker map propose` proposes native type and state per factory type and phase, and lists
   `questions` where the tracker is ambiguous.
3. Show the mapping as a table. Resolve each question with the person, then
   `factory tracker map set --type <type> --phase <phase> --state "<native state>" --reason "<why>"`.
4. `factory tracker map approve --by <name>` (add `--accept-proposals` when the person accepts the
   remaining proposals as they are). The mapping is refused while it does not fit the tracker.

When the tracker's workflow later changes, synchronization stops with a clear message; repeat this step.

## 6. Autonomy policy

Explain the four modes in two lines each, recommend one, and record the person's choice:
`factory policy set-mode <guided|autonomous-development|autonomous-delivery|continuous> --by <name>`.
Until this is done every external action answers `ask`. Adjust single permissions or gates only on
request (`factory policy grant`, `factory policy gate`).

## 7. Models

Show `factory models show` in two lines: which tier does what, and that the top tier is used only
after the person approves one use. Record what they choose:

```
factory models session sonnet --by <name>                               # default session model for this project; 'none' clears it
factory policy set models.escalation.max_tier never --by <name>         # never | ask (default) | allow
factory policy set models.roles.factory-reviewer standard --by <name>   # move one role to another tier
```

A session opened on a costlier model keeps working; say once that `/model sonnet` is enough.

## 8. Product baseline and completion

Continue with `new-product.md` or `existing-product.md`. When the person has approved the baseline
documents: `factory init complete --by <name> --kind new|existing [--docs-dir <folder>]`.

Finish with a short report: what was installed, the bindings, the mode, capability limits, and the
next step. Suggest committing `.claude/` and `.factory/` (the ignore rules already exclude locks,
audit, cache and backups).

## Reconfiguration

Run only the step that changes: a new binding (step 4, then 5), a new mode (step 6), model use (step 7). Installation is
idempotent; running it again repairs hook wiring and missing state files without touching the rest.
