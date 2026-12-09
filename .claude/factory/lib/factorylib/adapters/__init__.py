"""Provider adapter registry. Repository and tracker are separate bindings and may differ."""
from .base import NOT_FOUND, OK, UNSUPPORTED, RepoAdapter, Result

TRACKER_PROVIDERS = ("github", "azure", "mock")
REPO_PROVIDERS = ("github", "azure", "mock", "local")


class LocalRepo(RepoAdapter):
    """A repository with no hosting provider: there are no pull requests, only git facts."""
    provider = "local"

    def __init__(self, project):
        self.project = project

    def discover(self):
        branch = self.project.git("symbolic-ref", "--short", "HEAD")
        return Result(OK, {"provider": "local", "default_branch": branch, "ci": False, "required_reviews": 0,
                           "protected": False, "auto_close": "none", "identity": self.project.git("config", "user.name")})

    def pr_read(self, number):
        return Result(UNSUPPORTED, message="this repository has no pull request provider")


def tracker_for(f):
    if f.adapters.get("tracker") is not None:
        return f.adapters["tracker"]
    binding = f.bindings.get("tracker") or {}
    provider = binding.get("provider")
    if provider == "github":
        from .github import GitHubTracker
        return GitHubTracker(binding["owner"], binding["repo"], f.adapters.get("runner"), binding.get("project_board"))
    if provider == "azure":
        from .azure import AzureTracker
        return AzureTracker(binding["organization_url"], binding["project"], f.adapters.get("runner"),
                            f.tracker_metadata(cached_only=True), binding.get("team"))
    if provider == "mock":
        from .mock import MockTracker
        return MockTracker(f.project.cache_dir / "mock-tracker.json")
    return None


def repo_for(f):
    if f.adapters.get("repo") is not None:
        return f.adapters["repo"]
    binding = f.bindings.get("repo") or {}
    provider = binding.get("provider")
    if provider == "github":
        from .github import GitHubRepo
        return GitHubRepo(binding["owner"], binding["repo"], f.adapters.get("runner"))
    if provider == "azure":
        from .azure import AzureRepo
        return AzureRepo(binding["organization_url"], binding["project"], binding["repo"], f.adapters.get("runner"))
    if provider == "mock":
        from .mock import MockRepo
        return MockRepo(f.project.cache_dir / "mock-repo.json")
    return LocalRepo(f.project)
