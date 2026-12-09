"""Azure DevOps Boards / Repos adapter over `az rest` against the documented REST API.

`az rest --resource <Azure DevOps app id>` uses the existing `az login` session, so no token is
read or printed here. Processes are customizable, so states, categories, transitions, required
fields and link types are always discovered, never assumed.
"""
import json
import re
from urllib.parse import quote, urlencode

from .base import (AUTH, CONFLICT, NOT_FOUND, OK, TRANSIENT, UNKNOWN, UNSUPPORTED, VALIDATION, RepoAdapter, Result,
                   SubprocessRunner, TrackerAdapter)

DEVOPS_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
API = "7.1"
_CATEGORY = {"Proposed": "proposed", "InProgress": "in_progress", "Resolved": "resolved",
             "Completed": "completed", "Removed": "removed"}
_ERRORS = (
    ("tf26071", 409), ("test operation", 409), ("has been changed by someone else", 409),
    ("unauthorized", 401), ("aadsts", 401), ("az login", 401), ("forbidden", 403), ("tf401027", 403),
    ("too many requests", 429), ("tf400733", 429), ("precondition failed", 412), ("conflict", 409),
    ("not found", 404), ("tf401232", 404), ("bad request", 400),
    ("service unavailable", 503), ("bad gateway", 502), ("gateway timeout", 504), ("internal server error", 500),
)
LINKS = {"parent": "System.LinkTypes.Hierarchy-Reverse", "blocked_by": "System.LinkTypes.Dependency-Reverse",
         "related": "System.LinkTypes.Related", "duplicate_of": "System.LinkTypes.Duplicate-Reverse"}


class AzClient(object):
    def __init__(self, org_url, runner=None):
        self.org = org_url.rstrip("/")
        self.runner = runner or SubprocessRunner()

    def call(self, method, path, query=None, body=None, content_type="application/json", api=API, timeout=60):
        """Return (status, data, text). az rest hides the HTTP status, so it is inferred from the error text."""
        params = dict(query or {})
        params.setdefault("api-version", api)
        url = "%s/%s?%s" % (self.org, path.lstrip("/"), urlencode(params))
        args = ["az", "rest", "--method", method.lower(), "--url", url, "--resource", DEVOPS_RESOURCE,
                "--output", "json"]
        if body is not None:
            args += ["--body", json.dumps(body), "--headers", "Content-Type=%s" % content_type]
        rc, out, err = self.runner.run(args, None, timeout)
        if rc is None:
            return 0, None, "timeout"
        if rc == -1:
            return -1, None, err
        if rc == 0:
            try:
                return 200, (json.loads(out) if (out or "").strip() else None), out
            except ValueError:
                return 200, None, out
        lowered = (err or "").lower()
        for needle, status in _ERRORS:
            if needle in lowered:
                return status, None, err.strip()
        if any(word in lowered for word in ("timed out", "connection", "max retries", "temporary failure")):
            return 0, None, err.strip()
        return 400, None, (err or out or "").strip()

    def result(self, method, path, query=None, body=None, content_type="application/json", api=API, idempotent=True):
        status, data, text = self.call(method, path, query, body, content_type, api)
        write = method.upper() != "GET"
        if status == 200:
            return Result(OK, data)
        if status == -1:
            return Result(UNSUPPORTED, message="The Azure CLI (az) is not installed: %s" % text)
        message = (text or "")[:400]
        uncertain = Result(UNKNOWN if (write and not idempotent) else TRANSIENT, message=message or "no response")
        if status == 0 or status >= 500:
            return uncertain
        if status == 401:
            return Result(AUTH, message="Not authenticated to Azure DevOps. Run `az login`. (%s)" % message)
        if status == 403:
            return Result(AUTH, message="Permission denied: %s" % message)
        if status == 404:
            return Result(NOT_FOUND, message=message)
        if status in (409, 412):
            return Result(CONFLICT, message=message)
        if status == 429:
            match = re.search(r"(?i)retry[- ]after\D{0,10}(\d+)", text or "")
            return Result(TRANSIENT, message="rate limited: %s" % message,
                          retry_after=int(match.group(1)) if match else None)
        return Result(VALIDATION, message=message)


def _identity(value):
    if isinstance(value, dict):
        return value.get("uniqueName") or value.get("displayName")
    return value


class AzureTracker(TrackerAdapter):
    provider = "azure"
    body_format = "html"

    def __init__(self, org_url, project, runner=None, metadata=None, team=None):
        self.org = org_url.rstrip("/")
        self.project = project
        self.team = team
        self.client = AzClient(org_url, runner)
        self.metadata = metadata or {}
        self.p = quote(project)

    # ---------------------------------------------------------------- helpers
    def _category(self, type_name, state):
        for entry in (self.metadata.get("types", {}).get(type_name) or {}).get("states", []):
            if entry["name"] == state:
                return entry["category"]
        return None

    def _item(self, raw):
        fields = raw.get("fields") or {}
        relations = []
        parent = None
        for rel in raw.get("relations") or []:
            target = (rel.get("url") or "").rsplit("/", 1)[-1]
            relations.append([rel.get("rel"), target])
            if rel.get("rel") == LINKS["parent"]:
                parent = target
        category = self._category(fields.get("System.WorkItemType"), fields.get("System.State"))
        assignee = _identity(fields.get("System.AssignedTo"))
        return {
            "id": str(raw["id"]), "url": "%s/%s/_workitems/edit/%s" % (self.org, self.p, raw["id"]),
            "title": fields.get("System.Title") or "", "body": fields.get("System.Description") or "",
            "state": fields.get("System.State"), "state_category": category,
            "state_reason": fields.get("System.Reason"), "type": fields.get("System.WorkItemType"),
            "labels": [t.strip() for t in (fields.get("System.Tags") or "").split(";") if t.strip()],
            "assignees": [assignee] if assignee else [], "revision": str(raw.get("rev")),
            "closed": category in ("completed", "removed"), "parent": parent,
            "changed_by": _identity(fields.get("System.ChangedBy")), "relations": relations,
            "iteration": fields.get("System.IterationPath"), "area": fields.get("System.AreaPath"),
        }

    def _write(self, method, path, ops, idempotent=True):
        return self.client.result(method, path, body=ops, content_type="application/json-patch+json",
                                  idempotent=idempotent)

    # ---------------------------------------------------------------- contract
    def discover(self):
        project = self.client.result("GET", "_apis/projects/%s" % self.p, {"includeCapabilities": "true"})
        if not project.ok:
            return project
        types = self.client.result("GET", "%s/_apis/wit/workitemtypes" % self.p)
        if not types.ok:
            return types
        meta = {"provider": "azure", "organization": self.org, "project": self.project,
                "project_id": project.data.get("id"),
                "process": ((project.data.get("capabilities") or {}).get("processTemplate") or {}).get("templateName"),
                "types": {}, "notes": ["Board columns are not work item states; both are listed separately."]}
        for raw in types.data.get("value", []):
            if raw.get("isDisabled"):
                continue
            transitions = {}
            for source, targets in (raw.get("transitions") or {}).items():
                if source:
                    transitions[source] = sorted({t["to"] for t in targets if t.get("to")})
            fields = raw.get("fields") or []
            meta["types"][raw["name"]] = {
                "reference": raw.get("referenceName"),
                "states": [{"name": s["name"], "category": _CATEGORY.get(s.get("category"), "in_progress")}
                           for s in raw.get("states") or []],
                "transitions": transitions or None,
                "required_fields": sorted(f["referenceName"] for f in fields if f.get("alwaysRequired")
                                          and not f["referenceName"].startswith("System.")),
                "fields": sorted(f["referenceName"] for f in fields),
            }
        self.metadata = meta
        links = self.client.result("GET", "_apis/wit/workitemrelationtypes")
        meta["link_types"] = sorted(l["referenceName"] for l in links.data.get("value", [])
                                    if (l.get("attributes") or {}).get("enabled", True)) if links.ok else []
        teams = self.client.result("GET", "_apis/projects/%s/teams" % self.p)
        meta["teams"] = [t["name"] for t in teams.data.get("value", [])] if teams.ok else []
        team = self.team or (meta["teams"][0] if meta["teams"] else None)
        meta["board_columns"] = []
        if team:
            boards = self.client.result("GET", "%s/%s/_apis/work/boards" % (self.p, quote(team)))
            for board in (boards.data.get("value", []) if boards.ok else [])[:3]:
                columns = self.client.result(
                    "GET", "%s/%s/_apis/work/boards/%s/columns" % (self.p, quote(team), quote(board["name"])))
                if columns.ok:
                    meta["board_columns"].append({
                        "board": board["name"], "team": team,
                        "columns": [{"name": c["name"], "state_mappings": c.get("stateMappings") or {}}
                                    for c in columns.data.get("value", [])]})
        nodes = self.client.result("GET", "%s/_apis/wit/classificationnodes" % self.p, {"$depth": "2"})
        meta["classification"] = {}
        for node in (nodes.data.get("value", []) if nodes.ok else []):
            kind = "areas" if node.get("structureType") == "area" else "iterations"
            names = [node.get("name")] + ["%s\\%s" % (node.get("name"), c.get("name")) for c in node.get("children") or []]
            meta["classification"][kind] = names
        who = self.client.result("GET", "_apis/connectionData", api="7.1-preview.1")
        meta["identity"] = _identity(((who.data or {}).get("authenticatedUser") or {}).get("properties", {}).get(
            "Account", {}).get("$value")) if who.ok else None
        if who.ok and not meta["identity"]:
            meta["identity"] = (who.data.get("authenticatedUser") or {}).get("providerDisplayName")
        probe_type = "Task" if "Task" in meta["types"] else (sorted(meta["types"])[0] if meta["types"] else None)
        can_create = "unverified"
        if probe_type:
            probe = self.client.result(
                "POST", "%s/_apis/wit/workitems/$%s" % (self.p, quote(probe_type)), {"validateOnly": "true"},
                [{"op": "add", "path": "/fields/System.Title", "value": "factory capability probe"}],
                "application/json-patch+json")
            can_create = probe.status in (OK, VALIDATION)
        meta["capabilities"] = {
            "issues": bool(meta["types"]), "create": can_create, "edit": can_create, "transition": can_create,
            "comment": can_create, "hierarchy": LINKS["parent"] in meta["link_types"],
            "dependencies": LINKS["blocked_by"] in meta["link_types"],
        }
        return Result(OK, meta)

    def _query(self, where, limit):
        wiql = ("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project AND (%s) "
                "ORDER BY [System.Id] ASC" % where)
        found = self.client.result("POST", "%s/_apis/wit/wiql" % self.p, {"$top": str(limit + 1)}, {"query": wiql})
        if not found.ok:
            return found
        ids = [w["id"] for w in found.data.get("workItems", [])]
        complete = len(ids) <= limit
        items = []
        for start in range(0, len(ids[:limit]), 200):
            batch = self.client.result("POST", "_apis/wit/workitemsbatch", body={
                "ids": ids[start:start + 200], "$expand": "relations", "errorPolicy": "omit"})
            if not batch.ok:
                return batch
            items.extend(self._item(raw) for raw in batch.data.get("value", []) if raw)
        return Result(OK, {"items": items, "complete": complete})

    def search(self, text, include_closed=True, limit=300):
        words = [w.replace("'", "''") for w in re.findall(r"[\w-]{3,}", text or "")][:6]
        clause = " OR ".join("[System.Title] CONTAINS '%s'" % w for w in words) or "[System.Id] > 0"
        if not include_closed:
            clause = "(%s) AND [System.StateCategory] NOT IN ('Completed', 'Removed')" % clause
        return self._query(clause, limit)

    def find_by_correlation(self, correlation_id):
        return self._query("[System.Tags] CONTAINS '%s'" % correlation_id.replace("'", "''"), 50)

    def read(self, item_id):
        result = self.client.result("GET", "_apis/wit/workitems/%s" % item_id, {"$expand": "relations"})
        return Result(OK, self._item(result.data)) if result.ok else result

    def create(self, title, body, type_name=None, labels=None, fields=None):
        if not type_name:
            return Result(VALIDATION, message="Azure work items need a type from the discovered process")
        ops = [{"op": "add", "path": "/fields/System.Title", "value": title},
               {"op": "add", "path": "/fields/System.Description", "value": body}]
        if labels:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(labels)})
        for reference, value in sorted((fields or {}).items()):
            ops.append({"op": "add", "path": "/fields/%s" % reference, "value": value})
        result = self._write("POST", "%s/_apis/wit/workitems/$%s" % (self.p, quote(type_name)), ops, idempotent=False)
        return Result(OK, self._item(result.data)) if result.ok else result

    def _ops(self, expected_revision):
        # The server rejects the whole patch when the revision moved: true optimistic concurrency.
        return [{"op": "test", "path": "/rev", "value": int(expected_revision)}] if expected_revision else []

    def patch(self, item_id, changes, expected_revision=None):
        current = self.read(item_id)
        if not current.ok:
            return current
        if expected_revision is not None and current.data["revision"] != str(expected_revision):
            return Result(CONFLICT, current.data, "the work item changed since it was last read")
        ops = self._ops(current.data["revision"])
        if "title" in changes:
            ops.append({"op": "add", "path": "/fields/System.Title", "value": changes["title"]})
        if "body" in changes:
            ops.append({"op": "add", "path": "/fields/System.Description", "value": changes["body"]})
        if changes.get("labels_add") or changes.get("labels_remove"):
            tags = [t for t in current.data["labels"] if t not in changes.get("labels_remove", [])]
            tags += [t for t in changes.get("labels_add", []) if t not in tags]
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": "; ".join(tags)})
        for reference, value in sorted(changes.get("fields", {}).items()):
            ops.append({"op": "add", "path": "/fields/%s" % reference, "value": value})
        if len(ops) <= 1:
            return current
        result = self._write("PATCH", "_apis/wit/workitems/%s" % item_id, ops)
        return Result(OK, self._item(result.data)) if result.ok else result

    def transition(self, item_id, state, reason=None, expected_revision=None):
        current = self.read(item_id)
        if not current.ok:
            return current
        if expected_revision is not None and current.data["revision"] != str(expected_revision):
            return Result(CONFLICT, current.data, "the work item changed since it was last read")
        if current.data["state"] == state:
            return current
        ops = self._ops(current.data["revision"]) + [{"op": "add", "path": "/fields/System.State", "value": state}]
        result = self._write("PATCH", "_apis/wit/workitems/%s" % item_id, ops)
        return Result(OK, self._item(result.data)) if result.ok else result

    def relate(self, item_id, other_id, kind):
        rel = LINKS.get(kind)
        known = self.metadata.get("link_types")
        if not rel or (known is not None and known and rel not in known):
            return Result(UNSUPPORTED, message="link type for '%s' is not available in this organization" % kind)
        current = self.read(item_id)
        if not current.ok:
            return current
        if [rel, str(other_id)] in current.data["relations"]:
            return Result(OK, {"existing": True})
        if kind == "parent" and current.data["parent"]:
            return Result(VALIDATION, message="work item %s already has parent %s" % (item_id, current.data["parent"]))
        ops = [{"op": "add", "path": "/relations/-",
                "value": {"rel": rel, "url": "%s/_apis/wit/workItems/%s" % (self.org, other_id)}}]
        result = self._write("PATCH", "_apis/wit/workitems/%s" % item_id, ops)
        return Result(OK, {"link": [str(item_id), str(other_id), kind]}) if result.ok else result

    def comment(self, item_id, body, marker):
        path = "%s/_apis/wit/workItems/%s/comments" % (self.p, item_id)
        existing = self.client.result("GET", path, api="7.1-preview.4")
        if not existing.ok:
            return existing
        if any(marker in (c.get("text") or "") for c in existing.data.get("comments", [])):
            return Result(OK, {"created": False})
        text = body if marker in body else "%s<p>[%s]</p>" % (body, marker)
        result = self.client.result("POST", path, body={"text": text}, api="7.1-preview.4", idempotent=False)
        return Result(OK, {"created": True}) if result.ok else result

    def last_close(self, item_id):
        current = self.read(item_id)
        if not current.ok:
            return current
        me = (self.metadata.get("identity") or "").lower()
        actor = current.data.get("changed_by")
        # Azure records PR-completion auto-transitions under the identity that completed the PR.
        return Result(OK, {"actor": actor, "by_automation": bool(me and actor and actor.lower() == me)})


class AzureRepo(RepoAdapter):
    provider = "azure"

    def __init__(self, org_url, project, repo, runner=None):
        self.org = org_url.rstrip("/")
        self.project, self.repo = project, repo
        self.client = AzClient(org_url, runner)
        self.base = "%s/_apis/git/repositories/%s" % (quote(project), quote(repo))
        self.project_id = None

    def discover(self):
        repo = self.client.result("GET", self.base)
        if not repo.ok:
            return repo
        branch = (repo.data.get("defaultBranch") or "").replace("refs/heads/", "")
        self.project_id = (repo.data.get("project") or {}).get("id")
        meta = {"provider": "azure", "repository": self.repo, "repository_id": repo.data.get("id"),
                "default_branch": branch, "required_reviews": 0, "protected": False, "ci": False,
                "auto_close": "pr-completion-option", "notes": [
                    "Completing a PR can transition linked work items; complete with transition-work-items off "
                    "when completion needs deployment or acceptance."]}
        policies = self.client.result("GET", "%s/_apis/policy/configurations" % quote(self.project))
        if policies.ok:
            for policy in policies.data.get("value", []):
                if not policy.get("isEnabled") or not policy.get("isBlocking"):
                    continue
                scopes = (policy.get("settings") or {}).get("scope") or []
                if not any(s.get("repositoryId") in (None, repo.data.get("id")) and
                           (s.get("refName") in (None, "refs/heads/" + branch)) for s in scopes):
                    continue
                meta["protected"] = True
                name = ((policy.get("type") or {}).get("displayName") or "").lower()
                if "reviewer" in name:
                    meta["required_reviews"] = max(meta["required_reviews"],
                                                   int(policy["settings"].get("minimumApproverCount") or 1))
                if "build" in name:
                    meta["ci"] = True
        else:
            meta["protected"] = "unknown"
            meta["notes"].append("Branch policies could not be read: %s" % policies.message)
        who = self.client.result("GET", "_apis/connectionData", api="7.1-preview.1")
        meta["identity"] = ((who.data or {}).get("authenticatedUser") or {}).get("providerDisplayName") if who.ok else None
        return Result(OK, meta)

    def pr_read(self, number):
        result = self.client.result("GET", "%s/pullrequests/%s" % (self.base, number))
        if not result.ok:
            return result
        pr = result.data
        project_id = ((pr.get("repository") or {}).get("project") or {}).get("id") or self.project_id
        state = {"active": "open", "completed": "merged", "abandoned": "closed"}.get(pr.get("status"), "open")
        votes = [r.get("vote", 0) for r in pr.get("reviewers") or []]
        review = "changes_requested" if any(v < 0 for v in votes) else ("approved" if any(v >= 5 for v in votes) else "none")
        ci = "none"
        if project_id:
            evaluations = self.client.result(
                "GET", "%s/_apis/policy/evaluations" % quote(self.project),
                {"artifactId": "vstfs:///CodeReview/CodeReviewId/%s/%s" % (project_id, number)}, api="7.1-preview.1")
            if evaluations.ok:
                blocking = [e for e in evaluations.data.get("value", [])
                            if (e.get("configuration") or {}).get("isBlocking")]
                statuses = {e.get("status") for e in blocking}
                if blocking:
                    ci = "fail" if "rejected" in statuses or "broken" in statuses else (
                        "pending" if statuses & {"queued", "running"} else "pass")
                reviewers = [e for e in blocking if "reviewer" in (
                    ((e.get("configuration") or {}).get("type") or {}).get("displayName") or "").lower()]
                if reviewers and review != "changes_requested":
                    review = "approved" if all(e.get("status") == "approved" for e in reviewers) else "required"
        return Result(OK, {
            "number": str(pr.get("pullRequestId")), "state": state, "draft": bool(pr.get("isDraft")),
            "url": "%s/%s/_git/%s/pullrequest/%s" % (self.org, quote(self.project), quote(self.repo), number),
            "head": (pr.get("lastMergeSourceCommit") or {}).get("commitId"),
            "merge_commit": (pr.get("lastMergeCommit") or {}).get("commitId") if state == "merged" else None,
            "ci": ci, "review": review, "author": _identity(pr.get("createdBy")),
            "base": (pr.get("targetRefName") or "").replace("refs/heads/", ""),
            "closes": [str(w.get("id")) for w in pr.get("workItemRefs") or []]
            if (pr.get("completionOptions") or {}).get("transitionWorkItems") else [],
        })
