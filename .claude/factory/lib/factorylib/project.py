"""Project context: where the factory package lives, where project state lives, config I/O."""
import os
import subprocess
from pathlib import Path

from . import schema
from .util import FactoryError, Lease, new_id, read_json, write_json

PACKAGE_DIR = Path(__file__).resolve().parents[2]  # <root>/.claude/factory
SCHEMA_VERSION = 1
CONFIG_FILES = ("factory", "policy", "bindings", "mappings")
# Paths inside .claude/ that belong to the factory. Everything else is the project's own.
OWNED_PATHS = ("factory", "rules/factory-core.md", "agents/factory", "skills/factory",
               "skills/factory-init", "skills/factory-product", "skills/factory-feature",
               "skills/factory-review", "skills/factory-deliver")


def factory_version():
    return (PACKAGE_DIR / "VERSION").read_text(encoding="utf-8").strip()


def _git(path, *args):
    try:
        proc = subprocess.run(["git", "-C", str(path)] + list(args), capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip()


def main_worktree(path):
    """Map a path inside a linked git worktree to the same path in the main checkout.

    State must have one home, so every worktree reads and writes the main checkout's .factory/.
    """
    path = Path(path).resolve()
    top = _git(path, "rev-parse", "--show-toplevel")
    common = _git(path, "rev-parse", "--git-common-dir")
    if not top or not common:
        return path
    top = Path(top).resolve()
    common = Path(common)
    if not common.is_absolute():
        common = (path / common).resolve()
    common = common.resolve()
    if common.name != ".git":
        return path
    main_top = common.parent
    if main_top == top:
        return path
    try:
        return main_top / path.relative_to(top)
    except ValueError:
        return path


def find_root():
    env = os.environ.get("FACTORY_PROJECT_ROOT")
    if env:
        return Path(env).resolve()
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env and (Path(env) / ".claude" / "factory").exists():
        return main_worktree(env)
    return main_worktree(PACKAGE_DIR.parent.parent)


class Project(object):
    def __init__(self, root=None):
        self.root = Path(root).resolve() if root else find_root()
        self.dir = self.root / ".factory"
        self.config_dir = self.dir / "config"
        self.state_dir = self.dir / "state"
        self.items_dir = self.state_dir / "items"
        self.outbox_dir = self.state_dir / "outbox"
        self.evidence_dir = self.state_dir / "evidence"
        self.audit_dir = self.dir / "audit"
        self.locks_dir = self.dir / "locks"
        self.cache_dir = self.dir / "cache"
        self.backups_dir = self.dir / "backups"
        self.actor = os.environ.get("FACTORY_ACTOR", "factory")
        self._run_id = os.environ.get("FACTORY_RUN_ID")

    @property
    def run_id(self):
        """One identifier for the whole run: the environment's, else the stored run's, else a new one."""
        if not self._run_id:
            stored = read_json(self.state_dir / "run.json", None) or {}
            self._run_id = stored.get("run_id") or new_id("run")
        return self._run_id

    def new_run(self):
        self._run_id = os.environ.get("FACTORY_RUN_ID") or new_id("run")
        return self._run_id

    @property
    def initialized(self):
        return (self.config_dir / "factory.json").exists()

    def require_initialized(self):
        if not self.initialized:
            raise FactoryError(
                "The factory is not initialized in %s. Run /factory-init (or `factory install`)." % self.root,
                code="not_initialized",
            )

    def config_path(self, name):
        return self.config_dir / (name + ".json")

    def load(self, name, default=None):
        path = self.config_path(name)
        data = read_json(path, default)
        if data is not None and data is not default:
            schema.validate(data, name)
        return data

    def save(self, name, data):
        schema.validate(data, name)
        write_json(self.config_path(name), data)
        return data

    def lease(self, name, ttl=120, wait=15.0):
        return Lease(self.locks_dir / (name + ".lock"), ttl=ttl, wait=wait)

    def git(self, *args):
        """stdout of a git command in the project root, or None when it fails."""
        return _git(self.root, *args)

    def git_ok(self, *args):
        return _git(self.root, *args) is not None
