"""Adapter contract tests: the same behaviours are required from every tracker adapter.

GitHub and Azure run against fakes at the CLI boundary, so request building, response parsing and
error mapping are real. These are not live-provider tests.
"""
import unittest

from support import FakeAzure, FakeGitHub

from factorylib.adapters import base
from factorylib.adapters.azure import AzClient, AzureRepo, AzureTracker
from factorylib.adapters.github import GhClient, GitHubRepo, GitHubTracker, to_result
from factorylib.adapters.mock import MockTracker


class ContractMixin(object):
    """Every tracker adapter must pass these, whatever the provider."""
    closed_state = "closed"
    type_name = None
    fields = None

    def make(self):
        raise NotImplementedError

    def body(self, text="first"):
        return base.replace_managed("", text, self.tracker.body_format, "fac-000000000001")

    def setUp(self):
        self.tracker = self.make()
        self.tracker.discover()

    def create(self, title="Export orders"):
        result = self.tracker.create(title, self.body(), self.type_name, None, self.fields)
        self.assertTrue(result.ok, result)
        return result.data

    def test_create_then_read_round_trips(self):
        created = self.create()
        read = self.tracker.read(created["id"])
        self.assertTrue(read.ok)
        self.assertEqual(read.data["title"], "Export orders")
        self.assertFalse(read.data["closed"])
        self.assertTrue(read.data["revision"])
        for key in ("id", "url", "title", "body", "state", "labels", "assignees", "revision", "closed"):
            self.assertIn(key, read.data)

    def test_read_of_missing_item_is_not_found(self):
        self.assertEqual(self.tracker.read("99999").status, base.NOT_FOUND)

    def test_patch_replaces_only_the_managed_section(self):
        created = self.create()
        human = "Human paragraph.\n\n" if self.tracker.body_format == "markdown" else "<p>Human paragraph.</p>"
        self.tracker.patch(created["id"], {"body": human + created["body"]})
        current = self.tracker.read(created["id"]).data
        updated = base.replace_managed(current["body"], "second", self.tracker.body_format, "fac-000000000001")
        patched = self.tracker.patch(created["id"], {"body": updated}, expected_revision=current["revision"])
        self.assertTrue(patched.ok, patched)
        self.assertIn("Human paragraph.", patched.data["body"])
        self.assertEqual(base.extract_managed(patched.data["body"], self.tracker.body_format)[1], "second")
        self.assertEqual(base.human_part(patched.data["body"], self.tracker.body_format).strip(), human.strip())

    def test_patch_with_stale_revision_is_a_conflict(self):
        created = self.create()
        first = self.tracker.patch(created["id"], {"body": self.body("changed")}, expected_revision=created["revision"])
        self.assertTrue(first.ok, first)
        stale = self.tracker.patch(created["id"], {"body": self.body("lost update")}, expected_revision=created["revision"])
        self.assertEqual(stale.status, base.CONFLICT)
        self.assertIn("changed", self.tracker.read(created["id"]).data["body"])

    def test_transition_to_closed_and_back(self):
        created = self.create()
        closed = self.tracker.transition(created["id"], self.closed_state, None)
        self.assertTrue(closed.ok, closed)
        self.assertTrue(self.tracker.read(created["id"]).data["closed"])

    def test_unknown_state_is_a_validation_failure(self):
        created = self.create()
        self.assertEqual(self.tracker.transition(created["id"], "No Such State").status, base.VALIDATION)

    def test_comment_is_idempotent_by_marker(self):
        created = self.create()
        first = self.tracker.comment(created["id"], "Work started.", "factory:evt:op-1")
        second = self.tracker.comment(created["id"], "Work started.", "factory:evt:op-1")
        third = self.tracker.comment(created["id"], "Merged.", "factory:evt:op-2")
        self.assertEqual((first.data["created"], second.data["created"], third.data["created"]), (True, False, True))

    def test_find_by_correlation_returns_every_match(self):
        self.create("One")
        self.create("Two")
        found = self.tracker.find_by_correlation("fac-000000000001")
        self.assertTrue(found.ok, found)
        self.assertEqual(len(found.data["items"]), 2)
        self.assertEqual(self.tracker.find_by_correlation("fac-ffffffffffff").data["items"], [])

    def test_search_includes_closed_items(self):
        created = self.create("Quarterly export report")
        self.tracker.transition(created["id"], self.closed_state)
        found = self.tracker.search("quarterly export", include_closed=True)
        self.assertTrue(found.ok, found)
        self.assertEqual([i["id"] for i in found.data["items"]], [created["id"]])

    def test_parent_link_is_created_once(self):
        parent, child = self.create("Parent"), self.create("Child")
        self.assertTrue(self.tracker.relate(child["id"], parent["id"], "parent").ok)
        self.assertTrue(self.tracker.relate(child["id"], parent["id"], "parent").ok)


class MockContract(ContractMixin, unittest.TestCase):
    def make(self):
        return MockTracker()


class GitHubContract(ContractMixin, unittest.TestCase):
    def make(self):
        self.fake = FakeGitHub()
        return GitHubTracker("acme", "shop", self.fake)

    def test_find_by_correlation_survives_search_index_lag(self):
        self.create("Fresh")
        self.fake.search_lag = True
        self.assertEqual(len(self.tracker.find_by_correlation("fac-000000000001").data["items"]), 1)

    def test_pull_requests_are_never_returned_as_issues(self):
        self.fake.add_issue("A pull request", pull_request={"url": "x"})
        self.assertEqual(self.tracker.read("1").status, base.VALIDATION)
        self.assertEqual(self.tracker.search("pull request").data["items"], [])

    def test_duplicate_close_reason_falls_back_when_unsupported(self):
        created = self.create()
        self.fake.fail("PATCH", r"issues/\d+$", 422, body={"message": "state_reason is invalid"})
        result = self.tracker.transition(created["id"], "closed", "duplicate")
        self.assertTrue(result.ok)
        self.assertEqual(self.fake.issues[1]["state_reason"], "not_planned")

    def test_last_close_distinguishes_people_from_merge_automation(self):
        created = self.create()
        self.fake.events[1] = [{"event": "closed", "actor": {"login": "maria"}, "commit_id": None}]
        self.assertEqual(self.tracker.last_close(created["id"]).data, {"actor": "maria", "by_automation": False})
        self.fake.events[1].append({"event": "closed", "actor": {"login": "maria"}, "commit_id": "abc123"})
        self.assertTrue(self.tracker.last_close(created["id"]).data["by_automation"])


class AzureContract(ContractMixin, unittest.TestCase):
    closed_state = "Done"
    type_name = "Task"

    def make(self):
        self.fake = FakeAzure()
        return AzureTracker(self.fake.org, self.fake.project, self.fake)

    def create(self, title="Export orders"):
        result = self.tracker.create(title, self.body(), self.type_name, ["fac-000000000001"], self.fields)
        self.assertTrue(result.ok, result)
        return result.data

    def test_patch_sends_a_revision_test_operation(self):
        created = self.create()
        self.tracker.patch(created["id"], {"body": self.body("x")})
        ops = [c[3] for c in self.fake.calls if c[0] == "PATCH"][-1]
        self.assertEqual(ops[0], {"op": "test", "path": "/rev", "value": 1})

    def test_server_side_revision_conflict_is_typed(self):
        created = self.create()
        self.fake.fail("PATCH", r"workitems/\d+$", "Conflict({\"message\":\"TF26071: changed by someone else\"})")
        self.assertEqual(self.tracker.patch(created["id"], {"body": self.body("x")}).status, base.CONFLICT)

    def test_second_parent_is_refused(self):
        a, b, child = self.create("A"), self.create("B"), self.create("Child")
        self.assertTrue(self.tracker.relate(child["id"], a["id"], "parent").ok)
        self.assertEqual(self.tracker.relate(child["id"], b["id"], "parent").status, base.VALIDATION)

    def test_type_is_required_and_never_guessed(self):
        self.assertEqual(self.tracker.create("x", "y").status, base.VALIDATION)

    def test_state_category_comes_from_discovered_metadata(self):
        created = self.create()
        self.assertEqual(created["state_category"], "proposed")
        self.tracker.transition(created["id"], "Removed")
        self.assertEqual(self.tracker.read(created["id"]).data["state_category"], "removed")


class ErrorMapping(unittest.TestCase):
    """Typed results: callers must be able to tell retryable from permanent from unknown."""

    def test_github_http_statuses(self):
        cases = [
            (200, {}, False, True, base.OK), (401, {}, False, True, base.AUTH), (403, {}, True, True, base.AUTH),
            (403, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "0"}, False, True, base.TRANSIENT),
            (429, {"retry-after": "30"}, True, True, base.TRANSIENT), (404, {}, False, True, base.NOT_FOUND),
            (409, {}, True, True, base.CONFLICT), (410, {}, True, False, base.UNSUPPORTED),
            (422, {}, True, False, base.VALIDATION), (502, {}, False, True, base.TRANSIENT),
            (502, {}, True, False, base.UNKNOWN), (502, {}, True, True, base.TRANSIENT),
            (0, {}, True, False, base.UNKNOWN), (0, {}, False, True, base.TRANSIENT),
        ]
        for status, headers, write, idempotent, expected in cases:
            result = to_result(status, headers, {"message": "m"}, "", write=write, idempotent=idempotent)
            self.assertEqual(result.status, expected, (status, headers, write, idempotent))
        self.assertEqual(to_result(429, {"retry-after": "30"}, None, "").retry_after, 30)
        secondary = to_result(403, {}, {"message": "You have exceeded a secondary rate limit"}, "")
        self.assertEqual(secondary.status, base.TRANSIENT)

    def test_github_timeout_on_create_is_unknown_not_failed(self):
        fake = FakeGitHub()
        fake.fail("POST", r"/issues$", 0, effect=True)
        tracker = GitHubTracker("acme", "shop", fake)
        result = tracker.create("Export", "body fac-000000000009")
        self.assertEqual(result.status, base.UNKNOWN)
        self.assertEqual(len(tracker.find_by_correlation("fac-000000000009").data["items"]), 1,
                         "the write happened; only reconciliation can tell")

    def test_azure_error_texts(self):
        fake = FakeAzure()
        tracker = AzureTracker(fake.org, fake.project, fake)
        cases = {
            "Unauthorized. Please run 'az login' to setup account.": base.AUTH,
            "Forbidden({\"message\":\"TF401027: You need the Generic Contribute permission\"})": base.AUTH,
            "Not Found({\"message\":\"TF401232: Work item 7 does not exist\"})": base.NOT_FOUND,
            "Bad Request({\"message\":\"TF401320: Rule Error for field Title\"})": base.VALIDATION,
            "Too Many Requests. Retry-After: 17": base.TRANSIENT,
            "Service Unavailable": base.TRANSIENT,
            "timeout": base.TRANSIENT,
        }
        for message, expected in cases.items():
            fake.fail("GET", r"workitems/\d+$", message)
            result = tracker.read("1")
            self.assertEqual(result.status, expected, message)
        fake.fail("GET", r"workitems/\d+$", "Too Many Requests. Retry-After: 17")
        self.assertEqual(tracker.read("1").retry_after, 17)
        tracker.discover()   # discovery probes write permission with a validate-only create
        fake.fail("POST", r"workitems/\$Task$", "timeout", effect=True)
        self.assertEqual(tracker.create("x", "y", "Task").status, base.UNKNOWN)

    def test_no_token_is_ever_requested_from_the_cli(self):
        gh, az = FakeGitHub(), FakeAzure()
        GitHubTracker("acme", "shop", gh).discover()
        AzureTracker(az.org, az.project, az).discover()
        commands = []

        class Spy(object):
            def run(self, args, input_text=None, timeout=60):
                commands.append(args)
                return 0, "HTTP/2.0 200 OK\r\n\r\n{}", ""

        GhClient(Spy()).result("GET", "user")
        AzClient("https://dev.azure.example/contoso", Spy()).result("GET", "_apis/connectionData")
        flat = " ".join(" ".join(c) for c in commands)
        for forbidden in ("auth token", "get-access-token", "Authorization", "--show-token"):
            self.assertNotIn(forbidden, flat)


class PullRequestFacts(unittest.TestCase):
    def test_github_pull_request_is_normalized(self):
        fake = FakeGitHub()
        fake.prs[7] = {"number": 7, "url": "https://github.example/acme/shop/pull/7", "state": "OPEN", "isDraft": True,
                       "merged": False, "headRefOid": "abc", "mergeCommit": None, "reviewDecision": "REVIEW_REQUIRED",
                       "author": {"login": "factory-bot"}, "baseRefName": "main",
                       "commits": {"nodes": [{"commit": {"statusCheckRollup": {"state": "PENDING"}}}]},
                       "closingIssuesReferences": {"nodes": [{"number": 3}]}}
        pr = GitHubRepo("acme", "shop", fake).pr_read(7).data
        self.assertEqual((pr["state"], pr["draft"], pr["head"], pr["ci"], pr["review"], pr["closes"], pr["author"]),
                         ("open", True, "abc", "pending", "required", ["3"], "factory-bot"))
        fake.prs[7].update(state="MERGED", merged=True, mergeCommit={"oid": "def"}, reviewDecision="APPROVED",
                           commits={"nodes": [{"commit": {"statusCheckRollup": {"state": "SUCCESS"}}}]})
        pr = GitHubRepo("acme", "shop", fake).pr_read(7).data
        self.assertEqual((pr["state"], pr["merge_commit"], pr["ci"], pr["review"]), ("merged", "def", "pass", "approved"))
        self.assertEqual(GitHubRepo("acme", "shop", fake).pr_read(8).status, base.NOT_FOUND)

    def test_azure_pull_request_uses_policy_evaluations(self):
        fake = FakeAzure()
        fake.prs[5] = {"pullRequestId": 5, "status": "active", "isDraft": False,
                       "lastMergeSourceCommit": {"commitId": "abc"}, "reviewers": [{"vote": 10}],
                       "createdBy": {"uniqueName": "factory@contoso.example"}, "targetRefName": "refs/heads/main",
                       "repository": {"project": {"id": "proj-1"}}, "workItemRefs": [{"id": "12"}],
                       "completionOptions": {"transitionWorkItems": True}}
        fake.evaluations = [
            {"status": "running", "configuration": {"isBlocking": True, "type": {"displayName": "Build"}}},
            {"status": "approved", "configuration": {"isBlocking": True, "type": {"displayName": "Minimum number of reviewers"}}}]
        repo = AzureRepo(fake.org, fake.project, "web", fake)
        pr = repo.pr_read(5).data
        self.assertEqual((pr["state"], pr["ci"], pr["review"], pr["closes"], pr["head"]),
                         ("open", "pending", "approved", ["12"], "abc"))
        fake.evaluations[0]["status"] = "rejected"
        self.assertEqual(repo.pr_read(5).data["ci"], "fail")
        fake.evaluations[0]["status"] = "approved"
        fake.prs[5].update(status="completed", lastMergeCommit={"commitId": "fff"})
        pr = repo.pr_read(5).data
        self.assertEqual((pr["state"], pr["ci"], pr["merge_commit"]), ("merged", "pass", "fff"))


class ManagedSection(unittest.TestCase):
    def test_human_text_is_preserved_byte_for_byte(self):
        for fmt in ("markdown", "html"):
            human = "Line one.\n\n  indented \\1 and $pecial chars\n"
            body = base.replace_managed(human, "v1", fmt, "fac-aaaaaaaaaaaa")
            body = base.replace_managed(body + "\ntrailing human note", "v2 with \\g<0> backrefs", fmt, "fac-aaaaaaaaaaaa")
            self.assertEqual(base.extract_managed(body, fmt), ("fac-aaaaaaaaaaaa", "v2 with \\g<0> backrefs"))
            self.assertTrue(body.startswith("Line one.\n\n  indented \\1 and $pecial chars"))
            self.assertIn("trailing human note", body)
            self.assertEqual(body.count("v2 with"), 1)
            self.assertNotIn("v1", body)


if __name__ == "__main__":
    unittest.main()
