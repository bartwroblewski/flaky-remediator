#!/usr/bin/env python3
"""Run the deterministic flaky-remediation steps, then start the Pi/Node agent.

This launcher is the boundary between the Python deterministic steps and the
Node agent. It expects a JSON payload, e.g.:

  {"job_id": "140171144437", "repo": "bartwroblewski/flaky-bench"}

It then:

  1. Runs fetch_flaky_job_info.py to build job context.
  2. Runs prepare_target_repo.py to check out the job SHA locally.
  3. Runs reproduce_flaky_test.py to run the baseline reproduction.
  4. Invokes the Node agent with the combined deterministic context.

Standalone usage from the target repo checkout:

  python3 /opt/agent/scripts/run_flaky_agent.py \
      '{"job_id":"140171144437","repo":"bartwroblewski/flaky-bench"}'
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
AGENT_DIR = SCRIPT_DIR.parent
AGENT_ENTRY = AGENT_DIR / "dist" / "index.js"

FETCH_SCRIPT = SCRIPT_DIR / "fetch_flaky_job_info.py"
PREPARE_SCRIPT = SCRIPT_DIR / "prepare_target_repo.py"
REPRODUCE_SCRIPT = SCRIPT_DIR / "reproduce_flaky_test.py"


def run_step(
    script: Path,
    args: list[str],
    *,
    input_text: str | None = None,
) -> dict[str, Any]:
    process = subprocess.run(
        [sys.executable, str(script), *args],
        input=input_text,
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = (process.stderr or process.stdout or "unknown error").strip()
        raise RuntimeError(f"{script.name} failed: {detail}")
    try:
        return json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"{script.name} returned invalid JSON: {process.stdout[:500]}"
        ) from exc


def run_agent(payload: dict[str, Any]) -> int:
    job_info = run_step(
        FETCH_SCRIPT,
        [str(payload["job_id"]), "--repo", str(payload["repo"])],
    )
    workspace = run_step(
        PREPARE_SCRIPT,
        [],
        input_text=json.dumps(job_info),
    )
    reproduction = run_step(
        REPRODUCE_SCRIPT,
        [],
        input_text=json.dumps(job_info),
    )

    final_payload = {
        "job_id": payload["job_id"],
        "repo": payload["repo"],
        "context": {
            "job_info": job_info,
            "workspace": workspace,
            "reproduction": reproduction,
        },
    }

    process = subprocess.run(
        ["node", str(AGENT_ENTRY), json.dumps(final_payload)],
        cwd=str(Path.cwd()),
        check=False,
    )
    return process.returncode


def parse_payload(argv: list[str]) -> dict[str, Any]:
    raw = " ".join(argv).strip()
    if not raw:
        raise SystemExit(
            'Usage: python3 run_flaky_agent.py \'{"job_id":"...","repo":"OWNER/REPO"}\''
        )

    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("payload must be a JSON object")
    if not payload.get("job_id"):
        raise ValueError("payload must include job_id")
    if not payload.get("repo"):
        raise ValueError("payload must include repo")
    return payload


def main(argv: list[str] | None = None) -> int:
    try:
        payload = parse_payload(argv if argv is not None else sys.argv[1:])
        return run_agent(payload)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
