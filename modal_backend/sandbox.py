"""Sandbox manager: Modal Sandbox lifecycle, repo sync, execution, snapshots."""

from __future__ import annotations

import json
import os
import time
from typing import Callable

import modal

from .images import (
    get_app,
    get_base_image,
    get_session_snapshot_id,
    get_snapshot_image,
)
from .session import SessionLockedError, SessionManager, now_iso

AGENT_REPO_URL = os.environ.get(
    "AGENT_REPO_URL",
    "https://github.com/bartwroblewski/flaky-remediator.git",
)
AGENT_REPO_DIR = "/tmp/agent-repo"
TARGET_REPO_DIR = "/app"


class SandboxManager:
    def __init__(self, sessions: SessionManager | None = None) -> None:
        self.sessions = sessions or SessionManager()
        self.app = get_app()
        self.secret = modal.Secret.from_dotenv()

    @staticmethod
    def _write(line: str, on_output: Callable[[str], None] | None) -> None:
        if on_output is not None:
            on_output(line)
        else:
            print(line, end="", flush=True)

    def _stream_process(
        self,
        process: modal.container_process.ContainerProcess,
        on_output: Callable[[str], None] | None,
    ) -> int:
        for line in process.stdout:
            self._write(line, on_output)
        process.wait()
        return process.returncode

    def _run_required(
        self,
        sb: modal.Sandbox,
        args: list[str],
        on_output: Callable[[str], None] | None,
        *,
        timeout: int = 600,
    ) -> None:
        process = sb.exec(
            *args,
            timeout=timeout,
            stderr=modal.stream_type.StreamType.STDOUT,
        )
        returncode = self._stream_process(process, on_output)
        if returncode != 0:
            raise RuntimeError(f"[sandbox] command exited with code {returncode}")

    def run_session(
        self,
        *,
        session_id: str,
        repo: str,
        prompt: str | None = None,
        on_output: Callable[[str], None] | None = None,
        run_id: str | None = None,
    ) -> int:
        lock_token = self.sessions.acquire_lock(session_id)
        run_status = "failed"
        run_returncode: int | None = 1
        session_started = False
        active_run_id: str | None = None
        output_parts: list[str] = []
        last_flush = 0.0

        def emit(text: str) -> None:
            nonlocal last_flush
            output_parts.append(text)
            now_monotonic = time.monotonic()
            if active_run_id and now_monotonic - last_flush >= 1.0:
                self.sessions.update_run(active_run_id, output="".join(output_parts))
                last_flush = now_monotonic
            if on_output is not None:
                on_output(text)
            else:
                print(text, end="", flush=True)

        try:
            run = self.sessions.begin_run(
                session_id=session_id,
                repo=repo,
                prompt=prompt,
                run_id=run_id,
            )
            active_run_id = run["run_id"]
            run_status = "failed"
            run_returncode = 1
            session_started = True
            emit(f"[session] lock acquired for {session_id}\n")
            base_image = get_base_image()
            snapshot_id = get_session_snapshot_id(session_id)
            restored = False

            if snapshot_id:
                emit(f"[session] restoring {session_id} from snapshot {snapshot_id}\n")
                try:
                    sb = modal.Sandbox.create(
                        app=self.app,
                        image=get_snapshot_image(snapshot_id),
                        secrets=[self.secret],
                    )
                    restored = True
                except modal.exception.NotFoundError:
                    emit(f"[session] snapshot {snapshot_id} is missing/expired; starting fresh\n")
                    sb = modal.Sandbox.create(
                        app=self.app,
                        image=base_image,
                        secrets=[self.secret],
                    )
            else:
                emit(f"[session] starting new session {session_id}\n")
                sb = modal.Sandbox.create(
                    app=self.app,
                    image=base_image,
                    secrets=[self.secret],
                )

            agent_started = False
            try:
                if not restored:
                    target_repo_url = f"https://github.com/{repo}.git"
                    self._run_required(
                        sb,
                        [
                            "bash",
                            "-lc",
                            (
                                "set -euo pipefail; "
                                f"TARGET_REPO_DIR={TARGET_REPO_DIR}; "
                                f"TARGET_REPO_URL={target_repo_url}; "
                                'if [ -n "${GH_TOKEN:-}" ]; then '
                                '  ASKPASS="$(mktemp)"; '
                                '  cat > "$ASKPASS" <<\'EOF\'\n'
                                "#!/bin/sh\n"
                                'case "$1" in\n'
                                '  *Username*) printf \'%s\\n\' "x-access-token" ;;\n'
                                '  *) printf \'%s\\n\' "${GH_TOKEN:-}" ;;\n'
                                "esac\n"
                                "EOF\n"
                                '  chmod 700 "$ASKPASS"; '
                                '  export GIT_ASKPASS="$ASKPASS"; '
                                "  export GIT_TERMINAL_PROMPT=0; "
                                '  trap \'rm -f "$ASKPASS"\' EXIT; '
                                "fi; "
                                "rm -rf /tmp/target-repo; "
                                'git clone --no-checkout "$TARGET_REPO_URL" /tmp/target-repo; '
                                'mkdir -p "$TARGET_REPO_DIR"; '
                                'rm -rf "$TARGET_REPO_DIR/.git"; '
                                'cp -a /tmp/target-repo/.git "$TARGET_REPO_DIR/.git"; '
                                "rm -rf /tmp/target-repo; "
                                'if [ -f "$TARGET_REPO_DIR/requirements.txt" ]; then '
                                '  python3 -m pip install --no-cache-dir --disable-pip-version-check --no-input -r "$TARGET_REPO_DIR/requirements.txt"; '
                                "fi"
                            ),
                        ],
                        emit,
                    )
                    self._run_required(
                        sb,
                        [
                            "bash",
                            "-lc",
                            (
                                "set -euo pipefail; "
                                f"rm -rf {AGENT_REPO_DIR}; "
                                f"git clone --depth 1 {AGENT_REPO_URL} {AGENT_REPO_DIR}; "
                                f"cp -a {AGENT_REPO_DIR}/agent/. /opt/agent/; "
                                "cd /opt/agent; "
                                "npm install --no-audit --no-fund; "
                                "npm run build"
                            ),
                        ],
                        emit,
                    )

                agent_started = True
                agent_payload: dict[str, object] = {
                    "job_id": "154347102705",
                    "repo": repo,
                }
                if prompt:
                    agent_payload["prompt"] = prompt

                if restored:
                    emit("[session] starting Pi from persisted filesystem session\n")
                p = sb.exec(
                    "node",
                    "/opt/agent/dist/index.js",
                    json.dumps(agent_payload),
                    timeout=1800,
                    stderr=modal.stream_type.StreamType.STDOUT,
                )
                returncode = self._stream_process(p, emit)
                run_status = "succeeded" if returncode == 0 else "failed"
                run_returncode = returncode
                return returncode
            finally:
                if agent_started:
                    try:
                        snapshot = sb.snapshot_filesystem()
                        snapshot_id = snapshot.object_id
                        self.sessions.record_snapshot(
                            session_id=session_id,
                            repo=repo,
                            prompt=prompt,
                            snapshot_id=snapshot_id,
                            status=run_status,
                        )
                        emit(
                            f"[session] saved snapshot {snapshot_id} for session {session_id}\n"
                        )
                    except Exception as exc:
                        emit(f"[session] snapshot failed: {exc}\n")
                sb.terminate()
        finally:
            if active_run_id:
                self.sessions.finish_run(
                    active_run_id,
                    status=run_status,
                    output="".join(output_parts),
                    returncode=run_returncode,
                )
            self.sessions.release_lock(session_id, lock_token)
