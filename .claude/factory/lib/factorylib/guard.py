"""Classify tool calls into policy actions and decide allow / ask / deny.

This is deterministic enforcement that does not depend on what an agent says it is doing.
It is best-effort pattern matching, not a sandbox: provider-side protections (branch rules,
required reviewers, environment approvals) remain the real security boundary.
"""
import os
import re
import shlex

from . import lifecycle
from .project import _git

_WRAPPERS = {"sudo", "env", "command", "time", "nohup", "exec", "builtin", "nice"}
_CLOSING = re.compile(r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\s*:?\s+((\w[\w.-]*/)?[\w.-]+)?#\d+")
_SECRET_FILES = re.compile(
    r"(^|/)(\.env(\.(?!example|sample|template|dist)[\w.-]+)?|\.netrc|\.pgpass|id_rsa|id_ed25519|id_ecdsa|"
    r"credentials|[\w.-]+\.pem|[\w.-]+\.pfx|[\w.-]+\.p12)$")
_TOKEN_COMMANDS = (("gh", "auth", "token"), ("az", "account", "get-access-token"),
                   ("security", "find-generic-password"), ("security", "find-internet-password"),
                   ("gcloud", "auth", "print-access-token"), ("aws", "configure", "get"))
_HUMAN_DECISIONS = (("policy", "grant"), ("policy", "set-mode"), ("policy", "gate"), ("policy", "resume"),
                    ("policy", "set"), ("approval", "record"), ("item", "cancel"), ("item", "duplicate"),
                    ("tracker", "map"), ("tracker", "resolve"), ("init", "complete"), ("init", "rebind"),
                    ("models", "approve-max"), ("models", "session"), ("upgrade",), ("export",), ("bind",))
_DENY_STATE = (".factory/config/policy.json", ".factory/state/approvals.jsonl", ".factory/state/evidence/",
               ".factory/state/ledger.jsonl", ".factory/audit/")
_ASK_STATE = (".factory/", ".claude/settings.json", ".claude/settings.local.json", ".claude/factory/hooks/",
              ".claude/factory/lib/", ".claude/factory/bin/")
_WRITE_HINT = re.compile(r"(>|\btee\b|\bsed\b.*-i|\brm\b|\bmv\b|\bcp\b|\btruncate\b|\bdd\b|\bpython3?\b|\bperl\b|\bnode\b)")
_INSTALL = {
    "npm": ("install", "i", "add", "ci", "update"), "pnpm": ("install", "i", "add", "update"),
    "yarn": ("add", "install", "up"), "pip": ("install",), "pip3": ("install",), "uv": ("add", "sync"),
    "poetry": ("add", "install", "update"), "cargo": ("add", "install"), "go": ("get", "install"),
    "gem": ("install",), "bundle": ("install", "add"), "composer": ("require", "install", "update"),
    "brew": ("install", "upgrade"), "apt": ("install",), "apt-get": ("install",), "dotnet": ("restore",),
}
_DEPLOY = {
    "kubectl": ("apply", "delete", "rollout", "scale", "patch", "replace", "create", "set"),
    "helm": ("install", "upgrade", "uninstall", "rollback"), "vercel": ("deploy", "--prod", "promote"),
    "netlify": ("deploy",), "fly": ("deploy",), "flyctl": ("deploy",), "firebase": ("deploy",),
    "serverless": ("deploy", "remove"), "sls": ("deploy", "remove"), "eas": ("submit", "update"),
    "twine": ("upload",), "wrangler": ("deploy", "publish"), "heroku": ("releases:rollback", "container:release"),
}
_INFRA = {"terraform": ("apply", "destroy", "import"), "tofu": ("apply", "destroy", "import"),
          "pulumi": ("up", "destroy", "refresh"), "cdk": ("deploy", "destroy"), "bicep": ("deploy",)}
_AZ_READ = ("show", "list", "version", "login", "logout", "help", "query", "find", "wait", "exists", "account")
_ENV_FLAGS = ("--environment", "--env", "-e", "--stage", "--context", "--namespace", "-n", "--target", "--slot")


def finding(action=None, rule=None, reason="", **ctx):
    return {"action": action, "rule": rule, "reason": reason, "ctx": ctx}


# ------------------------------------------------------------------ parsing
def split_segments(command):
    """Split a shell line into simple commands, respecting quotes. Substitutions are scanned too."""
    segments, current, quote, i = [], [], None, 0
    text = command or ""
    while i < len(text):
        ch = text[i]
        if quote:
            current.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                current.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            current.append(ch)
        elif ch == "\\" and i + 1 < len(text):
            current.append(ch + text[i + 1])
            i += 1
        elif ch in ";\n" or text.startswith("&&", i) or text.startswith("||", i) or ch in "|&":
            segments.append("".join(current))
            current = []
            if text.startswith("&&", i) or text.startswith("||", i):
                i += 1
        else:
            current.append(ch)
        i += 1
    segments.append("".join(current))
    for inner in re.findall(r"\$\(([^()]*)\)", text) + re.findall(r"`([^`]*)`", text):
        segments.extend(split_segments(inner))
    return [s.strip() for s in segments if s.strip()]


def tokenize(segment):
    try:
        tokens = shlex.split(segment, posix=True)
    except ValueError:
        tokens = segment.split()
    while tokens and (re.match(r"^[A-Za-z_]\w*=", tokens[0]) or tokens[0] in _WRAPPERS):
        tokens = tokens[1:]
    return tokens


def _positionals(tokens, value_flags=()):
    out, skip = [], False
    for token in tokens:
        if skip:
            skip = False
            continue
        if token.startswith("-"):
            if token in value_flags:
                skip = True
            continue
        out.append(token)
    return out


def _flag_value(tokens, names):
    for index, token in enumerate(tokens):
        for name in names:
            if token == name and index + 1 < len(tokens):
                return tokens[index + 1]
            if token.startswith(name + "="):
                return token.split("=", 1)[1]
    return None


def _environment(tokens):
    if "--prod" in tokens or "--production" in tokens:
        return "production"
    return _flag_value(tokens, _ENV_FLAGS)


# ------------------------------------------------------------------ classifiers
def _git_push(tokens, cwd):
    args = tokens[tokens.index("push") + 1:]
    force = any(a in ("-f", "--force", "--force-if-includes") or a.startswith("--force-with-lease") for a in args)
    delete = "--delete" in args or "-d" in args
    positional = _positionals(args, ("--repo", "-o", "--push-option", "--receive-pack", "--exec"))
    refspecs = positional[1:]
    branch = None
    for spec in refspecs:
        if spec.startswith("+"):
            force, spec = True, spec[1:]
        if spec.startswith(":"):
            delete, spec = True, spec[1:]
        branch = spec.split(":")[-1] if spec else branch
    if not branch or branch == "HEAD":
        branch = _git(cwd or ".", "rev-parse", "--abbrev-ref", "HEAD")
    branch = (branch or "").replace("refs/heads/", "") or None
    found = [finding("push", branch=branch, force=force)]
    if delete or "--mirror" in args or "--all" in args:
        found.append(finding(rule="ask", reason="This push deletes or rewrites remote branches in bulk."))
    if "--no-verify" in args:
        found.append(finding(rule="ask", reason="--no-verify skips repository checks; a human must confirm."))
    return found


def _classify_git(tokens, cwd):
    args = tokens[1:]
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in ("-C", "-c", "--git-dir", "--work-tree") else args[1:]
    if not args:
        return []
    sub, rest = args[0], args[1:]
    if sub == "push":
        return _git_push(args, cwd)
    if sub == "commit":
        found = [finding("commit")]
        if "--no-verify" in rest or "-n" in rest:
            found.append(finding(rule="ask", reason="--no-verify skips commit checks; a human must confirm."))
        return found
    destructive = (
        (sub == "reset" and "--hard" in rest) or (sub == "clean" and any(r.startswith("-") and "f" in r for r in rest))
        or (sub == "checkout" and ("--" in rest or "." in rest)) or (sub == "restore" and "--staged" not in rest)
        or (sub == "stash" and rest[:1] in (["drop"], ["clear"])) or (sub == "branch" and "-D" in rest)
        or (sub == "worktree" and rest[:1] == ["remove"] and "--force" in rest))
    if destructive:
        return [finding(rule="ask", reason="`git %s` can discard uncommitted or unmerged work; a human must confirm."
                        % " ".join([sub] + rest[:2]))]
    if sub == "config" and any(r.startswith("core.hooksPath") for r in rest):
        return [finding(rule="ask", reason="Changing core.hooksPath can disable repository checks.")]
    return []


def _gh_api(rest):
    method = (_flag_value(rest, ("-X", "--method")) or "").upper()
    has_fields = any(r in ("-f", "-F", "--field", "--raw-field", "--input") for r in rest)
    if not method:
        method = "POST" if has_fields else "GET"
    path = (_positionals(rest, ("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input", "-H",
                               "--header", "-q", "--jq", "-t", "--template", "--hostname", "--cache")) or [""])[0]
    joined = " ".join(rest)
    if path == "graphql":
        return [finding(rule="ask", reason="GraphQL mutation through `gh api`; a human must confirm.")] \
            if re.search(r"\bmutation\b", joined) else []
    if method == "GET":
        return []
    if "/protection" in path or "/rulesets" in path:
        return [finding(rule="deny", reason="Changing branch protection or rulesets weakens mandatory gates.")]
    if re.search(r"/pulls/\d+/merge", path):
        return [finding("merge", pr=re.search(r"/pulls/(\d+)", path).group(1))]
    if re.search(r"/pulls/\d+/reviews", path):
        return [finding("pr_approve" if "APPROVE" in joined.upper() else "pr_create")]
    if "/pulls" in path:
        return [finding("pr_create")]
    if "/issues" in path or "/labels" in path or "/milestones" in path:
        if method == "PATCH" and re.search(r"state=closed|\"state\":\s*\"closed\"", joined):
            match = re.search(r"/issues/(\d+)", path)
            return [finding("tracker_write", close=match.group(1) if match else None)]
        return [finding("tracker_write")]
    if "/releases" in path:
        return [finding("release_create")]
    if "/deployments" in path or "/dispatches" in path:
        return [finding("deploy", environment=None)]
    if method == "DELETE" and re.match(r"/?repos/[^/]+/[^/]+/?$", path):
        return [finding(rule="deny", reason="Deleting a repository is never performed by the factory.")]
    return [finding(rule="ask", reason="Unclassified write through `gh api %s %s`." % (method, path))]


def _classify_gh(tokens):
    args = [t for t in tokens[1:]]
    if len(args) < 1:
        return []
    group, sub, rest = args[0], (args[1] if len(args) > 1 else ""), args[2:]
    if group == "api":
        return _gh_api(args[1:])
    if group == "auth":
        return [finding(rule="deny", reason="Printing a token exposes a secret; check `gh auth status` instead.")] \
            if sub == "token" else []
    if group == "pr":
        number = (_positionals(rest, ("-R", "--repo", "-b", "--body", "-t", "--title", "-B", "--base", "-H", "--head",
                                      "-F", "--body-file", "--subject", "--match-head-commit")) or [None])[0]
        if sub == "merge":
            found = [finding("merge", pr=number)]
            if "--admin" in rest:
                found.append(finding(rule="deny", reason="--admin bypasses branch protection; this is never allowed."))
            return found
        if sub == "review":
            return [finding("pr_approve", pr=number)] if "--approve" in rest or "-a" in rest else [finding("pr_create")]
        if sub in ("create", "edit", "ready", "comment", "close", "reopen", "update-branch"):
            found = [finding("pr_create")]
            body = _flag_value(rest, ("-b", "--body")) or ""
            if sub in ("create", "edit") and _CLOSING.search(body + " " + (_flag_value(rest, ("-t", "--title")) or "")):
                found.append(finding("closing_keyword"))
            return found
        return []
    if group == "issue":
        if sub in ("create", "edit", "comment", "reopen", "pin", "unpin", "lock", "unlock", "develop", "transfer"):
            return [finding("tracker_write")]
        if sub == "close":
            return [finding("tracker_write", close=(_positionals(rest, ("-R", "--repo", "-c", "--comment", "-r",
                                                                         "--reason")) or [None])[0])]
        if sub == "delete":
            return [finding(rule="ask", reason="Deleting an issue is irreversible; the factory never does it unasked.")]
        return []
    if group in ("label", "project") and sub not in ("list", "view", "field-list", "item-list", ""):
        if sub in ("delete", "field-delete", "field-create", "create", "close", "copy") and group == "project":
            return [finding(rule="ask", reason="Changing GitHub Project structure needs administrative approval.")]
        return [finding("tracker_write")]
    if group == "release" and sub in ("create", "edit", "delete", "upload"):
        return [finding("release_create")]
    if group == "workflow" and sub == "run":
        return [finding("deploy", environment=_environment(rest))]
    if group == "run" and sub in ("rerun", "cancel"):
        return [finding("push", branch=None, force=False)]
    if group == "repo":
        if sub == "delete":
            return [finding(rule="deny", reason="Deleting a repository is never performed by the factory.")]
        if sub in ("create", "edit", "rename", "archive", "fork", "sync"):
            return [finding(rule="ask", reason="`gh repo %s` publishes or changes a repository; a human must confirm." % sub)]
    if group in ("secret", "variable") and sub in ("set", "delete", "remove"):
        return [finding("infrastructure", environment=_environment(rest))]
    return []


def _classify_az(tokens):
    args = tokens[1:]
    words = [a for a in args if not a.startswith("-")]
    joined = " ".join(args)
    if not words:
        return []
    if words[:2] == ["account", "get-access-token"]:
        return [finding(rule="deny", reason="Printing an access token exposes a secret.")]
    if words[0] == "rest" or words[:2] == ["devops", "invoke"]:
        method = (_flag_value(args, ("--method", "-m", "--http-method")) or "get").lower()
        if method == "get":
            return []
        url = _flag_value(args, ("--url", "--uri", "-u")) or joined
        if "/wit/" in url or "workitems" in url.lower():
            return [finding("tracker_write")]
        if "pullrequests" in url.lower():
            return [finding("pr_create")]
        return [finding(rule="ask", reason="Unclassified write through `az %s`." % words[0])]
    if words[0] == "boards":
        verb = words[-1] if words[-1] in ("create", "update", "delete", "add", "remove") else None
        if words[1:2] == ["work-item"] and verb:
            if verb == "delete":
                return [finding(rule="ask", reason="Deleting a work item; the factory never deletes items unasked.")]
            return [finding("tracker_write", close_state=_flag_value(args, ("--state",)),
                            close=_flag_value(args, ("--id",)))]
        if verb:
            return [finding(rule="ask", reason="Changing areas, iterations or board structure needs administrative approval.")]
        return []
    if words[:2] == ["repos", "pr"]:
        verb = words[2] if len(words) > 2 else ""
        number = _flag_value(args, ("--id",))
        if "--bypass-policy" in joined and (_flag_value(args, ("--bypass-policy",)) or "true").lower() != "false":
            return [finding(rule="deny", reason="--bypass-policy overrides branch policies; this is never allowed.")]
        if verb == "set-vote":
            vote = (_flag_value(args, ("--vote",)) or "").lower()
            return [finding("pr_approve", pr=number)] if vote.startswith("approve") else [finding("pr_create")]
        if verb == "update":
            status = (_flag_value(args, ("--status",)) or "").lower()
            auto = (_flag_value(args, ("--auto-complete",)) or "").lower()
            if status == "completed" or auto == "true":
                return [finding("merge", pr=number)]
            return [finding("pr_create")]
        if verb in ("create", "reviewer", "work-item", "policy"):
            return [finding("pr_create")]
        return []
    if words[0] == "repos" and words[-1] in ("create", "delete", "update"):
        return [finding(rule="ask", reason="Changing repositories or branch policies needs a human decision.")]
    if words[0] == "pipelines":
        if words[-1] == "run" or words[1:3] == ["release", "create"] or words[1:3] == ["runs", "create"]:
            return [finding("deploy", environment=_environment(args))]
        if words[-1] in ("create", "update", "delete"):
            return [finding("infrastructure", environment=_environment(args))]
        return []
    if words[0] == "extension" and words[-1] in ("add", "update"):
        return [finding("install_dependencies")]
    if words[0] in ("devops", "login", "logout", "account", "version", "config", "configure", "find", "feedback"):
        return []
    if words[-1] in _AZ_READ or any(w.startswith(("list", "show", "get")) for w in words[-1:]):
        return []
    if any(w in ("deploy", "deployment", "up", "swap", "restart", "start", "stop") for w in words):
        return [finding("deploy", environment=_environment(args))]
    return [finding("infrastructure", environment=_environment(args))]


def _factory_cli(tokens):
    for index, token in enumerate(tokens[:3]):
        if token.replace("\\", "/").endswith(".claude/factory/bin/factory"):
            return tokens[index + 1:]
    return None


def classify_segment(segment, cwd=None):
    tokens = tokenize(segment)
    if not tokens:
        return []
    cli = _factory_cli(tokens)
    if cli is not None:
        words = [t for t in cli if not t.startswith("-")]
        for decision in _HUMAN_DECISIONS:
            if tuple(words[:len(decision)]) == decision:
                if decision == ("tracker", "map") and words[2:3] not in (["approve"], ["set"]):
                    return []
                if decision == ("bind",) and words[1:2] == ["show"]:
                    return []
                return [finding(rule="ask", reason="`factory %s` records a human decision. Confirm it is yours."
                                % " ".join(decision))]
        return [finding(rule="factory-cli")]
    name = os.path.basename(tokens[0])
    rest = tokens[1:]
    for token_command in _TOKEN_COMMANDS:
        if tuple([name] + [t for t in rest if not t.startswith("-")][:len(token_command) - 1]) == token_command:
            return [finding(rule="deny", reason="This command prints a credential. Capability is checked with "
                                                "status commands, never by reading secrets.")]
    if name in ("bash", "sh", "zsh") and "-c" in rest and rest.index("-c") + 1 < len(rest):
        return classify(rest[rest.index("-c") + 1], cwd)
    if name == "git":
        return _classify_git(tokens, cwd)
    if name == "gh":
        return _classify_gh(tokens)
    if name == "az":
        return _classify_az(tokens)
    if name in ("cat", "less", "more", "head", "tail", "bat", "grep", "awk", "sed", "source", ".", "open", "strings"):
        hits = [t for t in rest if _SECRET_FILES.search(t)]
        if hits:
            return [finding(rule="ask", reason="%s may contain secrets; reading it needs human confirmation." % hits[0])]
    if name in ("printenv",) or (name == "env" and not rest):
        return [finding(rule="ask", reason="Dumping the environment can reveal secrets.")]
    words = [t for t in rest if not t.startswith("-")]
    if name in _INSTALL and words[:1] and words[0] in _INSTALL[name]:
        if name in ("brew", "apt", "apt-get") or "-g" in rest or "--global" in rest:
            return [finding(rule="ask", reason="System-wide installation changes the machine, not just the project.")]
        return [finding("install_dependencies")]
    if name == "dotnet" and words[:2] == ["add", "package"] or (name == "dotnet" and words[:2] == ["tool", "install"]):
        return [finding("install_dependencies")]
    if name == "dotnet" and words[:2] == ["nuget", "push"] or (name in ("npm", "pnpm", "yarn") and words[:1] == ["publish"]) \
            or (name == "docker" and words[:1] == ["push"]):
        return [finding("deploy", environment=_environment(rest) or "registry")]
    if name in _INFRA and words[:1] and words[0] in _INFRA[name]:
        return [finding("infrastructure", environment=_environment(rest))]
    if name in _DEPLOY and any(w in _DEPLOY[name] for w in rest[:3]):
        if (name == "helm" and "rollback" in words) or (name == "kubectl" and words[:2] == ["rollout", "undo"]):
            return [finding("rollback", environment=_environment(rest))]
        return [finding("deploy", environment=_environment(rest))]
    if name in ("aws", "gcloud") and re.search(r"\b(create|delete|update|put|deploy|remove|terminate|run-instances)\b",
                                                " ".join(words)):
        action = "deploy" if "deploy" in words else "infrastructure"
        return [finding(action, environment=_environment(rest))]
    if name == "supabase" and (words[:2] in (["db", "push"], ["functions", "deploy"], ["db", "reset"]) or
                               words[:2] == ["migration", "up"]) and "--local" not in rest:
        return [finding("deploy", environment=_environment(rest))]
    lowered = segment.lower()
    if re.search(r"\b(drop\s+(database|table|schema)|truncate\s+table)\b", lowered) or \
            (name == "dotnet" and words[:3] == ["ef", "database", "drop"]) or \
            (name in ("prisma", "npx") and "migrate" in words and "reset" in words):
        return [finding(rule="ask", reason="This destroys data; explicit human authority is required.")]
    if name == "rm" and any(r.startswith("-") and "r" in r for r in rest):
        for target in words:
            clean = target.rstrip("/")
            if clean in ("", "/", "~", ".", "..", "*") or clean.endswith((".git", ".factory", ".claude")) \
                    or clean.startswith(("/", "~")) and clean.count("/") <= 2:
                return [finding(rule="ask", reason="`rm -r %s` could delete the repository, the factory or user files." % target)]
    return []


def classify(command, cwd=None):
    found = []
    for segment in split_segments(command):
        found.extend(classify_segment(segment, cwd))
    is_cli = any(f["rule"] == "factory-cli" for f in found)
    found = [f for f in found if f["rule"] != "factory-cli"]
    if not is_cli:
        normalized = (command or "").replace("\\", "/")
        for path in _DENY_STATE:
            if path in normalized and _WRITE_HINT.search(normalized):
                found.append(finding(rule="deny", reason="%s is factory-controlled state. Change it through the "
                                                         "factory CLI so the change is validated and audited." % path))
                break
    return found


_MCP_READ = re.compile(r"(^|_)(get|list|search|read|view|show|fetch|query|describe|download)(_|$)")
_MCP_RULES = (
    (re.compile(r"merge_pull_request|complete_pull_request"), "merge"),
    (re.compile(r"review|set_vote|approve"), "pr_approve?"),
    (re.compile(r"pull_request|create_branch"), "pr_create"),
    (re.compile(r"push_files|create_or_update_file|delete_file|create_repository|fork"), "push"),
    (re.compile(r"issue|work_item|workitem|wit_|comment|label|sub_issue|milestone"), "tracker_write"),
    (re.compile(r"release"), "release_create"),
    (re.compile(r"deploy|run_pipeline|run_workflow|trigger"), "deploy"),
)


def classify_mcp(tool_name, tool_input):
    short = tool_name.split("__")[-1].lower()
    if _MCP_READ.search(short) and not re.search(r"(create|update|write|delete|merge|add|close|push)", short):
        return []
    for pattern, action in _MCP_RULES:
        if pattern.search(short):
            if action == "pr_approve?":
                approving = re.search(r"approv", (str(tool_input) or "").lower()) is not None
                return [finding("pr_approve" if approving else "pr_create")]
            if action == "deploy":
                return [finding("deploy", environment=(tool_input or {}).get("environment"))]
            return [finding(action)]
    return []


def classify_path(path, root, write):
    """Guard direct file access to factory-controlled state and to likely secret files."""
    try:
        rel = os.path.relpath(os.path.realpath(path), os.path.realpath(str(root))).replace("\\", "/")
    except ValueError:
        rel = path
    if _SECRET_FILES.search(path.replace("\\", "/")):
        return [finding(rule="ask", reason="%s may contain secrets; a human must confirm access."
                        % os.path.basename(path))]
    if not write or rel.startswith(".."):
        return []
    for prefix in _DENY_STATE:
        if rel == prefix or rel.startswith(prefix):
            return [finding(rule="deny", reason="%s is factory-controlled state (policy, approvals, evidence, ledger, "
                                                "audit). Use the factory CLI; approvals must come from a person." % rel)]
    for prefix in _ASK_STATE:
        if rel == prefix or rel.startswith(prefix):
            return [finding(rule="ask", reason="%s controls factory behaviour or enforcement; confirm this edit." % rel)]
    return []


# ------------------------------------------------------------------ decision
def _state_checks(f, found):
    """Checks that need factory state: merges and closures must match recorded gate status."""
    extra = []
    for entry in found:
        ctx = entry["ctx"]
        if entry["action"] == "merge":
            number = re.sub(r"\D", "", str(ctx.get("pr") or "").rsplit("/", 1)[-1])
            items = f.items.find_by_pr(number) if number else []
            if not items:
                extra.append(finding(rule="ask", reason="This pull request is not linked to a factory work item, so "
                                                        "its merge gates cannot be verified."))
            for item in items:
                unmet = [] if item["phase"] == "ready_to_merge" else ["%s is in phase '%s', not ready_to_merge"
                                                                      % (item["key"], item["phase"])]
                unmet += lifecycle.unmet_for(f, item, "ready_to_merge")
                if unmet:
                    extra.append(finding(rule="deny", reason="Merge gates are not met: %s" % "; ".join(unmet[:4])))
        if entry["action"] == "tracker_write" and ctx.get("close"):
            item = f.items.find_by_tracker(ctx["close"])
            closing = True
            if "close_state" in ctx:  # Azure update: it closes only when the target state is a closed category
                meta = f.tracker_metadata(cached_only=True)
                categories = {s["name"]: s["category"] for t in (meta.get("types") or {}).values()
                              for s in t.get("states") or []}
                closing = categories.get(ctx["close_state"]) in ("completed", "removed", "closed")
            if closing and item and item["phase"] != "done" and not item.get("disposition"):
                extra.append(finding(rule="deny", reason=(
                    "%s is in phase '%s'. Tracker items are closed by `factory transition ... done` followed by "
                    "sync, once every completion gate is met.") % (item["key"], item["phase"])))
        if entry["action"] == "closing_keyword" and not f.policy["completion"].get("allow_closing_keywords"):
            extra.append(finding(rule="deny", reason="The PR text uses a closing keyword (Closes/Fixes #N). Merging "
                                 "would close the item before deployment or acceptance. Use 'Refs #N' instead."))
    return extra


def decide(f, found, cwd=None):
    """Combine findings into one decision. The strictest finding wins. None means no opinion."""
    if not found:
        return None, ""
    found = found + _state_checks(f, found)
    bindings = f.bindings
    decisions = []
    for entry in found:
        if entry["rule"] in ("deny", "ask"):
            decisions.append((entry["rule"], entry["reason"]))
            continue
        if entry["action"] in (None, "closing_keyword"):
            continue
        ctx = dict(entry["ctx"])
        ctx.setdefault("provider", (bindings.get("repo") or {}).get("provider"))
        if entry["action"] == "pr_approve":
            ctx["actor_identity"] = (f.repo().discover().data or {}).get("identity") if ctx.get("pr") else None
            pr = f.repo().pr_read(ctx["pr"]) if ctx.get("pr") else None
            ctx["pr_author"] = pr.data.get("author") if pr is not None and pr.ok else None
        decisions.append(f.authorize(entry["action"], **ctx)[:2])
    if not decisions:
        return None, ""
    for level in ("deny", "ask"):
        reasons = [reason for decision, reason in decisions if decision == level]
        if reasons:
            return level, " ".join(dict.fromkeys(reasons))
    return "allow", "Authorized by factory policy."


def evaluate(f, tool_name, tool_input, cwd=None):
    """Entry point for the PreToolUse hook."""
    tool_input = tool_input or {}
    if tool_name == "Bash":
        found = classify(tool_input.get("command", ""), cwd)
    elif tool_name in ("Write", "Edit", "MultiEdit", "NotebookEdit", "Read"):
        path = tool_input.get("file_path") or tool_input.get("notebook_path") or ""
        found = classify_path(path, f.project.root, write=tool_name != "Read") if path else []
    elif tool_name.startswith("mcp__"):
        found = classify_mcp(tool_name, tool_input)
    else:
        found = []
    return decide(f, found, cwd)
