from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from sandbox_service.infrastructure.docker_provider import DockerSandboxProvider
from sandbox_service.models import (
    SandboxNotFoundError,
    SandboxProviderError,
    SandboxSpec,
)
from sandbox_service.ports import SandboxProvider


class CreateSandboxRequest(BaseModel):
    repo_url: str = Field(min_length=1)
    commit_sha: str = Field(min_length=1)
    job_id: int


class CreateSandboxResponse(BaseModel):
    sandbox_id: str
    workspace: str


class ExecRequest(BaseModel):
    command: list[str] = Field(min_length=1)
    cwd: str | None = None
    timeout_seconds: int | None = Field(default=None, gt=0, le=3600)


class ExecResponse(BaseModel):
    exit_code: int
    stdout: str
    stderr: str


def create_app(provider: SandboxProvider | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.provider = provider or DockerSandboxProvider.from_env()
        yield

    app = FastAPI(
        title="Flaky Remediator Sandbox Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/sandboxes",
        response_model=CreateSandboxResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def create_sandbox(
        payload: CreateSandboxRequest, request: Request
    ) -> CreateSandboxResponse:
        sandbox_provider = _provider(request)
        try:
            sandbox = sandbox_provider.create(
                SandboxSpec(
                    repo_url=payload.repo_url,
                    commit_sha=payload.commit_sha,
                    job_id=payload.job_id,
                )
            )
        except SandboxProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

        return CreateSandboxResponse(
            sandbox_id=sandbox.id,
            workspace=sandbox.workspace,
        )

    @app.post(
        "/sandboxes/{sandbox_id}/exec",
        response_model=ExecResponse,
    )
    def exec_command(
        sandbox_id: str, payload: ExecRequest, request: Request
    ) -> ExecResponse:
        sandbox_provider = _provider(request)
        try:
            result = sandbox_provider.exec(
                sandbox_id,
                payload.command,
                cwd=payload.cwd,
                timeout_seconds=payload.timeout_seconds,
            )
        except SandboxNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
            ) from exc
        except SandboxProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

        return ExecResponse(
            exit_code=result.exit_code,
            stdout=result.stdout,
            stderr=result.stderr,
        )

    @app.delete(
        "/sandboxes/{sandbox_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def destroy_sandbox(sandbox_id: str, request: Request) -> Response:
        sandbox_provider = _provider(request)
        try:
            sandbox_provider.destroy(sandbox_id)
        except SandboxNotFoundError:
            pass
        except SandboxProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc

        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return app


def _provider(request: Request) -> SandboxProvider:
    return request.app.state.provider


app = create_app()
