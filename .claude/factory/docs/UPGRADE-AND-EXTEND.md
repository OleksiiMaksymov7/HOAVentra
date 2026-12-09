# Upgrade and extend

`factory <command>` means `python3 .claude/factory/bin/factory <command>` from the project root.

## Versions

| What | Where | Changes when |
|---|---|---|
| package version | `factory/VERSION` | any release of the factory |
| state schema version | `SCHEMA_VERSION` in `lib/factorylib/project.py`, recorded in `.factory/config/factory.json` | the shape of state files changes |
| package checksums | `factory/MANIFEST.json` | `factory manifest write` at release |

`factory version` shows all of them for the current project.

## Upgrade a project

1. Get the new `.claude/` folder somewhere outside the project (unpacked release, checkout, another
   project that already has it).
2. Run, in the project being upgraded:

   ```
   factory upgrade --from /path/to/new/.claude
   ```

3. Restart the Claude Code session so new rules, skills, agents and hooks are loaded.

What the upgrade does, in order: compares versions (a downgrade is refused unless
`--allow-downgrade`); compares every factory file with the installed manifest to find local
modifications; backs up the current package to `.factory/backups/upgrade-<time>/`; replaces only
factory-owned paths; runs the new version's `migrate run` and `install` to migrate state and
re-merge hook entries; records the new version.

Local modifications to factory files are never overwritten silently:

| Option | Effect |
|---|---|
| `--on-modified abort` (default) | stop, change nothing, list the modified files |
| `--on-modified keep` | upgrade everything else, keep your modified files as they are |
| `--on-modified overwrite` | take the new versions; your versions remain in the backup |

Never touched by an upgrade: `.factory/` content other than migrations, your `CLAUDE.md`, your own
rules, agents and skills, your entries in `.claude/settings.json`, your documents.

## Migrations

State changes between schema versions are functions in `lib/factorylib/migrate.py`:

```python
def _m2(project):
    """Schema 1 -> 2: describe the change in one line."""
    # read, transform and write state files through project.load / project.save or util.write_json

MIGRATIONS = [{"from": 1, "to": 2, "description": "describe the change", "apply": _m2}]
```

Rules for a migration: idempotent, forward-only, touches only `.factory/`, never calls a provider.
`factory migrate status` shows what is pending. `factory migrate run` takes a full backup, writes a
journal, applies pending migrations in order, validates the result against the schemas, and on any
failure, or when it finds the journal of an interrupted run, restores the backup, so state is
never left half-migrated. Raise `SCHEMA_VERSION` together with the migration and add a test beside
the existing ones in `tests/test_s01_s05_setup.py` (scenario 3).

## Copy to another project

```
factory export /path/to/other/project          # copies only factory-owned paths
```

Then run `/factory-init` there. `export` refuses to overwrite an existing factory unless
`--overwrite`; use `upgrade` for that. It never copies `.factory/`, `settings.json`,
`settings.local.json`, caches or anything else the source project owns.

If `.factory/` was copied by hand anyway, the new project detects that the state belongs to another
repository (`factory init status` shows `identity_warning`) and `factory init rebind --by <name>`
archives it and starts clean.

Before publishing a modified package: `factory portability` (no secrets, user paths, e-mail
addresses or real repository names in package files), `factory selftest`, `factory manifest write`.

## Extend

Keep extensions outside factory-owned paths when they are specific to one project; they then
survive upgrades untouched. Put them inside the package only when they should travel with it.

### Project-specific rules and knowledge

Write them in the project's own `CLAUDE.md` or `.claude/rules/<name>.md`. The factory reads project
instructions and gives them precedence for conventions. Record standing decisions with
`factory config decision` so every agent sees them in `factory config show`.

### A new role agent

Add `.claude/agents/factory/factory-<role>.md` (travels with the package) or
`.claude/agents/<name>.md` (project only). Follow the existing files: one bounded responsibility,
the operating rules block including the untrusted-data rule, an explicit list of what the role
returns and what it must not do. Reviewing roles get read-only tools. Name the agent in the workflow
that should delegate to it.

### A new workflow or template

Add a file under `factory/workflows/` or `factory/templates/` and reference it from the skill or
workflow that should use it. Keep commands exact: workflows are instructions an agent follows
literally. Run `factory manifest write` afterwards.

### A new skill

Add `.claude/skills/<name>/SKILL.md`. For it to be exported and upgraded with the package, add its
path to `OWNED_PATHS` in `lib/factorylib/project.py`. A good description states when to use the
skill in the words a person would use.

### A new tracker or repository provider

1. Implement the contract in `lib/factorylib/adapters/<provider>.py`: subclass `TrackerAdapter`
   and, for hosting, `RepoAdapter` from `adapters/base.py`. Return typed `Result` values; map every
   provider failure to one of the result statuses; never raise for a provider error.
2. `discover()` must return the provider's real types, states, transitions, required fields, link
   kinds and the permissions of the signed-in identity. Hard-code nothing about workflow.
3. Reach the provider through its official CLI or an already authenticated client. Do not read,
   request or store tokens.
4. Register it in `adapters/__init__.py` (`tracker_for`, `repo_for`), in `discovery.parse_remote` for
   URL recognition, in the `--provider` choices of `cli.py`, and in `guard.py` so its write commands
   are classified.
5. Add a fake at the CLI boundary in `tests/support.py` and a contract class in
   `tests/test_adapters_contract.py` that inherits `ContractMixin`. The shared contract tests then
   apply to the new adapter unchanged.

### A new gate condition or policy action

Gate conditions live in `lifecycle.unmet_for`; add the condition with a message that says exactly
what is missing, and a test that proves the forbidden transition is refused. Policy actions live in
`policy.ACTIONS` with their presets; add the classification in `guard.py`. Tightening is always
safe; loosening a gate is a product decision and needs the same review as any change.

## Releasing a new package version

1. Make the change with tests. `factory selftest --report .claude/factory/docs/VALIDATION.md`.
2. `factory portability`.
3. Raise `factory/VERSION` (and `SCHEMA_VERSION` with a migration when state changes).
4. `factory manifest write`.
5. Distribute the `.claude/` folder; projects take it with `factory upgrade --from`.
