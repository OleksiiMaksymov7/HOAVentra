#!/usr/bin/env python3
"""SessionStart hook: give a new, resumed or compacted session the durable factory state.

Output is plain text added to the session context. It is short on purpose and contains no secrets.
"""
import json
import os
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))


def main():
    event = {}
    try:
        event = json.load(sys.stdin)
    except ValueError:
        pass
    try:
        from factorylib import install, lifecycle, migrate, models, policy
        from factorylib.core import Factory
        from factorylib.project import Project, factory_version
        factory = Factory(Project())
        if not factory.project.initialized:
            print("Software Factory %s is installed but not initialized in this project. "
                  "Run /factory-init to set it up." % factory_version())
            return 0
        config = factory.project.load("factory")
        pol = factory.policy
        lines = ["Software Factory %s | init: %s | mode: %s%s" % (
            factory_version(), config["init"]["status"], pol["mode"],
            " | PAUSED: %s" % (pol["paused"].get("reason") or "no reason") if policy.is_paused(pol) else "")]
        if pol.get("pending_approval"):
            lines.append("The autonomy policy is an unapproved default: finish /factory-init.")
        table = models.config(pol)
        lines.append("Models: delegate with `factory models route <agent> --item <KEY>` and pass its model. "
                     "Top tier (%s): %s." % (table["tiers"]["max"], {
                         "never": "not used", "ask": "only after a person approves one use",
                         "allow": "allowed after repeated failures, within the run budget"}[table["escalation"]["max_tier"]]))
        advice = models.session_advice(pol, event.get("model") if isinstance(event, dict) else None)
        if advice:
            lines.append("Tell the user once: " + advice)
        warning = install.verify_identity(factory.project)
        if warning:
            lines.append("WARNING: " + warning)
        if migrate.status(factory.project)["needed"]:
            lines.append("State schema needs migration: run `factory migrate run`.")
        run = factory.run_state()
        open_items = [i for i in factory.items.all() if i["phase"] != "done" and not i.get("disposition")]
        for item in open_items[:8]:
            marker = "*" if item["key"] == run.get("active_item") else "-"
            lines.append("%s %s [%s] %s" % (marker, item["key"], lifecycle.effective_status(factory, item), item["title"][:70]))
        ops = factory.outbox.pending()
        if ops:
            lines.append("%d tracker update(s) not synchronized (%d blocked, %d unknown outcome)." % (
                len(ops), len([o for o in ops if o["status"] == "blocked"]),
                len([o for o in ops if o["status"] == "unknown"])))
        for note in run.get("notes", [])[-3:]:
            lines.append("note %s: %s" % (note["at"], note["note"][:160]))
        lines.append("Before continuing factory work run `python3 .claude/factory/bin/factory resume` "
                     "; read the procedure it names in `workflow`, then follow its next_safe_action.")
        print("\n".join(lines)[:6000])
    except Exception as exc:
        print("Software Factory: state could not be read (%s). Run `python3 .claude/factory/bin/factory doctor`." % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
