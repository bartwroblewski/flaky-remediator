"""Queue worker: routes prompts from Modal Queue into sandbox runs."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .queues import DispatchQueue, PromptQueue
from .session import SessionManager, now_iso

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SANDBOX_SCRIPT = REPO_ROOT / "sandbox" / "create_sandbox.py"
DEFAULT_SANDBOX_CWD = REPO_ROOT / "sandbox"
MAX_WORKERS = int(os.environ.get("WEBAPP_MAX_WORKERS", "4"))


def default_sandbox_python() -> str:
    override = os.environ.get("SANDBOX_PYTHON")
    if override:
        return override
    venv_python = REPO_ROOT / "sandbox" / "venv" / "bin" / "python"
    if venv_python.is_file():
        return str(venv_python)
    return sys.executable


class SessionWorker:
    def __init__(
        self,
        sessions: SessionManager | None = None,
        prompt_queue: PromptQueue | None = None,
        dispatch_queue: DispatchQueue | None = None,
        *,
        sandbox_script: Path | None = None,
        sandbox_cwd: Path | None = None,
        max_workers: int = MAX_WORKERS,
    ) -> None:
        self.sessions = sessions or SessionManager()
        self.prompt_queue = prompt_queue or PromptQueue()
        self.dispatch_queue = dispatch_queue or DispatchQueue()
        self.sandbox_script = sandbox_script or Path(
            os.environ.get("SANDBOX_CREATE_SCRIPT", DEFAULT_SANDBOX_SCRIPT)
        )
        self.sandbox_cwd = sandbox_cwd or Path(
            os.environ.get("SANDBOX_CWD", DEFAULT_SANDBOX_CWD)
        )
        self.executor = ThreadPoolExecutor(max_workers=max_workers)
        self.local_sessions_lock = threading.Lock()
        self.local_active_sessions: set[str] = set()
        self._worker_thread: threading.Thread | None = None

    def start(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(target=self._dispatch_loop, daemon=True)
        self._worker_thread.start()

    def _dispatch_loop(self) -> None:
        while True:
            try:
                message = self.dispatch_queue.get(timeout=1.0)
            except Exception as exc:
                print(f"[worker] dispatch error: {exc}", file=sys.stderr)
                time.sleep(1.0)
                continue
            if not message:
                continue
            session_id = message.get("session_id")
            if not session_id:
                continue
            with self.local_sessions_lock:
                if session_id in self.local_active_sessions:
                    continue
                self.local_active_sessions.add(session_id)
            self.executor.submit(self._process_session_queue, session_id)

    def _process_session_queue(self, session_id: str) -> None:
        try:
            while True:
                event = self.prompt_queue.dequeue(session_id)
                if event is None:
                    break
                self._process_prompt_event(event)
        finally:
            with self.local_sessions_lock:
                self.local_active_sessions.discard(session_id)
            # Handle a prompt enqueued just before we marked the session idle.
            if self.prompt_queue.pending_count(session_id) > 0:
                with self.local_sessions_lock:
                    if session_id not in self.local_active_sessions:
                        self.local_active_sessions.add(session_id)
                        self.executor.submit(self._process_session_queue, session_id)

    def _process_prompt_event(self, event: dict[str, Any]) -> None:
        run_id = event["run_id"]
        session_id = event["session_id"]
        repo = event["repo"]
        prompt = event["prompt"]

        now = now_iso()
        self.sessions.update_run(run_id, status="running", started_at=now)
        self.sessions.update_session(
            session_id,
            status="running",
            active_run_id=run_id,
            updated_at=now,
        )

        cmd = [
            default_sandbox_python(),
            str(self.sandbox_script),
            "--session-id",
            session_id,
            "--repo",
            repo,
            "--prompt",
            prompt,
            "--run-id",
            run_id,
        ]

        output_parts: list[str] = []
        last_flush = 0.0
        try:
            process = subprocess.Popen(
                cmd,
                cwd=str(self.sandbox_cwd),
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
                    self.sessions.update_run(run_id, output="".join(output_parts))
                    last_flush = now_monotonic
            returncode = process.wait()
        except Exception as exc:
            output_parts.append(f"\n[worker error] {exc}\n")
            returncode = 1

        output = "".join(output_parts)
        finished_at = now_iso()

        if returncode != 0 and "is locked by" in output:
            self.sessions.update_run(
                run_id,
                status="queued",
                output="",
                started_at=None,
                returncode=None,
            )
            session = self.sessions.get_session_record(session_id)
            if session is not None and session.get("active_run_id") == run_id:
                self.sessions.update_session(
                    session_id,
                    active_run_id=None,
                    status="queued",
                    updated_at=finished_at,
                )
            time.sleep(1.0)
            self.prompt_queue.requeue(event)
            return

        status = "succeeded" if returncode == 0 else "failed"
        self.sessions.update_run(
            run_id,
            status=status,
            output=output,
            returncode=returncode,
            finished_at=finished_at,
        )
        session = self.sessions.get_session_record(session_id)
        if session is not None:
            fields: dict[str, Any] = {
                "updated_at": finished_at,
                "status": status,
            }
            if session.get("active_run_id") == run_id:
                fields["active_run_id"] = None
            self.sessions.update_session(session_id, **fields)
