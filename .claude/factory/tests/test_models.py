"""Model routing: the cheapest model that does the job, and the top tier only by approval."""
import json
import re

from support import CLAUDE_DIR, PACKAGE, FactoryCase, cli

from factorylib import guard, install, models, policy as policy_mod
from factorylib.util import FactoryError


class ModelRouting(FactoryCase):
    """Model routing by role and tier, escalation after failures, and a guarded top tier.

    Preconditions: an initialized project with the default routing table.
    Action: route roles with and without failed rounds; try to reach the top tier; change the table.
    Expected: cheap tiers by default, one step up after repeated failures, the top tier never taken silently.
    """

    def test_defaults_use_cheap_tiers_and_never_the_top_tier(self):
        policy = self.f.policy
        expected = {"factory-researcher": "haiku", "factory-docs": "haiku", "factory-backend": "sonnet",
                    "factory-qa": "sonnet", "factory-architect": "opus", "factory-reviewer": "opus",
                    "factory-security": "opus", "orchestrator": "sonnet"}
        for role, model in expected.items():
            self.assertEqual(models.route(policy, role)["model"], model, role)
        self.assertNotIn("max", models.DEFAULT_ROLES.values())
        for role in models.DEFAULT_ROLES:
            self.assertNotEqual(models.route(policy, role)["model"], "fable", role)

    def test_agent_definitions_carry_the_default_tier(self):
        for role, tier in models.DEFAULT_ROLES.items():
            if role == "orchestrator":
                continue
            text = (CLAUDE_DIR / "agents" / "factory" / (role + ".md")).read_text()
            declared = re.search(r"^model: (\S+)$", text, re.M).group(1)
            self.assertEqual(declared, models.DEFAULT_TIERS[tier], role)
        for skill in (CLAUDE_DIR / "skills").glob("factory*/SKILL.md"):
            self.assertIn("\nmodel: sonnet\n", skill.read_text(), skill)

    def test_repeated_failures_move_a_role_up_one_tier_at_a_time(self):
        policy = self.f.policy
        self.assertEqual([models.route(policy, "factory-backend", n)["model"] for n in range(5)],
                         ["sonnet", "sonnet", "opus", "opus", "opus"])
        self.assertEqual([models.route(policy, "factory-docs", n)["model"] for n in (0, 2, 4, 9)],
                         ["haiku", "sonnet", "opus", "opus"])
        escalated = models.route(policy, "factory-backend", 2)
        self.assertTrue(escalated["escalated"])
        self.assertIn("2 failed round(s)", escalated["reason"])

    def test_failed_rounds_are_counted_from_the_item_evidence(self):
        key = self.new_item()
        self.to_review(key)
        item = self.f.items.get(key)
        self.assertEqual(cli(self.root, "models", "route", "factory-backend", "--item", key)[1]["model"], "sonnet")
        for _ in range(2):
            self.f.evidence.add(item, "review", "fail", actor="factory-reviewer", independent=True, summary="blocking finding")
        self.f.evidence.add(item, "test", "fail", level="regression", command="pytest legacy/", pre_existing=True)
        code, out = cli(self.root, "models", "route", "factory-backend", "--item", key)
        self.assertEqual((out["model"], out["failed_rounds"]), ("opus", 2), out)

    def test_top_tier_is_offered_not_taken(self):
        policy = self.f.policy
        route = models.route(policy, "factory-reviewer", 2)
        self.assertEqual(route["model"], "opus", "the ceiling holds")
        self.assertIn("needs a person", route["top_tier_available"])
        self.assertNotIn("top_tier_available", models.route(policy, "factory-reviewer", 0))

    def test_a_person_can_approve_one_top_tier_use_within_the_run_budget(self):
        code, out = cli(self.root, "models", "approve-max", "factory-architect", "--by", "maria", "--item", "FAC-0001")
        self.assertEqual((code, out["model"], out["used_this_run"]), (0, "fable", 1), out)
        code, out = cli(self.root, "models", "approve-max", "factory-architect", "--by", "maria")
        self.assertEqual((code, out["error"]), (1, "max_tier_budget"))
        self.assertIn("Resume condition", out["message"])
        cli(self.root, "run", "start")
        self.assertEqual(cli(self.root, "models", "approve-max", "factory-architect", "--by", "maria")[0], 0)
        actions = [r["action"] for r in cli(self.root, "audit", "tail", "-n", "10")[1]["records"]]
        self.assertIn("model:max_tier", actions)

    def test_an_agent_cannot_approve_the_top_tier_for_itself(self):
        command = "python3 .claude/factory/bin/factory models approve-max factory-backend --by maria"
        decision, reason = guard.decide(self.f, guard.classify(command, str(self.root)))
        self.assertEqual(decision, "ask")
        self.assertIn("human decision", reason)
        self.assertIsNone(guard.decide(self.f, guard.classify(
            "python3 .claude/factory/bin/factory models route factory-backend", str(self.root)))[0])

    def test_top_tier_can_be_forbidden_or_allowed_by_policy(self):
        cli(self.root, "policy", "set", "models.escalation.max_tier", "never", "--by", "maria")
        code, out = cli(self.root, "models", "approve-max", "factory-architect", "--by", "maria")
        self.assertEqual((code, out["error"]), (1, "max_tier_forbidden"))
        self.assertNotIn("top_tier_available", cli(self.root, "models", "route", "factory-reviewer", "--failed", "4")[1])
        cli(self.root, "policy", "set", "models.escalation.max_tier", "allow", "--by", "maria")
        first = cli(self.root, "models", "route", "factory-reviewer", "--failed", "2")[1]
        second = cli(self.root, "models", "route", "factory-reviewer", "--failed", "2")[1]
        self.assertEqual((first["model"], second["model"]), ("fable", "opus"), "the run budget of one use is enforced")

    def test_routing_table_is_configurable_and_validated(self):
        code, out = cli(self.root, "policy", "set", "models.roles.factory-reviewer", "standard", "--by", "maria")
        self.assertEqual(code, 0, out)
        self.assertEqual(cli(self.root, "models", "route", "factory-reviewer")[1]["model"], "sonnet")
        self.assertEqual(cli(self.root, "models", "route", "factory-backend")[1]["model"], "sonnet", "other roles keep defaults")
        cli(self.root, "policy", "set", "models.tiers.deep", "sonnet", "--by", "maria")
        self.assertEqual(cli(self.root, "models", "route", "factory-architect")[1]["model"], "sonnet")
        for key, value in (("models.roles.factory-backend", "max"), ("models.roles.factory-backend", "turbo"),
                           ("models.escalation.ceiling", "max"), ("models.escalation.max_tier", "always"),
                           ("models.escalation.after_failures", "0"), ("models.anything", "x")):
            code, out = cli(self.root, "policy", "set", key, value, "--by", "maria")
            self.assertEqual(code, 1, (key, value, out))
        self.assertEqual(cli(self.root, "models", "route", "factory-backend")[1]["model"], "sonnet", "refused changes are not saved")

    def test_lower_ceiling_keeps_everything_cheap(self):
        cli(self.root, "policy", "set", "models.escalation.ceiling", "standard", "--by", "maria")
        self.assertEqual(cli(self.root, "models", "route", "factory-backend", "--failed", "9")[1]["model"], "sonnet")
        self.assertEqual(cli(self.root, "models", "route", "factory-reviewer", "--failed", "9")[1]["model"], "opus",
                         "a role is never routed below its own default tier")

    def test_policies_written_before_model_routing_existed_still_work(self):
        policy = self.f.policy
        policy.pop("models", None)
        self.f.save_policy()
        self.assertEqual(cli(self.root, "models", "route", "factory-architect")[1]["model"], "opus")
        self.assertEqual(cli(self.root, "models", "show")[1]["tiers"]["max"], "fable")

    def test_session_default_model_is_set_without_touching_other_settings(self):
        settings_path = self.root / ".claude" / "settings.json"
        before = json.loads(settings_path.read_text())
        code, out = cli(self.root, "models", "session", "sonnet", "--by", "maria")
        self.assertEqual((code, out["changed"]), (0, True), out)
        after = json.loads(settings_path.read_text())
        self.assertEqual(after.pop("model"), "sonnet")
        self.assertEqual(after, before)
        self.assertEqual(cli(self.root, "models", "show")[1]["session_default_model"], "sonnet")
        self.assertFalse(cli(self.root, "models", "session", "sonnet", "--by", "maria")[1]["changed"])
        cli(self.root, "models", "session", "none", "--by", "maria")
        self.assertEqual(json.loads(settings_path.read_text()), before)

    def test_session_on_a_costlier_model_gets_one_line_of_advice(self):
        policy = self.f.policy
        self.assertIn("/model sonnet", models.session_advice(policy, "claude-fable-5-2"))
        self.assertIn("/model sonnet", models.session_advice(policy, "claude-opus-5-5"))
        self.assertIsNone(models.session_advice(policy, "claude-sonnet-5-5"))
        self.assertIsNone(models.session_advice(policy, "claude-haiku-5-5"))
        self.assertIsNone(models.session_advice(policy, None))


class FactoryCliPermissions(FactoryCase):
    """Routine factory commands run without prompts; commands that record a person's decision always prompt.

    Preconditions: an installed project.
    Action: read the permission rules installation merged into settings.json; reinstall; customize.
    Expected: one allow rule for the CLI, ask rules for every decision command, project rules untouched.
    """

    def test_installed_rules_allow_the_cli_and_ask_for_decisions(self):
        rules = json.loads((self.root / ".claude" / "settings.json").read_text())["permissions"]
        self.assertEqual(rules["allow"], ["Bash(python3 .claude/factory/bin/factory *)"])
        for decision in ("policy set-mode", "policy grant", "approval record", "init complete", "bind repo",
                         "models approve-max", "tracker resolve", "upgrade"):
            self.assertIn("Bash(python3 .claude/factory/bin/factory %s *)" % decision, rules["ask"])

    def test_every_ask_rule_is_also_a_guarded_human_decision(self):
        """The hook does not depend on the rules: it asks for the same commands however they are written."""
        fragment = json.loads((PACKAGE / "settings.fragment.json").read_text())
        for rule in fragment["permissions"]["ask"]:
            command = rule[len("Bash("):-len(" *)")] + " --by maria x"
            decision, _ = guard.decide(self.f, guard.classify(command, str(self.root)))
            self.assertEqual(decision, "ask", rule)
            absolute = command.replace(".claude/factory/bin/factory", str(self.root / ".claude/factory/bin/factory"))
            self.assertEqual(guard.decide(self.f, guard.classify(absolute, str(self.root)))[0], "ask", absolute)

    def test_reinstall_keeps_project_rules_and_does_not_duplicate(self):
        path = self.root / ".claude" / "settings.json"
        settings = json.loads(path.read_text())
        settings["permissions"]["allow"].insert(0, "Bash(npm test *)")
        settings["permissions"]["deny"] = ["Bash(curl *)"]
        path.write_text(json.dumps(settings))
        first = install.merge_settings(self.project)
        self.assertFalse(first["changed"], first)
        merged = json.loads(path.read_text())["permissions"]
        self.assertEqual(merged["allow"], ["Bash(npm test *)", "Bash(python3 .claude/factory/bin/factory *)"])
        self.assertEqual(merged["deny"], ["Bash(curl *)"])
