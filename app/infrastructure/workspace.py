import asyncio
import shutil
import uuid
from pathlib import Path

from app.infrastructure.git import GitRepository
from app.infrastructure.sandbox import DockerSandbox


class LocalJobWorkspace:
    def __init__(
        self,
        job_id: str,
        job_dir: Path,
        repo: str,
        git: GitRepository,
        sandbox: DockerSandbox,
    ) -> None:
        self._job_id = job_id
        self._job_dir = job_dir
        self._repo_dir = job_dir / "repo"
        self._repo = repo
        self._git = git
        self._sandbox = sandbox

    async def prepare(self, commit_sha: str) -> None:
        await asyncio.to_thread(
            self._git.prepare,
            self._repo_dir,
            self._repo,
            commit_sha,
        )

    async def run_agent(self, prompt: str) -> None:
        await self._sandbox.run(self._job_dir, prompt)

    async def has_changes(self) -> bool:
        return await asyncio.to_thread(self._git.has_changes, self._repo_dir)

    async def publish_changes(self, run_id: int) -> tuple[str, str]:
        branch = f"fix/flaky-run-{run_id}-{self._job_id}"
        token = await asyncio.to_thread(
            self._git.commit_and_push,
            self._repo_dir,
            self._repo,
            branch,
            run_id,
        )
        return branch, token

    async def cleanup(self) -> None:
        await asyncio.to_thread(shutil.rmtree, self._job_dir, ignore_errors=True)


class LocalWorkspaceFactory:
    def __init__(
        self,
        job_root: Path,
        git: GitRepository,
        sandbox: DockerSandbox,
    ) -> None:
        self._job_root = job_root
        self._git = git
        self._sandbox = sandbox

    def create(self, repo: str) -> LocalJobWorkspace:
        job_id = uuid.uuid4().hex[:8]
        return LocalJobWorkspace(
            job_id=job_id,
            job_dir=self._job_root / job_id,
            repo=repo,
            git=self._git,
            sandbox=self._sandbox,
        )
