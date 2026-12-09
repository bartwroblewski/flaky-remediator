import logging

from app.application.ports import (
    ChangeRequestPublisher,
    FailureSource,
    WorkspaceFactory,
)

logger = logging.getLogger(__name__)


class RemediateFlakyTest:
    def __init__(
        self,
        failure_source: FailureSource,
        change_requests: ChangeRequestPublisher,
        workspaces: WorkspaceFactory,
    ) -> None:
        self._failure_source = failure_source
        self._change_requests = change_requests
        self._workspaces = workspaces
        self._active_runs: set[tuple[str, int]] = set()

    def try_start(self, repo: str, run_id: int) -> bool:
        key = (repo, run_id)
        if key in self._active_runs:
            return False
        self._active_runs.add(key)
        return True

    async def run(self, repo: str, run_id: int) -> None:
        key = (repo, run_id)
        try:
            await self._execute(repo, run_id)
        except Exception:
            logger.debug("Remediation job failed", exc_info=True)
        finally:
            self._active_runs.discard(key)

    async def _execute(self, repo: str, run_id: int) -> str | None:
        workspace = self._workspaces.create(repo)

        try:
            context = await self._failure_source.hydrate(repo, run_id)
            await workspace.prepare(context.commit_sha)
            await workspace.run_agent(context.prompt)

            if not await workspace.has_changes():
                logger.info("Agent made no edits for %s run #%s", repo, run_id)
                return None

            branch, credential = await workspace.publish_changes(run_id)
            change_url = await self._change_requests.publish_change_request(
                repo,
                context.base_branch,
                branch,
                run_id,
                credential,
            )
            logger.info("Opened change request: %s", change_url)
            return change_url

        except Exception as exc:
            logger.error("Remediation failed for %s run #%s: %s", repo, run_id, exc)
            raise
        finally:
            await workspace.cleanup()
