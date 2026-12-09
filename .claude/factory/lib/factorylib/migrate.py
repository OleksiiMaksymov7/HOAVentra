"""Versioned migrations of .factory/ state, with backup, journal and recovery from interruption.

To add a migration when the state format changes:
  1. bump SCHEMA_VERSION in project.py;
  2. append {"from": N, "to": N + 1, "description": "...", "apply": function(project)} to MIGRATIONS;
  3. add a test beside the migration tests in tests/test_s01_s05_setup.py (scenario 3).
A migration must be safe to run again after a restore: it always starts from the backed-up state.
"""
import shutil

from . import schema
from .project import SCHEMA_VERSION, factory_version
from .util import FactoryError, now, now_iso, read_json, write_json

MIGRATIONS = []  # schema v1 is the first released format, so there is nothing to migrate from yet
_PARTS = ("config", "state")


def _journal_path(project):
    return project.dir / "migration.journal.json"


def _stored_version(project):
    config = read_json(project.config_path("factory"), None)
    return None if config is None else int(config.get("schema_version", 1))


def _backup(project):
    target = project.backups_dir / ("migration-%s" % now().strftime("%Y%m%dT%H%M%SZ"))
    suffix = 0
    while target.exists():
        suffix += 1
        target = project.backups_dir / ("migration-%s-%d" % (now().strftime("%Y%m%dT%H%M%SZ"), suffix))
    for part in _PARTS:
        source = project.dir / part
        if source.exists():
            shutil.copytree(str(source), str(target / part))
    return target


def _restore(project, backup):
    for part in _PARTS:
        current = project.dir / part
        if current.exists():
            shutil.rmtree(str(current))
        saved = backup / part
        if saved.exists():
            shutil.copytree(str(saved), str(current))


def _validate(project):
    for name in ("factory", "policy", "bindings", "mappings"):
        data = read_json(project.config_path(name), None)
        if data is not None:
            schema.validate(data, name)
    if project.items_dir.exists():
        for path in sorted(project.items_dir.glob("*.json")):
            schema.validate(read_json(path), "item")


def status(project, target=None):
    target = SCHEMA_VERSION if target is None else target
    journal = read_json(_journal_path(project), None)
    stored = _stored_version(project)
    return {"stored_schema": stored, "target_schema": target, "factory_version": factory_version(),
            "needed": stored is not None and stored != target,
            "interrupted": bool(journal and journal.get("status") == "in_progress"), "journal": journal}


def run(project, migrations=None, target=None):
    """Bring state to the target schema. Any failure restores the backup, so state is never left half-migrated."""
    migrations = MIGRATIONS if migrations is None else migrations
    target = SCHEMA_VERSION if target is None else target
    report = {"recovered_interrupted": False, "applied": []}
    with project.lease("migrate", ttl=600, wait=5):
        journal = read_json(_journal_path(project), None)
        if journal and journal.get("status") == "in_progress":
            _restore(project, project.dir / journal["backup"])
            journal.update(status="interrupted_restored", finished_at=now_iso())
            write_json(_journal_path(project), journal, keep_backup=False)
            report["recovered_interrupted"] = True
        stored = _stored_version(project)
        if stored is None:
            raise FactoryError("Nothing to migrate: the factory is not installed here.", code="not_initialized")
        report.update({"from": stored, "to": target})
        if stored > target:
            raise FactoryError("State schema v%d is newer than this factory (v%d). Upgrade the factory package."
                               % (stored, target), code="state_too_new")
        if stored == target:
            report["status"] = "up_to_date"
            return report
        chain, cursor = [], stored
        while cursor != target:
            step = [m for m in migrations if m["from"] == cursor]
            if not step:
                raise FactoryError("No migration path from schema v%d to v%d." % (cursor, target), code="no_migration_path")
            chain.append(step[0])
            cursor = step[0]["to"]
        backup = _backup(project)
        journal = {"status": "in_progress", "from": stored, "to": target, "step": None, "started_at": now_iso(),
                   "backup": str(backup.relative_to(project.dir))}
        write_json(_journal_path(project), journal, keep_backup=False)
        try:
            for step in chain:
                journal["step"] = step["to"]
                write_json(_journal_path(project), journal, keep_backup=False)
                step["apply"](project)
                config = read_json(project.config_path("factory"))
                config["schema_version"] = step["to"]
                config["factory_version"] = factory_version()
                write_json(project.config_path("factory"), config)
                report["applied"].append("%d -> %d: %s" % (step["from"], step["to"], step.get("description", "")))
            _validate(project)
        except Exception as exc:  # any failure, including a bug in a migration, must restore the backup
            _restore(project, backup)
            journal.update(status="failed_restored", error=str(exc), finished_at=now_iso())
            write_json(_journal_path(project), journal, keep_backup=False)
            raise FactoryError("Migration failed and the previous state was restored from %s: %s"
                               % (journal["backup"], exc), code="migration_failed",
                               details={"backup": journal["backup"], "applied_before_failure": report["applied"]})
        journal.update(status="completed", finished_at=now_iso())
        write_json(_journal_path(project), journal, keep_backup=False)
        report.update(status="migrated", backup=journal["backup"])
        return report
