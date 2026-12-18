"""Modal Queue wrappers for prompt routing and session dispatch."""

from __future__ import annotations

import os
import queue as pyqueue
from typing import Any

import modal

PROMPT_QUEUE_NAME = os.environ.get(
    "MODAL_WEBAPP_PROMPT_QUEUE", "flaky-remediator-session-prompts"
)
DISPATCH_QUEUE_NAME = os.environ.get(
    "MODAL_WEBAPP_DISPATCH_QUEUE", "flaky-remediator-session-dispatch"
)

_prompt_queue: Any | None = None
_dispatch_queue: Any | None = None


def get_prompt_queue() -> Any:
    global _prompt_queue
    if _prompt_queue is None:
        _prompt_queue = modal.Queue.from_name(
            PROMPT_QUEUE_NAME, create_if_missing=True
        )
    return _prompt_queue


def get_dispatch_queue() -> Any:
    global _dispatch_queue
    if _dispatch_queue is None:
        _dispatch_queue = modal.Queue.from_name(
            DISPATCH_QUEUE_NAME, create_if_missing=True
        )
    return _dispatch_queue


class PromptQueue:
    """FIFO prompt queue partitioned by session ID."""

    def enqueue(self, event: dict[str, Any]) -> None:
        session_id = event["session_id"]
        get_prompt_queue().put(event, partition=session_id)
        get_dispatch_queue().put({"session_id": session_id})

    def dequeue(self, session_id: str) -> dict[str, Any] | None:
        try:
            value = get_prompt_queue().get(partition=session_id, block=False)
        except pyqueue.Empty:
            return None
        return value if isinstance(value, dict) else None

    def requeue(self, event: dict[str, Any]) -> None:
        self.enqueue(event)

    def pending_count(self, session_id: str) -> int:
        try:
            return int(get_prompt_queue().len(partition=session_id))
        except Exception:
            return 0


class DispatchQueue:
    """Notifications that a session has pending prompts."""

    def notify(self, session_id: str) -> None:
        get_dispatch_queue().put({"session_id": session_id})

    def get(self, timeout: float = 1.0) -> dict[str, Any] | None:
        try:
            value = get_dispatch_queue().get(timeout=timeout)
        except pyqueue.Empty:
            return None
        return value if isinstance(value, dict) else None
