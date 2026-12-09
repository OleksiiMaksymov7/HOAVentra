"""GitHub Issues / Pull Requests adapter over the authenticated `gh` CLI (`gh api -i`).

Nothing here reads a token. Capability is proven by minimal read calls; every HTTP outcome is
mapped to a typed Result so callers never guess.
"""
import json
import re
import time

from .base import (AUTH, CONFLICT, NOT_FOUND, OK, TRANSIENT, UNKNOWN, UNSUPPORTED, VALIDATION, RepoAdapter, Result,
                   SubprocessRunner, TrackerAdapter)

_STATUS_LINE = re.compile(r"^HTTP/[\d.]+ (\d{3})")


class GhClient(object):
    def __init__(self, runner=None):
        self.runner = runner or SubprocessRunner()

    def call(self, method, path, params=None, body=None, timeout=60):
        """Return (status, headers, data, text). status 0 = no response, -1 = gh missing."""
        args = ["gh", "api", "-i", "--method", method, path, "-H", "Accept: application/vnd.github+json"]
        for key, value in sorted((params or {}).items()):
            args += ["-f", "%s=%s" % (key, value)]
        text_in = None
        if body is not None:
            args += ["--input", "-"]
            text_in = json.dumps(body)
        rc, out, err = self.runner.run(args, text_in, timeout)
        if rc is None:
            return 0, {}, None, "timeout"
        if rc == -1:
            return -1, {}, None, err
        match = _STATUS_LINE.match(out or "")
        if not match:
            lowered = (err or "").lower()
            if "gh auth login" in lowered or "authentication" in lowered or "not logged in" in lowered:
                return 401, {}, None, err.strip()
            return 0, {}, None, (err or out or "").strip()
        parts = re.split(r"\r?\n\r?\n", out, maxsplit=1)
        headers = {}
        for line in parts[0].splitlines()[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers[name.strip().lower()] = value.strip()
        text = parts[1] if len(parts) > 1 else ""
        try:
            data = json.loads(text) if text.strip() else None
        except ValueError:
            data = None
        return int(match.group(1)), headers, data, text

    def result(self, method, path, params=None, body=None, idempotent=True):
        status, headers, data, text = self.call(method, path, params, body)
        return to_result(status, headers, data, text, write=method != "GET", idempotent=idempotent)

    def graphql(self, query, variables=None):
        status, headers, data, text = self.call("POST", "graphql", body={"query": query, "variables": variables or {}})
        result = to_result(status, headers, data, text, write=False)
        if result.ok and isinstance(data, dict) and data.get("errors"):
            first = data["errors"][0]
            kind = (first.get("type") or "").upper()
            message = first.get("message", "GraphQL error")
            if kind == "NOT_FOUND":
                return Result(NOT_FOUND, message=message)
            if kind in ("FORBIDDEN", "INSUFFICIENT_SCOPES") or "scope" in message.lower():
                return Result(AUTH, message=message)
            if kind == "RATE_LIMITED":
                return Result(TRANSIENT, message=message)
            return Result(VALIDATION, message=message)
        if result.ok:
            return Result(OK, (data or {}).get("data"))
        return result


def to_result(status, headers, data, text, write=False, idempotent=True):
    message = data.get("message") if isinstance(data, dict) and data.get("message") else (text or "")[:300]
    if 200 <= status < 300 or status == 304:
        return Result(OK, data)
    if status == -1:
        return Result(UNSUPPORTED, message="The GitHub CLI (gh) is not installed: %s" % message)
    uncertain = Result(UNKNOWN if (write and not idempotent) else TRANSIENT, message=message or "no response")
    if status == 0:
        return uncertain
    if status == 401:
        return Result(AUTH, message="Not authenticated to GitHub. Run `gh auth login`. (%s)" % message)
    if status in (403, 429):
        retry, remaining = headers.get("retry-after"), headers.get("x-ratelimit-remaining")
        if retry or remaining == "0" or status == 429 or "rate limit" in message.lower():
            wait = None
            if retry and retry.isdigit():
                wait = int(retry)
            elif remaining == "0" and headers.get("x-ratelimit-reset", "").isdigit():
                wait = max(0, int(headers["x-ratelimit-reset"]) - int(time.time()))
            return Result(TRANSIENT, message="rate limited: %s" % message, retry_after=wait)
        return Result(AUTH, message="Permission denied: %s" % message)
    if status == 404:
        return Result(NOT_FOUND, message=message)
    if status == 409:
        return Result(CONFLICT, message=message)
    if status == 410:
        return Result(UNSUPPORTED, message=message or "feature disabled")
    if status == 422:
        return Result(VALIDATION, message=message)
    if status >= 500:
        return uncertain
    return Result(VALIDATION, message="HTTP %s: %s" % (status, message))


def _issue(raw):
    return {
        "id": str(raw["number"]), "db_id": raw.get("id"), "node_id": raw.get("node_id"),
        "url": raw.get("html_url"), "title": raw.get("title") or "", "body": raw.get("body") or "",
        "state": raw.get("state"), "state_category": "closed" if raw.get("state") == "closed" else "open",
        "state_reason": raw.get("state_reason"), "closed": raw.get("state") == "closed",
        "type": (raw.get("type") or {}).get("name") if isinstance(raw.get("type"), dict) else None,
        "labels": [l["name"] if isinstance(l, dict) else l for l in raw.get("labels", [])],
        "assignees": [a["login"] for a in raw.get("assignees", []) if isinstance(a, dict)],
        "milestone": (raw.get("milestone") or {}).get("title"),
        "revision": raw.get("updated_at"), "parent": None, "changed_by": None,
    }


class GitHubTracker(TrackerAdapter):
    provider = "github"
    body_format = "markdown"

    def __init__(self, owner, repo, runner=None, project=None):
        self.owner, self.repo = owner, repo
        self.base = "repos/%s/%s" % (owner, repo)
        self.client = GhClient(runner)
        self.project = project or {}

    def _paged(self, path, params=None, limit=1000, key=None):
        """Follow pages until a short page or the limit. Returns (items, complete, error_result)."""
        items, page = [], 1
        while True:
            query = dict(params or {}, per_page="100", page=str(page))
            result = self.client.result("GET", path, query)
            if not result.ok:
                return items, False, result
            chunk = result.data.get(key, []) if key else (result.data or [])
            items.extend(chunk)
            total = result.data.get("total_count") if key else None
            if len(chunk) < 100:
                incomplete = bool(key and result.data.get("incomplete_results"))
                return items, not incomplete, None
            if len(items) >= limit:
                return items, total is not None and total <= len(items), None
            page += 1

    def discover(self):
        repo = self.client.result("GET", self.base)
        if not repo.ok:
            return repo
        data = repo.data
        perms = data.get("permissions") or {}
        meta = {
            "provider": "github", "repository": "%s/%s" % (self.owner, self.repo), "url": data.get("html_url"),
            "default_branch": data.get("default_branch"), "archived": bool(data.get("archived")),
            "types": {"default": {
                "states": [{"name": "open", "category": "open"}, {"name": "closed", "category": "closed"}],
                "transitions": None, "required_fields": []}},
            "notes": ["Issue open/closed state is separate from any Project status field."],
        }
        can_triage = bool(perms.get("triage") or perms.get("push") or perms.get("admin"))
        caps = {
            "issues": bool(data.get("has_issues")), "create": bool(data.get("has_issues")) and not data.get("archived"),
            "edit": can_triage, "transition": can_triage, "label": can_triage, "comment": bool(data.get("has_issues")),
            "close_reasons": ["completed", "not_planned", "duplicate"],
            "hierarchy": "probe-on-use", "dependencies": "probe-on-use",
        }
        labels, _, error = self._paged(self.base + "/labels")
        meta["labels"] = [l["name"] for l in labels] if not error else []
        milestones = self.client.result("GET", self.base + "/milestones", {"state": "open", "per_page": "100"})
        meta["milestones"] = [m["title"] for m in milestones.data] if milestones.ok else []
        templates = self.client.result("GET", self.base + "/contents/.github/ISSUE_TEMPLATE")
        meta["templates"] = [t["name"] for t in templates.data] if templates.ok and isinstance(templates.data, list) else []
        types = self.client.result("GET", "orgs/%s/issue-types" % self.owner)
        meta["issue_types"] = [t["name"] for t in types.data] if types.ok and isinstance(types.data, list) else []
        caps["issue_types"] = bool(meta["issue_types"])
        user = self.client.result("GET", "user")
        meta["identity"] = user.data.get("login") if user.ok else None
        projects = self.client.graphql(
            "query($o:String!,$r:String!){repository(owner:$o,name:$r){projectsV2(first:20){nodes{id number title "
            "fields(first:50){nodes{... on ProjectV2SingleSelectField{id name options{id name}}}}}}}}",
            {"o": self.owner, "r": self.repo})
        if projects.ok:
            nodes = (((projects.data or {}).get("repository") or {}).get("projectsV2") or {}).get("nodes") or []
            meta["projects"] = [{"id": n["id"], "number": n["number"], "title": n["title"],
                                 "fields": [f for f in n["fields"]["nodes"] if f]} for n in nodes if n]
            caps["projects"] = "available"
        else:
            meta["projects"] = []
            caps["projects"] = "missing_access: %s" % projects.message
        meta["capabilities"] = caps
        return Result(OK, meta)

    def search(self, text, include_closed=True, limit=300):
        query = "repo:%s/%s is:issue %s%s" % (self.owner, self.repo, "" if include_closed else "is:open ", text)
        items, complete, error = self._paged("search/issues", {"q": query.strip()}, limit, key="items")
        if error:
            return error
        return Result(OK, {"items": [_issue(i) for i in items if "pull_request" not in i], "complete": complete})

    def find_by_correlation(self, correlation_id):
        """Search by marker, then scan the newest issues too: the search index lags behind fresh creations."""
        found = {}
        searched = self.search('"%s" in:body' % correlation_id)
        complete = searched.ok and searched.data["complete"]
        if searched.ok:
            for issue in searched.data["items"]:
                if correlation_id in issue["body"]:
                    found[issue["id"]] = issue
        recent = self.client.result("GET", self.base + "/issues",
                                    {"state": "all", "sort": "created", "direction": "desc", "per_page": "100"})
        if recent.ok:
            for raw in recent.data:
                if "pull_request" not in raw and correlation_id in (raw.get("body") or ""):
                    found[str(raw["number"])] = _issue(raw)
        elif not searched.ok:
            return recent
        return Result(OK, {"items": sorted(found.values(), key=lambda i: int(i["id"])),
                           "complete": complete or recent.ok})

    def read(self, item_id):
        result = self.client.result("GET", "%s/issues/%s" % (self.base, item_id))
        if not result.ok:
            return result
        if "pull_request" in result.data:
            return Result(VALIDATION, message="#%s is a pull request, not an issue" % item_id)
        return Result(OK, _issue(result.data))

    def create(self, title, body, type_name=None, labels=None, fields=None):
        payload = {"title": title, "body": body}
        if labels:
            payload["labels"] = list(labels)
        if type_name:
            payload["type"] = type_name
        payload.update(fields or {})
        result = self.client.result("POST", self.base + "/issues", body=payload, idempotent=False)
        return Result(OK, _issue(result.data)) if result.ok else result

    def _guard(self, item_id, expected_revision):
        """GitHub has no conditional issue update, so re-read right before writing and compare."""
        current = self.read(item_id)
        if not current.ok:
            return current
        if expected_revision is not None and current.data["revision"] != expected_revision:
            return Result(CONFLICT, current.data, "the issue changed since it was last read")
        return current

    def patch(self, item_id, changes, expected_revision=None):
        current = self._guard(item_id, expected_revision)
        if not current.ok:
            return current
        payload = {k: changes[k] for k in ("title", "body") if k in changes}
        payload.update(changes.get("fields", {}))
        if payload:
            result = self.client.result("PATCH", "%s/issues/%s" % (self.base, item_id), body=payload)
            if not result.ok:
                return result
        if changes.get("labels_add"):
            result = self.client.result("POST", "%s/issues/%s/labels" % (self.base, item_id),
                                        body={"labels": list(changes["labels_add"])})
            if not result.ok:
                return result
        for label in changes.get("labels_remove", []):
            if label in current.data["labels"]:
                result = self.client.result("DELETE", "%s/issues/%s/labels/%s" % (self.base, item_id, label))
                if not result.ok and result.status != NOT_FOUND:
                    return result
        return self.read(item_id)

    def transition(self, item_id, state, reason=None, expected_revision=None):
        if state not in ("open", "closed"):
            return Result(VALIDATION, message="GitHub issues only have the states open and closed")
        current = self._guard(item_id, expected_revision)
        if not current.ok:
            return current
        payload = {"state": state}
        if state == "closed":
            payload["state_reason"] = reason or "completed"
        elif current.data["closed"]:
            payload["state_reason"] = "reopened"
        result = self.client.result("PATCH", "%s/issues/%s" % (self.base, item_id), body=payload)
        if result.status == VALIDATION and payload.get("state_reason") == "duplicate":
            payload["state_reason"] = "not_planned"
            result = self.client.result("PATCH", "%s/issues/%s" % (self.base, item_id), body=payload)
        return Result(OK, _issue(result.data)) if result.ok else result

    def relate(self, item_id, other_id, kind):
        """Native sub-issue / dependency links where the API offers them; otherwise UNSUPPORTED so the
        caller falls back to explicit URLs in the managed section."""
        if kind not in ("parent", "blocked_by"):
            return Result(UNSUPPORTED, message="GitHub has no native '%s' link; use explicit URLs" % kind)
        subject = self.read(item_id if kind == "parent" else other_id)
        if not subject.ok:
            return subject
        if kind == "parent":
            path = "%s/issues/%s/sub_issues" % (self.base, other_id)
            payload = {"sub_issue_id": subject.data["db_id"]}
        else:
            path = "%s/issues/%s/dependencies/blocked_by" % (self.base, item_id)
            payload = {"issue_id": subject.data["db_id"]}
        result = self.client.result("POST", path, body=payload)
        if result.status == NOT_FOUND:
            return Result(UNSUPPORTED, message="native %s links are not available on this repository" % kind)
        if result.status == VALIDATION and "already" in (result.message or "").lower():
            return Result(OK, {"existing": True})
        return Result(OK, {"link": [str(item_id), str(other_id), kind]}) if result.ok else result

    def comment(self, item_id, body, marker):
        path = "%s/issues/%s/comments" % (self.base, item_id)
        existing, _, error = self._paged(path)
        if error:
            return error
        if any(marker in (c.get("body") or "") for c in existing):
            return Result(OK, {"created": False})
        text = body if marker in body else "%s\n\n<!-- %s -->" % (body, marker)
        result = self.client.result("POST", path, body={"body": text}, idempotent=False)
        return Result(OK, {"created": True}) if result.ok else result

    def last_close(self, item_id):
        events, _, error = self._paged("%s/issues/%s/events" % (self.base, item_id))
        if error:
            return error
        closes = [e for e in events if e.get("event") == "closed"]
        if not closes:
            return Result(OK, {"actor": None, "by_automation": False})
        last = closes[-1]
        return Result(OK, {"actor": (last.get("actor") or {}).get("login"), "by_automation": bool(last.get("commit_id"))})

    def set_project_status(self, node_id, option_id):
        """Update the bound Project's status field. This is a board position, never completion evidence."""
        project = self.project
        if not (project.get("id") and project.get("status_field_id")):
            return Result(UNSUPPORTED, message="no GitHub Project is bound")
        added = self.client.graphql(
            "mutation($p:ID!,$c:ID!){addProjectV2ItemById(input:{projectId:$p,contentId:$c}){item{id}}}",
            {"p": project["id"], "c": node_id})
        if not added.ok:
            return added
        return self.client.graphql(
            "mutation($p:ID!,$i:ID!,$f:ID!,$o:String!){updateProjectV2ItemFieldValue(input:{projectId:$p,itemId:$i,"
            "fieldId:$f,value:{singleSelectOptionId:$o}}){projectV2Item{id}}}",
            {"p": project["id"], "i": added.data["addProjectV2ItemById"]["item"]["id"],
             "f": project["status_field_id"], "o": option_id})


_PR_QUERY = (
    "query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n){number url state "
    "isDraft merged headRefOid mergeCommit{oid} reviewDecision author{login} baseRefName "
    "commits(last:1){nodes{commit{statusCheckRollup{state}}}} closingIssuesReferences(first:50){nodes{number}}}}}")


class GitHubRepo(RepoAdapter):
    provider = "github"

    def __init__(self, owner, repo, runner=None):
        self.owner, self.repo = owner, repo
        self.base = "repos/%s/%s" % (owner, repo)
        self.client = GhClient(runner)

    def discover(self):
        repo = self.client.result("GET", self.base)
        if not repo.ok:
            return repo
        branch = repo.data.get("default_branch")
        meta = {"provider": "github", "repository": "%s/%s" % (self.owner, self.repo), "default_branch": branch,
                "auto_close": "closing-keywords", "required_reviews": 0, "required_checks": [], "protected": False,
                "notes": []}
        protection = self.client.result("GET", "%s/branches/%s/protection" % (self.base, branch))
        if protection.ok:
            meta["protected"] = True
            reviews = protection.data.get("required_pull_request_reviews") or {}
            meta["required_reviews"] = int(reviews.get("required_approving_review_count") or 0)
            meta["required_checks"] = (protection.data.get("required_status_checks") or {}).get("contexts") or []
        elif protection.status == NOT_FOUND:
            meta["notes"].append("The default branch has no classic branch protection (rulesets are not inspected).")
        else:
            meta["protected"] = "unknown"
            meta["notes"].append("Branch protection could not be read: %s" % protection.message)
        workflows = self.client.result("GET", self.base + "/actions/workflows", {"per_page": "1"})
        count = workflows.data.get("total_count", 0) if workflows.ok else 0
        meta["ci"] = bool(count or meta["required_checks"])
        user = self.client.result("GET", "user")
        meta["identity"] = user.data.get("login") if user.ok else None
        return Result(OK, meta)

    def pr_read(self, number):
        result = self.client.graphql(_PR_QUERY, {"o": self.owner, "r": self.repo, "n": int(number)})
        if not result.ok:
            return result
        pr = ((result.data or {}).get("repository") or {}).get("pullRequest")
        if not pr:
            return Result(NOT_FOUND, message="no pull request #%s" % number)
        nodes = (pr.get("commits") or {}).get("nodes") or []
        rollup = ((nodes[0].get("commit") or {}).get("statusCheckRollup") or {}).get("state") if nodes else None
        ci = {"SUCCESS": "pass", "FAILURE": "fail", "ERROR": "fail", "PENDING": "pending", "EXPECTED": "pending"}.get(
            rollup, "none")
        review = {"APPROVED": "approved", "CHANGES_REQUESTED": "changes_requested",
                  "REVIEW_REQUIRED": "required"}.get(pr.get("reviewDecision"), "none")
        state = "merged" if pr.get("merged") else ("open" if pr.get("state") == "OPEN" else "closed")
        return Result(OK, {
            "number": str(pr["number"]), "url": pr.get("url"), "state": state, "draft": bool(pr.get("isDraft")),
            "head": pr.get("headRefOid"), "merge_commit": (pr.get("mergeCommit") or {}).get("oid"),
            "ci": ci, "review": review, "author": (pr.get("author") or {}).get("login"),
            "base": pr.get("baseRefName"),
            "closes": [str(n["number"]) for n in (pr.get("closingIssuesReferences") or {}).get("nodes") or []],
        })
