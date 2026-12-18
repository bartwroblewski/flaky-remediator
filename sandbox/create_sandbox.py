#!/usr/bin/env python3
"""CLI entrypoint for running one prompt in a Modal sandbox session."""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dotenv import load_dotenv  # noqa: E402

from modal_backend.sandbox import SandboxManager  # noqa: E402
from modal_backend.session import SessionLockedError  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--session-id",
        default=os.environ.get("FLAKY_SESSION_ID"),
        help="Session ID used to persist/restore a filesystem snapshot",
    )
    parser.add_argument(
        "--prompt",
        default=None,
        help="Optional task prompt passed to the agent (defaults to built-in prompt)",
    )
    parser.add_argument(
        "--repo",
        default=os.environ.get("FLAKY_REPO", "bartwroblewski/flaky-bench"),
        help="Target repository in OWNER/REPO form",
    )
    parser.add_argument(
        "--run-id",
        default=None,
        help="Existing shared run record ID to update (used by queue worker)",
    )
    args = parser.parse_args(argv)
    session_id = args.session_id or f"sess_{uuid.uuid4().hex[:8]}"

    try:
        return SandboxManager().run_session(
            session_id=session_id,
            repo=args.repo,
            prompt=args.prompt,
            run_id=args.run_id,
            on_output=lambda line: print(line, end="", flush=True),
        )
    except SessionLockedError as exc:
        print(f"[session] {exc}", file=sys.stderr, flush=True)
        return 1
    except Exception as exc:
        print(str(exc), file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
