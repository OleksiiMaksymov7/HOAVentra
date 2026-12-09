#!/usr/bin/env python3
"""PreToolUse hook: deterministic policy enforcement for consequential tool calls.

Reads the hook JSON on stdin. Prints a permission decision only when the factory has one:
  deny  - the action is not authorized, or a recorded gate is unmet;
  ask   - a person must confirm this instance;
  allow - only when the policy sets hook_auto_allow; otherwise the hook stays silent and
          Claude Code's own permission rules apply.
A broken hook must never silently approve a consequential action, so internal errors on
commands that look consequential become "ask".
"""
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "lib"))

_RISKY = re.compile(r"\b(git\s+(-\S+\s+\S+\s+)*push|gh\s|az\s|kubectl|helm|terraform|pulumi|deploy|publish|rm\s+-r)")


def emit(decision, reason):
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                             "permissionDecisionReason": "[factory] " + reason}}))


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    tool, tool_input = event.get("tool_name") or "", event.get("tool_input") or {}
    try:
        from factorylib import audit, guard
        from factorylib.core import Factory
        from factorylib.project import Project
        factory = Factory(Project())
        if not factory.project.initialized:
            return 0
        decision, reason = guard.evaluate(factory, tool, tool_input, event.get("cwd"))
        if decision in ("deny", "ask"):
            audit.record(factory.project, "hook:%s" % tool, decision, reason=reason,
                         before={"command": tool_input.get("command") or tool_input.get("file_path")},
                         actor=event.get("agent_type") or "session")
            emit(decision, reason)
        elif decision == "allow" and factory.policy.get("hook_auto_allow"):
            emit("allow", reason)
    except Exception as exc:  # fail closed for anything that looks consequential
        text = str(tool_input.get("command") or "")
        if tool.startswith("mcp__") or _RISKY.search(text):
            emit("ask", "The factory guard failed (%s); confirm this action manually." % exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
