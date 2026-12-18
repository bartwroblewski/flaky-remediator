"""Modal Dict namespaces used by the sandbox backend."""

from __future__ import annotations

import os
from typing import Any

import modal

STATE_DICT_NAME = os.environ.get(
    "MODAL_WEBAPP_DICT", "flaky-remediator-sandbox-snapshots"
)

SESSION_KEY_PREFIX = "__session__:"
LEGACY_SESSION_KEY_PREFIX = "__web_session__:"
RUN_KEY_PREFIX = "__web_run__:"

_state_dict: Any | None = None


def get_state_dict() -> Any:
    global _state_dict
    if _state_dict is None:
        _state_dict = modal.Dict.from_name(STATE_DICT_NAME, create_if_missing=True)
    return _state_dict


def session_key(session_id: str) -> str:
    return f"{SESSION_KEY_PREFIX}{session_id}"


def legacy_session_key(session_id: str) -> str:
    return f"{LEGACY_SESSION_KEY_PREFIX}{session_id}"


def run_key(run_id: str) -> str:
    return f"{RUN_KEY_PREFIX}{run_id}"
