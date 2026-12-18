"""Session manager: shared metadata, run records, and distributed locks."""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from .dicts import (
    LEGACY_SESSION_KEY_PREFIX,
    SESSION_KEY_PREFIX,
    get_state_dict,
    legacy_session_key,
    run_key,
    session_key,
)

LOCK_PREFIX = "__lock__:"
REAPER_PREFIX = "__lock_reap__:"
DEFAULT_LOCK_TTL_SECONDS = 2 * 60 * 60
REAPER_TTL_SECONDS = 60


class SessionLockedError(RuntimeError):
    def __init__(self, session_id: str, holder: dict[str, Any] | None) -> None:
        self.session_id = session_id
        self.holder = holder or {}
        owner = self.holder.get("owner", "unknown")
        expires_at = self.holder.get("expires_at")
        super().__init__(
            f"Session {session_id} is locked by {owner}"
            + (f" until {expires_at}" if expires_at else "")
        )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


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


class SessionManager:
    def __init__(self, state: Any | None = None) -> None:
        self.state = state if state is not None else get_state_dict()
        self._lock = threading.Lock()

    # --- sessions ---------------------------------------------------------
    def get_session_record(self, session_id: str) -> Optional[dict[str, Any]]:
        value = self.state.get(session_key(session_id))
        if isinstance(value, dict):
            return value
        legacy = self.state.get(legacy_session_key(session_id))
        if isinstance(legacy, dict):
            return legacy
        # Fallback for CLI-created sessions that only have a raw snapshot key.
        snapshot_id = self.state.get(session_id)
        if isinstance(snapshot_id, str):
            now = now_iso()
            return {
                "session_id": session_id,
                "repo": None,
                "status": "idle",
                "latest_run_id": None,
                "active_run_id": None,
                "last_prompt": "",
                "created_at": now,
                "updated_at": now,
            }
        return None

    def list_sessions(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        keys = list(self.state.keys())
        for key in keys:
            if not isinstance(key, str):
                continue
            if key.startswith(SESSION_KEY_PREFIX):
                session = self.state.get(key)
                if isinstance(session, dict) and session.get("session_id") not in seen:
                    seen.add(session.get("session_id"))
                    items.append(serialize_session(session))
            elif key.startswith(LEGACY_SESSION_KEY_PREFIX):
                session = self.state.get(key)
                if isinstance(session, dict) and session.get("session_id") not in seen:
                    seen.add(session.get("session_id"))
                    items.append(serialize_session(session))
        for key in keys:
            if not isinstance(key, str) or key.startswith("__") or key in seen:
                continue
            value = self.state.get(key)
            if isinstance(value, str):
                session = self.get_session_record(key)
                if session is not None:
                    seen.add(key)
                    items.append(serialize_session(session))
        items.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return items

    def mark_session_started(
        self, *, session_id: str, repo: str, prompt: str | None = None
    ) -> dict[str, Any]:
        now = now_iso()
        with self._lock:
            existing = self.state.get(session_key(session_id))
            if isinstance(existing, dict):
                session = dict(existing)
            else:
                session = {
                    "session_id": session_id,
                    "repo": repo,
                    "latest_run_id": None,
                    "active_run_id": None,
                    "last_prompt": "",
                    "created_at": now,
                }
            session["session_id"] = session_id
            session["repo"] = repo
            session["status"] = "running"
            session["updated_at"] = now
            if prompt:
                session["last_prompt"] = prompt
            self.state.put(session_key(session_id), session)
            return session

    def update_session(self, session_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        with self._lock:
            session = self.get_session_record(session_id)
            if session is None:
                return None
            session.update(fields)
            self.state.put(session_key(session_id), session)
            return session

    def get_session_detail(self, session_id: str) -> Optional[dict[str, Any]]:
        session = self.get_session_record(session_id)
        if session is None:
            return None
        data = serialize_session(session)
        run_id = data.get("latest_run_id")
        run = self.get_run_record(run_id) if run_id else None
        data["latest_run"] = serialize_run(run) if run is not None else None
        return data

    # --- runs -------------------------------------------------------------
    def get_run_record(self, run_id: str) -> Optional[dict[str, Any]]:
        value = self.state.get(run_key(run_id))
        return value if isinstance(value, dict) else None

    def update_run(self, run_id: str, **fields: Any) -> Optional[dict[str, Any]]:
        with self._lock:
            run = self.get_run_record(run_id)
            if run is None:
                return None
            run.update(fields)
            self.state.put(run_key(run_id), run)
            return run

    def create_queued_run(
        self,
        *,
        session_id: str,
        repo: str,
        prompt: str,
    ) -> dict[str, Any]:
        now = now_iso()
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        with self._lock:
            session = self.get_session_record(session_id)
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
                existing_repo = session.get("repo")
                if existing_repo and existing_repo != repo:
                    raise ValueError(
                        f"Session {session_id} belongs to repo {existing_repo}, not {repo}"
                    )
                if not existing_repo:
                    session["repo"] = repo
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
            self.state.put(run_key(run_id), run)
            self.state.put(session_key(session_id), session)
            return run

    def begin_run(
        self,
        *,
        session_id: str,
        repo: str,
        prompt: str | None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        now = now_iso()
        with self._lock:
            existing_session = self.get_session_record(session_id)
            if existing_session is not None:
                existing_repo = existing_session.get("repo")
                if existing_repo and existing_repo != repo:
                    raise ValueError(
                        f"Session {session_id} belongs to repo {existing_repo}, not {repo}"
                    )

            actual_run_id = run_id or f"run_{uuid.uuid4().hex[:12]}"
            run = self.get_run_record(actual_run_id)
            if run is None:
                run = {
                    "run_id": actual_run_id,
                    "session_id": session_id,
                    "repo": repo,
                    "prompt": prompt or "",
                    "status": "running",
                    "output": "",
                    "returncode": None,
                    "created_at": now,
                    "started_at": now,
                    "finished_at": None,
                }
            else:
                run = dict(run)
                run["status"] = "running"
                run["started_at"] = run.get("started_at") or now
                run["repo"] = repo
                if prompt:
                    run["prompt"] = prompt
            self.state.put(run_key(actual_run_id), run)

            if existing_session is None:
                session = {
                    "session_id": session_id,
                    "repo": repo,
                    "status": "running",
                    "latest_run_id": actual_run_id,
                    "active_run_id": actual_run_id,
                    "last_prompt": prompt or "",
                    "created_at": now,
                    "updated_at": now,
                }
            else:
                session = dict(existing_session)
                session["repo"] = repo
                if not session.get("latest_run_id"):
                    session["latest_run_id"] = actual_run_id
                session["active_run_id"] = actual_run_id
                session["status"] = "running"
                session["updated_at"] = now
                if prompt:
                    session["last_prompt"] = prompt
            self.state.put(session_key(session_id), session)
            return run

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        output: str,
        returncode: int | None,
    ) -> None:
        finished_at = now_iso()
        with self._lock:
            run = self.get_run_record(run_id)
            if run is not None:
                run = dict(run)
                run["status"] = status
                run["output"] = output
                run["returncode"] = returncode
                run["finished_at"] = finished_at
                self.state.put(run_key(run_id), run)
            session_id = run.get("session_id") if run is not None else None
            if session_id:
                session = self.get_session_record(session_id)
                if session is not None:
                    session = dict(session)
                    if session.get("active_run_id") == run_id:
                        session["active_run_id"] = None
                    session["status"] = status
                    session["updated_at"] = finished_at
                    self.state.put(session_key(session_id), session)

    def record_snapshot(
        self,
        *,
        session_id: str,
        repo: str,
        prompt: str | None,
        snapshot_id: str,
        status: str = "idle",
    ) -> None:
        # Raw key is used by sandbox image restore.
        self.state.put(session_id, snapshot_id)
        now = now_iso()
        with self._lock:
            existing = self.state.get(session_key(session_id))
            if isinstance(existing, dict):
                meta = dict(existing)
            else:
                meta = {
                    "session_id": session_id,
                    "status": "idle",
                    "latest_run_id": None,
                    "active_run_id": None,
                    "last_prompt": "",
                    "created_at": now,
                }
            meta["session_id"] = session_id
            meta["repo"] = repo
            meta["updated_at"] = now
            meta["status"] = status
            if prompt:
                meta["last_prompt"] = prompt
            self.state.put(session_key(session_id), meta)

    # --- locks ------------------------------------------------------------
    @staticmethod
    def _lock_key(session_id: str) -> str:
        return f"{LOCK_PREFIX}{session_id}"

    @staticmethod
    def _reaper_key(session_id: str) -> str:
        return f"{REAPER_PREFIX}{session_id}"

    @staticmethod
    def _new_token() -> str:
        return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"

    def acquire_lock(
        self,
        session_id: str,
        *,
        ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
    ) -> str:
        token = self._new_token()
        now = time.time()
        lock_value = {
            "owner": token,
            "acquired_at": now,
            "expires_at": now + ttl_seconds,
        }
        key = self._lock_key(session_id)
        if self.state.put(key, lock_value, skip_if_exists=True):
            return token

        existing = self.state.get(key)
        if isinstance(existing, dict) and float(existing.get("expires_at", 0)) > now:
            raise SessionLockedError(session_id, existing)

        reaper_key = self._reaper_key(session_id)
        reaper_value = {"owner": token, "expires_at": now + REAPER_TTL_SECONDS}
        if not self.state.put(reaper_key, reaper_value, skip_if_exists=True):
            raise SessionLockedError(session_id, existing)

        try:
            current = self.state.get(key)
            if (
                isinstance(current, dict)
                and float(current.get("expires_at", 0)) <= time.time()
            ):
                self.state.pop(key, None)
        finally:
            current_reaper = self.state.get(reaper_key)
            if (
                isinstance(current_reaper, dict)
                and current_reaper.get("owner") == token
            ):
                self.state.pop(reaper_key, None)

        if self.state.put(key, lock_value, skip_if_exists=True):
            return token
        raise SessionLockedError(session_id, self.state.get(key))

    def release_lock(self, session_id: str, token: str) -> bool:
        key = self._lock_key(session_id)
        try:
            current = self.state.get(key)
            if isinstance(current, dict) and current.get("owner") == token:
                self.state.pop(key, None)
                return True
        except Exception:
            return False
        return False

    def get_lock(self, session_id: str) -> dict[str, Any] | None:
        value = self.state.get(self._lock_key(session_id))
        return value if isinstance(value, dict) else None
