"""Append-only, redacted audit trail of every mutation the factory performs."""
import os

from .util import append_jsonl, now, now_iso, parse_iso, read_jsonl, redact


def record(project, action, result, item=None, provider=None, provider_id=None, op_id=None,
           reason=None, before=None, after=None, policy_ref=None, evidence=None, actor=None):
    entry = redact({
        "ts": now_iso(),
        "actor": actor or project.actor,
        "run_id": project.run_id,
        "action": action,
        "result": result,
        "item": item,
        "provider": provider,
        "provider_id": provider_id,
        "op_id": op_id,
        "reason": reason,
        "before": before,
        "after": after,
        "policy_ref": policy_ref,
        "evidence": evidence,
    })
    path = project.audit_dir / ("audit-%s.jsonl" % now().strftime("%Y-%m"))
    append_jsonl(path, {k: v for k, v in entry.items() if v is not None})
    try:
        os.chmod(str(path), 0o600)
    except OSError:
        pass
    return entry


def tail(project, limit=20, item=None):
    records = []
    if project.audit_dir.exists():
        for path in sorted(project.audit_dir.glob("audit-*.jsonl")):
            records.extend(read_jsonl(path))
    if item:
        records = [r for r in records if r.get("item") == item]
    return records[-limit:]


def prune(project, retention_days):
    """Delete whole monthly files older than the retention window. Returns removed file names."""
    removed = []
    if not project.audit_dir.exists():
        return removed
    cutoff = now().timestamp() - retention_days * 86400
    for path in sorted(project.audit_dir.glob("audit-*.jsonl")):
        records = read_jsonl(path)
        if records and all(parse_iso(r["ts"]).timestamp() < cutoff for r in records if "ts" in r):
            path.unlink()
            removed.append(path.name)
    return removed
