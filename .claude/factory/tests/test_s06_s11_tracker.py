"""Scenarios 6-11: discover-before-create, item content, custom workflows, deduplication, failures, human edits."""
import threading
import unittest

from support import FactoryCase, FakeAzure, FakeGitHub

from factorylib import install, lifecycle, mapping, policy as policy_mod, sync
from factorylib.adapters import base
from factorylib.adapters.azure import AzureTracker
from factorylib.adapters.github import GitHubTracker
from factorylib.adapters.mock import DEFAULT_METADATA, MockTracker
from factorylib.core import Factory
from factorylib.project import Project
from factorylib.util import FactoryError


class TrackerCase(FactoryCase):
    def setUp(self):
        super().setUp()
        self.bind()


class S06_DiscoverBeforeCreate(TrackerCase):
    """Scenario 6. Existing item discovery across pagination and closed items; creation only when missing.

    Preconditions: a tracker holding many items over several pages, some closed.
    Action: ensure a tracker item for new local work.
    Expected: matches are found on any page and in closed items; a new item is created only after a complete search.
    """

    def _populate(self, count=120):
        for index in range(count):
            self.tracker.create("Unrelated chore %d" % index, "text")

    def test_match_on_a_later_page_among_closed_items_prevents_creation(self):
        self._populate(110)
        self.tracker.create("Export orders as CSV", "User downloads a CSV of orders")
        self.tracker.human_edit("111", state="closed")
        self._populate(9)
        creates = self.tracker.count("create")
        key = self.new_item()
        outcome = sync.ensure(self.f, key)
        self.assertEqual(outcome["status"], "needs_decision")
        self.assertEqual(outcome["candidates"][0]["id"], "111")
        self.assertTrue(outcome["candidates"][0]["closed"])
        self.assertEqual(outcome["candidates"][0]["class"], "probable duplicate")
        self.assertEqual(self.tracker.count("create"), creates)
        self.assertGreaterEqual(max(c[1] for c in self.tracker.calls if c[0] == "search_pages"), 3)

    def test_explicit_reuse_enriches_and_preserves_human_content(self):
        self.tracker.create("Export orders as CSV", "Written by a person.\nSecond line.")
        creates = self.tracker.count("create")
        key = self.new_item()
        outcome = sync.ensure(self.f, key, decide="reuse:1")
        self.assertTrue(outcome["reused"])
        self.flush()
        body = self.tracker.state["items"]["1"]["body"]
        self.assertTrue(body.startswith("Written by a person.\nSecond line."))
        self.assertIn("AC-1", body)
        self.assertEqual(self.tracker.count("create"), creates)

    def test_creation_happens_once_when_nothing_matches(self):
        self._populate(60)
        creates = self.tracker.count("create")
        key = self.new_item()
        self.assertEqual(sync.ensure(self.f, key)["status"], "created")
        self.assertEqual(sync.ensure(self.f, key)["status"], "linked")
        self.assertEqual(self.tracker.count("create"), creates + 1)

    def test_incomplete_search_queues_instead_of_creating(self):
        self.tracker.search_complete = False
        key = self.new_item()
        outcome = sync.ensure(self.f, key)
        self.assertEqual(outcome["status"], "queued")
        self.assertIn("incomplete", outcome["reason"])
        self.assertEqual(self.tracker.count("create"), 0)
        self.assertEqual(self.f.items.get(key)["tracker"]["dedup"], "pending")
        self.assertEqual([op["kind"] for op in self.f.outbox.pending(key)], ["create"])

    def test_search_failure_queues_instead_of_assuming_absence(self):
        self.tracker.fail_next("search", base.TRANSIENT)
        key = self.new_item()
        self.assertEqual(sync.ensure(self.f, key)["status"], "queued")
        self.assertEqual(self.tracker.count("create"), 0)

    def test_related_but_distinct_work_can_be_created_by_decision(self):
        self.tracker.create("Export orders as CSV", "older increment")
        key = self.new_item()
        self.assertEqual(sync.ensure(self.f, key)["status"], "needs_decision")
        self.assertEqual(sync.ensure(self.f, key, decide="new")["status"], "created")

    def test_github_search_follows_pagination_and_includes_closed(self):
        fake = FakeGitHub()
        for index in range(230):
            fake.add_issue("Chore about orders %d" % index)
        fake.add_issue("Export orders as CSV", state="closed")
        tracker = GitHubTracker("acme", "shop", fake)
        result = tracker.search("orders")
        self.assertTrue(result.data["complete"])
        self.assertEqual(len(result.data["items"]), 231)
        self.assertTrue(result.data["items"][-1]["closed"])
        pages = [c[2]["page"] for c in fake.calls if c[1] == "search/issues"]
        self.assertEqual(pages, ["1", "2", "3"])


class S07_ItemContent(TrackerCase):
    """Scenario 7. Complete descriptions, required custom fields, acceptance criteria, hierarchy and dependency links.

    Preconditions: items with full specifications; an Azure process with a required custom field.
    Action: create and link tracker items.
    Expected: every required section is present; unknown required fields are surfaced; link kinds stay distinct.
    """

    def test_created_item_carries_the_complete_specification(self):
        key = self.new_item(acs=("User downloads a CSV of orders", "Export respects the active filters"))
        self.f.items.update(key, {"business_rules": ["Only own-tenant orders"], "nfr": ["Export under 5 seconds"],
                                  "design_refs": ["specs/design/orders.html"], "spec_refs": ["specs/mvp.md#export"],
                                  "implementation_outline": "Add an export endpoint."})
        sync.ensure(self.f, key)
        body = self.tracker.state["items"]["1"]["body"]
        item = self.f.items.get(key)
        for expected in ("<!-- factory:begin %s -->" % item["correlation_id"], "<!-- factory:end -->", "AC-1", "AC-2",
                         "### Non-goals", "Excel format", "### Definition of Done", "### Test and validation plan",
                         "Only own-tenant orders", "Export under 5 seconds", "specs/mvp.md#export",
                         "a proposal until the design is approved", "### Unresolved questions", "Baseline: not approved"):
            self.assertIn(expected, body)
        self.assertNotIn("Owner", body, "owner, priority and estimate are never fabricated")

    def test_incomplete_item_cannot_be_called_ready(self):
        item = self.f.items.create("bug", "Crash on export")
        self.approve(item["key"])
        with self.assertRaises(lifecycle.GateError) as caught:
            lifecycle.transition(self.f, item["key"], "ready")
        unmet = " ".join(caught.exception.details["unmet"])
        for expected in ("bug reproduction", "bug expected", "bug actual", "bug environment", "bug impact",
                         "acceptance criterion", "non-goals", "Definition of Done"):
            self.assertIn(expected, unmet)

    def test_spike_needs_question_timebox_and_deliverable(self):
        item = self.f.items.create("spike", "Evaluate export libraries")
        missing = " ".join(lifecycle.unmet_for(self.f, self.f.items.get(item["key"]), "ready"))
        for expected in ("spike question", "spike timebox", "spike deliverable"):
            self.assertIn(expected, missing)

    def test_unknown_required_provider_field_is_surfaced_not_invented(self):
        fake = FakeAzure()
        tracker = AzureTracker(fake.org, fake.project, fake)
        bindings = self.f.bindings
        bindings["tracker"] = {"provider": "azure", "organization_url": fake.org, "project": fake.project}
        self.project.save("bindings", bindings)
        f = self.factory(tracker=tracker)
        self.approve_mapping(f)
        key = self.new_item(item_type="story", f=f)
        outcome = sync.ensure(f, key)
        self.assertEqual(outcome["status"], "blocked")
        self.assertIn("Custom.BusinessUnit", outcome["reason"])
        self.assertEqual(fake.items, {})
        f.items.update(key, {"tracker_fields": {"Custom.BusinessUnit": "Retail"}})
        f.outbox.retry(key)
        self.assertEqual(sync.ensure(f, key)["status"], "created")
        created = fake.items[1]
        self.assertEqual(created["fields"]["System.WorkItemType"], "Product Backlog Item")
        self.assertEqual(created["fields"]["Custom.BusinessUnit"], "Retail")
        self.assertIn(f.items.get(key)["correlation_id"], created["fields"]["System.Tags"])
        self.assertIn("[factory-managed:begin", created["fields"]["System.Description"])

    def test_parent_child_and_dependency_links_are_native_and_distinct(self):
        epic = self.new_item("Checkout epic", "epic")
        first = self.new_item("Capture card payment")
        second = self.new_item("Email the receipt")
        self.f.items.set_parent(first, epic)
        self.f.items.set_parent(second, epic)
        self.f.items.add_dependency(second, first)
        for key in (epic, first, second):
            self.assertEqual(sync.ensure(self.f, key, decide="new")["status"], "created")
        self.flush()
        ids = {key: self.f.items.get(key)["tracker"]["id"] for key in (epic, first, second)}
        links = [tuple(link) for link in self.tracker.state["links"]]
        self.assertIn((ids[first], ids[epic], "parent"), links)
        self.assertIn((ids[second], ids[epic], "parent"), links)
        self.assertIn((ids[second], ids[first], "blocked_by"), links)
        self.assertEqual(len(links), 3)
        self.assertEqual(self.f.outbox.pending(), [])

    def test_second_parent_and_cycles_are_rejected(self):
        a, b, c = self.new_item("A", "epic"), self.new_item("B", "epic"), self.new_item("C")
        self.f.items.set_parent(c, a)
        with self.assertRaises(FactoryError) as caught:
            self.f.items.set_parent(c, b)
        self.assertEqual(caught.exception.code, "duplicate_parent")
        self.f.items.add_dependency(b, a)
        with self.assertRaises(FactoryError) as caught:
            self.f.items.add_dependency(a, b)
        self.assertEqual(caught.exception.code, "cycle")
        with self.assertRaises(FactoryError):
            self.f.items.set_parent(a, c)

    def test_parent_cannot_close_while_children_are_open(self):
        epic, story = self.new_item("Checkout epic", "epic"), self.new_item("Pay by card")
        self.f.items.set_parent(story, epic)
        unmet = lifecycle.unmet_for(self.f, self.f.items.get(epic), "done")
        self.assertTrue(any("child %s is not done" % story in u for u in unmet))


class S08_CustomWorkflows(TrackerCase):
    """Scenario 8. Custom Azure processes and GitHub Project statuses, distinct board/state semantics,
    mapping changes mid-run.

    Preconditions: an Azure process with non-default states and restricted transitions.
    Action: propose, approve and use a mapping; then change the provider workflow under it.
    Expected: mapping is derived, ambiguity is asked, multi-hop routes are used, and a changed workflow blocks visibly.
    """

    def setUp(self):
        super().setUp()
        self.fake = FakeAzure()
        self.az = AzureTracker(self.fake.org, self.fake.project, self.fake)
        bindings = self.f.bindings
        bindings["tracker"] = {"provider": "azure", "organization_url": self.fake.org, "project": self.fake.project}
        self.project.save("bindings", bindings)
        self.f = self.factory(tracker=self.az)

    def _item(self):
        key = self.new_item()
        self.f.items.update(key, {"tracker_fields": {"Custom.BusinessUnit": "Retail"}})
        return key

    def test_mapping_is_derived_from_discovered_states(self):
        proposal = mapping.propose(self.f.tracker_metadata(refresh=True))
        phases = proposal["types"]["feature"]["phases"]
        self.assertEqual(proposal["types"]["feature"]["native_type"], "Feature")
        story = proposal["types"]["story"]
        self.assertEqual(story["native_type"], "Product Backlog Item")
        self.assertEqual(story["phases"]["proposed"]["state"], "New")
        self.assertEqual(story["phases"]["ready"]["state"], "Approved")
        self.assertEqual(story["phases"]["in_progress"]["state"], "Committed")
        self.assertEqual(story["phases"]["review"]["state"], "In Review")
        self.assertEqual(story["phases"]["done"]["state"], "Done")
        self.assertEqual(story["dispositions"]["cancelled"]["state"], "Removed")
        self.assertFalse(proposal["valid"], "a proposal is not an approval")
        self.assertEqual(phases["done"]["state"], "Done")

    def test_ambiguous_mapping_needs_a_human_answer(self):
        process = {"Task": {"states": [("Backlog", "Proposed"), ("Triage", "Proposed"), ("Doing", "InProgress"),
                                       ("Verifying", "InProgress"), ("Shipped", "Completed"), ("Archived", "Completed")],
                            "transitions": None, "required": []}}
        fake = FakeAzure(process=process)
        proposal = mapping.propose(AzureTracker(fake.org, fake.project, fake).discover().data)
        self.assertTrue(any("'ready'" in q for q in proposal["questions"]))
        self.assertTrue(any("'done'" in q for q in proposal["questions"]))
        with self.assertRaises(FactoryError) as caught:
            mapping.approve(proposal, "owner")
        self.assertEqual(caught.exception.code, "mapping_ambiguous")
        meta = AzureTracker(fake.org, fake.project, fake).discover().data
        mapping.set_state(proposal, meta, "task", "done", "Shipped")
        self.assertEqual(proposal["types"]["task"]["phases"]["done"]["provenance"], "user")

    def test_restricted_transitions_are_walked_hop_by_hop(self):
        self.approve_mapping(self.f)
        key = self._item()
        self.f.items.update(key, {"type": "story"})
        self.to_review(key, f=self.f)
        self.flush(f=self.f)
        states = [c[3][-1]["value"] for c in self.fake.calls
                  if c[0] == "PATCH" and c[3] and c[3][-1]["path"] == "/fields/System.State"]
        self.assertEqual(states, ["Approved", "Committed", "In Review"])
        self.assertEqual(self.fake.items[1]["fields"]["System.State"], "In Review")
        self.assertEqual(self.f.items.get(key)["tracker"]["verified_phase"], "review")

    def test_internal_phase_is_kept_when_the_provider_state_is_coarser(self):
        self.approve_mapping(self.f)
        key = self._item()
        self.to_ready(key, f=self.f)
        self.flush(f=self.f)
        description = self.fake.items[1]["fields"]["System.Description"]
        self.assertIn("Factory phase: ready", description)
        self.assertEqual(self.fake.items[1]["fields"]["System.State"], "New")

    def test_workflow_change_mid_run_blocks_until_remapped(self):
        self.approve_mapping(self.f)
        key = self._item()
        self.f.items.update(key, {"type": "story"})
        self.to_ready(key, f=self.f)
        self.flush(f=self.f)
        spec = self.fake.process["Product Backlog Item"]
        spec["states"] = [(("Peer Review" if name == "In Review" else name), cat) for name, cat in spec["states"]]
        spec["transitions"]["Committed"] = ["Peer Review", "Approved", "Removed"]
        spec["transitions"]["Peer Review"] = spec["transitions"].pop("In Review")
        item = self.f.items.get(key)
        item["phase"] = "review"
        self.f.items.save(item)
        self.f.changed(item, "phase")
        summary = self.flush(f=self.f)
        blocked = self.f.outbox.pending(key)
        self.assertTrue(any(op["status"] == "blocked" for op in blocked), summary)
        self.assertFalse(self.f.mappings["tracker"]["valid"])
        self.assertTrue(any("In Review" in q for q in self.f.mappings["tracker"]["questions"]))
        self.assertIn("sync_blocked", self.f.items.get(key)["flags"])
        mappings = self.f.mappings
        meta = self.f.tracker_metadata()
        for phase in ("review", "awaiting_approval", "ready_to_merge"):
            for internal in ("story", "feature"):
                if mappings["tracker"]["types"][internal]["metadata_type"] == "Product Backlog Item":
                    mapping.set_state(mappings["tracker"], meta, internal, phase, "Peer Review")
        mapping.approve(mappings["tracker"], "owner", True)
        self.project.save("mappings", mappings)
        self.f.outbox.retry(key)
        self.flush(f=self.f)
        self.assertEqual(self.fake.items[1]["fields"]["System.State"], "Peer Review")
        self.assertNotIn("sync_blocked", self.f.items.get(key)["flags"])

    def test_github_project_status_is_not_issue_state(self):
        fake = FakeGitHub()
        tracker = GitHubTracker("acme", "shop", fake, {"id": "PVT_1", "status_field_id": "F1"})
        meta = tracker.discover().data
        proposal = mapping.propose(meta)
        phases = proposal["types"]["feature"]["phases"]
        self.assertEqual({phases[p]["state"] for p in lifecycle.PHASES[:-1]}, {"open"})
        self.assertEqual(phases["done"]["state"], "closed")
        issue = fake.add_issue("Export")
        self.assertTrue(tracker.set_project_status(issue["node_id"], "o3").ok)
        self.assertEqual(fake.issues[issue["number"]]["state"], "open", "a board move never closes the issue")


class S09_Deduplication(TrackerCase):
    """Scenario 9. Deduplication under concurrent workers, timed-out creation with unknown outcome,
    retry-safe comments, partial link failure.

    Preconditions: several workers with the same creation intent; provider calls that time out after taking effect.
    Action: run the workers and replay the outbox.
    Expected: one canonical item, no duplicate comments, failed links stay visible.
    """

    def test_concurrent_workers_create_exactly_one_item(self):
        key = self.new_item()
        self.tracker.create_delay = 0.05
        results, errors = [], []

        def worker():
            try:
                results.append(sync.ensure(self.factory(), key)["status"])
            except Exception as exc:  # pragma: no cover - reported through the assertion below
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.tracker.count("create"), 1)
        self.assertEqual(sorted(results), ["created"] + ["linked"] * 5)

    def test_duplicates_from_unsynchronized_clones_are_linked_never_deleted(self):
        key = self.new_item()
        clone_root = self.tmp / "clone"
        clone_project = Project(clone_root)
        install.install(clone_project)
        for name in ("bindings.json", "mappings.json", "policy.json"):
            (clone_project.config_dir / name).write_text((self.project.config_dir / name).read_text())
        clone_project.items_dir.mkdir(parents=True, exist_ok=True)
        (clone_project.items_dir / (key + ".json")).write_text((self.project.items_dir / (key + ".json")).read_text())
        (clone_project.cache_dir / "tracker-metadata.json").write_text(
            (self.project.cache_dir / "tracker-metadata.json").read_text())
        clone = self.factory(project=clone_project)
        original_find = self.tracker.find_by_correlation
        state = {"lag": 1}

        def lagging(correlation_id):
            if state["lag"] > 0:  # the other clone has not seen the first creation yet
                state["lag"] -= 1
                return base.Result(base.OK, {"items": [], "complete": True})
            return original_find(correlation_id)

        self.assertEqual(sync.ensure(self.f, key)["status"], "created")
        self.tracker.find_by_correlation = lagging
        self.tracker.search = lambda *a, **k: base.Result(base.OK, {"items": [], "complete": True})
        outcome = sync.ensure(clone, key)
        self.assertEqual(outcome["status"], "created")
        self.assertEqual(outcome["id"], "1", "the canonical item is the earliest one")
        self.assertEqual(sorted(self.tracker.state["items"]), ["1", "2"], "the duplicate is kept, not deleted")
        self.assertIn(["2", "1", "duplicate_of"], self.tracker.state["links"])
        self.assertTrue(any("Duplicate of" in c for c in self.tracker.state["comments"]["2"]))
        self.assertFalse(self.tracker.state["items"]["2"]["closed"], "closing duplicates needs explicit policy")
        self.assertEqual(clone.items.get(key)["tracker"]["duplicates"], ["2"])

    def test_timed_out_creation_is_reconciled_before_any_retry(self):
        key = self.new_item()
        self.tracker.fail_next("create", base.UNKNOWN, after_effect=True)
        outcome = sync.ensure(self.f, key)
        self.assertEqual(outcome["status"], "unknown_outcome")
        self.assertIsNone(self.f.items.get(key)["tracker"]["id"])
        self.assertEqual(self.f.outbox.pending(key)[0]["status"], "unknown")
        self.clock.advance(600)
        self.flush()
        self.assertEqual(self.tracker.count("create"), 1)
        self.assertEqual(self.f.items.get(key)["tracker"]["id"], "1")
        self.assertEqual(len(self.tracker.state["items"]), 1)

    def test_timed_out_creation_that_did_not_happen_is_retried_once(self):
        key = self.new_item()
        self.tracker.fail_next("create", base.UNKNOWN, after_effect=False)
        self.assertEqual(sync.ensure(self.f, key)["status"], "unknown_outcome")
        self.clock.advance(600)
        self.flush()
        self.assertEqual(len(self.tracker.state["items"]), 1)
        self.assertEqual(self.tracker.count("create"), 2)

    def test_comments_are_not_duplicated_when_the_outcome_was_unknown(self):
        key = self.new_item()
        self.to_ready(key)
        self.flush()
        self.tracker.fail_next("comment", base.UNKNOWN, after_effect=True)
        lifecycle.set_flag(self.f, key, "blocked", "waiting for the API contract")
        for _ in range(4):
            self.clock.advance(600)
            self.flush()
        blocked_comments = [c for c in self.tracker.state["comments"]["1"] if "Blocked" in c]
        self.assertEqual(len(blocked_comments), 1)
        self.assertEqual(self.f.outbox.pending(), [])

    def test_partial_link_failure_stays_visible_and_blocks_done(self):
        epic, story = self.new_item("Checkout epic", "epic"), self.new_item("Pay by card")
        other = self.new_item("Refund by card")
        self.f.items.set_parent(story, epic)
        self.f.items.add_dependency(story, other)
        for key in (epic, story, other):
            sync.ensure(self.f, key, decide="new")
        self.tracker.fail_next("relate", base.VALIDATION, times=1, message="link rejected")
        self.flush()
        pending = self.f.outbox.pending(story)
        self.assertEqual([(op["kind"], op["status"]) for op in pending], [("relate", "blocked")])
        self.assertEqual(len(self.tracker.state["links"]), 1, "the other link still succeeded")
        self.assertIn("sync_blocked", self.f.items.get(story)["flags"])
        unmet = lifecycle.unmet_for(self.f, self.f.items.get(story), "done")
        self.assertTrue(any("not synchronized" in u for u in unmet))


class S10_Failures(TrackerCase):
    """Scenario 10. Rate limits, transient outages, permanent errors, expired credentials, offline outbox replay,
    retry exhaustion.

    Preconditions: a linked item and a provider that fails in each way.
    Action: flush the outbox over time.
    Expected: Retry-After is honoured, backoff grows, permanent errors are not retried, exhaustion is a visible block.
    """

    def _linked(self):
        key = self.new_item()
        self.to_ready(key)
        self.flush()
        self.assertEqual(self.f.outbox.pending(), [])
        return key

    def _change(self, key):
        self.f.items.update(key, {"context": "changed %s" % self.clock.now.isoformat()})
        self.f.changed(self.f.items.get(key), "phase")

    def test_rate_limit_honours_retry_after(self):
        key = self._linked()
        self._change(key)
        self.tracker.fail_next("read", base.TRANSIENT, retry_after=120, message="rate limited")
        summary = sync.flush(self.f)
        self.assertEqual(summary["done"], [])
        reads = self.tracker.count("read")
        self.clock.advance(60)
        self.assertIn("retry not due", sync.flush(self.f)["waiting"][0]["reason"])
        self.assertEqual(self.tracker.count("read"), reads, "no call before Retry-After elapsed")
        self.clock.advance(61)
        self.assertEqual(len(sync.flush(self.f)["done"]), 1)

    def test_backoff_grows_and_is_capped(self):
        key = self._linked()
        self._change(key)
        op = self.f.outbox.pending(key)[0]
        delays = []
        for attempt in range(1, 5):
            op["attempts"] = attempt
            stamp = sync._backoff(self.f, op)
            delays.append((sync.parse_iso(stamp) - self.clock.now).total_seconds())
        self.assertTrue(all(b > a for a, b in zip(delays, delays[1:])), delays)
        op["attempts"] = 30
        capped = (sync.parse_iso(sync._backoff(self.f, op)) - self.clock.now).total_seconds()
        self.assertLessEqual(capped, self.f.policy["sync"]["backoff_cap_seconds"] + self.f.policy["sync"]["backoff_base_seconds"])

    def test_permanent_validation_error_is_not_retried(self):
        key = self._linked()
        self._change(key)
        before = self.tracker.count("patch")
        self.tracker.fail_next("patch", base.VALIDATION, times=5, message="field too long")
        self.flush()
        patches = self.tracker.count("patch")
        for _ in range(3):
            self.clock.advance(900)
            sync.flush(self.f)
        self.assertLessEqual(patches - before, 2, "one attempt plus one after refreshing metadata")
        self.assertEqual(self.tracker.count("patch"), patches)
        self.assertEqual(self.f.outbox.pending(key)[0]["status"], "blocked")

    def test_expired_credentials_block_without_retry(self):
        key = self._linked()
        self._change(key)
        self.tracker.fail_next("read", base.AUTH, times=9, message="token expired")
        summary = sync.flush(self.f)
        self.assertIn("auth_failure", summary["blocked"][0]["reason"])
        reads = self.tracker.count("read")
        self.clock.advance(900)
        sync.flush(self.f)
        self.assertEqual(self.tracker.count("read"), reads)
        self.tracker.failures = []
        self.f.outbox.retry(key)
        self.flush()
        self.assertEqual(self.f.outbox.pending(), [])

    def test_offline_work_queues_and_replays_without_claiming_completion(self):
        key = self.new_item()
        self.approve(key)
        self.tracker.fail_next("*", base.TRANSIENT, times=1000, message="network unreachable")
        self.assertEqual(sync.ensure(self.f, key)["status"], "queued")
        self.assertEqual(lifecycle.transition(self.f, key, "ready")["phase"], "ready")
        self.assertEqual(lifecycle.effective_status(self.f, self.f.items.get(key)), "ready")
        unmet = lifecycle.unmet_for(self.f, self.f.items.get(key), "done")
        self.assertTrue(any("tracker item is not created" in u for u in unmet))
        self.tracker.failures = []
        self.clock.advance(3600)
        self.flush()
        self.assertEqual(self.tracker.count("create"), 1)
        self.assertEqual(self.f.outbox.pending(), [])
        self.assertIn("Factory phase: ready", self.tracker.state["items"]["1"]["body"])

    def test_retry_exhaustion_becomes_a_visible_block(self):
        key = self._linked()
        self._change(key)
        self.tracker.fail_next("read", base.TRANSIENT, times=1000, message="503")
        for _ in range(self.f.policy["sync"]["max_attempts"] + 2):
            self.clock.advance(3600)
            sync.flush(self.f)
        op = self.f.outbox.pending(key)[0]
        self.assertEqual(op["status"], "blocked")
        self.assertEqual(op["attempts"], self.f.policy["sync"]["max_attempts"])
        self.assertIn("retries exhausted", op["last_error"])
        self.assertIn("sync_blocked", self.f.items.get(key)["flags"])
        self.assertNotEqual(self.f.items.get(key)["tracker"]["verified_phase"], None)
        outcomes = [e["outcome"] for e in self.f.outbox.ledger() if e.get("event") == "result" and e.get("kind") == "sync"]
        self.assertEqual(outcomes.count("done"), 1, "only the original sync succeeded; nothing was fabricated")


class S11_HumanChanges(TrackerCase):
    """Scenario 11. Human edits, stale revisions, reassignment, scope changes, pause/cancel, conflict resolution.

    Preconditions: a linked item that people also edit directly on the tracker.
    Action: synchronize after each kind of human change.
    Expected: human intent is preserved and escalated; stale factory state never overwrites it.
    """

    def _linked(self):
        key = self.new_item()
        self.to_ready(key)
        self.flush()
        return key

    def test_human_text_outside_the_managed_section_survives(self):
        key = self._linked()
        body = self.tracker.state["items"]["1"]["body"]
        self.tracker.human_edit("1", body="Customer note: also needed for the audit.\n\n" + body)
        self.f.items.update(key, {"context": "more context"})
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        after = self.tracker.state["items"]["1"]["body"]
        self.assertTrue(after.startswith("Customer note: also needed for the audit."))
        self.assertIn("more context", after)
        item = self.f.items.get(key)
        self.assertEqual(item["tracker"]["conflicts"][0]["kind"], "human_edit")
        self.assertIn("needs_attention", item["flags"])

    def test_stale_revision_is_detected_and_converges(self):
        key = self._linked()
        self.f.items.update(key, {"context": "v2"})
        self.f.changed(self.f.items.get(key), "phase")
        self.tracker.fail_next("patch", base.CONFLICT, message="revision changed")
        self.flush()
        self.assertIn("v2", self.tracker.state["items"]["1"]["body"])
        self.assertEqual(self.f.outbox.pending(), [])
        stale = self.tracker.patch("1", {"body": "overwrite"}, expected_revision="0")
        self.assertEqual(stale.status, base.CONFLICT)
        self.assertIn("v2", self.tracker.state["items"]["1"]["body"])

    def test_reassignment_is_pulled_not_overwritten(self):
        key = self._linked()
        self.tracker.human_edit("1", assignees=["maria"])
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        self.assertEqual(self.f.items.get(key)["owner"], "maria")
        self.assertEqual(self.tracker.state["items"]["1"]["assignees"], ["maria"])

    def test_human_close_pauses_the_item_instead_of_being_reverted(self):
        key = self._linked()
        self.tracker.human_edit("1", state="closed")
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        item = self.f.items.get(key)
        self.assertTrue(self.tracker.state["items"]["1"]["closed"], "the factory did not reopen it")
        self.assertIn("paused", item["flags"])
        self.assertEqual(item["tracker"]["conflicts"][0]["kind"], "human_close")
        self.assertGate(key, "in_progress", "paused")

    def test_human_state_move_is_respected(self):
        metadata = dict(DEFAULT_METADATA, types={"default": {
            "states": [{"name": "todo", "category": "proposed"}, {"name": "on hold", "category": "proposed"},
                       {"name": "doing", "category": "in_progress"}, {"name": "closed", "category": "completed"}],
            "transitions": None, "required_fields": []}})
        self.tracker = MockTracker(metadata=metadata)
        self.f = self.factory()
        self.approve_mapping()
        key = self._linked()
        self.tracker.human_edit("1", state="on hold")
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        self.assertEqual(self.tracker.state["items"]["1"]["state"], "on hold")
        self.assertEqual(self.f.items.get(key)["tracker"]["state_override"], "on hold")

    def test_scope_change_invalidates_approvals_and_blocks_progress(self):
        key = self._linked()
        self.assertTrue(self.f.approvals.valid("baseline", self.f.items.get(key)))
        self.f.items.add_ac(key, "Export includes refunded orders")
        self.assertIsNone(self.f.approvals.valid("baseline", self.f.items.get(key)))
        item = self.f.items.get(key)
        item["branches"].append("main")
        self.f.items.save(item)
        self.assertGate(key, "in_progress", "stale")
        self.approve(key)
        self.assertEqual(lifecycle.transition(self.f, key, "in_progress")["phase"], "in_progress")

    def test_pause_stops_consequential_actions_and_keeps_a_resume_path(self):
        key = self._linked()
        policy_mod.pause(self.f.policy, "owner", "release freeze")
        self.f.save_policy()
        f = self.factory()
        item = f.items.get(key)
        item["branches"].append("main")
        f.items.save(item)
        self.assertGate(key, "in_progress", "paused", f=f)
        decision, reason, _ = f.authorize("push", branch="feature/x")
        self.assertEqual(decision, "deny")
        self.assertIn("factory policy resume", reason)
        self.assertEqual(f.authorize("local_edit")[0], "allow", "local work may continue")
        policy_mod.resume(f.policy, "owner")
        f.save_policy()
        self.assertEqual(lifecycle.transition(self.factory(), key, "in_progress")["phase"], "in_progress")

    def test_cancellation_keeps_its_true_disposition(self):
        key = self._linked()
        lifecycle.close_as(self.f, key, "cancelled", "owner", "no longer needed")
        self.flush()
        item = self.f.items.get(key)
        remote = self.tracker.state["items"]["1"]
        self.assertEqual((item["disposition"], item["phase"]), ("cancelled", "ready"))
        self.assertEqual((remote["closed"], remote["state_reason"]), (True, "not_planned"))
        self.assertEqual(lifecycle.effective_status(self.f, item), "cancelled")
        self.assertGate(key, "in_progress", "disposition is final")

    def test_conflict_resolution_is_a_recorded_human_decision(self):
        key = self._linked()
        self.tracker.human_edit("1", state="closed")
        self.f.changed(self.f.items.get(key), "phase")
        self.flush()
        from support import cli
        code, out = cli(self.root, "tracker", "resolve", key, "--by", "owner", "--note", "closed on purpose",
                        "--action", "cancel")
        self.assertEqual(code, 0, out)
        item = Factory(Project(self.root)).items.get(key)
        self.assertEqual(item["disposition"], "cancelled")
        self.assertEqual(item["tracker"]["conflicts"], [])


if __name__ == "__main__":
    unittest.main()
