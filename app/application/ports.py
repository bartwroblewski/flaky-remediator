from typing import Protocol

from app.application.models import FailureContext


class FailureSource(Protocol):
    async def hydrate(self, repo: str, run_id: int) -> FailureContext: ...


class ChangeRequestPublisher(Protocol):
    async def publish_change_request(
        self,
        repo: str,
        base_branch: str,
        branch_name: str,
        run_id: int,
        credential: str,
    ) -> str: ...


class JobWorkspace(Protocol):
    async def prepare(self, commit_sha: str) -> None: ...

    async def run_agent(self, prompt: str) -> None: ...

    async def has_changes(self) -> bool: ...

    async def publish_changes(self, run_id: int) -> tuple[str, str]:
        """Commit, push a generated branch, and return (branch_name, credential)."""

    async def cleanup(self) -> None: ...


class WorkspaceFactory(Protocol):
    def create(self, repo: str) -> JobWorkspace: ...
