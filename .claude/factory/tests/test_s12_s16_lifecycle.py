"""Scenarios 12-16: the implementation lifecycle, failing gates, approvals, PR/item shapes, delivery."""
import json
import subprocess
import sys
import unittest

from support import PACKAGE, FactoryCase, cli, git

from factorylib import guard, lifecycle, policy as policy_mod, sync
from factorylib.util import FactoryError


class DeliveryCase(FactoryCase):
    def setUp(self):
        super().setUp()
        self.bind()


class S12_SuccessfulFeature(DeliveryCase):
    """Scenario 12. Successful feature implementation with meaningful tests, experiential validation where
    applicable, independent review, PR and CI.

    Preconditions: an approved feature in a fixture repository with a tracker and a PR provider (fakes).
    Action: implement real code with a real test, record evidence, review, open a PR, pass CI, accept, merge.
    Expected: every phase is entered only with its evidence, and Done is reached with the tracker verified.
    """

    def test_full_lifecycle_to_done(self):
        f = self.f
        key = self.new_item("Greeting function", acs=("greet('Ada') returns 'Hello, Ada!'",))
        self.approve(key)
        self.assertEqual(sync.ensure(f, key)["status"], "created")
        lifecycle.transition(f, key, "ready")
        base_commit = git(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "-q", "-b", "feature/greeting")
        item = f.items.get(key)
        item["branches"].append("feature/greeting")
        item["base_commit"] = base_commit
        item["implementer"] = "factory-backend"
        f.items.save(item)
        lifecycle.transition(f, key, "in_progress")

        (self.root / "greeting.py").write_text("def greet(name):\n    return 'Hello, %s!' % name\n")
        (self.root / "test_greeting.py").write_text(
            "import unittest\nfrom greeting import greet\n\n\nclass T(unittest.TestCase):\n"
            "    def test_greets_by_name(self):\n        self.assertEqual(greet('Ada'), 'Hello, Ada!')\n")
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", "Add greeting (%s)" % key)
        head = git(self.root, "rev-parse", "HEAD")
        lifecycle.set_head(f, key, head)
        lifecycle.transition(f, key, "validation")

        command = [sys.executable, "-B", "-m", "unittest", "test_greeting", "-v"]
        run = subprocess.run(command, cwd=str(self.root), capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.matrix(key, ("unit",))
        f.evidence.add(f.items.get(key), "test", "pass" if run.returncode == 0 else "fail", level="unit",
                       ac_ids=["AC-1"], command=" ".join(command), environment="local fixture",
                       versions="python %s" % sys.version.split()[0], summary=run.stderr.strip().splitlines()[-1])
        matrix = f.items.get(key)["test_matrix"]
        self.assertFalse(matrix["experiential"]["applicable"])
        self.assertTrue(matrix["experiential"]["reason"], "a level that does not apply must say why")
        lifecycle.transition(f, key, "review")

        f.evidence.add(f.items.get(key), "review", "pass", actor="factory-reviewer", independent=True,
                       summary="Diff inspected against AC-1; no findings.")
        item = f.items.get(key)
        item["prs"].append({"number": "12", "acs": ["AC-1"]})
        f.items.save(item)
        self.repo.set_pr("12", head=head, ci="pass", state="open", url="mock://prs/12")
        report = sync.pr_sync(f, key)
        self.assertEqual(report["warnings"], [])
        lifecycle.transition(f, key, "awaiting_approval")
        self.assertEqual(lifecycle.effective_status(f, f.items.get(key)), "implementation complete, awaiting acceptance")
        self.approve(key, "acceptance")
        lifecycle.transition(f, key, "ready_to_merge")
        self.repo.set_pr("12", state="merged", merge_commit="c0ffee" * 6 + "c0ff")
        sync.pr_sync(f, key)
        lifecycle.transition(f, key, "merged")
        self.assertIn("merged, awaiting", lifecycle.effective_status(f, f.items.get(key)))
        self.flush()
        self.assertFalse(self.tracker.state["items"]["1"]["closed"], "merge alone never closes the tracker item")
        lifecycle.transition(f, key, "done")
        self.assertEqual(lifecycle.effective_status(f, f.items.get(key)), "done locally, tracker synchronization pending")
        self.flush()
        item = f.items.get(key)
        self.assertEqual(lifecycle.effective_status(f, item), "done")
        self.assertTrue(item["done_verified"])
        remote = self.tracker.state["items"]["1"]
        self.assertEqual((remote["closed"], remote["state_reason"]), (True, "completed"))
        self.assertIn("evidence on current commit: pass", remote["body"])
        self.assertIn("- Factory phase: done\n", remote["body"])
        self.assertNotIn("synchronization pending", remote["body"], "the tracker copy must not claim it is unsynchronized")
        events = [c for c in self.tracker.state["comments"]["1"]]
        self.assertTrue(any("Work started" in c for c in events) and any("Merged" in c for c in events))
        code, trace = cli(self.root, "trace")
        entry = [i for i in trace["items"] if i["key"] == key][0]
        self.assertEqual(entry["acceptance_criteria"][0]["evidence"][0]["commit"], head)
        self.assertEqual(entry["pull_requests"][0]["state"], "merged")
        self.assertEqual([a["kind"] for a in entry["approvals"]], ["baseline", "acceptance"])

    def test_phases_cannot_be_skipped(self):
        key = self.new_item()
        self.to_ready(key)
        for target in ("validation", "review", "awaiting_approval", "ready_to_merge", "merged", "released", "done"):
            self.assertGate(key, target, "not a permitted transition")

    def test_documented_command_sequence_runs_end_to_end(self):
        """The demonstration drives the real CLI with the commands the workflows document."""
        proc = subprocess.run([sys.executable, "-B", str(PACKAGE / "tests" / "demo_lifecycle.py"), "--quiet"],
                              capture_output=True, text=True)
        summary = json.loads(proc.stdout)
        self.assertEqual((proc.returncode, summary["unexpected"]), (0, []), proc.stdout[-2000:])
        self.assertGreater(summary["steps"], 50)

    def test_experiential_validation_needs_real_browser_evidence(self):
        key = self.new_item()
        self.to_review(key)
        lifecycle.transition(self.f, key, "in_progress")
        lifecycle.set_head(self.f, key, self.commit("screen.txt"))
        lifecycle.transition(self.f, key, "validation")
        self.matrix(key, ("unit", "experiential"))
        self.pass_tests(key)
        self.assertGate(key, "review", "no experiential test evidence")
        item = self.f.items.get(key)
        self.f.evidence.add(item, "browser", "blocked", level="experiential", ac_ids=["AC-1"],
                            command="browser: open /orders, press Export",
                            summary="no browser automation tool is available in this session")
        self.assertGate(key, "review", "experiential tests are 'blocked'")
        record = self.f.evidence.add(item, "browser", "pass", level="experiential", ac_ids=["AC-1"],
                                     command="browser: open /orders, press Export, read the downloaded file",
                                     ref="evidence/export-flow.trace.zip", summary="exported orders as a signed-in user")
        self.assertEqual(record["commit"], item["head_commit"])
        lifecycle.transition(self.f, key, "review")
        self.assertEqual(self.f.items.get(key)["phase"], "review")

    def test_evidence_kind_and_level_mistakes_are_explained(self):
        key = self.new_item()
        self.to_review(key)
        code, out = cli(self.root, "evidence", "add", key, "--kind", "unit", "--result", "pass", "--command", "make test")
        self.assertEqual((code, out["error"]), (1, "bad_kind"))
        self.assertIn("--kind test --level unit", out["message"])
        code, review = cli(self.root, "evidence", "add", key, "--kind", "review", "--result", "pass", "--level", "unit",
                           "--independent", "--actor", "factory-reviewer", "--summary", "no blocking findings")
        self.assertEqual(code, 0, review)
        self.assertIsNone(review["level"])

    def test_in_progress_requires_a_real_branch(self):
        key = self.new_item()
        self.to_ready(key)
        self.assertGate(key, "in_progress", "no working branch")
        item = self.f.items.get(key)
        item["branches"].append("feature/imaginary")
        self.f.items.save(item)
        self.assertGate(key, "in_progress", "does not exist in the repository")

    def test_validation_requires_an_actual_change(self):
        key = self.new_item()
        self.to_ready(key)
        item = self.f.items.get(key)
        item["branches"].append("main")
        self.f.items.save(item)
        lifecycle.transition(self.f, key, "in_progress")
        self.assertGate(key, "validation", "no commit is recorded")
        head = git(self.root, "rev-parse", "HEAD")
        lifecycle.set_head(self.f, key, head, base=head)
        self.assertGate(key, "validation", "no change to validate")


class S13_FailingGates(DeliveryCase):
    """Scenario 13. Failing tests, security findings, flaky CI, review changes, merge conflicts, and evidence
    becoming stale after new commits.

    Preconditions: an item in validation or review.
    Action: record failures, findings, reruns and new commits.
    Expected: each one blocks the next phase until it is genuinely resolved.
    """

    def test_failing_tests_block_review(self):
        key = self.new_item()
        self.to_ready(key)
        item = self.f.items.get(key)
        item["branches"].append("main")
        self.f.items.save(item)
        lifecycle.transition(self.f, key, "in_progress")
        lifecycle.set_head(self.f, key, self.commit())
        lifecycle.transition(self.f, key, "validation")
        self.assertGate(key, "review", "test matrix does not assess")
        self.matrix(key, ("unit", "api"))
        self.f.evidence.add(self.f.items.get(key), "test", "fail", level="unit", ac_ids=["AC-1"], command="pytest")
        self.assertGate(key, "review", "unit tests are 'fail'")
        self.assertGate(key, "review", "no api test evidence")
        self.assertGate(key, "review", "AC-1 has result 'fail'")

    def test_skipped_and_blocked_never_count_as_passing(self):
        key = self.new_item()
        self.to_review(key)
        item = self.f.items.get(key)
        lifecycle.transition(self.f, key, "in_progress")
        lifecycle.set_head(self.f, key, self.commit("second.txt"))
        lifecycle.transition(self.f, key, "validation")
        for result in ("skipped", "blocked"):
            self.f.evidence.add(self.f.items.get(key), "test", result, level="unit", ac_ids=["AC-1"],
                                command="pytest", summary="browser not installed")
            self.assertGate(key, "review", "unit tests are '%s'" % result)
        self.assertEqual(item["key"], key)

    def test_pre_existing_failures_are_reported_separately(self):
        key = self.new_item()
        self.to_review(key)
        self.matrix(key, ("unit", "regression"))
        self.f.evidence.add(self.f.items.get(key), "test", "fail", level="regression", command="pytest legacy/",
                            pre_existing=True, summary="fails on main before this change")
        self.assertNotIn("regression", " ".join(lifecycle._tests(self.f, self.f.items.get(key))))
        record = self.f.evidence.latest(self.f.items.get(key), "test", level="regression")
        self.assertTrue(record["pre_existing"])

    def test_security_finding_blocks_until_resolved_or_accepted_by_a_person(self):
        key = self.new_item()
        self.to_review(key)
        self.review_pass(key)
        code, finding = cli(self.root, "item", "finding", "add", key, "--severity", "high",
                            "--title", "Export ignores tenant filter", "--evidence", "orders.py:42",
                            "--remediation", "filter by tenant id", "--source", "factory-security")
        self.assertEqual(code, 0)
        self.assertGate(key, "awaiting_approval", "high finding FND-1 is open")
        code, out = cli(self.root, "item", "finding", "accept", key, "--id", "FND-1", "--note", "tolerable")
        self.assertEqual(out["error"], "risk_acceptance_missing", "the implementing agent cannot waive the gate")
        self.approve(key, "risk_acceptance", subject="FND-1", note="accepted for internal beta")
        code, out = cli(self.root, "item", "finding", "accept", key, "--id", "FND-1", "--note", "internal beta only")
        self.assertEqual((code, out["status"], out["accepted_by"]), (0, "accepted", "owner"))
        self.assertEqual(lifecycle._findings(self.factory(), self.factory().items.get(key)), [])

    def test_low_severity_findings_do_not_block(self):
        key = self.new_item()
        self.to_review(key)
        cli(self.root, "item", "finding", "add", key, "--severity", "low", "--title", "Rename variable")
        self.assertEqual(lifecycle._findings(self.factory(), self.factory().items.get(key)), [])

    def test_rerunning_until_green_needs_an_explanation_and_has_a_budget(self):
        key = self.new_item()
        self.to_review(key)
        item = self.f.items.get(key)
        self.f.evidence.add(item, "test", "fail", level="unit", ac_ids=["AC-1"], command="pytest")
        with self.assertRaises(FactoryError) as caught:
            self.f.evidence.add(item, "test", "pass", level="unit", ac_ids=["AC-1"], command="pytest")
        self.assertEqual(caught.exception.code, "flaky_unexplained")
        self.f.evidence.add(item, "test", "pass", level="unit", ac_ids=["AC-1"], command="pytest",
                            flaky_note="Port collision with a parallel job; test now uses a free port.")
        with self.assertRaises(FactoryError) as caught:
            self.f.evidence.add(item, "test", "pass", level="unit", ac_ids=["AC-1"], command="pytest", flaky_note="again")
        self.assertEqual(caught.exception.code, "retry_budget_exhausted")

    def test_ci_failures_are_bounded_and_block_merge(self):
        key = self.new_item()
        head = self.to_review(key)
        self.review_pass(key)
        item = self.f.items.get(key)
        item["prs"].append({"number": "3"})
        self.f.items.save(item)
        self.repo.set_pr("3", head=head, ci="pending", state="open")
        sync.pr_sync(self.f, key)
        self.assertIsNone(self.f.evidence.latest(self.f.items.get(key), "ci"), "pending CI is not evidence")
        lifecycle.transition(self.f, key, "awaiting_approval")
        self.approve(key, "acceptance")
        self.assertGate(key, "ready_to_merge", "no provider CI result")
        self.repo.set_pr("3", ci="fail")
        sync.pr_sync(self.f, key)
        self.assertGate(key, "ready_to_merge", "provider CI is 'fail'")
        with self.assertRaises(FactoryError) as caught:
            self.f.evidence.add(self.f.items.get(key), "ci", "pass", command="it is green, trust me")
        self.assertEqual(caught.exception.code, "provider_evidence_only")
        for _ in range(self.f.policy["budgets"]["max_ci_attempts"]):
            self.repo.set_pr("3", ci="pass")
            sync.pr_sync(self.f, key)
            self.repo.set_pr("3", ci="fail")
            sync.pr_sync(self.f, key)
        self.assertIn("CI attempt budget", self.f.items.get(key)["flags"]["blocked"]["reason"])

    def test_requested_changes_block_merge(self):
        self.bind(required_reviews=1)
        key = self.new_item()
        head = self.to_review(key)
        self.review_pass(key)
        item = self.f.items.get(key)
        item["prs"].append({"number": "4"})
        self.f.items.save(item)
        self.repo.set_pr("4", head=head, ci="pass", review="changes_requested")
        sync.pr_sync(self.f, key)
        lifecycle.transition(self.f, key, "awaiting_approval")
        self.approve(key, "acceptance")
        self.assertGate(key, "ready_to_merge", "required provider reviews are not satisfied")
        self.repo.set_pr("4", review="approved")
        sync.pr_sync(self.f, key)
        self.assertEqual(lifecycle.transition(self.f, key, "ready_to_merge")["phase"], "ready_to_merge")

    def test_new_commits_make_evidence_and_approvals_stale(self):
        key = self.new_item()
        head = self.to_ready_to_merge(key, pr="5")
        self.assertTrue(self.f.approvals.valid("acceptance", self.f.items.get(key)))
        resolved = self.commit("conflict-resolution.txt")
        self.repo.set_pr("5", head=resolved, ci="pass")
        report = sync.pr_sync(self.f, key)
        self.assertIn("stale", report["warnings"][0])
        item = self.f.items.get(key)
        self.assertEqual(item["head_commit"], resolved)
        self.assertNotEqual(head, resolved)
        self.assertIsNone(self.f.approvals.valid("acceptance", item))
        unmet = lifecycle.unmet_for(self.f, item, "ready_to_merge")
        for expected in ("no unit test evidence for the current commit", "no independent review exists for the current commit",
                         "acceptance approval is stale"):
            self.assertTrue(any(expected in u for u in unmet), (expected, unmet))
        decision, reason = guard.decide(self.f, guard.classify("gh pr merge 5 --squash"))
        self.assertEqual(decision, "deny")

    def test_review_by_the_implementer_is_not_independent(self):
        key = self.new_item()
        self.to_review(key)
        item = self.f.items.get(key)
        self.f.evidence.add(item, "review", "pass", actor="factory-backend", independent=True)
        self.assertGate(key, "awaiting_approval", "the reviewer is the implementer")
        self.f.evidence.add(item, "review", "pass", actor="factory-reviewer", independent=False)
        self.assertGate(key, "awaiting_approval", "not independent")


class S14_Approvals(DeliveryCase):
    """Scenario 14. Approval denial, approval invalidation, unauthorized merge/deployment, prohibited self-approval.

    Preconditions: items at approval gates; policy in Autonomous Development.
    Action: deny, change scope, attempt merges and deployments, attempt self-approval.
    Expected: no forbidden transition or command is permitted.
    """

    def test_denied_baseline_blocks_ready(self):
        key = self.new_item()
        self.approve(key, decision="denied", note="scope too broad")
        self.assertGate(key, "ready", "baseline was denied by owner")

    def test_denied_acceptance_blocks_merge(self):
        key = self.new_item()
        self.to_review(key)
        self.review_pass(key)
        item = self.f.items.get(key)
        item["prs"].append({"number": "8"})
        self.f.items.save(item)
        self.repo.set_pr("8", head=item["head_commit"], ci="pass")
        sync.pr_sync(self.f, key)
        lifecycle.transition(self.f, key, "awaiting_approval")
        self.approve(key, "acceptance", decision="denied", note="wrong column order")
        self.assertGate(key, "ready_to_merge", "acceptance was denied by owner")

    def test_scope_change_invalidates_acceptance(self):
        key = self.new_item()
        self.to_ready_to_merge(key, pr="9")
        code, out = cli(self.root, "item", "ac", "add", key, "--text", "Export also includes refunds")
        self.assertEqual(code, 0)
        self.assertEqual(len(out["invalidated_approvals"]), 2)
        f = self.factory()
        self.assertIsNone(f.approvals.valid("acceptance", f.items.get(key)))
        self.assertIsNone(f.approvals.valid("baseline", f.items.get(key)))
        invalidated = [a for a in f.approvals.all() if a.get("invalidated")]
        self.assertEqual(len(invalidated), 2, "history is kept; approvals are invalidated, not erased")

    def test_merge_is_denied_without_authority_or_gates(self):
        key = self.new_item()
        self.to_review(key)
        item = self.f.items.get(key)
        item["prs"].append({"number": "21"})
        self.f.items.save(item)
        decision, reason = guard.decide(self.f, guard.classify("gh pr merge 21 --squash"))
        self.assertEqual(decision, "deny")
        self.assertIn("not authorized in mode 'autonomous-development'", reason)
        policy_mod.grant(self.f.policy, "merge", "owner")
        decision, reason = guard.decide(self.f, guard.classify("gh pr merge 21 --squash"))
        self.assertEqual(decision, "deny", "authority alone is not enough: the gates must be met")
        self.assertIn("not ready_to_merge", reason)
        decision, reason = guard.decide(self.f, guard.classify("gh pr merge 999"))
        self.assertEqual(decision, "ask", "an untracked PR cannot be verified")

    def test_merge_is_allowed_only_when_authorized_and_ready(self):
        key = self.new_item()
        self.to_ready_to_merge(key, pr="22")
        policy_mod.grant(self.f.policy, "merge", "owner")
        self.assertEqual(guard.decide(self.f, guard.classify("gh pr merge 22 --squash"))[0], "allow")
        self.assertEqual(guard.decide(self.f, guard.classify("gh pr merge 22 --admin"))[0], "deny")
        self.assertEqual(guard.decide(self.f, guard.classify("az repos pr update --id 22 --status completed "
                                                             "--bypass-policy true"))[0], "deny")

    def test_deployment_needs_an_explicit_environment_grant(self):
        self.assertEqual(guard.decide(self.f, guard.classify("kubectl apply -f k8s/ --context production"))[0], "deny")
        policy_mod.set_mode(self.f.policy, "autonomous-delivery", "owner")
        decision, reason = guard.decide(self.f, guard.classify("kubectl apply -f k8s/ --context production"))
        self.assertEqual(decision, "ask")
        self.assertIn("no environment is granted", reason)
        policy_mod.grant(self.f.policy, "deploy", "owner", scope={"environments": ["staging"]})
        self.assertEqual(guard.decide(self.f, guard.classify("kubectl apply -f k8s/ --context staging"))[0], "allow")
        self.assertEqual(guard.decide(self.f, guard.classify("kubectl apply -f k8s/ --context production"))[0], "ask")
        self.assertEqual(guard.decide(self.f, guard.classify("kubectl apply -f k8s/"))[0], "ask")

    def test_expired_grant_is_not_honoured(self):
        policy_mod.grant(self.f.policy, "merge", "owner", valid_until="2026-01-01T13:00:00Z")
        self.assertEqual(self.f.authorize("merge")[0], "allow")
        self.clock.advance(7200)
        self.assertEqual(self.f.authorize("merge")[0], "ask")

    def test_self_approval_is_prohibited_even_with_a_grant(self):
        policy_mod.grant(self.f.policy, "pr_approve", "owner")
        self.repo.set_pr("30", author="factory-bot")
        self.assertEqual(guard.decide(self.f, guard.classify("gh pr review 30 --approve"))[0], "deny")
        self.repo.set_pr("31", author="maria")
        self.assertEqual(guard.decide(self.f, guard.classify("gh pr review 31 --approve"))[0], "allow")
        self.assertEqual(self.f.authorize("pr_approve")[0], "ask", "identity must be provable")
        policy_mod.revoke(self.f.policy, "pr_approve", "owner")
        self.assertEqual(guard.decide(self.f, guard.classify("gh pr review 31 --approve"))[0], "deny")

    def test_an_agent_cannot_grant_itself_authority(self):
        for path in (".factory/config/policy.json", ".factory/state/approvals.jsonl", ".factory/audit/audit-2026-01.jsonl",
                     ".factory/state/evidence/FAC-0001.jsonl"):
            decision, _ = guard.evaluate(self.f, "Write", {"file_path": str(self.root / path)})
            self.assertEqual(decision, "deny", path)
        self.assertEqual(guard.evaluate(self.f, "Bash", {"command": "echo '{}' > .factory/config/policy.json"})[0], "deny")
        for command in ("python3 .claude/factory/bin/factory policy grant merge --by owner",
                        "python3 .claude/factory/bin/factory approval record FAC-0001 --kind acceptance --by owner",
                        "python3 .claude/factory/bin/factory policy set-mode continuous --by owner",
                        "python3 .claude/factory/bin/factory policy resume --by owner"):
            self.assertEqual(guard.evaluate(self.f, "Bash", {"command": command})[0], "ask", command)
        self.assertIsNone(guard.evaluate(self.f, "Bash", {"command": "python3 .claude/factory/bin/factory status"})[0])

    def test_delegated_approval_only_inside_the_delegated_scope(self):
        key = self.new_item()
        self.to_review(key)
        self.review_pass(key)
        code, out = cli(self.root, "approval", "delegate", key, "--kind", "acceptance")
        self.assertEqual(out["error"], "not_delegated")
        other = "FAC-9999"
        cli(self.root, "policy", "gate", "final_acceptance", "delegated", "--by", "owner", "--items", other)
        self.assertEqual(cli(self.root, "approval", "delegate", key, "--kind", "acceptance")[1]["error"], "not_delegated")
        code, out = cli(self.root, "policy", "gate", "final_acceptance", "delegated", "--by", "owner")
        self.assertEqual(out["error"], "missing_scope", "a delegation without scope is refused")
        cli(self.root, "policy", "gate", "final_acceptance", "delegated", "--by", "owner", "--items", key)
        code, record = cli(self.root, "approval", "delegate", key, "--kind", "acceptance")
        self.assertEqual((code, record["actor_type"]), (0, "delegated"), record)
        self.assertIn("by owner", record["policy_ref"])


class S15_ItemAndPrShapes(DeliveryCase):
    """Scenario 15. Multiple PRs per item, multiple items per PR, incomplete children, premature provider
    auto-close, reopening, and cancellation.

    Preconditions: items with several PRs and shared PRs; a provider that auto-closes on merge.
    Action: merge partially, close early, reopen, cancel.
    Expected: completion follows evidence for every PR and child; early closure is reconciled and reported.
    """

    def test_every_pull_request_must_be_merged(self):
        key = self.new_item(acs=("API returns CSV", "UI has an export button"))
        head = self.to_review(key)
        self.review_pass(key)
        code, _ = cli(self.root, "item", "pr", key, "40", "--acs", "AC-1")
        code, out = cli(self.root, "item", "pr", key, "41", "--acs", "AC-2")
        self.assertEqual([p["acs"] for p in out["prs"]], [["AC-1"], ["AC-2"]])
        for number in ("40", "41"):
            self.repo.set_pr(number, head=head, ci="pass")
        f = self.factory()
        sync.pr_sync(f, key)
        lifecycle.transition(f, key, "awaiting_approval")
        self.approve(key, "acceptance", f=f)
        lifecycle.transition(f, key, "ready_to_merge")
        self.repo.set_pr("40", state="merged", merge_commit="a" * 40)
        sync.pr_sync(f, key)
        self.assertGate(key, "merged", "PR 41 is not merged", f=f)
        self.repo.set_pr("41", state="merged", merge_commit="b" * 40)
        sync.pr_sync(f, key)
        self.assertEqual(lifecycle.transition(f, key, "merged")["phase"], "merged")

    def test_one_pull_request_can_serve_several_items(self):
        first, second = self.new_item("Export orders as CSV"), self.new_item("Import supplier price list")
        head = self.to_review(first, branch="feature/exports")
        self.to_ready(second)
        item = self.f.items.get(second)
        item["branches"].append("feature/exports")
        self.f.items.save(item)
        lifecycle.transition(self.f, second, "in_progress")
        lifecycle.set_head(self.f, second, head)
        for key in (first, second):
            item = self.f.items.get(key)
            item["prs"].append({"number": "50"})
            self.f.items.save(item)
        self.assertEqual(sorted(i["key"] for i in self.f.items.find_by_pr("50")), [first, second])
        policy_mod.grant(self.f.policy, "merge", "owner")
        decision, reason = guard.decide(self.f, guard.classify("gh pr merge 50"))
        self.assertEqual(decision, "deny")
        self.assertIn(second, reason, "one unready item blocks the shared PR")

    def test_parent_progress_follows_child_evidence(self):
        self.bind(tracker_provider=None)
        epic, story = self.new_item("Exports epic", "epic"), self.new_item("Export orders as CSV")
        self.f.items.set_parent(story, epic)
        self.to_merged(story, pr="60")
        unmet = lifecycle.unmet_for(self.f, self.f.items.get(epic), "done")
        self.assertTrue(any("child %s is not done (merged)" % story in u for u in unmet))
        lifecycle.transition(self.f, story, "done")
        self.assertFalse(any("child" in u for u in lifecycle.unmet_for(self.f, self.f.items.get(epic), "done")))

    def test_closing_keyword_and_auto_close_are_caught_before_merge(self):
        key = self.new_item()
        head = self.to_review(key)
        self.assertEqual(guard.decide(self.f, guard.classify('gh pr create --title "Export" --body "Closes #1"'))[0], "deny")
        self.assertEqual(guard.decide(self.f, guard.classify('gh pr create --title "Export" --body "Refs #1"'))[0], "allow")
        item = self.f.items.get(key)
        item["prs"].append({"number": "70"})
        self.f.items.save(item)
        self.repo.set_pr("70", head=head, ci="pass", closes=[item["tracker"]["id"]])
        report = sync.pr_sync(self.f, key)
        self.assertTrue(any("will close tracker item" in w for w in report["warnings"]))

    def test_premature_auto_close_is_reopened_and_reported(self):
        key = self.new_item()
        self.to_merged(key, pr="71")
        self.flush()
        self.tracker.human_edit("1", state="closed")
        self.tracker.state["items"]["1"]["changed_by"] = "automation"
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        self.assertFalse(self.tracker.state["items"]["1"]["closed"], "reopened: merge is not completion")
        self.assertTrue(any("closed by merge automation" in c for c in self.tracker.state["comments"]["1"]))
        from factorylib import audit
        self.assertTrue([r for r in audit.tail(self.f.project, 200) if r["action"] == "premature_close"])
        self.assertEqual(self.f.items.get(key)["phase"], "merged")

    def test_premature_auto_close_can_be_report_only(self):
        self.f.policy["completion"]["on_premature_close"] = "report"
        self.f.save_policy()
        key = self.new_item()
        self.to_merged(key, pr="72")
        self.flush()
        self.tracker.human_edit("1", state="closed")
        self.tracker.state["items"]["1"]["changed_by"] = "automation"
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        item = self.f.items.get(key)
        self.assertEqual(item["tracker"]["conflicts"][0]["kind"], "premature_close")
        self.assertGate(key, "done", "unresolved tracker conflict")

    def test_direct_issue_close_is_denied_while_gates_are_open(self):
        key = self.new_item()
        self.to_ready(key)
        self.assertEqual(guard.decide(self.f, guard.classify("gh issue close 1 --reason completed"))[0], "deny")
        self.assertEqual(guard.decide(self.f, guard.classify("gh issue comment 1 --body hi"))[0], "allow")

    def test_reopening_after_done_invalidates_acceptance(self):
        self.bind(tracker_provider=None)
        key = self.new_item()
        self.to_merged(key, pr="73")
        lifecycle.transition(self.f, key, "done")
        item = lifecycle.reopen(self.f, key, "validation failed after closure")
        self.assertEqual((item["phase"], item["reopen_count"]), ("in_progress", 1))
        self.assertIsNone(self.f.approvals.valid("acceptance", self.f.items.get(key)))
        self.assertIn("reopened", self.f.items.get(key)["flags"])
        with self.assertRaises(FactoryError):
            lifecycle.reopen(self.f, self.new_item("Other"), "not delivered yet")

    def test_cancelled_and_duplicate_items_are_never_relabelled_done(self):
        key, canonical = self.new_item(), self.new_item("Export orders (canonical)")
        self.to_ready(key)
        lifecycle.close_as(self.f, key, "duplicate", "owner", "same as canonical", duplicate_of=canonical)
        self.assertGate(key, "in_progress", "disposition is final")
        self.assertEqual(lifecycle.effective_status(self.f, self.f.items.get(key)), "duplicate")
        self.flush()
        self.assertEqual(self.tracker.state["items"]["1"]["state_reason"], "duplicate")
        with self.assertRaises(FactoryError) as caught:
            lifecycle.close_as(self.f, canonical, "duplicate", "owner", "x")
        self.assertEqual(caught.exception.code, "missing_canonical")


class S16_Delivery(DeliveryCase):
    """Scenario 16. Authorized delivery, failed deployment, rollback/forward recovery, exact completion gates.

    Preconditions: a merged item; a completion policy that requires release to named environments.
    Action: record a failed deployment, a rollback and a successful redeployment.
    Expected: Released and Done follow environment-specific evidence, never the merge alone.
    """

    def setUp(self):
        super().setUp()
        self.f.policy["completion"].update(requires_release=True, release_environments=["staging", "production"])
        self.f.save_policy()

    def test_merge_is_not_release_and_release_is_not_done_without_evidence(self):
        key = self.new_item()
        self.to_merged(key, pr="80")
        self.flush()
        self.assertGate(key, "done", "requires a verified release")
        self.assertGate(key, "released", "no deployment evidence for environment 'staging'")
        item = self.f.items.get(key)
        with self.assertRaises(FactoryError) as caught:
            self.f.evidence.add(item, "deploy", "pass", environment="staging")
        self.assertEqual(caught.exception.code, "missing_environment")
        self.f.evidence.add(item, "deploy", "pass", environment="staging", ref="mock://deploy/1",
                            command="smoke: GET /health -> 200", extra={"version": "1.4.0"})
        self.assertGate(key, "released", "no deployment evidence for environment 'production'")

    def test_failed_deployment_rollback_and_forward_recovery(self):
        key = self.new_item()
        self.to_merged(key, pr="81")
        self.flush()
        item = self.f.items.get(key)
        self.f.evidence.add(item, "deploy", "pass", environment="staging", extra={"version": "1.4.0"})
        self.f.evidence.add(item, "deploy", "fail", environment="production", extra={"version": "1.4.0"},
                            summary="smoke check failed: /health returned 500")
        self.assertGate(key, "released", "deployment to 'production' is 'fail'")
        self.f.evidence.add(item, "deploy", "pass", environment="production", extra={"version": "1.3.9", "rollback": True},
                            summary="rolled back to 1.3.9")
        lifecycle.set_flag(self.f, key, "failed", "production deploy of 1.4.0 failed; rolled back")
        self.assertGate(key, "released", "the item is failed")
        lifecycle.clear_flag(self.f, key, "failed")
        self.f.evidence.add(item, "deploy", "pass", environment="production", extra={"version": "1.4.1"},
                            summary="forward fix deployed; smoke checks pass")
        self.assertEqual(lifecycle.transition(self.f, key, "released")["phase"], "released")
        self.flush()
        lifecycle.transition(self.f, key, "done")
        self.flush()
        self.assertEqual(lifecycle.effective_status(self.f, self.f.items.get(key)), "done")
        code, trace = cli(self.root, "trace")
        self.assertEqual(trace["items"][0]["releases"], ["1.4.0", "1.4.0", "1.3.9", "1.4.1"])

    def test_delivery_authority_is_environment_specific(self):
        policy_mod.set_mode(self.f.policy, "autonomous-delivery", "owner")
        policy_mod.grant(self.f.policy, "deploy", "owner", scope={"environments": ["staging"]})
        policy_mod.grant(self.f.policy, "rollback", "owner", scope={"environments": ["staging"]})
        self.assertEqual(self.f.authorize("deploy", environment="staging")[0], "allow")
        self.assertEqual(self.f.authorize("deploy", environment="production")[0], "ask")
        self.assertEqual(guard.decide(self.f, guard.classify("helm rollback shop 3 --namespace staging"))[0], "allow")
        self.assertEqual(guard.decide(self.f, guard.classify("helm rollback shop 3 --namespace production"))[0], "ask")
        self.assertEqual(guard.decide(self.f, guard.classify("psql -c 'DROP TABLE orders'"))[0], "ask",
                         "destructive data operations always need a person")

    def test_each_completion_gate_is_enforced_on_its_own(self):
        self.f.policy["completion"].update(requires_release=False, release_environments=[])
        self.f.save_policy()
        key = self.new_item()
        self.to_merged(key, pr="82")
        unmet = lifecycle.unmet_for(self.f, self.f.items.get(key), "done")
        self.assertTrue(any("tracker update(s) are not synchronized" in u for u in unmet), unmet)
        self.flush()
        self.assertEqual(lifecycle.unmet_for(self.f, self.f.items.get(key), "done"), [])
        acceptance = self.f.approvals.latest("acceptance", key)
        self.f.approvals.invalidate(acceptance["id"], "test")
        self.assertTrue(any("acceptance" in u for u in lifecycle.unmet_for(self.f, self.f.items.get(key), "done")))
        self.approve(key, "acceptance")
        item = self.f.items.get(key)
        item["findings"].append({"id": "FND-1", "severity": "critical", "title": "late finding", "status": "open"})
        self.f.items.save(item)
        self.assertTrue(any("FND-1" in u for u in lifecycle.unmet_for(self.f, self.f.items.get(key), "done")))
        item["findings"] = []
        self.f.items.save(item)
        self.flush()
        self.assertEqual(lifecycle.transition(self.f, key, "done")["phase"], "done")

    def test_done_is_not_reported_until_the_tracker_is_verified(self):
        self.f.policy["completion"].update(requires_release=False, release_environments=[])
        self.f.save_policy()
        key = self.new_item()
        self.to_merged(key, pr="83")
        self.flush()
        lifecycle.transition(self.f, key, "done")
        from factorylib.adapters import base
        self.tracker.fail_next("read", base.TRANSIENT, times=1000)
        self.flush()
        self.assertEqual(lifecycle.effective_status(self.f, self.f.items.get(key)),
                         "done locally, tracker synchronization pending")
        self.tracker.failures = []
        self.clock.advance(3600)
        self.flush()
        self.assertEqual(lifecycle.effective_status(self.f, self.f.items.get(key)), "done")


if __name__ == "__main__":
    unittest.main()
