#!/usr/bin/env python3
"""Lifecycle demonstration in a safe fixture.

Builds a throwaway project, copies the factory into it with `factory export`, and drives one feature
from setup to Done using the same CLI commands the workflows document. A mock tracker and a mock
hosting provider stand in for GitHub or Azure DevOps: nothing leaves this machine.

    python3 demo_lifecycle.py [--keep] [--quiet]

Exit code 0 only when every step behaved as expected, including the refusals.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE_CLI = os.path.join(os.path.dirname(HERE), "bin", "factory")
OWNER = "demo.owner"

GREET = 'def greet(name):\n    return "Hello, %s!" % name\n'
GREET_TEST = ("import unittest\n\nfrom greet import greet\n\n\nclass GreetTest(unittest.TestCase):\n"
              "    def test_greets_by_name(self):\n        self.assertEqual(greet('Ada'), 'Hello, Ada!')\n\n\n"
              "if __name__ == '__main__':\n    unittest.main()\n")


class Demo(object):
    def __init__(self, root, quiet=False):
        self.root, self.quiet, self.steps, self.failed = root, quiet, [], []
        self.cli = os.path.join(root, ".claude", "factory", "bin", "factory")
        self.env = dict(os.environ, FACTORY_ACTOR="demo-runner")
        for name in ("FACTORY_PROJECT_ROOT", "CLAUDE_PROJECT_DIR", "FACTORY_FAKE_NOW"):
            self.env.pop(name, None)

    def say(self, text):
        if not self.quiet:
            print(text)

    def sh(self, *args):
        proc = subprocess.run(list(args), cwd=self.root, capture_output=True, text=True, env=self.env)
        if proc.returncode != 0:
            raise RuntimeError("%s failed: %s" % (" ".join(args), proc.stderr.strip() or proc.stdout.strip()))
        return proc.stdout.strip()

    def factory(self, *args, **expect):
        """Run one factory command. expect: ok=True|False, has=<text that must appear in the output>."""
        proc = subprocess.run([sys.executable, "-B", self.cli] + list(args), cwd=self.root, capture_output=True,
                              text=True, env=self.env)
        try:
            out = json.loads(proc.stdout)
        except ValueError:
            out = {"raw": proc.stdout.strip() or proc.stderr.strip()}
        ok = proc.returncode == 0
        text = json.dumps(out)
        good = ok == expect.get("ok", True) and (expect.get("has") is None or expect["has"] in text)
        label = "ok     " if ok else "refused"
        note = expect.get("note") or (out.get("error") or out.get("message") or "" if not ok else "")
        self.say("  %s  factory %s%s" % (label, " ".join(_quote(a) for a in args), ("\n           -> " + str(note)[:220]) if note else ""))
        self.steps.append({"command": "factory " + " ".join(args), "exit": proc.returncode, "expected": good})
        if not good:
            self.failed.append({"command": "factory " + " ".join(args), "output": out, "expected": expect})
            self.say("           !! unexpected result: %s" % text[:600])
        return out

    def provider(self, number, **fields):
        """Stand in for the hosting provider: set what the provider would report for a pull request."""
        code = ("import sys, json; sys.path.insert(0, sys.argv[1]); from factorylib.adapters.mock import MockRepo; "
                "MockRepo(sys.argv[2]).set_pr(sys.argv[3], **json.loads(sys.argv[4]))")
        self.sh(sys.executable, "-B", "-c", code, os.path.join(self.root, ".claude", "factory", "lib"),
                os.path.join(self.root, ".factory", "cache", "mock-repo.json"), str(number), json.dumps(fields))
        self.say("  provider   pull request %s now reports %s" % (number, json.dumps(fields, sort_keys=True)))


def _quote(arg):
    return '"%s"' % arg if (" " in arg or not arg) else arg


def run(root, quiet=False):
    d = Demo(root, quiet)
    d.say("\n== 0. A new project, and the factory copied into it")
    d.sh("git", "init", "-q", "-b", "main", ".")
    d.sh("git", "config", "user.email", "demo@example.invalid")
    d.sh("git", "config", "user.name", "Demo")
    with open(os.path.join(root, "README.md"), "w") as handle:
        handle.write("# Demo product\n")
    subprocess.run([sys.executable, "-B", PACKAGE_CLI, "export", root], check=True, capture_output=True)
    d.say("  ok       factory export <demo project>   (only factory-owned files are copied)")

    d.say("\n== 1. Initialization (workflows/init.md)")
    d.factory("detect", "--no-probe")
    d.factory("policy", "check", "push", ok=False, note="not installed yet: nothing is authorized")
    d.factory("install")
    d.factory("policy", "check", "push", has='"ask"', note="default policy is a recommendation: external actions ask")
    d.factory("bind", "repo", "--provider", "mock", "--by", OWNER)
    d.factory("bind", "tracker", "--provider", "mock", "--by", OWNER)
    d.factory("tracker", "discover")
    d.factory("tracker", "map", "propose")
    d.factory("tracker", "map", "approve", "--by", OWNER, "--accept-proposals")
    d.factory("policy", "set-mode", "autonomous-development", "--by", OWNER)
    d.factory("policy", "check", "push", "--branch", "feature/x", has='"allow"')
    d.factory("init", "complete", "--by", OWNER, "--kind", "new")
    d.sh("git", "add", "-A")
    d.sh("git", "commit", "-q", "-m", "Initial commit with the factory")

    d.say("\n== 1b. Model use (workflows/init.md, step 7)")
    d.factory("models", "session", "sonnet", "--by", OWNER, note="new sessions in this project start on the standard tier")
    d.factory("models", "route", "factory-researcher", has='"haiku"', note="reading and research: fast tier")
    d.factory("models", "route", "factory-backend", has='"sonnet"', note="implementation: standard tier")
    d.factory("models", "route", "factory-reviewer", has='"opus"', note="independent review: deep tier")
    d.factory("models", "route", "factory-backend", "--failed", "2", has='"opus"', note="two failed rounds: one tier up")
    d.factory("models", "route", "factory-reviewer", "--failed", "2", has="needs a person",
              note="the top tier is offered to the person, never taken")

    d.say("\n== 2. Specification and baseline (workflows/feature-discovery.md)")
    item = d.factory("item", "new", "--type", "feature", "--title", "Greet a visitor by name")
    key = item.get("key", "FAC-0001")
    d.factory("item", "set", key, "--field", "problem=Visitors are greeted anonymously; a personal greeting is wanted.",
              "--list", "scope=A greet(name) function returning the greeting", "--list", "non_goals=None identified",
              "--list", "actors=Visitor", "--list", "scenarios=A visitor gives a name and reads the greeting")
    d.factory("item", "ac", "add", key, "--text", "Given the name Ada, when greet is called, then it returns 'Hello, Ada!'")
    d.factory("transition", key, "ready", ok=False, has="baseline", note="refused: the baseline is not approved")
    d.factory("approval", "record", key, "--kind", "baseline", "--by", OWNER, "--note", "approved as specified")

    d.say("\n== 3. Work item and tracker (workflows/work-items.md)")
    d.factory("transition", key, "ready", ok=False, has="missing", note="refused: the item is incomplete")
    d.factory("item", "set", key, "--field", "test_plan=Unit test for the criterion; full suite for regression.",
              "--field", "definition_of_done=Criterion proven, reviewed, merged through a pull request.",
              "--field", "dependencies_reviewed=true")
    d.factory("tracker", "ensure", key, has='"created"', note="searched first, nothing matched, created once")
    d.factory("tracker", "ensure", key, has='"linked"', note="second call links, it does not create a duplicate")
    d.factory("transition", key, "ready")

    d.say("\n== 4. Implementation (workflows/implementation.md)")
    d.factory("transition", key, "in_progress", ok=False, has="branch", note="refused: no working branch exists")
    base = d.sh("git", "rev-parse", "HEAD")
    branch = "feature/%s-greet" % key
    d.sh("git", "switch", "-q", "-c", branch)
    d.factory("item", "branch", key, branch, "--base", base, "--implementer", "factory-backend")
    d.factory("transition", key, "in_progress")
    for name, text in (("greet.py", GREET), ("test_greet.py", GREET_TEST)):
        with open(os.path.join(root, name), "w") as handle:
            handle.write(text)
    d.sh("git", "add", "greet.py", "test_greet.py")
    d.sh("git", "commit", "-q", "-m", "%s: greet a visitor by name" % key)
    head = d.sh("git", "rev-parse", "HEAD")
    d.factory("item", "head", key, head)
    d.factory("transition", key, "validation")

    d.say("\n== 5. Testing (workflows/testing.md)")
    d.factory("transition", key, "review", ok=False, has="test matrix", note="refused: the test matrix is not assessed")
    d.factory("item", "matrix", key, "unit=yes", "regression=yes", "component=no:single function, no module boundary",
              "integration=no:no collaborators", "database=no:no data access", "api=no:no service boundary",
              "e2e=no:no user-facing flow yet", "security=no:no input reaches a sensitive sink",
              "accessibility=no:no user interface", "performance=no:no hot path", "smoke=no:nothing is deployed",
              "experiential=no:no user interface to exercise")
    d.factory("transition", key, "review", ok=False, has="evidence", note="refused: no test evidence on this commit")
    test = subprocess.run([sys.executable, "-B", "-m", "unittest", "test_greet"], cwd=root, capture_output=True, text=True)
    result = "pass" if test.returncode == 0 else "fail"
    d.say("  ran        python3 -m unittest test_greet -> %s" % result)
    for level in ("unit", "regression"):
        d.factory("evidence", "add", key, "--kind", "test", "--level", level, "--result", result, "--ac", "AC-1",
                  "--command", "python3 -m unittest test_greet", "--environment", "local",
                  "--summary", (test.stderr.strip().splitlines() or ["no output"])[-1])
    d.factory("transition", key, "review")

    d.say("\n== 6. Independent review (workflows/review.md)")
    d.factory("evidence", "add", key, "--kind", "review", "--result", "pass", "--independent", "--actor",
              "factory-backend", "--summary", "reviewed by the implementer")
    d.factory("gate", key, "ready_to_merge", has="implementer", note="a review by the implementer does not count")
    d.factory("item", "finding", "add", key, "--severity", "low", "--title", "No handling of an empty name",
              "--detail", "greet('') returns 'Hello, !'", "--evidence", "greet.py:2",
              "--remediation", "Decide the behaviour in a follow-up item", "--source", "factory-reviewer")
    d.factory("evidence", "add", key, "--kind", "review", "--result", "pass", "--independent", "--actor",
              "factory-reviewer", "--summary", "criterion proven by test_greets_by_name; one low finding recorded")

    d.say("\n== 7. Pull request, CI and acceptance (workflows/delivery.md)")
    d.factory("evidence", "add", key, "--kind", "ci", "--result", "pass", ok=False,
              note="refused: CI results can only come from the provider")
    d.provider(1, head=head, state="open", draft=True, ci="pending", review="none")
    d.factory("item", "pr", key, "1", "--url", "mock://prs/1", "--acs", "AC-1")
    d.factory("pr", "sync", key)
    d.factory("transition", key, "ready_to_merge", ok=False, has="acceptance", note="refused: no acceptance, draft PR, CI pending")
    d.factory("transition", key, "awaiting_approval", note="a real approval is outstanding: final acceptance")
    d.factory("approval", "record", key, "--kind", "acceptance", "--by", OWNER, "--note", "accepted on the evidence shown")
    d.factory("transition", key, "ready_to_merge", ok=False, has="draft", note="refused: the pull request is still a draft")
    d.provider(1, draft=False, ci="pass", review="approved")
    d.factory("pr", "sync", key)
    d.factory("transition", key, "ready_to_merge")

    d.say("\n== 8. Merge (the person's step in this mode; here the person merges at the provider)")
    d.factory("policy", "check", "merge", "--branch", "main", has='"deny"',
              note="autonomous-development: merging is the person's step unless they grant it")
    d.factory("guard", "gh pr merge 1 --squash", has='"deny"', note="the hook would stop the factory from merging")
    d.factory("transition", key, "merged", ok=False, has="not merged", note="refused: the provider does not report a merge")
    d.sh("git", "switch", "-q", "main")
    d.sh("git", "merge", "-q", "--no-ff", "-m", "Merge %s" % branch, branch)
    merge_commit = d.sh("git", "rev-parse", "HEAD")
    d.provider(1, state="merged", merge_commit=merge_commit)
    d.factory("pr", "sync", key)
    d.factory("transition", key, "merged")

    d.say("\n== 9. Done (release is not required by this project's completion policy)")
    d.factory("outbox", "flush", key)
    d.factory("transition", key, "done")
    d.factory("outbox", "flush", key)
    status = d.factory("status", key)
    d.factory("item", "reopen", key, "--reason", "demonstration: delivered work can be reopened")
    d.factory("trace", "--write")
    d.factory("audit", "tail", "-n", "5")
    d.factory("portability")
    return {"ok": not d.failed, "steps": len(d.steps), "unexpected": d.failed, "item": key,
            "final_status_before_reopen": (status.get("items") or [status])[0] if isinstance(status, dict) else status}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keep", action="store_true", help="keep the demo project and print its path")
    parser.add_argument("--quiet", action="store_true", help="print only the JSON summary")
    args = parser.parse_args(argv)
    root = tempfile.mkdtemp(prefix="factory-demo-")
    try:
        summary = run(root, args.quiet)
    finally:
        if not args.keep:
            shutil.rmtree(root, ignore_errors=True)
    summary["project"] = root if args.keep else "(removed)"
    summary.pop("final_status_before_reopen", None) if args.quiet else None
    print(json.dumps({k: v for k, v in summary.items() if k != "final_status_before_reopen"}, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
