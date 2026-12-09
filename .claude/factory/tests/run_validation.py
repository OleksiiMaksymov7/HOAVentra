#!/usr/bin/env python3
"""Run the factory validation suite and report observed results per scenario.

    python3 run_validation.py [--report PATH.md] [--json PATH.json] [-v]

Exit code 0 only when every test passed. The report states what was observed in this run, on this
machine; it is generated, never written by hand.
"""
import argparse
import datetime
import json
import os
import platform
import re
import sys
import time
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "lib"))

SUPPORTING = {
    "MockContract": "Adapter contract: mock tracker",
    "GitHubContract": "Adapter contract: GitHub (fake at the gh CLI boundary)",
    "AzureContract": "Adapter contract: Azure DevOps (fake at the az CLI boundary)",
    "ErrorMapping": "Typed error mapping for provider failures",
    "PullRequestFacts": "Pull request, CI and review facts normalized from providers",
    "ManagedSection": "Managed section preserves human-written text",
    "ModelRouting": "Model routing: cheap tiers by default, escalation after failures, top tier only by approval",
    "FactoryCliPermissions": "Permission rules: routine factory commands run freely, decision commands always prompt",
}


class Recorder(unittest.TestResult):
    def __init__(self, verbose=False):
        super(Recorder, self).__init__()
        self.rows, self.verbose, self._started = [], verbose, {}

    def startTest(self, test):
        super(Recorder, self).startTest(test)
        self._started[test.id()] = time.time()

    def _add(self, test, outcome, detail=""):
        cls, method = type(test).__name__, getattr(test, "_testMethodName", str(test))
        self.rows.append({"class": cls, "test": method, "outcome": outcome, "detail": detail,
                          "seconds": round(time.time() - self._started.get(test.id(), time.time()), 3)})
        if self.verbose or outcome not in ("pass", "skipped"):
            sys.stderr.write("%-7s %s.%s\n" % (outcome, cls, method))
            if detail and outcome != "skipped":
                sys.stderr.write(detail + "\n")

    def addSuccess(self, test):
        super(Recorder, self).addSuccess(test)
        self._add(test, "pass")

    def addFailure(self, test, err):
        super(Recorder, self).addFailure(test, err)
        self._add(test, "fail", self._exc_info_to_string(err, test))

    def addError(self, test, err):
        super(Recorder, self).addError(test, err)
        self._add(test, "error", self._exc_info_to_string(err, test))

    def addSkip(self, test, reason):
        super(Recorder, self).addSkip(test, reason)
        self._add(test, "skipped", reason)


def _docs(suite, found=None):
    """Map test class name -> parsed class docstring."""
    found = {} if found is None else found
    for entry in suite:
        if isinstance(entry, unittest.TestSuite):
            _docs(entry, found)
        else:
            found.setdefault(type(entry).__name__, _parse(type(entry).__doc__ or ""))
    return found


def _parse(doc):
    lines = [l.strip() for l in doc.strip().splitlines()]
    head = []
    while lines and lines[0]:
        head.append(lines.pop(0))   # the title is the whole first paragraph, however it is wrapped
    out = {"title": re.sub(r"^Scenario \d+\.\s*", "", " ".join(head))}
    current = None
    for line in lines:
        match = re.match(r"^(Preconditions|Action|Expected):\s*(.*)$", line)
        if match:
            current = match.group(1).lower()
            out[current] = match.group(2)
        elif current and line:
            out[current] += " " + line
        elif not line:
            current = None
    return out


def _words(name):
    return name[5:].replace("_", " ") if name.startswith("test_") else name


def collect(verbose=False):
    suite = unittest.defaultTestLoader.discover(HERE, pattern="test_*.py", top_level_dir=HERE)
    docs = _docs(suite)
    recorder = Recorder(verbose)
    started = time.time()
    suite.run(recorder)
    groups = {}
    for row in recorder.rows:
        groups.setdefault(row["class"], []).append(row)
    scenarios, supporting = [], []
    for cls in sorted(groups):
        rows = groups[cls]
        counts = {k: len([r for r in rows if r["outcome"] == k]) for k in ("pass", "fail", "error", "skipped")}
        entry = dict(docs.get(cls, {}), **{"class": cls, "tests": rows, "counts": counts,
                                           "result": "pass" if counts["fail"] + counts["error"] == 0 and counts["pass"]
                                           else "fail"})
        match = re.match(r"^S(\d{2})_", cls)
        if match:
            entry["id"] = int(match.group(1))
            scenarios.append(entry)
        else:
            entry["title"] = SUPPORTING.get(cls, entry.get("title") or cls)
            supporting.append(entry)
    total = {k: len([r for r in recorder.rows if r["outcome"] == k]) for k in ("pass", "fail", "error", "skipped")}
    version_file = os.path.join(os.path.dirname(HERE), "VERSION")
    return {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "factory_version": open(version_file).read().strip() if os.path.exists(version_file) else "unknown",
        "python": platform.python_version(), "platform": "%s %s" % (platform.system(), platform.machine()),
        "seconds": round(time.time() - started, 2), "total": total, "tests_run": len(recorder.rows),
        "ok": total["fail"] + total["error"] == 0 and total["pass"] > 0,
        "scenarios": sorted(scenarios, key=lambda s: s["id"]), "supporting": supporting,
    }


def markdown(report):
    total = report["total"]
    out = [
        "# Validation: scenarios and observed results",
        "",
        "Generated by `factory selftest --report <path>`. Do not edit by hand: rerun to refresh.",
        "",
        "| | |",
        "|---|---|",
        "| Run at (UTC) | %s |" % report["generated_at"],
        "| Factory version | %s |" % report["factory_version"],
        "| Python | %s on %s |" % (report["python"], report["platform"]),
        "| Tests | %d run: %d passed, %d failed, %d errors, %d skipped, in %s s |" % (
            report["tests_run"], total["pass"], total["fail"], total["error"], total["skipped"], report["seconds"]),
        "| Overall | **%s** |" % ("PASS" if report["ok"] else "FAIL"),
        "",
        "## What this run does and does not prove",
        "",
        "- The factory engine (state, gates, policy, hooks, synchronization, recovery, installation, upgrade)",
        "  ran for real against temporary projects and temporary git repositories.",
        "- GitHub and Azure DevOps were **not contacted**. Their adapters ran against fakes placed at the",
        "  `gh` and `az` command boundary, so request building, response parsing, pagination and error",
        "  mapping are exercised, while the providers' real behaviour is not. Nothing was created remotely.",
        "- Hooks were executed as subprocesses with the JSON a session would send. This suite does not start",
        "  Claude Code, so skill, workflow and agent instructions are not exercised by it. The manual check",
        "  that Claude Code loads the skills, agents and hooks, and the one end-to-end session that was",
        "  observed while the package was prepared, are in `OPERATIONS.md`, \"Verify in a session\".",
        "- The lifecycle demonstration (`factory demo`, also run by scenario 12) drives the real CLI with the",
        "  commands the workflows document, in a temporary git repository with the mock provider.",
        "",
        "## Scenario summary",
        "",
        "| # | Scenario | Tests | Observed |",
        "|---|---|---|---|",
    ]
    for s in report["scenarios"]:
        out.append("| %d | %s | %d | %s |" % (s["id"], s.get("title", s["class"]).rstrip("."),
                                              len(s["tests"]), _verdict(s)))
    out += ["", "## Supporting suites", "", "| Suite | Tests | Observed |", "|---|---|---|"]
    for s in report["supporting"]:
        out.append("| %s | %d | %s |" % (s["title"], len(s["tests"]), _verdict(s)))
    out += ["", "## Scenario detail", ""]
    for s in report["scenarios"]:
        out += ["### Scenario %d: %s" % (s["id"], s.get("title", s["class"]).rstrip(".")), ""]
        for label in ("preconditions", "action", "expected"):
            if s.get(label):
                out.append("- **%s:** %s" % (label.capitalize(), s[label]))
        out += ["- **Observed:** %s (`%s`)" % (_verdict(s), s["class"]), "", "| Check | Observed |", "|---|---|"]
        for row in s["tests"]:
            out.append("| %s | %s |" % (_words(row["test"]), row["outcome"]))
        out.append("")
    failures = [r for s in report["scenarios"] + report["supporting"] for r in s["tests"]
                if r["outcome"] in ("fail", "error")]
    if failures:
        out += ["## Failures", ""]
        for row in failures:
            out += ["### %s.%s" % (row["class"], row["test"]), "", "```", row["detail"].strip(), "```", ""]
    return "\n".join(out).rstrip() + "\n"


def _verdict(entry):
    counts = entry["counts"]
    if entry["result"] == "pass":
        return "pass (%d/%d)" % (counts["pass"], len(entry["tests"]))
    return "**FAIL** (%d failed, %d errors of %d)" % (counts["fail"], counts["error"], len(entry["tests"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", help="write a markdown report to this path")
    parser.add_argument("--json", dest="json_path", help="write the full result as JSON to this path")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    for target in (args.report, args.json_path):
        folder = os.path.dirname(os.path.abspath(target)) if target else None
        if folder and not os.path.isdir(folder):
            print(json.dumps({"ok": False, "error": "bad_path", "message":
                              "Cannot write %s: the folder %s does not exist. The path is relative to the "
                              "current directory." % (target, folder)}, indent=2))
            return 2
    report = collect(args.verbose)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as handle:
            handle.write(markdown(report))
    if args.json_path:
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
    summary = {"ok": report["ok"], "tests_run": report["tests_run"], "total": report["total"],
               "seconds": report["seconds"],
               "scenarios": {"S%02d" % s["id"]: s["result"] for s in report["scenarios"]},
               "supporting": {s["class"]: s["result"] for s in report["supporting"]},
               "report": args.report, "json": args.json_path}
    print(json.dumps(summary, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
