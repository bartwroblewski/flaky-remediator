import os
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

WEBAPP_DIR = Path(__file__).resolve().parent
REPO_ROOT = WEBAPP_DIR.parent
FRONTEND_DIR = WEBAPP_DIR / "frontend"
SANDBOX_SCRIPT = Path(
    os.environ.get("SANDBOX_CREATE_SCRIPT", REPO_ROOT / "sandbox" / "create_sandbox.py")
)
SANDBOX_CWD = Path(os.environ.get("SANDBOX_CWD", REPO_ROOT / "sandbox"))
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def load_available_repos() -> list[str]:
    raw = os.environ.get("SANDBOX_REPOS", "bartwroblewski/flaky-bench")
    repos = [item.strip() for item in raw.split(",") if item.strip()]
    return repos or ["bartwroblewski/flaky-bench"]


AVAILABLE_REPOS = load_available_repos()


def default_sandbox_python() -> str:
    override = os.environ.get("SANDBOX_PYTHON")
    if override:
        return override
    venv_python = REPO_ROOT / "sandbox" / "venv" / "bin" / "python"
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


class RunRequest(BaseModel):
    prompt: str
    session_id: Optional[str] = None
    repo: Optional[str] = None


app = FastAPI(title="Flaky Remediator Sandbox")


def stream_sandbox(
    session_id: str,
    repo: str,
    prompt: str,
):
    cmd = [
        default_sandbox_python(),
        str(SANDBOX_SCRIPT),
        "--session-id",
        session_id,
        "--repo",
        repo,
        "--prompt",
        prompt,
    ]
    yield f"$ {' '.join(cmd)}\n\n"
    try:
        process = subprocess.Popen(
            cmd,
            cwd=str(SANDBOX_CWD),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=os.environ.copy(),
        )
        assert process.stdout is not None
        for line in process.stdout:
            yield line
        returncode = process.wait()
        if returncode != 0:
            yield f"\n[webapp] sandbox process exited with code {returncode}\n"
    except Exception as exc:
        yield f"\n[webapp error] {exc}\n"


@app.post("/api/runs")
def create_run(request: RunRequest):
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
        if not SESSION_ID_RE.fullmatch(session_id):
            raise HTTPException(
                status_code=400,
                detail="session_id must match [A-Za-z0-9_-]{1,80}",
            )
    else:
        session_id = f"sess_{uuid.uuid4().hex[:8]}"

    return StreamingResponse(
        stream_sandbox(session_id, repo, prompt),
        media_type="text/plain; charset=utf-8",
        headers={"X-Session-Id": session_id},
    )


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
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
