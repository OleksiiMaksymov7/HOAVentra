"""Shared fixtures for the factory validation suite.

Everything runs in temporary directories against in-memory provider fakes. Nothing here can
reach a real tracker: the fakes replace the `gh` and `az` processes at the command boundary,
so adapter code (argument building, parsing, error mapping) is exercised for real.
"""
import datetime
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

sys.dont_write_bytecode = True
PACKAGE = Path(__file__).resolve().parents[1]
CLAUDE_DIR = PACKAGE.parent
sys.path.insert(0, str(PACKAGE / "lib"))

from factorylib import install, lifecycle, policy as policy_mod, sync, util  # noqa: E402
from factorylib.adapters.mock import MockRepo, MockTracker  # noqa: E402
from factorylib.core import Factory  # noqa: E402
from factorylib.items import TEST_LEVELS  # noqa: E402
from factorylib.project import Project  # noqa: E402

CLI = str(PACKAGE / "bin" / "factory")


def git(root, *args):
    proc = subprocess.run(["git", "-C", str(root)] + list(args), capture_output=True, text=True)
    if proc.returncode != 0:
        raise AssertionError("git %s failed: %s" % (" ".join(args), proc.stderr))
    return proc.stdout.strip()


def cli(root, *args, **kwargs):
    """Run the real CLI in a subprocess. Returns (exit_code, parsed_json)."""
    env = dict(os.environ, FACTORY_PROJECT_ROOT=str(root))
    env.pop("CLAUDE_PROJECT_DIR", None)
    proc = subprocess.run([sys.executable, kwargs.get("cli", CLI)] + list(args), capture_output=True, text=True, env=env)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except ValueError:
        return proc.returncode, {"raw": proc.stdout, "stderr": proc.stderr}


class Clock(object):
    def __init__(self):
        self.now = datetime.datetime(2026, 1, 1, 12, 0, 0, tzinfo=datetime.timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += datetime.timedelta(seconds=seconds)


class FactoryCase(unittest.TestCase):
    """Base class: a temp git project with the factory installed and an approved policy."""
    MODE = "autonomous-development"
    GIT = True

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="factory-test-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.clock = Clock()
        util.set_clock(self.clock)
        self.addCleanup(util.set_clock, None)
        util.RECOVERIES[:] = []
        self.root = self.tmp / "project"
        self.root.mkdir()
        if self.GIT:
            git(self.root, "init", "-q", "-b", "main")
            git(self.root, "config", "user.email", "dev@example.com")
            git(self.root, "config", "user.name", "Dev")
            (self.root / "README.md").write_text("# fixture\n")
            git(self.root, "add", "-A")
            git(self.root, "commit", "-q", "-m", "initial")
        self.project = Project(self.root)
        install.install(self.project)
        self.tracker = MockTracker()
        self.repo = MockRepo()
        self.f = self.factory()
        policy_mod.set_mode(self.f.policy, self.MODE, "owner")
        self.f.save_policy()

    def factory(self, tracker=None, repo=None, project=None):
        return Factory(project or Project(self.root),
                       adapters={"tracker": tracker or self.tracker, "repo": repo or self.repo},
                       rng=random.Random(7))

    def bind(self, tracker_provider="mock", repo_provider="mock", ci=True, required_reviews=0):
        bindings = self.f.bindings
        bindings["tracker"] = {"provider": tracker_provider, "bound_by": "owner"}
        bindings["repo"] = {"provider": repo_provider, "bound_by": "owner", "default_branch": "main", "ci": ci,
                            "required_reviews": required_reviews}
        self.project.save("bindings", bindings)
        if tracker_provider:
            self.approve_mapping()

    def approve_mapping(self, f=None):
        from factorylib import mapping
        f = f or self.f
        mappings = f.mappings
        mappings["tracker"] = mapping.approve(mapping.propose(f.tracker_metadata(refresh=True)), "owner", True)
        f.project.save("mappings", mappings)

    # ------------------------------------------------------------ item helpers
    def new_item(self, title="Export orders as CSV", item_type="feature", acs=("User downloads a CSV of orders",), f=None):
        f = f or self.f
        item = f.items.create(item_type, title, {
            "problem": "Managers need order data in spreadsheets.", "scope": ["CSV export of the order list"],
            "non_goals": ["Excel format"], "actors": ["Manager"], "test_plan": "Unit and API tests.",
            "definition_of_done": "All acceptance criteria pass and the change is merged.",
            "dependencies_reviewed": True})
        for text in acs:
            f.items.add_ac(item["key"], text)
        return item["key"]

    def approve(self, key, kind="baseline", by="owner", f=None, **kwargs):
        f = f or self.f
        return f.approvals.record(kind, f.items.get(key), by, **kwargs)

    def commit(self, name="change.txt", text="x"):
        (self.root / name).write_text(text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "change %s" % name)
        return git(self.root, "rev-parse", "HEAD")

    def matrix(self, key, levels=("unit",), f=None):
        f = f or self.f
        matrix = {level: {"applicable": level in levels, "reason": "" if level in levels else "not relevant to this change"}
                  for level in TEST_LEVELS}
        f.items.update(key, {"test_matrix": matrix})

    def pass_tests(self, key, levels=("unit",), f=None):
        f = f or self.f
        item = f.items.get(key)
        acs = [ac["id"] for ac in item["acceptance_criteria"]]
        for level in levels:
            f.evidence.add(item, "test", "pass", level=level, ac_ids=acs, command="python -m unittest")

    def to_ready(self, key, f=None):
        f = f or self.f
        self.approve(key, f=f)
        if f.tracker_bound():
            outcome = sync.ensure(f, key)
            self.assertIn(outcome["status"], ("created", "linked"), outcome)
        lifecycle.transition(f, key, "ready")

    def to_review(self, key, branch="feature/x", f=None):
        """Drive an item from proposed to review with real git facts and passing evidence."""
        f = f or self.f
        self.to_ready(key, f)
        base = git(self.root, "rev-parse", "HEAD")
        if self.GIT and branch not in git(self.root, "branch", "--list", branch):
            git(self.root, "checkout", "-q", "-b", branch)
        item = f.items.get(key)
        item["branches"].append(branch)
        item["base_commit"] = base
        item["implementer"] = "factory-backend"
        f.items.save(item)
        lifecycle.transition(f, key, "in_progress")
        head = self.commit("%s.txt" % key)
        lifecycle.set_head(f, key, head)
        lifecycle.transition(f, key, "validation")
        self.matrix(key, f=f)
        self.pass_tests(key, f=f)
        lifecycle.transition(f, key, "review")
        return head

    def review_pass(self, key, f=None):
        f = f or self.f
        f.evidence.add(f.items.get(key), "review", "pass", actor="factory-reviewer", independent=True,
                       summary="no blocking findings")

    def to_ready_to_merge(self, key, pr="1", f=None):
        """Review -> PR -> CI -> human acceptance -> ready_to_merge."""
        f = f or self.f
        head = self.to_review(key, f=f)
        self.review_pass(key, f=f)
        item = f.items.get(key)
        item["prs"].append({"number": pr, "acs": []})
        f.items.save(item)
        self.repo.set_pr(pr, head=head, ci="pass", state="open")
        sync.pr_sync(f, key)
        lifecycle.transition(f, key, "awaiting_approval")
        self.approve(key, "acceptance", f=f)
        lifecycle.transition(f, key, "ready_to_merge")
        return head

    def to_merged(self, key, pr="1", f=None):
        f = f or self.f
        head = self.to_ready_to_merge(key, pr, f)
        self.repo.set_pr(pr, state="merged", merge_commit="m" * 40)
        sync.pr_sync(f, key)
        lifecycle.transition(f, key, "merged")
        return head

    def flush(self, rounds=4, f=None):
        f = f or self.f
        last = None
        for _ in range(rounds):
            last = sync.flush(f)
            if not f.outbox.pending():
                break
        return last

    def assertGate(self, key, target, fragment, f=None):
        f = f or self.f
        with self.assertRaises(lifecycle.GateError) as caught:
            lifecycle.transition(f, key, target)
        self.assertIn(fragment, " | ".join(caught.exception.details["unmet"]))


# ---------------------------------------------------------------------- fake GitHub (gh api -i)
class FakeGitHub(object):
    def __init__(self, owner="acme", repo="shop"):
        self.owner, self.repo = owner, repo
        self.base = "repos/%s/%s" % (owner, repo)
        self.repo_data = {"html_url": "https://github.example/%s/%s" % (owner, repo), "default_branch": "main",
                          "has_issues": True, "archived": False, "permissions": {"push": True, "triage": True}}
        self.issues, self.comments, self.events, self.prs = {}, {}, {}, {}
        self.seq = 0
        self.clock = 0
        self.calls = []
        self.failures = []      # [(method, path_regex, status, headers, body, times, apply_effect)]
        self.search_lag = False  # the search index does not see fresh issues
        self.projects_error = None
        self.native_links = True
        self.protection = None
        self.workflows = 1
        self.login = "factory-bot"
        self.authenticated = True
        self.sub_issues, self.blocked_by = [], []

    def fail(self, method, path_regex, status, times=1, headers=None, body=None, effect=False):
        self.failures.append([method, re.compile(path_regex), status, headers or {}, body or {"message": "injected"},
                              times, effect])

    def add_issue(self, title, body="", state="open", **extra):
        self.seq += 1
        self.clock += 1
        issue = {"number": self.seq, "id": 1000 + self.seq, "node_id": "I_%d" % self.seq, "title": title,
                 "body": body, "state": state, "state_reason": None, "labels": [], "assignees": [],
                 "html_url": "https://github.example/%s/%s/issues/%d" % (self.owner, self.repo, self.seq),
                 "updated_at": "rev-%d" % self.clock}
        issue.update(extra)
        self.issues[self.seq] = issue
        return issue

    def touch(self, number, **changes):
        self.clock += 1
        self.issues[number].update(changes)
        self.issues[number]["updated_at"] = "rev-%d" % self.clock

    def run(self, args, input_text=None, timeout=60):
        if args[0] != "gh":
            return -1, "", "unexpected command"
        if not self.authenticated:
            return 1, "", "To get started with GitHub CLI, please run:  gh auth login"
        method, path = args[args.index("--method") + 1], args[args.index("--method") + 2]
        params = {}
        for index, token in enumerate(args):
            if token == "-f":
                key, value = args[index + 1].split("=", 1)
                params[key] = value
        body = json.loads(input_text) if input_text else None
        self.calls.append((method, path, params, body))
        effect_after = None
        for failure in self.failures:
            if failure[5] > 0 and failure[0] in (method, "*") and failure[1].search(path):
                failure[5] -= 1
                if failure[6]:
                    effect_after = failure
                    break
                return self._respond(failure[2], failure[4], failure[3])
        status, data = self._route(method, path, params, body)
        if effect_after is not None:
            if effect_after[2] == 0:
                return None, "", "timeout"
            return self._respond(effect_after[2], effect_after[4], effect_after[3])
        return self._respond(status, data)

    def _respond(self, status, data, headers=None):
        if status == 0:
            return None, "", "timeout"
        head = "HTTP/2.0 %d X\r\n" % status + "".join("%s: %s\r\n" % kv for kv in (headers or {}).items())
        return (0 if status < 400 else 1), head + "\r\n" + json.dumps(data), ""

    def _page(self, items, params):
        size, page = int(params.get("per_page", 30)), int(params.get("page", 1))
        return items[(page - 1) * size: page * size]

    def _route(self, method, path, params, body):
        if path == "user":
            return 200, {"login": self.login}
        if path == "graphql":
            return self._graphql(body)
        if path == "search/issues":
            query = params.get("q", "")
            quoted = re.search(r'"([^"]+)" in:body', query)
            pool = sorted(self.issues.values(), key=lambda i: i["number"])
            if quoted:
                found = [] if self.search_lag else [i for i in pool if quoted.group(1) in i["body"]]
            else:
                words = [w.lower() for w in query.split() if ":" not in w]
                found = [i for i in pool if any(w in i["title"].lower() for w in words)]
            return 200, {"total_count": len(found), "incomplete_results": False, "items": self._page(found, params)}
        if path.startswith("orgs/") and path.endswith("/issue-types"):
            return 404, {"message": "Not Found"}
        if not path.startswith(self.base):
            return 404, {"message": "Not Found"}
        rest = path[len(self.base):].strip("/")
        if rest == "":
            return 200, self.repo_data
        if rest == "labels":
            return 200, self._page([{"name": "bug"}, {"name": "enhancement"}], params)
        if rest == "milestones":
            return 200, []
        if rest.startswith("contents/"):
            return 404, {"message": "Not Found"}
        if rest == "actions/workflows":
            return 200, {"total_count": self.workflows}
        if rest.startswith("branches/"):
            return (200, self.protection) if self.protection else (404, {"message": "Branch not protected"})
        if rest == "issues" and method == "GET":
            pool = sorted(self.issues.values(), key=lambda i: -i["number"])
            return 200, self._page(pool, params)
        if rest == "issues" and method == "POST":
            if not self.repo_data["has_issues"]:
                return 410, {"message": "Issues are disabled for this repo"}
            if not body.get("title"):
                return 422, {"message": "Validation Failed"}
            issue = self.add_issue(body["title"], body.get("body", ""))
            issue["labels"] = [{"name": l} for l in body.get("labels", [])]
            return 201, issue
        match = re.match(r"issues/(\d+)(?:/(.*))?$", rest)
        if not match or int(match.group(1)) not in self.issues:
            return 404, {"message": "Not Found"}
        number, tail = int(match.group(1)), match.group(2)
        issue = self.issues[number]
        if tail is None:
            if method == "PATCH":
                if not self.repo_data["permissions"].get("triage"):
                    return 403, {"message": "Must have triage access"}
                changes = dict(body)
                if changes.get("state") == "closed" and issue["state"] != "closed":
                    self.events.setdefault(number, []).append({"event": "closed", "actor": {"login": self.login},
                                                               "commit_id": None})
                self.touch(number, **changes)
            return 200, issue
        if tail == "comments":
            if method == "POST":
                self.comments.setdefault(number, []).append({"body": body["body"]})
                return 201, {"id": len(self.comments[number])}
            return 200, self._page(self.comments.get(number, []), params)
        if tail == "events":
            return 200, self._page(self.events.get(number, []), params)
        if tail == "labels" and method == "POST":
            for label in body["labels"]:
                if {"name": label} not in issue["labels"]:
                    issue["labels"].append({"name": label})
            self.touch(number)
            return 200, issue["labels"]
        if tail in ("sub_issues", "dependencies/blocked_by"):
            if not self.native_links:
                return 404, {"message": "Not Found"}
            (self.sub_issues if tail == "sub_issues" else self.blocked_by).append((number, body))
            return 201, {}
        return 404, {"message": "Not Found"}

    def _graphql(self, body):
        query = body["query"]
        if "projectsV2" in query:
            if self.projects_error:
                return 200, {"errors": [{"type": "INSUFFICIENT_SCOPES", "message": self.projects_error}]}
            return 200, {"data": {"repository": {"projectsV2": {"nodes": [{
                "id": "PVT_1", "number": 1, "title": "Delivery", "fields": {"nodes": [
                    {"id": "F1", "name": "Status", "options": [{"id": "o1", "name": "Todo"},
                                                               {"id": "o2", "name": "In Progress"},
                                                               {"id": "o3", "name": "Done"}]}, None]}}]}}}}
        if "pullRequest" in query:
            pr = self.prs.get(int(body["variables"]["n"]))
            if not pr:
                return 200, {"data": {"repository": {"pullRequest": None}}}
            return 200, {"data": {"repository": {"pullRequest": pr}}}
        if "addProjectV2ItemById" in query:
            return 200, {"data": {"addProjectV2ItemById": {"item": {"id": "PVTI_1"}}}}
        if "updateProjectV2ItemFieldValue" in query:
            self.project_status = body["variables"]["o"]
            return 200, {"data": {"updateProjectV2ItemFieldValue": {"projectV2Item": {"id": "PVTI_1"}}}}
        return 200, {"data": {}}


# ---------------------------------------------------------------------- fake Azure DevOps (az rest)
SCRUM_LIKE = {
    "Product Backlog Item": {
        "states": [("New", "Proposed"), ("Approved", "Proposed"), ("Committed", "InProgress"),
                   ("In Review", "InProgress"), ("Done", "Completed"), ("Removed", "Removed")],
        "transitions": {"New": ["Approved", "Removed"], "Approved": ["Committed", "New", "Removed"],
                        "Committed": ["In Review", "Approved", "Removed"], "In Review": ["Done", "Committed"],
                        "Done": ["Committed"], "Removed": ["New"]},
        "required": ["Custom.BusinessUnit"]},
    "Task": {"states": [("To Do", "Proposed"), ("In Progress", "InProgress"), ("Done", "Completed"),
                        ("Removed", "Removed")], "transitions": None, "required": []},
    "Bug": {"states": [("New", "Proposed"), ("Committed", "InProgress"), ("Done", "Completed"),
                       ("Removed", "Removed")], "transitions": None, "required": []},
    "Epic": {"states": [("New", "Proposed"), ("In Progress", "InProgress"), ("Done", "Completed"),
                        ("Removed", "Removed")], "transitions": None, "required": []},
    "Feature": {"states": [("New", "Proposed"), ("In Progress", "InProgress"), ("Done", "Completed"),
                           ("Removed", "Removed")], "transitions": None, "required": []},
}


class FakeAzure(object):
    def __init__(self, org="https://dev.azure.example/contoso", project="Shop", process=None):
        self.org, self.project = org, project
        self.process = json.loads(json.dumps(process or SCRUM_LIKE))
        self.items, self.comments, self.prs = {}, {}, {}
        self.seq = 0
        self.calls, self.failures = [], []
        self.login = "factory@contoso.example"
        self.can_write = True
        self.evaluations = []

    def fail(self, method, url_regex, message, times=1, effect=False):
        self.failures.append([method, re.compile(url_regex), message, times, effect])

    def add_item(self, title, type_name="Task", description="", tags="", state=None):
        self.seq += 1
        first = self.process[type_name]["states"][0][0]
        self.items[self.seq] = {"id": self.seq, "rev": 1, "relations": [], "fields": {
            "System.Title": title, "System.Description": description, "System.State": state or first,
            "System.WorkItemType": type_name, "System.Tags": tags, "System.ChangedBy": {"uniqueName": self.login}}}
        return self.items[self.seq]

    def human_edit(self, number, **fields):
        item = self.items[number]
        item["fields"].update(fields)
        item["fields"]["System.ChangedBy"] = {"uniqueName": "person@contoso.example"}
        item["rev"] += 1

    def run(self, args, input_text=None, timeout=60):
        if args[:2] != ["az", "rest"]:
            return -1, "", "unexpected command"
        method = args[args.index("--method") + 1].upper()
        url = urlparse(args[args.index("--url") + 1])
        body = json.loads(args[args.index("--body") + 1]) if "--body" in args else None
        path, query = unquote(url.path), {k: v[0] for k, v in parse_qs(url.query).items()}
        self.calls.append((method, path, query, body))
        pending = None
        for failure in self.failures:
            if failure[3] > 0 and failure[0] in (method, "*") and failure[1].search(path):
                failure[3] -= 1
                if failure[4]:
                    pending = failure
                    break
                return self._error(failure[2])
        result = self._route(method, path, query, body)
        if pending is not None:
            return self._error(pending[2])
        if isinstance(result, str):
            return self._error(result)
        return 0, json.dumps(result), ""

    @staticmethod
    def _error(message):
        if message == "timeout":
            return None, "", "timeout"
        return 1, "", message

    def _type_payload(self, name):
        spec = self.process[name]
        return {"name": name, "referenceName": "Custom." + name.replace(" ", ""), "isDisabled": False,
                "states": [{"name": s, "category": c} for s, c in spec["states"]],
                "transitions": {k: [{"to": t} for t in v] for k, v in (spec["transitions"] or {}).items()},
                "fields": [{"referenceName": "System.Title", "alwaysRequired": True}] +
                          [{"referenceName": r, "alwaysRequired": True} for r in spec["required"]]}

    def _apply(self, item, ops, create=False):
        spec = self.process[item["fields"]["System.WorkItemType"]]
        for op in ops:
            if op["op"] == "test" and op["path"] == "/rev" and op["value"] != item["rev"]:
                return "Conflict({\"message\":\"TF26071: This work item has been changed by someone else\"})"
        for op in ops:
            if op["op"] != "add":
                continue
            if op["path"] == "/relations/-":
                rel = op["value"]
                if rel["rel"] == "System.LinkTypes.Hierarchy-Reverse" and any(
                        r["rel"] == rel["rel"] for r in item["relations"]):
                    return "Bad Request({\"message\":\"TF201036: You cannot add a second parent link\"})"
                item["relations"].append(rel)
                continue
            field = op["path"].replace("/fields/", "")
            if field == "System.State" and not create:
                names = [s for s, _ in spec["states"]]
                current = item["fields"]["System.State"]
                if op["value"] not in names:
                    return "Bad Request({\"message\":\"TF401347: Invalid field status 'InvalidState' for field 'System.State'\"})"
                allowed = spec["transitions"]
                if allowed and op["value"] != current and op["value"] not in allowed.get(current, []):
                    return "Bad Request({\"message\":\"TF401320: Rule Error: transition not permitted\"})"
            item["fields"][field] = op["value"]
        missing = [r for r in spec["required"] if not item["fields"].get(r)]
        if missing:
            return "Bad Request({\"message\":\"TF401320: Rule Error for field %s. Error code: Required\"})" % missing[0]
        item["fields"]["System.ChangedBy"] = {"uniqueName": self.login}
        return None

    def _route(self, method, path, query, body):
        project = "/" + self.project
        if path.endswith("/_apis/projects/" + self.project):
            return {"id": "proj-1", "name": self.project, "capabilities": {"processTemplate": {"templateName": "Custom Scrum"}}}
        if path.endswith(project + "/_apis/wit/workitemtypes"):
            return {"value": [self._type_payload(n) for n in self.process]}
        if path.endswith("/_apis/wit/workitemrelationtypes"):
            return {"value": [{"referenceName": r, "attributes": {"enabled": True}} for r in (
                "System.LinkTypes.Hierarchy-Reverse", "System.LinkTypes.Hierarchy-Forward",
                "System.LinkTypes.Dependency-Reverse", "System.LinkTypes.Related", "System.LinkTypes.Duplicate-Reverse")]}
        if path.endswith("/teams"):
            return {"value": [{"name": "Shop Team"}]}
        if path.endswith("/_apis/work/boards"):
            return {"value": [{"name": "Backlog items"}]}
        if "/_apis/work/boards/" in path and path.endswith("/columns"):
            return {"value": [{"name": "New", "stateMappings": {"Product Backlog Item": "New"}},
                              {"name": "Doing", "stateMappings": {"Product Backlog Item": "Committed"}},
                              {"name": "Verify", "stateMappings": {"Product Backlog Item": "Committed"}},
                              {"name": "Done", "stateMappings": {"Product Backlog Item": "Done"}}]}
        if path.endswith("/classificationnodes"):
            return {"value": [{"structureType": "area", "name": "Shop", "children": [{"name": "Web"}]},
                              {"structureType": "iteration", "name": "Shop", "children": [{"name": "Sprint 1"}]}]}
        if path.endswith("/_apis/connectionData"):
            return {"authenticatedUser": {"providerDisplayName": self.login,
                                          "properties": {"Account": {"$value": self.login}}}}
        match = re.search(r"/_apis/wit/workitems/\$(.+)$", path)
        if match and method == "POST":
            if not self.can_write:
                return "Forbidden({\"message\":\"TF401027: You need the Generic Write permission\"})"
            type_name = match.group(1)
            if type_name not in self.process:
                return "Not Found({\"message\":\"work item type does not exist\"})"
            draft = {"id": self.seq + 1, "rev": 1, "relations": [], "fields": {
                "System.WorkItemType": type_name, "System.State": self.process[type_name]["states"][0][0],
                "System.Tags": "", "System.Description": ""}}
            error = self._apply(draft, body, create=True)
            if error:
                return error
            if query.get("validateOnly") == "true":
                return draft
            self.seq += 1
            self.items[self.seq] = draft
            return draft
        if path.endswith("/_apis/wit/wiql"):
            wiql = body["query"]
            tag = re.search(r"\[System\.Tags\] CONTAINS '([^']+)'", wiql)
            words = re.findall(r"\[System\.Title\] CONTAINS '([^']+)'", wiql)
            found = []
            for number, item in sorted(self.items.items()):
                fields = item["fields"]
                if tag and tag.group(1) in fields.get("System.Tags", ""):
                    found.append(number)
                elif words and any(w.lower() in fields["System.Title"].lower() for w in words):
                    found.append(number)
            return {"workItems": [{"id": n} for n in found[:int(query.get("$top", 200))]]}
        if path.endswith("/_apis/wit/workitemsbatch"):
            return {"value": [self.items[n] for n in body["ids"] if n in self.items]}
        match = re.search(r"/_apis/wit/work[Ii]tems/(\d+)/comments$", path)
        if match:
            number = int(match.group(1))
            if method == "POST":
                self.comments.setdefault(number, []).append({"text": body["text"]})
                return {"id": len(self.comments[number])}
            return {"comments": self.comments.get(number, [])}
        match = re.search(r"/_apis/wit/workitems/(\d+)$", path)
        if match:
            item = self.items.get(int(match.group(1)))
            if not item:
                return "Not Found({\"message\":\"TF401232: Work item does not exist\"})"
            if method == "PATCH":
                if not self.can_write:
                    return "Forbidden({\"message\":\"TF401027: permission\"})"
                error = self._apply(item, body)
                if error:
                    return error
                item["rev"] += 1
            return item
        if re.search(r"/_apis/git/repositories/[^/]+$", path):
            return {"id": "repo-1", "defaultBranch": "refs/heads/main", "project": {"id": "proj-1"}}
        if path.endswith("/_apis/policy/configurations"):
            return {"value": [
                {"isEnabled": True, "isBlocking": True, "type": {"displayName": "Minimum number of reviewers"},
                 "settings": {"minimumApproverCount": 2, "scope": [{"repositoryId": "repo-1", "refName": "refs/heads/main"}]}},
                {"isEnabled": True, "isBlocking": True, "type": {"displayName": "Build"},
                 "settings": {"scope": [{"repositoryId": "repo-1", "refName": "refs/heads/main"}]}}]}
        match = re.search(r"/pullrequests/(\d+)$", path)
        if match:
            pr = self.prs.get(int(match.group(1)))
            return pr if pr else "Not Found({\"message\":\"TF401180: The requested pull request was not found\"})"
        if path.endswith("/_apis/policy/evaluations"):
            return {"value": self.evaluations}
        return "Not Found({\"message\":\"no route for %s\"})" % path


class Runners(object):
    """Dispatch to the right provider fake by command name, for mixed repository/tracker bindings."""

    def __init__(self, gh=None, az=None):
        self.gh, self.az = gh, az

    def run(self, args, input_text=None, timeout=60):
        target = self.gh if args[0] == "gh" else self.az
        if target is None:
            return -1, "", "command not found: %s" % args[0]
        return target.run(args, input_text, timeout)
