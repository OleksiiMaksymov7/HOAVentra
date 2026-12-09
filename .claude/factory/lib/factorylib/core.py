"""The Factory facade: one object that wires project state, policy, adapters and the outbox."""
import random

from . import adapters as adapter_registry
from . import audit, lifecycle, policy as policy_mod
from .items import Approvals, Evidence, ItemStore
from .project import Project
from .util import FactoryError, now_iso, read_json, write_json

EMPTY_BINDINGS = {"schema_version": 1, "repo": {"provider": None}, "tracker": {"provider": None}}


class Factory(object):
    def __init__(self, project=None, adapters=None, rng=None):
        self.project = project or Project()
        self.adapters = adapters or {}
        self.rng = rng or random.Random()
        self.items = ItemStore(self.project)
        self.approvals = Approvals(self.project)
        self.evidence = Evidence(self.project)
        self._policy = None
        self._outbox = None

    # ------------------------------------------------------------ configuration
    @property
    def policy(self):
        if self._policy is None:
            self.project.require_initialized()
            self._policy = self.project.load("policy")
            if self._policy is None:
                raise FactoryError("No policy is recorded. Run `factory policy set-mode <mode> --by <name>`.",
                                   code="no_policy")
        return self._policy

    def save_policy(self):
        self.project.save("policy", self._policy)

    @property
    def bindings(self):
        return self.project.load("bindings", None) or dict(EMPTY_BINDINGS)

    @property
    def mappings(self):
        return self.project.load("mappings", None) or {"schema_version": 1}

    def tracker_bound(self):
        return (self.bindings.get("tracker") or {}).get("provider") in adapter_registry.TRACKER_PROVIDERS

    def tracker(self):
        tracker = adapter_registry.tracker_for(self)
        if tracker is None:
            raise FactoryError("No tracker is bound. Run `factory bind tracker ...`.", code="no_tracker")
        return tracker

    def repo(self):
        return adapter_registry.repo_for(self)

    def tracker_metadata(self, refresh=False, cached_only=False):
        """Discovered tracker workflow metadata, cached because it is ephemeral and re-discoverable."""
        path = self.project.cache_dir / "tracker-metadata.json"
        if not refresh:
            cached = read_json(path, None)
            if cached is not None or cached_only:
                return cached or {}
        result = self.tracker().discover()
        if not result.ok:
            raise FactoryError("Tracker discovery failed (%s): %s" % (result.status, result.message),
                               code="discovery_failed", details=result.to_dict())
        result.data["discovered_at"] = now_iso()
        write_json(path, result.data, keep_backup=False)
        return result.data

    @property
    def outbox(self):
        if self._outbox is None:
            from .sync import Outbox
            self._outbox = Outbox(self)
        return self._outbox

    # ------------------------------------------------------------ authority
    def authorize(self, action, **ctx):
        return policy_mod.authorize(self.policy, action, ctx)

    def require(self, action, **ctx):
        decision, reason, ref = self.authorize(action, **ctx)
        audit.record(self.project, "authorize:%s" % action, decision, reason=reason, policy_ref=ref)
        if decision != "allow":
            raise FactoryError("Not authorized: %s" % reason, code="not_authorized",
                               details={"action": action, "decision": decision})
        return ref

    # ------------------------------------------------------------ change notification
    def changed(self, item, event):
        """Every meaningful local change lands here: queue tracker sync and refresh the run checkpoint."""
        from .sync import enqueue_change
        enqueue_change(self, item, event)
        self.checkpoint(active_item=item["key"])

    def checkpoint(self, **updates):
        path = self.project.state_dir / "run.json"
        run = read_json(path, None) or {"schema_version": 1, "started_at": now_iso(), "notes": [],
                                        "items_completed": [], "active_item": None}
        run.update(updates)
        run.update(updated_at=now_iso(), run_id=self.project.run_id)
        write_json(path, run)
        return run

    def run_state(self):
        return read_json(self.project.state_dir / "run.json", None) or {}

    def next_action(self, item):
        """The next safe step for an item, computed from recorded facts rather than remembered narration."""
        if item.get("disposition"):
            return "none: the item is %s" % item["disposition"]
        for flag in lifecycle.STOP_FLAGS:
            if item["flags"].get(flag):
                return "resolve '%s': %s" % (flag, item["flags"][flag].get("reason"))
        if item["tracker"].get("conflicts"):
            return "resolve tracker conflict: %s" % item["tracker"]["conflicts"][0]["detail"]
        if item["phase"] == "done":
            if self.tracker_bound() and not item.get("done_verified"):
                return "run `factory outbox flush` until the tracker shows the item as done"
            return "none: done"
        forward = [p for p in lifecycle.ALLOWED[item["phase"]] if lifecycle.is_forward(item["phase"], p)]
        best, best_unmet = None, None
        for target in forward:
            unmet = lifecycle.check(self, item, target)
            if not unmet:
                return "ready to move to '%s': run `factory transition %s %s`" % (target, item["key"], target)
            if best_unmet is None or len(unmet) < len(best_unmet):
                best, best_unmet = target, unmet
        return "to reach '%s': %s" % (best, "; ".join(best_unmet))
