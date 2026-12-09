"""Scenarios 1-5: initialization, existing projects, upgrades, provider discovery, missing capabilities."""
import json
import shutil
import unittest

from support import CLAUDE_DIR, FactoryCase, FakeAzure, FakeGitHub, Runners, cli, git

from factorylib import discovery, install, lifecycle, migrate, sync
from factorylib.adapters import base
from factorylib.adapters.azure import AzureRepo, AzureTracker
from factorylib.adapters.github import GitHubRepo, GitHubTracker
from factorylib.core import Factory
from factorylib.project import Project
from factorylib.util import FactoryError, read_json


class S01_EmptyProjectInit(FactoryCase):
    """Scenario 1. Empty project initialization and the new-product discovery flow.

    Preconditions: an empty folder that is not a git repository.
    Action: detect, install, approve a mode, bind, record product decisions, complete init, add MVP items.
    Expected: nothing is authorized before approval; init is recorded; MVP work cannot start unapproved.
    """
    GIT = False

    def test_empty_folder_is_classified_and_gaps_are_reported(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        found = discovery.detect(empty, probe=False)
        self.assertEqual(found["project"]["kind"], "empty")
        self.assertFalse(found["git"]["is_repo"])
        missing = [c["capability"] for c in found["capabilities"]["missing"]]
        self.assertIn("repository", missing)
        self.assertIn("approval", [c for c in found["capabilities"]["missing"] if c["capability"] == "repository"][0]["fallback"])

    def test_default_policy_is_a_recommendation_not_an_approval(self):
        fresh = self.tmp / "fresh"
        fresh.mkdir()
        project = Project(fresh)
        install.install(project)
        f = Factory(project)
        self.assertTrue(f.policy["pending_approval"])
        self.assertEqual(f.authorize("push", branch="feature/x")[0], "ask")
        self.assertEqual(f.authorize("tracker_write")[0], "ask")
        code, out = cli(fresh, "init", "complete", "--by", "owner", "--kind", "new")
        self.assertEqual((code, out["error"]), (1, "policy_pending"))

    def test_full_init_flow_through_the_cli(self):
        fresh = self.tmp / "product"
        fresh.mkdir()
        self.assertEqual(cli(fresh, "status")[1]["initialized"], False)
        self.assertEqual(cli(fresh, "install")[0], 0)
        self.assertEqual(cli(fresh, "policy", "set-mode", "autonomous-development", "--by", "owner")[0], 0)
        self.assertEqual(cli(fresh, "bind", "repo", "--provider", "local", "--by", "owner")[0], 0)
        code, decision = cli(fresh, "config", "decision", "--title", "MVP scope", "--class", "business",
                             "--decision", "Order export only", "--by", "owner")
        self.assertEqual(code, 0)
        cli(fresh, "config", "assumption", "--text", "Single tenant", "--impact", "data model",
            "--validation", "confirm with owner")
        code, done = cli(fresh, "init", "complete", "--by", "owner", "--kind", "new", "--docs-dir", "specs")
        self.assertTrue(done["initialized"])
        config = read_json(fresh / ".factory" / "config" / "factory.json")
        self.assertEqual(config["init"]["approved_by"], "owner")
        self.assertEqual(config["decisions"][0]["title"], "MVP scope")
        self.assertEqual(config["assumptions"][0]["status"], "open")
        self.assertEqual(config["factory_version"], (CLAUDE_DIR / "factory" / "VERSION").read_text().strip())

    def test_mvp_items_cannot_become_ready_without_an_approved_baseline(self):
        epic = self.new_item("Order export MVP", "epic")
        story = self.new_item("Export orders as CSV")
        self.f.items.set_parent(story, epic)
        self.assertGate(story, "ready", "baseline is not approved")
        self.approve(story)
        self.assertEqual(lifecycle.transition(self.f, story, "ready")["phase"], "ready")

    def test_product_templates_exist(self):
        for name in ("product-brief.md", "mvp-requirements.md", "feature-spec.md", "adr.md", "architecture.md",
                     "test-strategy.md", "delivery-plan.md", "design-system.html"):
            self.assertTrue((CLAUDE_DIR / "factory" / "templates" / name).exists(), name)


class S02_ExistingProject(FactoryCase):
    """Scenario 2. Existing-project audit, preserved instructions, dirty working trees, partial implementations.

    Preconditions: a repository with code, CI, its own CLAUDE.md and .claude config, and uncommitted edits.
    Action: detect and install.
    Expected: stack and conventions are reported; nothing the project owns is changed.
    """

    def _existing(self):
        root = self.tmp / "legacy"
        (root / "src").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / ".github" / "workflows").mkdir(parents=True)
        (root / ".claude" / "rules").mkdir(parents=True)
        (root / "package.json").write_text(json.dumps({"dependencies": {"react": "19", "@mui/material": "7"},
                                                       "devDependencies": {"vite": "7", "vitest": "3", "typescript": "5"}}))
        (root / "package-lock.json").write_text("{}")
        (root / "src" / "app.tsx").write_text("export const App = () => null;\n")
        (root / "tests" / "app.test.tsx").write_text("test('x', () => {});\n")
        (root / ".github" / "workflows" / "ci.yml").write_text("on: push\n")
        (root / "CLAUDE.md").write_text("# House rules\nUse pnpm. Never touch legacy/.\n")
        (root / ".claude" / "rules" / "style.md").write_text("Prefer named exports.\n")
        (root / ".claude" / "settings.json").write_text(json.dumps(
            {"permissions": {"deny": ["Bash(rm -rf *)"]}, "env": {"CI": "1"},
             "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "./lint.sh"}]}]}}))
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "dev@example.com")
        git(root, "config", "user.name", "Dev")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "legacy")
        (root / "src" / "wip.tsx").write_text("// half finished\n")
        (root / "src" / "app.tsx").write_text("export const App = () => 'edited';\n")
        return root

    def test_audit_reports_stack_conventions_and_dirty_tree(self):
        root = self._existing()
        found = discovery.detect(root, probe=False)
        self.assertEqual(found["project"]["kind"], "partial")
        self.assertIn("React", found["stacks"]["frameworks"])
        self.assertIn("MUI", found["stacks"]["frameworks"])
        self.assertIn("GitHub Actions", found["stacks"]["ci"])
        self.assertIn("npm", found["stacks"]["package_managers"])
        self.assertIn("CLAUDE.md", found["instructions"]["instruction_files"])
        self.assertEqual(found["instructions"]["claude"]["other_rules"], ["style.md"])
        self.assertEqual(found["git"]["dirty"]["count"], 2)

    def test_install_preserves_everything_the_project_owns(self):
        root = self._existing()
        before = {p: (root / p).read_text() for p in ("CLAUDE.md", ".claude/rules/style.md", "src/wip.tsx", "src/app.tsx")}
        report = install.install(Project(root))
        for path, text in before.items():
            self.assertEqual((root / path).read_text(), text, path)
        settings = json.loads((root / ".claude" / "settings.json").read_text())
        self.assertEqual(settings["permissions"]["deny"], ["Bash(rm -rf *)"], "the project's own rules are kept")
        self.assertEqual(settings["permissions"]["allow"], ["Bash(python3 .claude/factory/bin/factory *)"])
        self.assertIn("Bash(python3 .claude/factory/bin/factory approval record *)", settings["permissions"]["ask"])
        self.assertEqual(settings["env"], {"CI": "1"})
        commands = [h["command"] for g in settings["hooks"]["PreToolUse"] for h in g["hooks"]]
        self.assertIn("./lint.sh", commands)
        self.assertTrue(any("factory/hooks/pre_tool_use.py" in c for c in commands))
        self.assertTrue(report["settings"]["backup"])
        self.assertIn(" M src/app.tsx", git(root, "status", "--porcelain").replace("\n", "\n "))

    def test_invalid_settings_are_reported_not_overwritten(self):
        root = self._existing()
        (root / ".claude" / "settings.json").write_text("{ not json")
        report = install.install(Project(root))
        self.assertEqual((root / ".claude" / "settings.json").read_text(), "{ not json")
        self.assertTrue(any("not valid JSON" in w for w in report["warnings"]))

    def test_mature_project_is_distinguished(self):
        root = self._existing()
        for index in range(210):
            (root / "src" / ("m%d.ts" % index)).write_text("export {}\n")
        self.assertEqual(discovery.detect(root, probe=False)["project"]["kind"], "mature")


class S03_ReinitUpgradeMigration(FactoryCase):
    """Scenario 3. Safe repeated initialization, upgrade/migration, and failed migration recovery.

    Preconditions: an initialized project with items, decisions and a project-owned rule file.
    Action: install again; upgrade from a newer package; run a migration that fails; interrupt a migration.
    Expected: no data loss, conflicts are shown, and failed or interrupted migrations restore the prior state.
    """

    def _packaged(self):
        install.export(CLAUDE_DIR, self.root)
        install.write_manifest(self.root / ".claude")
        return str(self.root / ".claude" / "factory" / "bin" / "factory")

    def _newer(self, version="1.1.0"):
        source = self.tmp / "newer" / ".claude"
        if not source.exists():
            install.export(CLAUDE_DIR, self.tmp / "newer")
        (source / "factory" / "VERSION").write_text(version + "\n")
        (source / "factory" / "workflows" / "added-in-new-version.md").write_text("new workflow\n")
        return source

    def test_reinstall_changes_nothing(self):
        key = self.new_item()
        snapshot = {p.name: p.read_text() for p in self.project.config_dir.glob("*.json")}
        item_before = (self.project.items_dir / (key + ".json")).read_text()
        report = install.install(self.project)
        self.assertEqual(report["created"], [])
        self.assertFalse(report["settings"]["changed"])
        self.assertEqual({p.name: p.read_text() for p in self.project.config_dir.glob("*.json")}, snapshot)
        self.assertEqual((self.project.items_dir / (key + ".json")).read_text(), item_before)

    def test_upgrade_preserves_state_and_customizations(self):
        project_cli = self._packaged()
        key = self.new_item()
        custom = self.root / ".claude" / "rules" / "project-style.md"
        custom.write_text("project rule\n")
        code, out = cli(self.root, "upgrade", "--from", str(self._newer()), cli=project_cli)
        self.assertEqual((code, out["status"]), (0, "upgraded"), out)
        self.assertEqual((self.root / ".claude" / "factory" / "VERSION").read_text().strip(), "1.1.0")
        self.assertTrue((self.root / ".claude" / "factory" / "workflows" / "added-in-new-version.md").exists())
        self.assertEqual(custom.read_text(), "project rule\n")
        self.assertEqual(self.f.items.get(key)["title"], "Export orders as CSV")
        self.assertEqual(read_json(self.project.config_path("factory"))["factory_version"], "1.1.0")
        self.assertTrue((self.root / ".factory" / "backups").exists())

    def test_upgrade_shows_conflicts_for_locally_modified_factory_files(self):
        project_cli = self._packaged()
        rule = self.root / ".claude" / "rules" / "factory-core.md"
        rule.write_text(rule.read_text() + "\nlocal tweak\n")
        code, out = cli(self.root, "upgrade", "--from", str(self._newer()), cli=project_cli)
        self.assertEqual(out["status"], "conflict")
        self.assertEqual(out["locally_modified"], ["rules/factory-core.md"])
        self.assertIn("local tweak", rule.read_text())
        code, out = cli(self.root, "upgrade", "--from", str(self._newer()), "--on-modified", "keep", cli=project_cli)
        self.assertEqual(out["status"], "upgraded")
        self.assertIn("local tweak", rule.read_text())

    def test_downgrade_is_refused(self):
        project_cli = self._packaged()
        code, out = cli(self.root, "upgrade", "--from", str(self._newer("0.9.0")), cli=project_cli)
        self.assertEqual(out["error"], "downgrade")

    def _migration(self, fail=False):
        def apply(project):
            for path in project.items_dir.glob("*.json"):
                data = read_json(path)
                data["migrated_marker"] = True
                path.write_text(json.dumps(data))
            if fail:
                raise RuntimeError("boom halfway")
        return [{"from": 1, "to": 2, "description": "add marker", "apply": apply}]

    def test_successful_migration_is_versioned_and_backed_up(self):
        key = self.new_item()
        report = migrate.run(self.project, self._migration(), target=2)
        self.assertEqual(report["status"], "migrated")
        self.assertEqual(read_json(self.project.config_path("factory"))["schema_version"], 2)
        self.assertTrue(read_json(self.project.items_dir / (key + ".json"))["migrated_marker"])
        self.assertTrue((self.project.dir / report["backup"] / "state" / "items" / (key + ".json")).exists())
        self.assertEqual(migrate.run(self.project, self._migration(), target=2)["status"], "up_to_date")

    def test_failed_migration_restores_previous_state(self):
        key = self.new_item()
        before = (self.project.items_dir / (key + ".json")).read_text()
        with self.assertRaises(FactoryError) as caught:
            migrate.run(self.project, self._migration(fail=True), target=2)
        self.assertEqual(caught.exception.code, "migration_failed")
        self.assertEqual((self.project.items_dir / (key + ".json")).read_text(), before)
        self.assertEqual(read_json(self.project.config_path("factory"))["schema_version"], 1)
        self.assertEqual(migrate.status(self.project, 2)["journal"]["status"], "failed_restored")

    def test_interrupted_migration_is_recovered_on_next_run(self):
        key = self.new_item()
        before = (self.project.items_dir / (key + ".json")).read_text()
        backup = migrate._backup(self.project)
        (self.project.items_dir / (key + ".json")).write_text('{"half": "written"')
        (self.project.dir / "migration.journal.json").write_text(json.dumps(
            {"status": "in_progress", "from": 1, "to": 2, "backup": str(backup.relative_to(self.project.dir))}))
        self.assertTrue(migrate.status(self.project, 2)["interrupted"])
        report = migrate.run(self.project, self._migration(), target=2)
        self.assertTrue(report["recovered_interrupted"])
        self.assertEqual(report["status"], "migrated")
        restored = read_json(self.project.items_dir / (key + ".json"))
        self.assertEqual(restored["title"], json.loads(before)["title"])

    def test_state_newer_than_factory_is_refused(self):
        config = read_json(self.project.config_path("factory"))
        config["schema_version"] = 9
        self.project.config_path("factory").write_text(json.dumps(config))
        with self.assertRaises(FactoryError) as caught:
            migrate.run(self.project)
        self.assertEqual(caught.exception.code, "state_too_new")


class S04_ProviderDiscovery(FactoryCase):
    """Scenario 4. GitHub and Azure repository/tracker discovery, mixed bindings, ambiguous destinations.

    Preconditions: remotes on both providers; provider fakes with realistic metadata.
    Action: parse remotes, discover both providers, bind repository and tracker to different providers.
    Expected: nothing is hard-coded; ambiguity is reported instead of guessed; mixed bindings work.
    """

    def test_remote_urls_are_recognized_and_credentials_are_stripped(self):
        cases = {
            "https://github.com/acme/shop.git": ("github", "acme", "shop"),
            "git@github.com:acme/shop.git": ("github", "acme", "shop"),
            "https://dev.azure.com/contoso/Shop/_git/web": ("azure", "https://dev.azure.com/contoso", "Shop"),
            "git@ssh.dev.azure.com:v3/contoso/Shop/web": ("azure", "https://dev.azure.com/contoso", "Shop"),
            "https://contoso.visualstudio.com/Shop/_git/web": ("azure", "https://contoso.visualstudio.com", "Shop"),
        }
        for url, expected in cases.items():
            parsed = discovery.parse_remote(url)
            actual = (parsed["provider"], parsed.get("owner") or parsed.get("organization_url"),
                      parsed.get("repo") if parsed["provider"] == "github" else parsed.get("project"))
            self.assertEqual(actual, expected, url)
        leaked = discovery.parse_remote("https://user:s3cr3tt0ken@github.com/acme/shop.git")
        self.assertNotIn("s3cr3tt0ken", json.dumps(leaked))
        self.assertEqual(discovery.parse_remote("https://gitlab.example/x/y.git")["provider"], "unknown")

    def test_multiple_plausible_remotes_are_reported_as_ambiguous(self):
        git(self.root, "remote", "add", "origin", "https://github.com/acme/shop.git")
        git(self.root, "remote", "add", "azure", "https://dev.azure.com/contoso/Shop/_git/web")
        found = discovery.detect(self.root, probe=False)
        self.assertTrue(found["binding_candidates"]["ambiguous"])
        self.assertEqual(sorted(r["provider"] for r in found["binding_candidates"]["repo"]), ["azure", "github"])
        self.assertEqual(self.f.bindings["repo"]["provider"], None, "detection must never bind by itself")

    def test_github_discovery_reads_capabilities_without_assumptions(self):
        fake = FakeGitHub()
        meta = GitHubTracker("acme", "shop", fake).discover().data
        self.assertTrue(meta["capabilities"]["create"])
        self.assertEqual(meta["identity"], "factory-bot")
        self.assertEqual(meta["projects"][0]["fields"][0]["name"], "Status")
        self.assertIn("separate from any Project status", meta["notes"][0])
        self.assertTrue(all(call[0] == "GET" or call[1] == "graphql" for call in fake.calls), "discovery must be read-only")
        repo = GitHubRepo("acme", "shop", fake).discover().data
        self.assertEqual((repo["default_branch"], repo["ci"], repo["protected"]), ("main", True, False))

    def test_azure_discovery_reads_custom_process(self):
        fake = FakeAzure()
        meta = AzureTracker(fake.org, fake.project, fake).discover().data
        pbi = meta["types"]["Product Backlog Item"]
        self.assertEqual([s["name"] for s in pbi["states"]], ["New", "Approved", "Committed", "In Review", "Done", "Removed"])
        self.assertEqual(pbi["states"][1]["category"], "proposed")
        self.assertEqual(pbi["transitions"]["New"], ["Approved", "Removed"])
        self.assertEqual(pbi["required_fields"], ["Custom.BusinessUnit"])
        columns = [c["name"] for c in meta["board_columns"][0]["columns"]]
        self.assertIn("Verify", columns)
        self.assertNotIn("Verify", [s["name"] for s in pbi["states"]], "a board column is not a state")
        self.assertTrue(meta["capabilities"]["hierarchy"])
        self.assertEqual(meta["identity"], "factory@contoso.example")
        writes = [c for c in fake.calls if c[0] != "GET" and c[2].get("validateOnly") != "true" and "wiql" not in c[1]]
        self.assertEqual(writes, [], "discovery must not create anything")
        repo = AzureRepo(fake.org, fake.project, "web", fake).discover().data
        self.assertEqual((repo["default_branch"], repo["required_reviews"], repo["ci"]), ("main", 2, True))

    def test_mixed_binding_github_repo_with_azure_boards(self):
        gh, az = FakeGitHub(), FakeAzure()
        code, _ = cli(self.root, "bind", "repo", "--provider", "github", "--url", "https://github.com/acme/shop.git",
                      "--by", "owner", "--no-discover")
        self.assertEqual(code, 0)
        code, _ = cli(self.root, "bind", "tracker", "--provider", "azure", "--organization-url", az.org,
                      "--project", az.project, "--by", "owner")
        self.assertEqual(code, 0)
        f = Factory(Project(self.root), adapters={"runner": Runners(gh, az)})
        self.assertIsInstance(f.tracker(), AzureTracker)
        self.assertIsInstance(f.repo(), GitHubRepo)
        self.assertEqual(f.bindings["repo"]["owner"], "acme")
        self.approve_mapping(f)
        key = self.new_item(f=f)
        f.items.update(key, {"tracker_fields": {"Custom.BusinessUnit": "Retail"}})
        self.approve(key, f=f)
        self.assertEqual(sync.ensure(f, key)["status"], "created")
        self.assertEqual(len(az.items), 1)
        self.assertEqual(gh.issues, {})

    def test_incomplete_binding_is_refused(self):
        code, out = cli(self.root, "bind", "tracker", "--provider", "azure", "--project", "Shop", "--by", "owner")
        self.assertEqual(out["error"], "incomplete_binding")


class S05_MissingCapabilities(FactoryCase):
    """Scenario 5. Missing authentication, insufficient permissions, disabled Issues, missing Project access,
    unsupported capabilities.

    Preconditions: provider fakes configured to deny or lack each capability.
    Action: discover and attempt tracked work.
    Expected: each gap is typed and reported with a fallback; nothing is retried blindly or faked.
    """

    def _github(self, fake):
        bindings = self.f.bindings
        bindings["tracker"] = {"provider": "github", "owner": "acme", "repo": "shop"}
        self.project.save("bindings", bindings)
        f = self.factory(tracker=GitHubTracker("acme", "shop", fake))
        return f

    def test_missing_authentication_is_typed_and_explained(self):
        fake = FakeGitHub()
        fake.authenticated = False
        result = GitHubTracker("acme", "shop", fake).discover()
        self.assertEqual(result.status, base.AUTH)
        self.assertIn("gh auth login", result.message)

    def test_missing_cli_is_unsupported_not_a_crash(self):
        result = GitHubTracker("acme", "shop", Runners()).read("1")
        self.assertEqual(result.status, base.UNSUPPORTED)
        result = AzureTracker("https://dev.azure.example/contoso", "Shop", Runners()).read("1")
        self.assertEqual(result.status, base.UNSUPPORTED)

    def test_disabled_issues_block_creation_with_a_reason(self):
        fake = FakeGitHub()
        fake.repo_data["has_issues"] = False
        f = self._github(fake)
        self.approve_mapping(f)
        key = self.new_item(f=f)
        outcome = sync.ensure(f, key)
        self.assertEqual(outcome["status"], "blocked")
        self.assertIn("disabled", outcome["reason"])
        self.assertEqual(fake.issues, {})
        self.assertIn("sync_blocked", f.items.get(key)["flags"])

    def test_missing_project_access_degrades_gracefully(self):
        fake = FakeGitHub()
        fake.projects_error = "Your token has not been granted the required scopes: read:project"
        meta = GitHubTracker("acme", "shop", fake).discover().data
        self.assertTrue(meta["capabilities"]["projects"].startswith("missing_access"))
        self.assertTrue(meta["capabilities"]["create"], "issues still work without Project access")

    def test_insufficient_permission_is_not_retried(self):
        fake = FakeGitHub()
        f = self._github(fake)
        self.approve_mapping(f)
        key = self.new_item(f=f)
        self.assertEqual(sync.ensure(f, key)["status"], "created")
        fake.repo_data["permissions"] = {"push": False, "triage": False}
        f.items.update(key, {"context": "added after creation"})
        f.changed(f.items.get(key), "phase")
        patches_before = len([c for c in fake.calls if c[0] == "PATCH"])
        summary = sync.flush(f)
        self.assertTrue(summary["blocked"])
        self.assertIn("auth_failure", summary["blocked"][0]["reason"])
        sync.flush(f)
        sync.flush(f)
        self.assertEqual(len([c for c in fake.calls if c[0] == "PATCH"]), patches_before + 1)

    def test_azure_permission_denied_blocks_creation(self):
        fake = FakeAzure()
        fake.can_write = False
        tracker = AzureTracker(fake.org, fake.project, fake)
        self.assertFalse(tracker.discover().data["capabilities"]["create"])
        bindings = self.f.bindings
        bindings["tracker"] = {"provider": "azure", "organization_url": fake.org, "project": fake.project}
        self.project.save("bindings", bindings)
        f = self.factory(tracker=tracker)
        self.approve_mapping(f)
        key = self.new_item(f=f)
        self.assertEqual(sync.ensure(f, key)["status"], "blocked")
        self.assertEqual(fake.items, {})

    def test_unsupported_native_links_fall_back_to_explicit_references(self):
        fake = FakeGitHub()
        fake.native_links = False
        f = self._github(fake)
        self.approve_mapping(f)
        parent, child = self.new_item("Checkout epic", "epic", f=f), self.new_item("Pay by card", f=f)
        f.items.set_parent(child, parent)
        for key in (parent, child):
            self.assertEqual(sync.ensure(f, key)["status"], "created")
        for _ in range(3):
            sync.flush(f)
        self.assertEqual(f.outbox.pending(), [])
        child_body = fake.issues[int(f.items.get(child)["tracker"]["id"])]["body"]
        parent_body = fake.issues[int(f.items.get(parent)["tracker"]["id"])]["body"]
        self.assertIn("Parent: %s" % parent, child_body)
        self.assertIn("Child: %s" % child, parent_body)
        self.assertIn(f.items.get(parent)["tracker"]["url"], child_body)


if __name__ == "__main__":
    unittest.main()
