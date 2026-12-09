import os
import secrets
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from pipeline import run_remediation_pipeline

app = FastAPI(title="Flaky Test Remediator MVP")
security = HTTPBearer()

# Simple in-memory deduplication to prevent duplicate runs for the same workflow run_id
ACTIVE_RUNS: set[tuple[str, int]] = set()


def verify_token(creds: HTTPAuthorizationCredentials = Security(security)):
    expected = os.getenv("REMEDIATOR_SECRET", "")
    if not expected or not secrets.compare_digest(creds.credentials, expected):
        raise HTTPException(status_code=401, detail="Invalid bearer token")


class RemediateRequest(BaseModel):
    repo: str      # e.g., "acme/backend"
    run_id: int    # GitHub Actions workflow run ID


async def tracked_pipeline(
    repo: str,
    run_id: int,
    gh_token: str,
    llm_env: dict[str, str],
    pi_model_args: str,
):
    key = (repo, run_id)
    try:
        await run_remediation_pipeline(repo, run_id, gh_token, llm_env, pi_model_args)
    finally:
        ACTIVE_RUNS.discard(key)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/remediate", status_code=202, dependencies=[Depends(verify_token)])
async def trigger_remediation(req: RemediateRequest, bg: BackgroundTasks):
    gh_token = os.getenv("GITHUB_TOKEN")
    llm_api_key = os.getenv("LLM_API_KEY")
    llm_api_key_env = os.getenv("LLM_API_KEY_ENV", "OPENAI_API_KEY")
    pi_model_args = os.getenv("PI_MODEL_ARGS", "").strip()

    if not gh_token or not llm_api_key:
        raise HTTPException(
            status_code=500,
            detail="Missing GITHUB_TOKEN or LLM_API_KEY environment variables",
        )

    key = (req.repo, req.run_id)
    if key in ACTIVE_RUNS:
        return {"status": "already_running", "repo": req.repo, "run_id": req.run_id}

    ACTIVE_RUNS.add(key)
    llm_env = {llm_api_key_env: llm_api_key}
    bg.add_task(tracked_pipeline, req.repo, req.run_id, gh_token, llm_env, pi_model_args)
    return {"status": "accepted", "repo": req.repo, "run_id": req.run_id}
