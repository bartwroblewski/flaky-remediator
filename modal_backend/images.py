"""Modal Image and snapshot metadata helpers."""

from __future__ import annotations

import os
from typing import Any

import modal

from .dicts import get_state_dict

BASE_IMAGE_NAME = os.environ.get(
    "FLAKY_REMEDIATOR_BASE_IMAGE", "flaky-remediator-agent-runtime"
)
APP_NAME = os.environ.get("FLAKY_REMEDIATOR_APP_NAME", "flaky_remediator_app")


def get_base_image() -> modal.Image:
    return modal.Image.from_name(BASE_IMAGE_NAME)


def get_snapshot_image(snapshot_id: str) -> modal.Image:
    return modal.Image.from_id(snapshot_id)


def get_session_snapshot_id(session_id: str) -> str | None:
    value = get_state_dict().get(session_id)
    return value if isinstance(value, str) else None


def save_session_snapshot_id(session_id: str, snapshot_id: str) -> None:
    get_state_dict().put(session_id, snapshot_id)


def get_app() -> modal.App:
    return modal.App.lookup(APP_NAME, create_if_missing=True)
