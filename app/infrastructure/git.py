import shutil
import subprocess
from pathlib import Path


class GitRepository:
    def __init__(self, github_token: str, push_token: str | None = None) -> None:
        self.github_token = github_token
        self.push_token = push_token

    def prepare(self, repo_dir: Path, repo: str, commit_sha: str) -> None:
        auth_url = self._auth_url(repo, self.github_token)
        self._checkout_commit_safely(repo_dir, auth_url, commit_sha)
        self._git(repo_dir, "remote", "remove", "origin")

    def has_changes(self, repo_dir: Path) -> bool:
        return bool(self._git(repo_dir, "status", "--porcelain").stdout.strip())

    def commit_and_push(
        self,
        repo_dir: Path,
        repo: str,
        branch: str,
        run_id: int,
    ) -> str:
        self._git(repo_dir, "checkout", "-b", branch)
        self._git(repo_dir, "config", "user.name", "Flaky Remediator Bot")
        self._git(repo_dir, "config", "user.email", "bot@users.noreply.github.com")
        self._git(repo_dir, "add", "-A")
        self._git(repo_dir, "commit", "-m", f"fix: flaky test from run {run_id}")
        return self._push_branch(repo_dir, repo, branch, self._candidate_push_tokens())


    @staticmethod
    def _auth_url(repo: str, token: str) -> str:
        return f"https://x-access-token:{token}@github.com/{repo}.git"

    def _git(self, repo_dir: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            check=check,
            capture_output=True,
            text=True,
        )

    def _has_commit_tree(self, repo_dir: Path, commit_sha: str) -> bool:
        result = self._git(repo_dir, "cat-file", "-e", f"{commit_sha}^{{tree}}", check=False)
        return result.returncode == 0

    def _checkout_commit_safely(self, repo_dir: Path, auth_url: str, commit_sha: str) -> None:
        """Fetch and check out any commit SHA, including older and PR commits."""

        def init_repo() -> None:
            if repo_dir.exists():
                shutil.rmtree(repo_dir)
            repo_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                ["git", "init", str(repo_dir)],
                check=True,
                capture_output=True,
                text=True,
            )
            self._git(repo_dir, "remote", "add", "origin", auth_url)

        init_repo()

        direct_fetch = self._git(
            repo_dir,
            "fetch",
            "--depth=1",
            "--no-tags",
            "origin",
            commit_sha,
            check=False,
        )
        if direct_fetch.returncode == 0 and self._has_commit_tree(repo_dir, commit_sha):
            self._git(repo_dir, "checkout", "--detach", commit_sha)
            return

        init_repo()
        fetch_all = self._git(
            repo_dir,
            "fetch",
            "--tags",
            "origin",
            "+refs/heads/*:refs/remotes/origin/*",
            "+refs/pull/*/head:refs/remotes/origin/pr/*",
            check=False,
        )

        if fetch_all.returncode != 0 or not self._has_commit_tree(repo_dir, commit_sha):
            direct_full_fetch = self._git(
                repo_dir,
                "fetch",
                "origin",
                commit_sha,
                check=False,
            )
            if direct_full_fetch.returncode != 0 and not self._has_commit_tree(repo_dir, commit_sha):
                raise RuntimeError(
                    f"Unable to fetch commit {commit_sha} from origin.\n"
                    f"Ref fetch failed: {fetch_all.stderr.strip()}\n"
                    f"Direct fetch failed: {direct_full_fetch.stderr.strip()}"
                )

        if not self._has_commit_tree(repo_dir, commit_sha):
            raise RuntimeError(f"Commit {commit_sha} was fetched but its tree is missing or incomplete.")

        self._git(repo_dir, "checkout", "--detach", commit_sha)

    def _candidate_push_tokens(self) -> list[str]:
        tokens: list[str] = []
        for token in (self.push_token, self.github_token):
            if token and token not in tokens:
                tokens.append(token)

        # Fine-grained GITHUB_TOKENs are often read-only. If the host has an
        # authenticated GitHub CLI, its token usually has repo write access.
        gh = shutil.which("gh")
        if gh:
            try:
                result = subprocess.run(
                    [gh, "auth", "token", "--hostname", "github.com"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                gh_token = result.stdout.strip()
                if result.returncode == 0 and gh_token and gh_token not in tokens:
                    tokens.append(gh_token)
            except (OSError, subprocess.SubprocessError):
                pass

        return tokens

    def _push_branch(self, repo_dir: Path, repo: str, branch: str, tokens: list[str]) -> str:
        if not tokens:
            raise RuntimeError("No GitHub push token is available.")

        errors: list[str] = []
        for token in tokens:
            self._git(repo_dir, "remote", "remove", "origin", check=False)
            self._git(repo_dir, "remote", "add", "origin", self._auth_url(repo, token))
            result = self._git(repo_dir, "push", "-u", "origin", branch, check=False)
            if result.returncode == 0:
                return token
            errors.append(result.stderr.replace(token, "<redacted>").strip())

        raise RuntimeError(
            "Failed to push fix branch with any available GitHub token. "
            "Set GIT_PUSH_TOKEN to a token with contents:write access.\n"
            + "\n".join(errors)
        )
