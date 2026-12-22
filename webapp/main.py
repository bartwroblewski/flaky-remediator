import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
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
MAX_WORKERS = int(os.environ.get("WEBAPP_MAX_WORKERS", "4"))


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


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        threading.Thread(
            target=dispatch_prompts, args=(executor,), daemon=True
        ).start()
        yield


app = FastAPI(title="Flaky Remediator Sandbox", lifespan=lifespan)

from queue import Queue

# API threads and worker callbacks send events here. The dispatcher thread
# owns all scheduler state: per-session queues, ready sessions, scheduled IDs.
dispatcher_events: "Queue[tuple[str, object]]" = Queue()
runs: dict[str, dict] = {}
runs_lock = threading.Lock()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def update_run(run_id: str, **fields) -> None:
    with runs_lock:
        run = runs.get(run_id)
        if run is None:
            return
        run.update(fields)


def process_prompt(run_id: str, session_id: str, repo: str, prompt: str) -> None:
    update_run(run_id, status="running", started_at=now_iso())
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
    output_parts = [f"$ {' '.join(cmd)}\n\n"]
    last_flush = 0.0
    returncode = 1
    try:
        process = subprocess.Popen(
            cmd,
            cwd=str(SANDBOX_CWD),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            output_parts.append(line)
            print(line, end="", flush=True)
            now = time.monotonic()
            if now - last_flush >= 1.0:
                update_run(run_id, output="".join(output_parts))
                last_flush = now
        returncode = process.wait()
    except Exception as exc:
        output_parts.append(f"\n[webapp error] {exc}\n")

    update_run(
        run_id,
        status="succeeded" if returncode == 0 else "failed",
        output="".join(output_parts),
        returncode=returncode,
        finished_at=now_iso(),
    )


def dispatch_prompts(executor: ThreadPoolExecutor) -> None:
    # Dispatcher-owned scheduler state; no locks needed.
    session_queues: dict[str, deque[tuple[str, str, str, str]]] = {}
    ready_sessions: deque[str] = deque()
    scheduled_sessions: set[str] = set()
    in_flight = 0

    while True:
        # Dispatch one prompt per ready session, in round-robin order.
        while ready_sessions and in_flight < MAX_WORKERS:
            session_id = ready_sessions.popleft()
            item = session_queues[session_id].popleft()
            in_flight += 1
            future = executor.submit(process_prompt, *item)
            future.add_done_callback(
                lambda _future, sid=session_id: dispatcher_events.put(("done", sid))
            )

        kind, payload = dispatcher_events.get()
        if kind == "prompt":
            item = payload
            session_id = item[1]
            session_queues.setdefault(session_id, deque()).append(item)
            if session_id not in scheduled_sessions:
                scheduled_sessions.add(session_id)
                ready_sessions.append(session_id)
        elif kind == "done":
            session_id = payload
            in_flight -= 1
            if session_queues.get(session_id):
                ready_sessions.append(session_id)
            else:
                scheduled_sessions.discard(session_id)
                session_queues.pop(session_id, None)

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

    run_id = f"run_{uuid.uuid4().hex[:12]}"
    with runs_lock:
        runs[run_id] = {
            "run_id": run_id,
            "session_id": session_id,
            "repo": repo,
            "prompt": prompt,
            "status": "queued",
            "output": "",
            "created_at": now_iso(),
        }
    dispatcher_events.put(("prompt", (run_id, session_id, repo, prompt)))
    return {"ok": True, "run_id": run_id, "session_id": session_id}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    with runs_lock:
        run = runs.get(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Run not found")
        return dict(run)


@app.get("/api/runs/{run_id}/stream")
def stream_run(run_id: str):
    with runs_lock:
        if run_id not in runs:
            raise HTTPException(status_code=404, detail="Run not found")

    def generate():
        sent = 0
        while True:
            with runs_lock:
                run = runs.get(run_id)
                if run is None:
                    return
                status = run.get("status")
                output = run.get("output", "")
            if len(output) > sent:
                yield output[sent:]
                sent = len(output)
            if status not in ("queued", "running"):
                return
            time.sleep(0.1)

    return StreamingResponse(generate(), media_type="text/plain; charset=utf-8")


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
        "max_workers": MAX_WORKERS,
    }


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
