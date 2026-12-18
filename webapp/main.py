import os
import re
import subprocess
import sys
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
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


@dataclass
class Run:
    run_id: str
    session_id: str
    prompt: str
    status: str = "running"
    output: str = ""
    returncode: Optional[int] = None
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: Optional[str] = None


class RunRequest(BaseModel):
    prompt: str
    session_id: Optional[str] = None
    repo: Optional[str] = None


runs: dict[str, Run] = {}
runs_lock = threading.Lock()
active_sessions: set[str] = set()

app = FastAPI(title="Flaky Remediator Sandbox")


def append_output(run_id: str, chunk: str) -> None:
    with runs_lock:
        run = runs.get(run_id)
        if run is not None:
            run.output += chunk


def finish_run(run_id: str, returncode: int) -> None:
    with runs_lock:
        run = runs.get(run_id)
        if run is None:
            return
        run.returncode = returncode
        run.status = "succeeded" if returncode == 0 else "failed"
        run.finished_at = datetime.now(timezone.utc).isoformat()
        active_sessions.discard(run.session_id)


def run_sandbox_process(
    run_id: str, session_id: str, repo: str, prompt: str
) -> None:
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
    append_output(run_id, f"$ {' '.join(cmd)}\n\n")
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
            append_output(run_id, line)
        returncode = process.wait()
    except Exception as exc:
        append_output(run_id, f"\n[webapp error] {exc}\n")
        returncode = 1
    finish_run(run_id, returncode)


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
        if not SESSION_ID_RE.fullmatch(session_id):
            raise HTTPException(
                status_code=400,
                detail="session_id must match [A-Za-z0-9_-]{1,80}",
            )
    else:
        session_id = f"sess_{uuid.uuid4().hex[:8]}"

    with runs_lock:
        if session_id in active_sessions:
            raise HTTPException(
                status_code=409,
                detail=f"Session {session_id} already has a running sandbox",
            )
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        runs[run_id] = Run(run_id=run_id, session_id=session_id, prompt=prompt)
        active_sessions.add(session_id)

    thread = threading.Thread(
        target=run_sandbox_process,
        args=(run_id, session_id, repo, prompt),
        daemon=True,
    )
    thread.start()
    return {"run_id": run_id, "session_id": session_id}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    with runs_lock:
        run = runs.get(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return {
            "run_id": run.run_id,
            "session_id": run.session_id,
            "prompt": run.prompt,
            "status": run.status,
            "output": run.output,
            "returncode": run.returncode,
            "created_at": run.created_at,
            "finished_at": run.finished_at,
        }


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
