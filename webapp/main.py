"""FastAPI web client/API for the shared Modal sandbox backend."""

import os
import sys
from pathlib import Path
from typing import Optional

WEBAPP_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEBAPP_DIR.parent
FRONTEND_DIR = WEBAPP_DIR / "frontend"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fastapi import FastAPI, HTTPException  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from modal_backend.dicts import STATE_DICT_NAME  # noqa: E402
from modal_backend.queues import (  # noqa: E402
    DISPATCH_QUEUE_NAME,
    PROMPT_QUEUE_NAME,
    PromptQueue,
)
from modal_backend.session import (  # noqa: E402
    SessionManager,
    serialize_run,
)
from modal_backend.worker import SessionWorker, default_sandbox_python  # noqa: E402

SANDBOX_SCRIPT = Path(
    os.environ.get("SANDBOX_CREATE_SCRIPT", REPO_ROOT / "sandbox" / "create_sandbox.py")
)
SANDBOX_CWD = Path(os.environ.get("SANDBOX_CWD", REPO_ROOT / "sandbox"))


def load_available_repos() -> list[str]:
    raw = os.environ.get("SANDBOX_REPOS", "bartwroblewski/flaky-bench")
    repos = [item.strip() for item in raw.split(",") if item.strip()]
    return repos or ["bartwroblewski/flaky-bench"]


AVAILABLE_REPOS = load_available_repos()

sessions = SessionManager()
prompt_queue = PromptQueue()
worker = SessionWorker(sessions=sessions, prompt_queue=prompt_queue)


class RunRequest(BaseModel):
    prompt: str
    session_id: Optional[str] = None
    repo: Optional[str] = None


app = FastAPI(title="Flaky Remediator Sandbox")


@app.on_event("startup")
def start_worker() -> None:
    worker.start()


@app.post("/api/runs")
def create_run(request: RunRequest) -> dict:
    prompt = request.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="Prompt must not be empty")

    repo = (request.repo or AVAILABLE_REPOS[0]).strip()
    if repo not in AVAILABLE_REPOS:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown repo. Available: {', '.join(AVAILABLE_REPOS)}",
        )

    session_id = (request.session_id or "").strip()
    if session_id:
        from modal_backend.session import SESSION_KEY_PREFIX  # noqa: F401

        import re

        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", session_id):
            raise HTTPException(
                status_code=400,
                detail="session_id must match [A-Za-z0-9_-]{1,80}",
            )
    else:
        import uuid

        session_id = f"sess_{uuid.uuid4().hex[:8]}"

    try:
        run = sessions.create_queued_run(
            session_id=session_id,
            repo=repo,
            prompt=prompt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    event = {
        "run_id": run["run_id"],
        "session_id": session_id,
        "repo": repo,
        "prompt": prompt,
    }
    prompt_queue.enqueue(event)
    return {"run_id": run["run_id"], "session_id": session_id, "status": "queued"}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = sessions.get_run_record(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return serialize_run(run)


@app.get("/api/sessions")
def list_sessions() -> dict:
    return {"sessions": sessions.list_sessions()}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict:
    session = sessions.get_session_detail(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@app.get("/api/repos")
def get_repos() -> dict:
    return {"repos": AVAILABLE_REPOS}


@app.get("/api/health")
def health() -> dict:
    return {
        "ok": True,
        "sandbox_script": str(SANDBOX_SCRIPT),
        "sandbox_cwd": str(SANDBOX_CWD),
        "sandbox_python": default_sandbox_python(),
        "state_dict": STATE_DICT_NAME,
        "prompt_queue": PROMPT_QUEUE_NAME,
        "dispatch_queue": DISPATCH_QUEUE_NAME,
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
