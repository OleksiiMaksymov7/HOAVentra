"""Adapter contract, typed results, command runner and factory-managed section helpers."""
import re
import subprocess

OK = "ok"
UNSUPPORTED = "unsupported"
AUTH = "auth_failure"
VALIDATION = "validation_failure"
CONFLICT = "conflict"
TRANSIENT = "transient_failure"
UNKNOWN = "unknown_outcome"
NOT_FOUND = "not_found"
STATUSES = (OK, UNSUPPORTED, AUTH, VALIDATION, CONFLICT, TRANSIENT, UNKNOWN, NOT_FOUND)


class Result(object):
    """Every adapter call returns one of these; callers branch on `status`, never on exceptions."""

    def __init__(self, status, data=None, message="", retry_after=None):
        assert status in STATUSES, status
        self.status = status
        self.data = data
        self.message = message
        self.retry_after = retry_after

    @property
    def ok(self):
        return self.status == OK

    def to_dict(self):
        return {"status": self.status, "data": self.data, "message": self.message, "retry_after": self.retry_after}

    def __repr__(self):
        return "Result(%s, %r)" % (self.status, self.message)


class SubprocessRunner(object):
    """Runs a provider CLI. Tests replace this with a fake that emulates the provider."""

    def run(self, args, input_text=None, timeout=60):
        try:
            proc = subprocess.run(args, input=input_text, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return None, "", "timeout after %ss" % timeout
        except OSError as exc:
            return -1, "", "cannot run %s: %s" % (args[0], exc)
        return proc.returncode, proc.stdout, proc.stderr


class TrackerAdapter(object):
    """Work-item provider contract. All methods return Result.

    Normalized remote item: id, url, title, body, state, state_category, state_reason, type,
    labels, assignees, revision, closed, parent, changed_by.
    """
    provider = "abstract"
    body_format = "markdown"

    def discover(self):
        raise NotImplementedError

    def search(self, text, include_closed=True, limit=300):
        raise NotImplementedError

    def find_by_correlation(self, correlation_id):
        raise NotImplementedError

    def read(self, item_id):
        raise NotImplementedError

    def create(self, title, body, type_name=None, labels=None, fields=None):
        raise NotImplementedError

    def patch(self, item_id, changes, expected_revision=None):
        raise NotImplementedError

    def transition(self, item_id, state, reason=None, expected_revision=None):
        raise NotImplementedError

    def relate(self, item_id, other_id, kind):
        raise NotImplementedError

    def comment(self, item_id, body, marker):
        raise NotImplementedError

    def last_close(self, item_id):
        """Who or what closed the item last: {'actor': ..., 'by_automation': bool}. Optional."""
        return Result(UNSUPPORTED, message="close attribution is not available")


class RepoAdapter(object):
    """Repository/PR provider contract (read-only; writes are done by agents under the hook guard)."""
    provider = "abstract"

    def discover(self):
        raise NotImplementedError

    def pr_read(self, number):
        """Result data: number, url, state(open|merged|closed), draft, head, merge_commit, ci(pass|fail|pending|none),
        review(approved|changes_requested|required|none), author, closes(list of item ids)."""
        raise NotImplementedError


# ------------------------------------------------------------- managed section
def markers(fmt, correlation_id):
    if fmt == "html":
        return "<p>[factory-managed:begin %s]</p>" % correlation_id, "<p>[factory-managed:end]</p>"
    return "<!-- factory:begin %s -->" % correlation_id, "<!-- factory:end -->"


_PATTERNS = {
    "html": re.compile(r"<p>\[factory-managed:begin ([\w-]+)\]</p>(.*?)<p>\[factory-managed:end\]</p>", re.S),
    "markdown": re.compile(r"<!-- factory:begin ([\w-]+) -->(.*?)<!-- factory:end -->", re.S),
}


def extract_managed(body, fmt):
    """Return (correlation_id, managed_text) or (None, None)."""
    match = _PATTERNS[fmt].search(body or "")
    if not match:
        return None, None
    return match.group(1), match.group(2).strip()


def human_part(body, fmt):
    """Everything a human wrote: the body with the factory-managed section removed."""
    return _PATTERNS[fmt].sub("", body or "").strip()


def replace_managed(body, managed, fmt, correlation_id):
    """Replace only the factory-managed section; text outside it is preserved byte for byte."""
    begin, end = markers(fmt, correlation_id)
    block = "%s\n%s\n%s" % (begin, managed.strip(), end)
    body = body or ""
    if _PATTERNS[fmt].search(body):
        return _PATTERNS[fmt].sub(lambda _m: block, body, count=1)
    return (body.rstrip() + "\n\n" + block).strip() if body.strip() else block


def markdown_to_html(text):
    """Minimal conversion for providers that store HTML descriptions."""
    out, in_list = [], False

    def esc(value):
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>%s</li>" % esc(stripped[2:]))
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if not stripped:
            continue
        if stripped.startswith("#"):
            out.append("<h3>%s</h3>" % esc(stripped.lstrip("#").strip()))
        else:
            out.append("<p>%s</p>" % esc(stripped))
    if in_list:
        out.append("</ul>")
    return "\n".join(out)
