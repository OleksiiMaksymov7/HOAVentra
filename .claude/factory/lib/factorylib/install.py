"""Install, re-install, export, upgrade and portability checks for the factory package."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from . import policy as policy_mod
from .project import OWNED_PATHS, PACKAGE_DIR, SCHEMA_VERSION, factory_version
from .util import FactoryError, find_secrets, new_id, now, now_iso, read_json, stable_hash, write_json

HOOK_MARK = ".claude/factory/hooks/"
CLI_MARK = ".claude/factory/bin/factory"
GITIGNORE_BEGIN = "# >>> software-factory (managed block)"
GITIGNORE_END = "# <<< software-factory"
ROOT_IGNORES = (".claude/worktrees/", ".claude/settings.local.json", ".claude/factory/**/__pycache__/")
STATE_IGNORES = ("audit/", "locks/", "cache/", "backups/", "*.tmp", "*.corrupt", "migration.journal.json")
_IGNORED_NAMES = ("__pycache__", ".DS_Store")


def _stamp():
    return now().strftime("%Y%m%dT%H%M%SZ")


# ------------------------------------------------------------------ settings merge
def _commands(groups):
    return [h.get("command", "") for g in groups for h in g.get("hooks", [])]


def merge_settings(project, dry_run=False):
    """Add the factory hooks to .claude/settings.json without touching anything else in it."""
    path = project.root / ".claude" / "settings.json"
    fragment = json.loads((PACKAGE_DIR / "settings.fragment.json").read_text(encoding="utf-8"))
    report = {"path": str(path), "changed": False, "added": [], "updated": [], "conflicts": [], "backup": None}
    settings = {}
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            report["conflicts"].append("settings.json is not valid JSON (%s). It was left untouched; fix it and "
                                       "run install again." % exc)
            return report
        if not isinstance(settings, dict):
            report["conflicts"].append("settings.json is not a JSON object. It was left untouched.")
            return report
    if settings.get("disableAllHooks"):
        report["conflicts"].append("settings.json sets disableAllHooks: true, so factory enforcement hooks will not "
                                   "run. The factory did not change that setting.")
    hooks = settings.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        report["conflicts"].append("settings.json 'hooks' is not an object. It was left untouched.")
        return report
    for event, groups in fragment["hooks"].items():
        existing = hooks.setdefault(event, [])
        if not isinstance(existing, list):
            report["conflicts"].append("settings.json hooks.%s is not a list. It was left untouched." % event)
            continue
        # Separate what the factory owns from what the project owns; only the former is replaced.
        ours, theirs = [], []
        for entry in existing:
            handlers = entry.get("hooks", []) if isinstance(entry, dict) else []
            mine = [h for h in handlers if HOOK_MARK in h.get("command", "")]
            if mine and len(mine) == len(handlers):
                ours.append(entry)
            elif mine:
                ours.append(dict(entry, hooks=mine))
                theirs.append(dict(entry, hooks=[h for h in handlers if h not in mine]))
            else:
                theirs.append(entry)
        if ours == groups:
            continue
        hooks[event] = theirs + groups
        label = "%s: %s" % (event, ", ".join(sorted({c.split(HOOK_MARK)[1].split('"')[0] for c in _commands(groups)})))
        report["updated" if ours else "added"].append(label)
    wanted_rules = fragment.get("permissions") or {}
    current = settings.setdefault("permissions", {}) if wanted_rules else {}
    if not isinstance(current, dict):
        report["conflicts"].append("settings.json 'permissions' is not an object. It was left untouched.")
        wanted_rules = {}
    for kind, wanted in wanted_rules.items():
        existing = current.get(kind, [])
        if not isinstance(existing, list):
            report["conflicts"].append("settings.json permissions.%s is not a list. It was left untouched." % kind)
            continue
        # Rules for the factory CLI in these lists are managed here; every other rule belongs to the project.
        ours = [r for r in existing if isinstance(r, str) and CLI_MARK in r]
        if ours == wanted:
            continue
        current[kind] = [r for r in existing if r not in ours] + list(wanted)
        report["updated" if ours else "added"].append("permissions.%s: %d rule(s) for the factory CLI" % (kind, len(wanted)))
    report["changed"] = bool(report["added"] or report["updated"])
    if report["changed"] and not dry_run:
        if path.exists():
            backup = project.backups_dir / "settings" / ("settings.json.%s" % _stamp())
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(path), str(backup))
            report["backup"] = str(backup)
        write_json(path, settings, keep_backup=False)
    return report


def read_settings(project):
    path = project.root / ".claude" / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def set_session_model(project, model):
    """Set or clear the project's default session model in .claude/settings.json. Nothing else is touched."""
    path = project.root / ".claude" / "settings.json"
    report = {"path": str(path), "model": model, "previous": None, "changed": False, "backup": None}
    settings = {}
    if path.exists():
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise FactoryError("settings.json is not valid JSON (%s). It was left untouched." % exc, code="bad_settings")
        if not isinstance(settings, dict):
            raise FactoryError("settings.json is not a JSON object. It was left untouched.", code="bad_settings")
    report["previous"] = settings.get("model")
    if settings.get("model") == model:
        return report
    if path.exists():
        backup = project.backups_dir / "settings" / ("settings.json.%s" % _stamp())
        backup.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(path), str(backup))
        report["backup"] = str(backup)
    if model:
        settings["model"] = model
    else:
        settings.pop("model", None)
    write_json(path, settings, keep_backup=False)
    report["changed"] = True
    report["note"] = ("New sessions in this project start on '%s'. `/model` still changes one session." % model
                      if model else "New sessions use the user's own default model again.")
    return report


def _managed_block(path, lines, dry_run):
    block = "\n".join([GITIGNORE_BEGIN] + list(lines) + [GITIGNORE_END])
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    pattern = re.compile(re.escape(GITIGNORE_BEGIN) + r".*?" + re.escape(GITIGNORE_END), re.S)
    if pattern.search(text):
        updated = pattern.sub(lambda _m: block, text)
    else:
        updated = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block + "\n"
    if updated != text and not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(updated, encoding="utf-8")
    return updated != text


# ------------------------------------------------------------------ identity
def identity_fingerprint(project):
    """A fingerprint of the repository this state belongs to; None when nothing identifies it yet."""
    first = project.git("rev-list", "--max-parents=0", "HEAD")
    origin = project.git("config", "--get", "remote.origin.url")
    if not first and not origin:
        return None
    return stable_hash({"first": (first or "").split("\n")[0], "origin": re.sub(r"(://)[^/@\s]+@", r"\1", origin or "")})


def verify_identity(project):
    """Return a warning when .factory/ state was created for a different repository (e.g. a copied folder)."""
    config = read_json(project.config_path("factory"), None)
    if not config:
        return None
    stored = (config.get("project") or {}).get("fingerprint")
    current = identity_fingerprint(project)
    if stored and current and stored != current:
        return ("The .factory/ state belongs to a different repository than this one (it was probably copied). "
                "Run `factory init rebind --by <name>` to archive it and start clean.")
    return None


# ------------------------------------------------------------------ install
def install(project, dry_run=False):
    """Idempotent: creates what is missing, merges settings, never overwrites project data."""
    report = {"root": str(project.root), "dry_run": dry_run, "created": [], "kept": [], "warnings": []}
    for directory in (project.config_dir, project.items_dir, project.outbox_dir, project.evidence_dir,
                      project.audit_dir, project.locks_dir, project.cache_dir, project.backups_dir):
        if not directory.exists():
            report["created"].append(str(directory.relative_to(project.root)) + "/")
            if not dry_run:
                directory.mkdir(parents=True, exist_ok=True)
    defaults = {
        "factory": lambda: {
            "schema_version": SCHEMA_VERSION, "factory_version": factory_version(),
            "project": {"id": new_id("prj"), "name": project.root.name, "fingerprint": identity_fingerprint(project)},
            "init": {"status": "installed", "installed_at": now_iso()},
            "docs_dir": "specs", "decisions": [], "assumptions": []},
        "policy": lambda: dict(policy_mod.default_policy(), pending_approval=True),
        "bindings": lambda: {"schema_version": 1, "repo": {"provider": None}, "tracker": {"provider": None}},
        "mappings": lambda: {"schema_version": 1},
    }
    for name, build in defaults.items():
        path = project.config_path(name)
        if path.exists():
            report["kept"].append(str(path.relative_to(project.root)))
        else:
            report["created"].append(str(path.relative_to(project.root)))
            if not dry_run:
                project.save(name, build())
    if _managed_block(project.dir / ".gitignore", STATE_IGNORES, dry_run):
        report["created"].append(".factory/.gitignore (managed block)")
    if _managed_block(project.root / ".gitignore", ROOT_IGNORES, dry_run):
        report["created"].append(".gitignore (managed block)")
    report["settings"] = merge_settings(project, dry_run)
    report["warnings"] += report["settings"]["conflicts"]
    warning = verify_identity(project)
    if warning:
        report["warnings"].append(warning)
    config = read_json(project.config_path("factory"), None)
    if config:
        if config.get("schema_version") != SCHEMA_VERSION:
            report["warnings"].append("State schema is v%s but this factory uses v%s. Run `factory migrate run`."
                                      % (config.get("schema_version"), SCHEMA_VERSION))
        elif config.get("factory_version") != factory_version() and not dry_run:
            config["factory_version"] = factory_version()
            project.save("factory", config)
        if not config["project"].get("fingerprint") and not dry_run:
            fingerprint = identity_fingerprint(project)
            if fingerprint:
                config["project"]["fingerprint"] = fingerprint
                project.save("factory", config)
    report["next"] = ("Hooks were added to .claude/settings.json; restart the Claude Code session (or review them "
                      "in /hooks) so they take effect." if report["settings"]["changed"] else "No restart needed.")
    return report


def rebind(project, by):
    """Archive state that belongs to another repository and start with a clean identity."""
    target = project.backups_dir / ("rebind-%s" % _stamp())
    target.mkdir(parents=True, exist_ok=True)
    for name in ("state",):
        source = project.dir / name
        if source.exists():
            shutil.move(str(source), str(target / name))
    for name in ("bindings", "mappings"):
        path = project.config_path(name)
        if path.exists():
            shutil.move(str(path), str(target / (name + ".json")))
    config = read_json(project.config_path("factory"))
    config["project"] = {"id": new_id("prj"), "name": project.root.name, "fingerprint": identity_fingerprint(project)}
    config["init"] = {"status": "installed", "installed_at": now_iso(), "rebound_by": by}
    project.save("factory", config)
    policy = dict(policy_mod.default_policy(), pending_approval=True)
    project.save("policy", policy)
    install(project)
    return {"archived_to": str(target), "project_id": config["project"]["id"]}


# ------------------------------------------------------------------ package files
def owned_files(claude_dir):
    """Every file that belongs to the factory package under a .claude directory."""
    claude_dir = Path(claude_dir)
    files = []
    for rel in OWNED_PATHS:
        path = claude_dir / rel
        if path.is_file():
            files.append(path)
        elif path.is_dir():
            for base, dirs, names in os.walk(str(path)):
                dirs[:] = sorted(d for d in dirs if d not in _IGNORED_NAMES)
                files.extend(Path(base) / n for n in sorted(names) if n not in _IGNORED_NAMES and not n.endswith(".pyc"))
    return sorted(files)


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def manifest(claude_dir):
    claude_dir = Path(claude_dir)
    return {str(p.relative_to(claude_dir)).replace("\\", "/"): _digest(p) for p in owned_files(claude_dir)
            if p.name != "MANIFEST.json"}


def write_manifest(claude_dir):
    data = {"factory_version": factory_version(), "files": manifest(claude_dir)}
    path = Path(claude_dir) / "factory" / "MANIFEST.json"
    path.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return {"path": str(path), "files": len(data["files"])}


def modified_files(claude_dir):
    """Factory files changed locally since the package manifest was written."""
    path = Path(claude_dir) / "factory" / "MANIFEST.json"
    if not path.exists():
        return None
    recorded = json.loads(path.read_text(encoding="utf-8"))["files"]
    current = manifest(claude_dir)
    changed = sorted(k for k in recorded if k in current and current[k] != recorded[k])
    added = sorted(k for k in current if k not in recorded)
    removed = sorted(k for k in recorded if k not in current)
    return {"changed": changed, "added": added, "removed": removed}


def export(source_claude, destination_root, overwrite=False):
    """Copy only factory-owned paths into another project's .claude/. Never settings, state or credentials."""
    source_claude, destination = Path(source_claude), Path(destination_root) / ".claude"
    existing = [rel for rel in OWNED_PATHS if (destination / rel).exists()]
    if existing and not overwrite:
        raise FactoryError("The destination already contains factory files (%s). Use `factory upgrade` there, or "
                           "pass --overwrite." % ", ".join(existing), code="destination_not_empty")
    copied = 0
    for path in owned_files(source_claude):
        target = destination / path.relative_to(source_claude)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(path), str(target))
        copied += 1
    return {"destination": str(destination), "files_copied": copied,
            "next": "Open the destination project in Claude Code and run /factory-init."}


def _version_tuple(text):
    return tuple(int(p) for p in re.findall(r"\d+", text)[:3])


def upgrade(project, source_claude, on_modified="abort", allow_downgrade=False):
    """Replace factory-owned files from a newer package, then migrate state with the new code."""
    source_claude = Path(source_claude)
    version_file = source_claude / "factory" / "VERSION"
    if not version_file.exists():
        raise FactoryError("%s is not a factory package (.claude folder with factory/VERSION)." % source_claude,
                           code="bad_source")
    new_version, old_version = version_file.read_text().strip(), factory_version()
    if _version_tuple(new_version) < _version_tuple(old_version) and not allow_downgrade:
        raise FactoryError("Source version %s is older than the installed %s." % (new_version, old_version),
                           code="downgrade")
    claude = project.root / ".claude"
    local = modified_files(claude) or {"changed": [], "added": [], "removed": []}
    report = {"from": old_version, "to": new_version, "locally_modified": local["changed"], "kept": [], "backup": None}
    if local["changed"] and on_modified == "abort":
        report.update(status="conflict", message=(
            "These factory files were changed locally. Nothing was modified. Re-run with --on-modified overwrite "
            "(your versions are backed up) or --on-modified keep (your versions stay)."))
        return report
    backup = project.backups_dir / ("upgrade-%s" % _stamp()) / "claude"
    for path in owned_files(claude):
        target = backup / path.relative_to(claude)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(path), str(target))
    report["backup"] = str(backup)
    keep = set(local["changed"]) if on_modified == "keep" else set()
    incoming = {str(p.relative_to(source_claude)).replace("\\", "/"): p for p in owned_files(source_claude)}
    for path in owned_files(claude):
        rel = str(path.relative_to(claude)).replace("\\", "/")
        if rel not in incoming and rel not in keep:
            path.unlink()
    for rel, path in incoming.items():
        if rel in keep:
            report["kept"].append(rel)
            continue
        target = claude / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(path), str(target))
    cli = claude / "factory" / "bin" / "factory"
    env = dict(os.environ, FACTORY_PROJECT_ROOT=str(project.root))
    steps = []
    for args in (["migrate", "run"], ["install"]):
        proc = subprocess.run([sys.executable, str(cli)] + args, capture_output=True, text=True, env=env)
        steps.append({"command": "factory " + " ".join(args), "exit": proc.returncode,
                      "output": (proc.stdout or proc.stderr)[-600:]})
    report["steps"] = steps
    report["status"] = "upgraded" if all(s["exit"] == 0 for s in steps) else "upgraded_with_errors"
    return report


# ------------------------------------------------------------------ portability
_PORTABILITY_PATTERNS = (
    (re.compile(r"/Users/[A-Za-z0-9._-]+/|/home/[a-z0-9._-]+/|[A-Z]:\\Users\\[^\\\s]+"), "absolute user path"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.(?!example\b)[A-Za-z0-9.-]*[A-Za-z]{2,}"), "email address"),
    (re.compile(r"dev\.azure\.com/(?!\{|<|org\b|example|ORG|your-)[\w-]+"), "Azure DevOps organization"),
    (re.compile(r"github\.com/(?!\{|<|owner\b|example|OWNER|your-|anthropics/)[\w-]+/[\w.-]+"), "GitHub repository"),
)
_ALLOWED_EMAILS = ("noreply@anthropic.com", "git@github.com", "git@ssh.dev.azure.com", "org@dev.azure.com")


def portability_check(claude_dir):
    """Scan the package for anything that must not travel to another project."""
    claude_dir = Path(claude_dir)
    findings = []
    for name in ("settings.local.json", "worktrees"):
        if (claude_dir / name).exists():
            findings.append({"path": name, "issue": "must not be copied to another project (it is not part of the "
                                                     "factory package; `factory export` leaves it behind)"})
    for path in owned_files(claude_dir):
        rel = str(path.relative_to(claude_dir)).replace("\\", "/")
        if "/tests/" in "/" + rel:
            continue  # tests contain synthetic look-alike secrets and identifiers on purpose
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            findings.append({"path": rel, "issue": "binary or unreadable file in the package"})
            continue
        secrets = [s for s in find_secrets(text) if "password|passwd" not in s and "a-z2-7" not in s]
        for line in text.splitlines():
            if secrets and find_secrets(line) and "REDACT" not in line and "re.compile" not in line \
                    and "example" not in line.lower():
                hits = [s for s in find_secrets(line) if "password|passwd" not in s and "a-z2-7" not in s]
                if hits:
                    findings.append({"path": rel, "issue": "possible secret: %s" % line.strip()[:60]})
            for pattern, label in _PORTABILITY_PATTERNS:
                match = pattern.search(line)
                if match and match.group(0) not in _ALLOWED_EMAILS and "re.compile" not in line:
                    findings.append({"path": rel, "issue": "%s: %s" % (label, match.group(0))})
    for forbidden in (".factory",):
        if (claude_dir / forbidden).exists():
            findings.append({"path": forbidden, "issue": "project state inside the package"})
    return {"clean": not findings, "findings": findings, "files_checked": len(owned_files(claude_dir))}
