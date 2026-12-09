"""In-memory (optionally file-backed) provider for fixtures and tests. Never a production tracker.

It reproduces the behaviours the factory must survive: custom states and transitions, required
fields, pagination, stale revisions, injected failures and writes whose outcome is unknown.
"""
import json
import threading
import time
from pathlib import Path

from .base import (AUTH, CONFLICT, NOT_FOUND, OK, UNKNOWN, UNSUPPORTED, VALIDATION, RepoAdapter, Result,
                   TrackerAdapter)

DEFAULT_METADATA = {
    "provider": "mock",
    "types": {"default": {
        "states": [{"name": "open", "category": "open"}, {"name": "closed", "category": "closed"}],
        "transitions": None, "required_fields": []}},
    "capabilities": {"issues": True, "create": True, "edit": True, "transition": True, "comment": True,
                     "hierarchy": True, "dependencies": True, "close_reasons": ["completed", "not_planned", "duplicate"]},
    "identity": "factory-bot",
}


class MockTracker(TrackerAdapter):
    provider = "mock"

    def __init__(self, path=None, metadata=None):
        self.path = Path(path) if path else None
        self._lock = threading.RLock()
        self.metadata = json.loads(json.dumps(metadata or DEFAULT_METADATA))
        self.failures = []
        self.calls = []
        self.search_complete = True
        self.page_size = 50
        self.create_delay = 0.0
        self.state = {"seq": 0, "rev": 0, "items": {}, "comments": {}, "links": []}
        if self.path and self.path.exists():
            saved = json.loads(self.path.read_text())
            self.state = saved["state"]
            self.metadata = saved.get("metadata", self.metadata)

    # ---------------------------------------------------------------- test controls
    def fail_next(self, op, status, times=1, retry_after=None, after_effect=False, message="injected"):
        self.failures.append({"op": op, "status": status, "times": times, "retry_after": retry_after,
                              "after_effect": after_effect, "message": message})

    def human_edit(self, item_id, **changes):
        """Simulate a person changing the item directly in the tracker."""
        with self._lock:
            item = self.state["items"][str(item_id)]
            item.update(changes)
            if "state" in changes:
                item["closed"] = self._category(item.get("type"), changes["state"]) in ("closed", "completed", "removed")
            item["changed_by"] = "human"
            self._bump(item)

    def count(self, op):
        return len([c for c in self.calls if c[0] == op])

    # ---------------------------------------------------------------- internals
    def _save(self):
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"state": self.state, "metadata": self.metadata}, indent=1))

    def _bump(self, item):
        self.state["rev"] += 1
        item["revision"] = str(self.state["rev"])
        self._save()

    def _type(self, type_name):
        types = self.metadata["types"]
        return types.get(type_name) or types.get("default") or list(types.values())[0]

    def _category(self, type_name, state):
        for entry in self._type(type_name)["states"]:
            if entry["name"] == state:
                return entry["category"]
        return None

    def _enter(self, op, *args):
        """Record the call and return (failure_result, apply_effect_anyway)."""
        self.calls.append((op,) + args)
        for failure in self.failures:
            if failure["op"] in (op, "*") and failure["times"] > 0:
                failure["times"] -= 1
                return Result(failure["status"], message=failure["message"],
                              retry_after=failure["retry_after"]), failure["after_effect"]
        return None, False

    def _view(self, item):
        return dict(item, labels=list(item["labels"]), assignees=list(item["assignees"]))

    # ---------------------------------------------------------------- contract
    def discover(self):
        failure, _ = self._enter("discover")
        if failure:
            return failure
        return Result(OK, json.loads(json.dumps(self.metadata)))

    def search(self, text, include_closed=True, limit=300):
        failure, _ = self._enter("search", text)
        if failure:
            return failure
        words = [w.lower() for w in (text or "").split() if len(w) > 2]
        with self._lock:
            found, pages = [], 0
            items = sorted(self.state["items"].values(), key=lambda i: int(i["id"]))
            for start in range(0, len(items), self.page_size):
                pages += 1
                for item in items[start:start + self.page_size]:
                    if item["closed"] and not include_closed:
                        continue
                    haystack = (item["title"] + " " + item["body"]).lower()
                    if not words or any(w in haystack for w in words):
                        found.append(self._view(item))
            self.calls.append(("search_pages", pages))
        return Result(OK, {"items": found[:limit], "complete": self.search_complete and len(found) <= limit})

    def find_by_correlation(self, correlation_id):
        failure, _ = self._enter("find_by_correlation", correlation_id)
        if failure:
            return failure
        with self._lock:
            found = [self._view(i) for i in self.state["items"].values() if correlation_id in i["body"]]
        return Result(OK, {"items": sorted(found, key=lambda i: int(i["id"])), "complete": self.search_complete})

    def read(self, item_id):
        failure, _ = self._enter("read", str(item_id))
        if failure:
            return failure
        with self._lock:
            item = self.state["items"].get(str(item_id))
            return Result(OK, self._view(item)) if item else Result(NOT_FOUND, message="no item %s" % item_id)

    def create(self, title, body, type_name=None, labels=None, fields=None):
        failure, effect = self._enter("create", title)
        if failure and not effect:
            return failure
        caps = self.metadata["capabilities"]
        if not caps.get("issues", True):
            return Result(UNSUPPORTED, message="work items are disabled for this destination")
        if not caps.get("create", True):
            return Result(AUTH, message="the identity may not create items here")
        missing = [f for f in self._type(type_name).get("required_fields", []) if not (fields or {}).get(f)]
        if missing:
            return Result(VALIDATION, message="missing required fields: %s" % ", ".join(missing))
        if self.create_delay:
            time.sleep(self.create_delay)
        with self._lock:
            self.state["seq"] += 1
            item_id = str(self.state["seq"])
            first = self._type(type_name)["states"][0]
            item = {"id": item_id, "url": "mock://items/%s" % item_id, "title": title, "body": body,
                    "type": type_name, "state": first["name"], "state_category": first["category"],
                    "state_reason": None, "labels": list(labels or []), "assignees": [], "closed": False,
                    "parent": None, "fields": dict(fields or {}), "changed_by": self.metadata["identity"]}
            self.state["items"][item_id] = item
            self._bump(item)
            view = self._view(item)
        return Result(UNKNOWN, message=failure.message) if failure else Result(OK, view)

    def patch(self, item_id, changes, expected_revision=None):
        failure, effect = self._enter("patch", str(item_id))
        if failure and not effect:
            return failure
        with self._lock:
            item = self.state["items"].get(str(item_id))
            if not item:
                return Result(NOT_FOUND, message="no item %s" % item_id)
            if expected_revision is not None and item["revision"] != str(expected_revision):
                return Result(CONFLICT, self._view(item), "revision changed")
            for key in ("title", "body"):
                if key in changes:
                    item[key] = changes[key]
            for label in changes.get("labels_add", []):
                if label not in item["labels"]:
                    item["labels"].append(label)
            item["labels"] = [l for l in item["labels"] if l not in changes.get("labels_remove", [])]
            item["fields"].update(changes.get("fields", {}))
            item["changed_by"] = self.metadata["identity"]
            self._bump(item)
            view = self._view(item)
        return Result(UNKNOWN, message=failure.message) if failure else Result(OK, view)

    def transition(self, item_id, state, reason=None, expected_revision=None):
        failure, effect = self._enter("transition", str(item_id), state)
        if failure and not effect:
            return failure
        with self._lock:
            item = self.state["items"].get(str(item_id))
            if not item:
                return Result(NOT_FOUND, message="no item %s" % item_id)
            if expected_revision is not None and item["revision"] != str(expected_revision):
                return Result(CONFLICT, self._view(item), "revision changed")
            category = self._category(item.get("type"), state)
            if category is None:
                return Result(VALIDATION, message="state '%s' does not exist" % state)
            allowed = self._type(item.get("type")).get("transitions")
            if allowed is not None and state != item["state"] and state not in allowed.get(item["state"], []):
                return Result(VALIDATION, message="transition %s -> %s is not permitted" % (item["state"], state))
            item.update(state=state, state_category=category, state_reason=reason,
                        closed=category in ("closed", "completed", "removed"), changed_by=self.metadata["identity"])
            self._bump(item)
            view = self._view(item)
        return Result(UNKNOWN, message=failure.message) if failure else Result(OK, view)

    def relate(self, item_id, other_id, kind):
        failure, effect = self._enter("relate", str(item_id), str(other_id), kind)
        if failure and not effect:
            return failure
        caps = self.metadata["capabilities"]
        if kind == "parent" and not caps.get("hierarchy", True):
            return Result(UNSUPPORTED, message="hierarchy is not supported")
        if kind == "blocked_by" and not caps.get("dependencies", True):
            return Result(UNSUPPORTED, message="dependencies are not supported")
        with self._lock:
            items = self.state["items"]
            if str(item_id) not in items or str(other_id) not in items:
                return Result(NOT_FOUND, message="link target missing")
            link = [str(item_id), str(other_id), kind]
            if kind == "parent":
                current = items[str(item_id)].get("parent")
                if current and current != str(other_id):
                    return Result(VALIDATION, message="item already has parent %s" % current)
                items[str(item_id)]["parent"] = str(other_id)
            if link not in self.state["links"]:
                self.state["links"].append(link)
            self._save()
        return Result(UNKNOWN, message=failure.message) if failure else Result(OK, {"link": link})

    def comment(self, item_id, body, marker):
        failure, effect = self._enter("comment", str(item_id), marker)
        if failure and not effect:
            return failure
        with self._lock:
            if str(item_id) not in self.state["items"]:
                return Result(NOT_FOUND, message="no item %s" % item_id)
            comments = self.state["comments"].setdefault(str(item_id), [])
            if not any(marker in c for c in comments):
                comments.append(body if marker in body else "%s\n%s" % (body, marker))
                self._save()
                created = True
            else:
                created = False
        return Result(UNKNOWN, message=failure.message) if failure else Result(OK, {"created": created})

    def last_close(self, item_id):
        with self._lock:
            item = self.state["items"].get(str(item_id))
        if not item:
            return Result(NOT_FOUND)
        return Result(OK, {"actor": item.get("changed_by"), "by_automation": item.get("changed_by") == "automation"})


class MockRepo(RepoAdapter):
    provider = "mock"

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.prs = {}
        self.metadata = {"provider": "mock", "default_branch": "main", "ci": True, "required_reviews": 0,
                         "protected": True, "auto_close": "closing-keywords", "identity": "factory-bot"}
        self.failures = []
        if self.path and self.path.exists():
            saved = json.loads(self.path.read_text())
            self.prs, self.metadata = saved["prs"], saved["metadata"]

    def set_pr(self, number, **fields):
        pr = self.prs.setdefault(str(number), {
            "number": str(number), "url": "mock://prs/%s" % number, "state": "open", "draft": False, "head": None,
            "merge_commit": None, "ci": "none", "review": "none", "author": "factory-bot", "closes": []})
        pr.update(fields)
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps({"prs": self.prs, "metadata": self.metadata}, indent=1))
        return pr

    def discover(self):
        return Result(OK, dict(self.metadata))

    def pr_read(self, number):
        if self.failures:
            return self.failures.pop(0)
        pr = self.prs.get(str(number))
        return Result(OK, dict(pr)) if pr else Result(NOT_FOUND, message="no PR %s" % number)
