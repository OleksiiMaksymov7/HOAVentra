"""Shared helpers: time, ids, atomic JSON storage, redaction, leases."""
import datetime
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path

_MISSING = object()
RECOVERIES = []  # files restored from backup during this process
_clock = None
_sleep = time.sleep


class FactoryError(Exception):
    """An expected, reportable failure. `code` is stable and machine-readable."""

    def __init__(self, message, code="error", details=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details or {}

    def to_dict(self):
        return {"ok": False, "error": self.code, "message": self.message, "details": self.details}


class CorruptState(FactoryError):
    def __init__(self, path, reason):
        super().__init__(
            "State file is corrupt and no valid backup exists: %s (%s). "
            "See docs/OPERATIONS.md, 'Manual recovery'." % (path, reason),
            code="corrupt_state",
            details={"path": str(path)},
        )


# ---------------------------------------------------------------- time / ids
def set_clock(fn):
    """Tests inject a clock; pass None to restore the real one."""
    global _clock
    _clock = fn


def set_sleep(fn):
    global _sleep
    _sleep = fn or time.sleep


def sleep(seconds):
    _sleep(seconds)


def now():
    if _clock:
        return _clock()
    fake = os.environ.get("FACTORY_FAKE_NOW")
    if fake:
        return parse_iso(fake)
    return datetime.datetime.now(datetime.timezone.utc)


def now_iso():
    return now().strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    value = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value


def new_id(prefix):
    return "%s-%s" % (prefix, uuid.uuid4().hex[:12])


def stable_hash(obj, length=16):
    data = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:length]


# ---------------------------------------------------------------- storage
def _factory_dir_of(path):
    for parent in Path(path).resolve().parents:
        if parent.name == ".factory":
            return parent
    return None


def _backup_path(path):
    fdir = _factory_dir_of(path)
    if not fdir:
        return None
    rel = Path(path).resolve().relative_to(fdir)
    if rel.parts and rel.parts[0] in ("backups", "locks", "cache", "audit"):
        return None
    return fdir / "backups" / "last" / rel


def atomic_write_text(path, text, keep_backup=True):
    """Write through a temp file and rename, so a crash never leaves a half file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if keep_backup and path.exists():
        backup = _backup_path(path)
        if backup is not None:
            try:
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(path), str(backup))
            except OSError:
                pass
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_json(path, data, keep_backup=True):
    atomic_write_text(path, json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", keep_backup)


def read_json(path, default=_MISSING):
    """Read JSON; on corruption fall back to the last good backup, else raise CorruptState."""
    path = Path(path)
    if not path.exists():
        if default is _MISSING:
            raise FactoryError("Missing file: %s" % path, code="missing_file", details={"path": str(path)})
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        backup = _backup_path(path)
        if backup is not None and backup.exists():
            try:
                data = json.loads(backup.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise CorruptState(path, str(exc))
            quarantine = path.with_name(path.name + ".corrupt")
            try:
                os.replace(str(path), str(quarantine))
            except OSError:
                pass
            write_json(path, data, keep_backup=False)
            RECOVERIES.append({"path": str(path), "restored_from": str(backup), "quarantined": str(quarantine)})
            return data
        raise CorruptState(path, str(exc))


def append_jsonl(path, record):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, sort_keys=True, ensure_ascii=False)
    with open(str(path), "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_jsonl(path):
    """Return every decodable record. A torn last line (crash mid-append) is skipped."""
    path = Path(path)
    if not path.exists():
        return []
    records = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


# ---------------------------------------------------------------- redaction
_SECRET_KEY = re.compile(
    r"(?i)(pass(word|wd)?|secret|token|api[_-]?key|authorization|credential|cookie|private[_-]?key|\bpat\b|connection[_-]?string)"
)
_SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"xox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9+/._=-]{16,}"),
    re.compile(r"(?i)(://[^/\s:@]+):[^/\s:@]+@"),
    re.compile(r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)\s*[=:]\s*[\"']?[^\s\"',;]{6,}"),
    re.compile(r"\b[a-z2-7]{52}\b"),  # Azure DevOps PAT shape
]
REDACTED = "[REDACTED]"


def redact_text(text):
    if not isinstance(text, str):
        return text
    out = text
    for pattern in _SECRET_PATTERNS:
        if pattern.pattern.startswith("(?i)(://"):
            out = pattern.sub(r"\1:%s@" % REDACTED, out)
        else:
            out = pattern.sub(REDACTED, out)
    return out


def redact(obj):
    """Recursively redact secret-looking keys and values. Used before any audit or report write."""
    if isinstance(obj, dict):
        result = {}
        for key, value in obj.items():
            if isinstance(key, str) and _SECRET_KEY.search(key) and not isinstance(value, (dict, list, bool, type(None))):
                result[key] = REDACTED
            else:
                result[key] = redact(value)
        return result
    if isinstance(obj, (list, tuple)):
        return [redact(v) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def find_secrets(text):
    """Return the pattern sources that match; used by the portability and leak checks."""
    return [p.pattern for p in _SECRET_PATTERNS if p.search(text or "")]


# ---------------------------------------------------------------- leases
class Lease(object):
    """A lock file with an owner and an expiry, so a crashed worker cannot block others forever."""

    def __init__(self, path, ttl=120, wait=15.0, owner=None):
        self.path = Path(path)
        self.ttl = ttl
        self.wait = wait
        self.owner = owner or new_id("lease")
        self.held = False

    def _try_create(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            return False
        with os.fdopen(fd, "w") as handle:
            json.dump({"owner": self.owner, "pid": os.getpid(), "expires": time.time() + self.ttl}, handle)
        return True

    def _expired(self):
        try:
            data = json.loads(self.path.read_text())
            return float(data.get("expires", 0)) < time.time()
        except (OSError, ValueError):
            try:
                return time.time() - self.path.stat().st_mtime > 5
            except OSError:
                return False

    def _steal(self):
        guard = Path(str(self.path) + ".steal")
        try:
            os.mkdir(str(guard))
        except FileExistsError:
            try:
                if time.time() - guard.stat().st_mtime > 30:
                    os.rmdir(str(guard))
            except OSError:
                pass
            return
        try:
            if self._expired():
                try:
                    os.unlink(str(self.path))
                except OSError:
                    pass
        finally:
            try:
                os.rmdir(str(guard))
            except OSError:
                pass

    def acquire(self):
        deadline = time.time() + self.wait
        while True:
            if self._try_create():
                self.held = True
                return self
            if self._expired():
                self._steal()
                continue
            if time.time() >= deadline:
                raise FactoryError(
                    "Could not acquire lock %s; another worker holds it." % self.path.name,
                    code="locked",
                    details={"lock": str(self.path)},
                )
            time.sleep(0.02)

    def release(self):
        if not self.held:
            return
        try:
            data = json.loads(self.path.read_text())
            if data.get("owner") == self.owner:
                os.unlink(str(self.path))
        except (OSError, ValueError):
            pass
        self.held = False

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False
