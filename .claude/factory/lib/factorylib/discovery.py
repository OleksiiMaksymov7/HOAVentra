"""Non-destructive project discovery: what exists, what the machine can do, what is missing.

Only presence is checked for credentials (exit codes, variable names). Values are never read.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from .util import redact_text

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "dist", "build", "obj", ".next", "target", "__pycache__",
             ".claude", ".factory", ".idea", ".vscode", "vendor", "Pods", ".gradle", "coverage", ".turbo", ".cache"}
SOURCE_EXT = {".py", ".js", ".jsx", ".ts", ".tsx", ".cs", ".go", ".rs", ".java", ".kt", ".swift", ".rb", ".php",
              ".dart", ".sql", ".vue", ".svelte", ".c", ".cpp", ".h", ".fs", ".scala", ".m"}
INSTRUCTION_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", ".cursorrules",
                     ".github/copilot-instructions.md", "CONTRIBUTING.md")
ENV_NAMES = ("GH_TOKEN", "GITHUB_TOKEN", "AZURE_DEVOPS_EXT_PAT", "ANTHROPIC_API_KEY", "SUPABASE_ACCESS_TOKEN")
TOOLS = ("git", "gh", "az", "node", "npm", "pnpm", "yarn", "python3", "dotnet", "docker", "psql", "supabase",
         "playwright", "xcrun", "adb", "java", "go", "cargo", "claude")


def _run(args, cwd=None, timeout=20):
    try:
        proc = subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None, ""
    return proc.returncode, proc.stdout.strip()


def scan_files(root, cap=8000):
    files, truncated = [], False
    for base, dirs, names in os.walk(str(root)):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            files.append(os.path.relpath(os.path.join(base, name), str(root)).replace("\\", "/"))
            if len(files) >= cap:
                return files, True
    return files, truncated


def parse_remote(url):
    """Recognize the provider of a git remote. Embedded credentials are stripped from the result."""
    clean = re.sub(r"(://)[^/@\s]+@", r"\1", url.strip())
    info = {"url": redact_text(clean), "provider": "unknown"}
    match = re.search(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(\.git)?/?$", clean)
    if match:
        info.update(provider="github", owner=match.group(1), repo=match.group(2))
        return info
    match = re.search(r"dev\.azure\.com/([^/\s]+)/([^/\s]+)/_git/([^/\s]+?)/?$", clean)
    if match:
        info.update(provider="azure", organization_url="https://dev.azure.com/%s" % match.group(1),
                    project=match.group(2), repo=match.group(3))
        return info
    match = re.search(r"ssh\.dev\.azure\.com[:/]+v3/([^/\s]+)/([^/\s]+)/([^/\s]+?)/?$", clean)
    if match:
        info.update(provider="azure", organization_url="https://dev.azure.com/%s" % match.group(1),
                    project=match.group(2), repo=match.group(3))
        return info
    match = re.search(r"https?://([^./\s]+)\.visualstudio\.com/(?:DefaultCollection/)?([^/\s]+)/_git/([^/\s]+?)/?$", clean)
    if match:
        info.update(provider="azure", organization_url="https://%s.visualstudio.com" % match.group(1),
                    project=match.group(2), repo=match.group(3))
    return info


def git_info(root):
    rc, top = _run(["git", "-C", str(root), "rev-parse", "--show-toplevel"])
    if rc != 0:
        return {"is_repo": False}
    info = {"is_repo": True, "toplevel": top, "is_subdirectory": Path(top).resolve() != Path(root).resolve()}
    info["branch"] = _run(["git", "-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"])[1] or None
    rc, head = _run(["git", "-C", str(root), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    info["default_branch"] = head.split("/", 1)[1] if rc == 0 and "/" in head else None
    rc, status = _run(["git", "-C", str(root), "status", "--porcelain"])
    lines = [l for l in status.splitlines() if l.strip()] if rc == 0 else []
    info["dirty"] = {"count": len(lines), "sample": lines[:10]}
    rc, count = _run(["git", "-C", str(root), "rev-list", "--count", "HEAD"])
    info["commits"] = int(count) if rc == 0 and count.isdigit() else 0
    remotes = {}
    rc, out = _run(["git", "-C", str(root), "remote", "-v"])
    for line in out.splitlines() if rc == 0 else []:
        parts = line.split()
        if len(parts) >= 2 and "(fetch)" in line:
            remotes[parts[0]] = parse_remote(parts[1])
    info["remotes"] = remotes
    rc, trees = _run(["git", "-C", str(root), "worktree", "list", "--porcelain"])
    info["worktrees"] = len([l for l in trees.splitlines() if l.startswith("worktree ")]) if rc == 0 else 0
    return info


def _package_json(root, rel):
    try:
        return json.loads((Path(root) / rel).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def stacks(root, files):
    names = {f.rsplit("/", 1)[-1] for f in files}
    found = {"languages": [], "frameworks": [], "package_managers": [], "databases": [], "tests": [], "ci": [],
             "infrastructure": [], "docs": [], "design": [], "monorepo": [], "platforms": []}

    def add(key, value):
        if value not in found[key]:
            found[key].append(value)

    for rel in [f for f in files if f.endswith("package.json")][:20]:
        pkg = _package_json(root, rel)
        deps = dict(pkg.get("dependencies") or {}, **(pkg.get("devDependencies") or {}))
        add("languages", "TypeScript" if "typescript" in deps else "JavaScript")
        for dep, label in (("react", "React"), ("vite", "Vite"), ("@mui/material", "MUI"), ("next", "Next.js"),
                           ("react-native", "React Native"), ("expo", "Expo"), ("@angular/core", "Angular"),
                           ("vue", "Vue"), ("express", "Express"), ("@nestjs/core", "NestJS"),
                           ("@supabase/supabase-js", "Supabase client")):
            if dep in deps:
                add("frameworks", label)
        for dep, label in (("jest", "Jest"), ("vitest", "Vitest"), ("@playwright/test", "Playwright"),
                           ("cypress", "Cypress"), ("@testing-library/react", "Testing Library")):
            if dep in deps:
                add("tests", label)
        if "react-native" in deps or "expo" in deps:
            add("platforms", "mobile")
        if pkg.get("workspaces"):
            add("monorepo", "npm/yarn workspaces (%s)" % rel)
    for marker, key, label in (
            ("package-lock.json", "package_managers", "npm"), ("pnpm-lock.yaml", "package_managers", "pnpm"),
            ("yarn.lock", "package_managers", "yarn"), ("poetry.lock", "package_managers", "poetry"),
            ("uv.lock", "package_managers", "uv"), ("requirements.txt", "package_managers", "pip"),
            ("pyproject.toml", "languages", "Python"), ("go.mod", "languages", "Go"), ("Cargo.toml", "languages", "Rust"),
            ("pom.xml", "languages", "Java"), ("build.gradle", "languages", "Java/Kotlin"),
            ("Gemfile", "languages", "Ruby"), ("composer.json", "languages", "PHP"), ("pubspec.yaml", "frameworks", "Flutter"),
            ("Dockerfile", "infrastructure", "Docker"), ("docker-compose.yml", "infrastructure", "Docker Compose"),
            ("compose.yaml", "infrastructure", "Docker Compose"), ("azure-pipelines.yml", "ci", "Azure Pipelines"),
            (".gitlab-ci.yml", "ci", "GitLab CI"), ("pnpm-workspace.yaml", "monorepo", "pnpm workspace"),
            ("nx.json", "monorepo", "Nx"), ("turbo.json", "monorepo", "Turborepo"), ("lerna.json", "monorepo", "Lerna"),
            ("go.work", "monorepo", "Go workspace"), ("pytest.ini", "tests", "pytest"),
            ("playwright.config.ts", "tests", "Playwright"), ("schema.prisma", "databases", "Prisma")):
        if marker in names:
            add(key, label)
    if any(f.endswith((".csproj", ".sln", ".fsproj")) for f in files):
        add("languages", "C#/.NET")
    if len([f for f in files if f.endswith(".sln")]) > 1:
        add("monorepo", "multiple .NET solutions")
    if any(f.endswith(".py") for f in files):
        add("languages", "Python")
    if any(f.startswith(".github/workflows/") for f in files):
        add("ci", "GitHub Actions")
    if any(f.startswith("supabase/") for f in files):
        add("databases", "Supabase")
    if any("/migrations/" in "/" + f or f.startswith("migrations/") for f in files):
        add("databases", "schema migrations present")
    if any(f.endswith(".tf") for f in files):
        add("infrastructure", "Terraform")
    if any(f.endswith(".bicep") for f in files):
        add("infrastructure", "Bicep")
    if any(re.search(r"(^|/)(k8s|kubernetes|helm|charts)/", f) for f in files):
        add("infrastructure", "Kubernetes/Helm")
    if any(re.search(r"(^|/)(tests?|__tests__|spec)/|\.(test|spec)\.[jt]sx?$|_test\.(go|py)$|Tests?\.cs$", f) for f in files):
        add("tests", "test files present")
    for folder in ("specs", "docs", "doc", "documentation", "adr", "docs/adr"):
        if any(f.startswith(folder + "/") for f in files):
            add("docs", folder + "/")
    if "README.md" in files:
        add("docs", "README.md")
    for folder in ("design", "designs", ".storybook", "design-system", "storybook"):
        if any(f.startswith(folder + "/") for f in files):
            add("design", folder + "/")
    if any(f.startswith(("ios/", "android/")) for f in files):
        add("platforms", "mobile")
    return found


def instructions(root):
    root = Path(root)
    found = [name for name in INSTRUCTION_FILES if (root / name).exists()]
    claude = root / ".claude"
    existing = {"settings": (claude / "settings.json").exists(), "local_settings": (claude / "settings.local.json").exists(),
                "mcp": (root / ".mcp.json").exists(), "other_rules": [], "other_skills": [], "other_agents": []}
    for kind, folder in (("other_rules", "rules"), ("other_skills", "skills"), ("other_agents", "agents")):
        if (claude / folder).exists():
            existing[kind] = sorted(p.name for p in (claude / folder).iterdir() if not p.name.startswith("factory"))
    mcp = []
    if existing["mcp"]:
        try:
            mcp = sorted((json.loads((root / ".mcp.json").read_text()).get("mcpServers") or {}).keys())
        except (OSError, ValueError):
            mcp = ["(unreadable .mcp.json)"]
    existing["mcp_servers"] = mcp
    return {"instruction_files": found, "claude": existing}


def tools(probe=True):
    available = {name: bool(shutil.which(name)) for name in TOOLS}
    auth = {"env_present": sorted(n for n in ENV_NAMES if os.environ.get(n))}
    if probe:
        if available["gh"]:
            rc, _ = _run(["gh", "auth", "status"])
            auth["github_cli"] = "authenticated" if rc == 0 else "not authenticated"
        if available["az"]:
            rc, _ = _run(["az", "account", "show", "--query", "id", "-o", "none"])
            auth["azure_cli"] = "authenticated" if rc == 0 else "not authenticated"
            rc, out = _run(["az", "extension", "list", "--query", "[].name", "-o", "tsv"])
            auth["azure_devops_extension"] = rc == 0 and "azure-devops" in out.split()
        if available["xcrun"]:
            rc, _ = _run(["xcrun", "simctl", "help"])
            available["ios_simulator"] = rc == 0
    return {"available": available, "auth": auth}


def classify(root, files, git):
    root = Path(root)
    source = [f for f in files if os.path.splitext(f)[1] in SOURCE_EXT]
    has_tests = any(re.search(r"(^|/)(tests?|__tests__|spec)/|\.(test|spec)\.|_test\.|Tests?\.cs$", f) for f in files)
    has_ci = any(f.startswith(".github/workflows/") or f in ("azure-pipelines.yml", ".gitlab-ci.yml") for f in files)
    evidence = {"source_files": len(source), "has_tests": has_tests, "has_ci": has_ci,
                "commits": git.get("commits", 0), "initialized": (root / ".factory" / "config" / "factory.json").exists()}
    if evidence["initialized"]:
        kind = "initialized"
    elif not source:
        kind = "empty"
    elif (len(source) >= 20 and has_tests and (has_ci or evidence["commits"] > 50)) or len(source) >= 200:
        kind = "mature"
    else:
        kind = "partial"
    return {"kind": kind, "evidence": evidence, "note": "Heuristic classification; confirm with the user."}


def capability_report(detected):
    available, missing, optional, blocking = [], [], [], []
    have, auth = detected["tools"]["available"], detected["tools"]["auth"]
    git = detected["git"]

    def entry(name, detail, fallback=None):
        return {"capability": name, "detail": detail, "fallback": fallback}

    if have.get("git"):
        available.append(entry("git", "installed"))
    else:
        blocking.append(entry("git", "not installed", "Install git; the factory needs branches and commits."))
    if not git.get("is_repo"):
        missing.append(entry("repository", "this folder is not a git repository",
                             "Offer `git init`; publishing to a remote needs explicit approval."))
    elif not git.get("remotes"):
        missing.append(entry("remote", "no git remote is configured",
                             "Work locally, or create/connect a remote after the user approves."))
    providers = {r.get("provider") for r in (git.get("remotes") or {}).values()}
    for provider, tool, key, login in (("github", "gh", "github_cli", "gh auth login"), ("azure", "az", "azure_cli", "az login")):
        label = "GitHub" if provider == "github" else "Azure DevOps"
        bucket = missing if provider in providers else optional
        if not have.get(tool):
            bucket.append(entry(label, "the %s CLI is not installed" % tool,
                                "Install it, or use an approved MCP connector; until then tracking stays local."))
        elif auth.get(key) != "authenticated":
            bucket.append(entry(label, "the %s CLI is not signed in" % tool,
                                "Run `%s` yourself in a terminal. Never paste a token into the chat." % login))
        else:
            available.append(entry(label, "%s CLI is signed in (capability, not authority)" % tool))
    if have.get("az") and auth.get("azure_devops_extension") is False:
        optional.append(entry("azure-devops CLI extension", "not installed",
                              "The factory uses `az rest`, so the extension is not required."))
    if have.get("playwright") or "Playwright" in detected["stacks"]["tests"]:
        available.append(entry("browser automation", "Playwright is present"))
    else:
        optional.append(entry("browser automation", "no browser automation tool detected in the project",
                              "Use a browser MCP tool if the session has one; otherwise web experiential checks "
                              "are a blocked gate that needs an authorized exception."))
    if "mobile" in detected["stacks"]["platforms"] and not (have.get("ios_simulator") or have.get("adb")):
        missing.append(entry("mobile simulator", "the project targets mobile but no simulator/emulator was found",
                             "Install Xcode simulators or Android emulator; mobile experiential checks are blocked."))
    optional.append(entry("continuous runner", "no background runner is assumed",
                          "Continuous mode runs only inside an open session (/loop) or a real runner "
                          "(headless `claude -p`, GitHub Action, scheduled cloud task)."))
    optional.append(entry("Claude Ship / Claude Design", "not verified from the CLI",
                          "Optional integrations; the factory falls back to gh/az and versioned HTML design files."))
    return {"available": available, "missing": missing, "optional": optional, "blocking": blocking}


def detect(root, probe=True):
    root = Path(root)
    files, truncated = scan_files(root)
    git = git_info(root)
    detected = {
        "root": str(root), "files_scanned": len(files), "scan_truncated": truncated, "git": git,
        "project": classify(root, files, git), "stacks": stacks(root, files),
        "instructions": instructions(root), "tools": tools(probe),
    }
    plausible = [dict(r, remote=name) for name, r in (git.get("remotes") or {}).items()]
    detected["binding_candidates"] = {
        "repo": plausible,
        "ambiguous": len({(r.get("provider"), r.get("owner"), r.get("repo"), r.get("project")) for r in plausible}) > 1,
        "note": "Repository and tracker are bound separately and may use different providers.",
    }
    detected["capabilities"] = capability_report(detected)
    return detected
