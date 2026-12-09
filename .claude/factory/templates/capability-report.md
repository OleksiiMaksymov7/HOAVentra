# Factory setup proposal and capability report

Project: <name> | Detected kind: empty | partial | mature | initialized | Date: <date>

## What was found

| Area | Finding |
|---|---|
| Stack | |
| Repository | <git state, remote, default branch, protection> |
| Existing instructions | <files that will be respected> |
| Documents and specifications | |
| Tests and CI | |
| Tracker candidates | |

## Capabilities

| Capability | Available | Detail | If missing |
|---|---|---|---|
| Python 3.9+ | | | factory cannot run |
| git | | | no branches, no change evidence |
| GitHub CLI signed in | | | no GitHub pull requests or issues; sign in with `gh auth login` |
| Azure CLI signed in | | | no Azure DevOps boards or repos; sign in with `az login` |
| Browser or device automation | | | experiential validation reported as blocked, checked by hand |
| CI on the repository | | | no provider CI evidence; local test evidence only |
| Unattended runner | | | continuous mode runs only inside an open session |

## Proposed setup

- Install: `.factory/` state, hook entries merged into `.claude/settings.json` (existing content kept,
  backup written), managed block in `.gitignore`.
- Repository binding: <provider and location | local git | none>
- Tracker binding: <provider and location | none: local work items>
- Autonomy mode: <recommended mode> — <what it allows, what stays with you>
- Documentation folder: <path>

## What stays manual

- <for example: merging pull requests, production deployment, signing in to provider CLIs>

## Questions

1. <only what detection could not answer> — recommended: <answer>

## Approval

Approve as proposed | approve with changes: <...>
