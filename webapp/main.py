import os
import queue as pyqueue
import re
import subprocess
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import modal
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

STATE_DICT_NAME = os.environ.get(
    "MODAL_WEBAPP_DICT", "flaky-remediator-sandbox-snapshots"
)
PROMPT_QUEUE_NAME = os.environ.get(
    "MODAL_WEBAPP_PROMPT_QUEUE", "flaky-remediator-session-prompts"
)
DISPATCH_QUEUE_NAME = os.environ.get(
    "MODAL_WEBAPP_DISPATCH_QUEUE", "flaky-remediator-session-dispatch"
)
MAX_WORKERS = int(os.environ.get("WEBAPP_MAX_WORKERS", "4"))

SESSION_KEY_PREFIX = "__web_session__:"
RUN_KEY_PREFIX = "__web_run__:"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")


def load_available_repos() -> list[str]:
    raw = os.environ.get("SANDBOX_REPOS", "bartwroblewski/flaky-bench")
    repos = [item.strip() for item in raw.split(",") if item.strip()]
    return repos or ["bartwroblewski/flaky-bench"]


AVAILABLE_REPOS = load_available_repos()

state_dict = modal.Dict.from_name(STATE_DICT_NAME, create_if_missing=True)
prompt_queue = modal.Queue.from_name(PROMPT_QUEUE_NAME, create_if_missing=True)
dispatch_queue = modal.Queue.from_name(DISPATCH_QUEUE_NAME, create_if_missing=True)

state_lock = threading.Lock()
local_sessions_lock = threading.Lock()
local_active_sessions: set[str] = set()
executor = ThreadPoolExecutor(max_workers=MAX_WORKERS)


def default_sandbox_python() -> str:
    override = os.environ.get("SANDBOX_PYTHON")
    if override:
        return override
    venv_python = REPO_ROOT / "sandbox" / "venv" / "bin" / "python"
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def session_key(session_id: str) -> str:
    return f"{SESSION_KEY_PREFIX}{session_id}"


def run_key(run_id: str) -> str:
    return f"{RUN_KEY_PREFIX}{run_id}"


def get_session_record(session_id: str) -> Optional[dict[str, Any]]:
    value = state_dict.get(session_key(session_id))
    return value if isinstance(value, dict) else None


def get_run_record(run_id: str) -> Optional[dict[str, Any]]:
    value = state_dict.get(run_key(run_id))
    return value if isinstance(value, dict) else None


def serialize_run(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "run_id": run.get("run_id"),
        "session_id": run.get("session_id"),
        "repo": run.get("repo"),
        "prompt": run.get("prompt"),
        "status": run.get("status"),
        "output": run.get("output", ""),
        "returncode": run.get("returncode"),
        "created_at": run.get("created_at"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
    }


def serialize_session(session: dict[str, Any]) -> dict[str, Any]:
    prompt = session.get("last_prompt") or ""
    if len(prompt) > 180:
        prompt = prompt[:177] + "..."
    active_run_id = session.get("active_run_id")
    latest_run_id = active_run_id or session.get("latest_run_id")
    return {
        "session_id": session.get("session_id"),
        "repo": session.get("repo"),
        "status": session.get("status", "idle"),
        "latest_run_id": latest_run_id,
        "active_run_id": active_run_id,
        "last_prompt": prompt,
        "created_at": session.get("created_at"),
        "updated_at": session.get("updated_at"),
    }


class RunRequest(BaseModel):
    prompt: str
    session_id: Optional[str] = None
    repo: Optional[str] = None


app = FastAPI(title="Flaky Remediator Sandbox")


def update_run(run_id: str, **fields: Any) -> None:
    with state_lock:
        run = get_run_record(run_id)
        if run is None:
            return
        run.update(fields)
        state_dict.put(run_key(run_id), run)


def update_session(session_id: str, **fields: Any) -> None:
    with state_lock:
        session = get_session_record(session_id)
        if session is None:
            return
        session.update(fields)
        state_dict.put(session_key(session_id), session)


def process_prompt_event(event: dict[str, Any]) -> None:
    run_id = event["run_id"]
    session_id = event["session_id"]
    repo = event["repo"]
    prompt = event["prompt"]

    now = now_iso()
    update_run(run_id, status="running", started_at=now)
    update_session(
        session_id,
        status="running",
        active_run_id=run_id,
        updated_at=now,
    )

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

    output_parts: list[str] = []
    last_flush = 0.0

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
            output_parts.append(line)
            now_monotonic = time.monotonic()
            if now_monotonic - last_flush >= 1.0:
                update_run(run_id, output="".join(output_parts))
                last_flush = now_monotonic
        returncode = process.wait()
    except Exception as exc:
        output_parts.append(f"\n[webapp error] {exc}\n")
        returncode = 1

    output = "".join(output_parts)
    finished_at = now_iso()

    # If another backend process owns the session lock, requeue this prompt.
    if returncode != 0 and "is locked by" in output:
        update_run(
            run_id,
            status="queued",
            output="",
            started_at=None,
            returncode=None,
        )
        with state_lock:
            session = get_session_record(session_id)
            if session is not None and session.get("active_run_id") == run_id:
                session["active_run_id"] = None
                session["status"] = "queued"
                session["updated_at"] = finished_at
                state_dict.put(session_key(session_id), session)
        time.sleep(1.0)
        prompt_queue.put(event, partition=session_id)
        dispatch_queue.put({"session_id": session_id})
        return

    status = "succeeded" if returncode == 0 else "failed"
    update_run(
        run_id,
        status=status,
        output=output,
        returncode=returncode,
        finished_at=finished_at,
    )
    with state_lock:
        session = get_session_record(session_id)
        if session is not None:
            if session.get("active_run_id") == run_id:
                session["active_run_id"] = None
            session["updated_at"] = finished_at
            session["status"] = status
            state_dict.put(session_key(session_id), session)


def process_session_queue(session_id: str) -> None:
    try:
        while True:
            try:
                event = prompt_queue.get(partition=session_id, block=False)
            except pyqueue.Empty:
                event = None
            if event is None:
                break
            process_prompt_event(event)
    finally:
        with local_sessions_lock:
            local_active_sessions.discard(session_id)
        # Handle the race where a prompt was enqueued just before we removed
        # ourselves from local_active_sessions.
        try:
            pending = prompt_queue.len(partition=session_id)
        except Exception:
            pending = 0
        if pending > 0:
            with local_sessions_lock:
                if session_id not in local_active_sessions:
                    local_active_sessions.add(session_id)
                    executor.submit(process_session_queue, session_id)


def dispatch_loop() -> None:
    while True:
        try:
            message = dispatch_queue.get(timeout=1.0)
        except pyqueue.Empty:
            continue
        except Exception as exc:
            print(f"[webapp worker] dispatch error: {exc}", file=sys.stderr)
            time.sleep(1.0)
            continue
        if not isinstance(message, dict):
            continue
        session_id = message.get("session_id")
        if not session_id:
            continue
        with local_sessions_lock:
            if session_id in local_active_sessions:
                continue
            local_active_sessions.add(session_id)
        executor.submit(process_session_queue, session_id)


@app.on_event("startup")
def start_worker() -> None:
    thread = threading.Thread(target=dispatch_loop, daemon=True)
    thread.start()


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

    now = now_iso()
    run_id = f"run_{uuid.uuid4().hex[:12]}"

    with state_lock:
        session = get_session_record(session_id)
        if session is None:
            session = {
                "session_id": session_id,
                "repo": repo,
                "status": "queued",
                "latest_run_id": run_id,
                "active_run_id": None,
                "last_prompt": prompt,
                "created_at": now,
                "updated_at": now,
            }
        else:
            if session.get("repo") != repo:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Session {session_id} belongs to repo {session.get('repo')}, "
                        f"not {repo}"
                    ),
                )
            session["latest_run_id"] = run_id
            session["last_prompt"] = prompt
            session["updated_at"] = now
            if session.get("status") not in ("running",):
                session["status"] = "queued"

        run = {
            "run_id": run_id,
            "session_id": session_id,
            "repo": repo,
            "prompt": prompt,
            "status": "queued",
            "output": "",
            "returncode": None,
            "created_at": now,
            "started_at": None,
            "finished_at": None,
        }
        state_dict.put(run_key(run_id), run)
        state_dict.put(session_key(session_id), session)

    event = {
        "run_id": run_id,
        "session_id": session_id,
        "repo": repo,
        "prompt": prompt,
    }
    prompt_queue.put(event, partition=session_id)
    dispatch_queue.put({"session_id": session_id})

    return {"run_id": run_id, "session_id": session_id, "status": "queued"}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    run = get_run_record(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return serialize_run(run)


@app.get("/api/sessions")
def list_sessions() -> dict:
    items: list[dict[str, Any]] = []
    for key in state_dict.keys():
        if not isinstance(key, str) or not key.startswith(SESSION_KEY_PREFIX):
            continue
        session = state_dict.get(key)
        if isinstance(session, dict):
            items.append(serialize_session(session))
    items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return {"sessions": items}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict:
    session = get_session_record(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Session not found")
    data = serialize_session(session)
    run_id = data.get("latest_run_id")
    run = get_run_record(run_id) if run_id else None
    data["latest_run"] = serialize_run(run) if run is not None else None
    return data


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
