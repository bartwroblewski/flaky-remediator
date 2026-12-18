"""Distributed session locks backed by a Modal Dict.

Acquisition uses Modal Dict's atomic `put(..., skip_if_exists=True)` primitive.
Lock values are namespaced under `__lock__:<session_id>` so they can share the
existing snapshot metadata Dict without colliding with snapshot IDs.
"""

from __future__ import annotations

import os
import socket
import time
import uuid
from typing import Any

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


def _lock_key(session_id: str) -> str:
    return f"{LOCK_PREFIX}{session_id}"


def _reaper_key(session_id: str) -> str:
    return f"{REAPER_PREFIX}{session_id}"


def _new_token() -> str:
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"


def acquire_session_lock(
    store: Any,
    session_id: str,
    *,
    ttl_seconds: int = DEFAULT_LOCK_TTL_SECONDS,
) -> str:
    """Acquire a session lock or raise SessionLockedError.

    Returns an owner token to pass to release_session_lock.
    """
    token = _new_token()
    now = time.time()
    lock_value = {
        "owner": token,
        "acquired_at": now,
        "expires_at": now + ttl_seconds,
    }
    key = _lock_key(session_id)

    if store.put(key, lock_value, skip_if_exists=True):
        return token

    existing = store.get(key)
    if isinstance(existing, dict) and float(existing.get("expires_at", 0)) > now:
        raise SessionLockedError(session_id, existing)

    # Stale lock: serialize reclamation with a short-lived reaper lock so only
    # one contender removes the expired holder.
    reaper_key = _reaper_key(session_id)
    reaper_value = {
        "owner": token,
        "expires_at": now + REAPER_TTL_SECONDS,
    }
    if not store.put(reaper_key, reaper_value, skip_if_exists=True):
        raise SessionLockedError(session_id, existing)

    try:
        current = store.get(key)
        if isinstance(current, dict) and float(current.get("expires_at", 0)) <= time.time():
            store.pop(key, None)
    finally:
        current_reaper = store.get(reaper_key)
        if isinstance(current_reaper, dict) and current_reaper.get("owner") == token:
            store.pop(reaper_key, None)

    # Retry; another contender may have acquired the lock while we reclaimed it.
    if store.put(key, lock_value, skip_if_exists=True):
        return token
    raise SessionLockedError(session_id, store.get(key))


def release_session_lock(store: Any, session_id: str, token: str) -> bool:
    """Release a lock only if this token still owns it."""
    key = _lock_key(session_id)
    try:
        current = store.get(key)
        if isinstance(current, dict) and current.get("owner") == token:
            store.pop(key, None)
            return True
    except Exception:
        return False
    return False


def get_session_lock(store: Any, session_id: str) -> dict[str, Any] | None:
    value = store.get(_lock_key(session_id))
    return value if isinstance(value, dict) else None
