import docker
from fastapi import FastAPI

from app.application.use_cases import RemediateFlakyTest
from app.config import Settings
from app.infrastructure.git_client import CliGitClient
from app.infrastructure.github import GitHubClient
from app.infrastructure.sandbox import PiDockerSandbox
from app.infrastructure.workspace import LocalWorkspaceFactory
from app.presentation.routes import create_router


def create_app(settings: Settings | None = None) -> FastAPI:
    """Composition root: build concrete dependencies and wire the app manually."""
    settings = settings or Settings.from_env()
    settings.validate()

    github = GitHubClient(token=settings.github_token)
    git = CliGitClient(
        github_token=settings.github_token,
        push_token=settings.git_push_token,
    )
    sandbox = PiDockerSandbox(
        client=docker.from_env(),
        image=settings.sandbox_image,
        timeout_seconds=settings.sandbox_timeout_seconds,
        llm_env={settings.llm_api_key_env: settings.llm_api_key},
        model_args=settings.pi_model_args,
        max_concurrency=settings.max_concurrent_sandboxes,
    )
    workspaces = LocalWorkspaceFactory(
        job_root=settings.job_root,
        git=git,
        sandbox=sandbox,
    )
    use_case = RemediateFlakyTest(
        failure_source=github,
        change_requests=github,
        workspaces=workspaces,
    )

    app = FastAPI(title="Flaky Test Remediator MVP")
    app.include_router(create_router(use_case, settings.remediator_secret))
    return app
