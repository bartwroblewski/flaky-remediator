import secrets

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.application.use_cases import RemediateFlakyTest

security = HTTPBearer()


class RemediateBody(BaseModel):
    repo: str
    run_id: int


def create_router(use_case: RemediateFlakyTest, expected_secret: str) -> APIRouter:
    def verify_token(
        creds: HTTPAuthorizationCredentials = Security(security),
    ) -> None:
        if not secrets.compare_digest(creds.credentials, expected_secret):
            raise HTTPException(status_code=401, detail="Invalid bearer token")

    router = APIRouter()

    @router.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.post(
        "/remediate",
        status_code=202,
        dependencies=[Depends(verify_token)],
    )
    async def trigger_remediation(
        body: RemediateBody,
        background_tasks: BackgroundTasks,
    ) -> dict[str, str | int]:
        if not use_case.try_start(body.repo, body.run_id):
            return {
                "status": "already_running",
                "repo": body.repo,
                "run_id": body.run_id,
            }

        background_tasks.add_task(use_case.run, body.repo, body.run_id)
        return {
            "status": "accepted",
            "repo": body.repo,
            "run_id": body.run_id,
        }

    return router
