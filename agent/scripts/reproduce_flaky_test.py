#!/usr/bin/env python3
"""Deterministic baseline reproduction of a fetched flaky GitHub job.

Runs the pytest command from the job info in the current working directory and
returns a compact pass/fail summary. Intended to run after
fetch_flaky_job_info.py and before agent inference, but it can also be executed
standalone for testing.

Standalone usage:

  # First fetch job info:
  GH_TOKEN=github_pat_... python3 agent/scripts/fetch_flaky_job_info.py \
      140171144437 --repo bartwroblewski/flaky-bench > /tmp/job-info.json

  # Then reproduce in the target repo checkout:
  cd /path/to/target-repo
  python3 /path/to/reproduce_flaky_test.py --job-info /tmp/job-info.json --pretty

  # Or pipe job info on stdin:
  cat /tmp/job-info.json | python3 /path/to/reproduce_flaky_test.py

The script reads the JSON produced by fetch_flaky_job_info.py. It prefers the
pytest command recorded there, runs it locally, and returns compact JSON:

  {"reproduced": true, "exit_code": 1, "failed_tests": ["..."], "duration_ms": 123}
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import fetch_flaky_job_info as job_info_tools  # noqa: E402

DEFAULT_TIMEOUT_SECONDS = 120


def build_local_command(
    job_info: dict[str, Any],
    junit_path: Path | None = None,
) -> list[str]:
    raw_command = ((job_info.get("pytest") or {}).get("command") or "").strip()
    if not raw_command:
        raise ValueError("job info does not contain pytest.command")

    argv = shlex.split(raw_command)
    if not argv:
        raise ValueError("pytest.command is empty")

    if junit_path is None:
        return argv

    rebuilt: list[str] = []
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg.startswith("--junitxml="):
            rebuilt.append(f"--junitxml={junit_path}")
            index += 1
            continue
        if arg == "--junitxml" and index + 1 < len(argv):
            rebuilt.extend(["--junitxml", str(junit_path)])
            index += 2
            continue
        rebuilt.append(arg)
        index += 1
    return rebuilt


def reproduce_job(
    job_info: dict[str, Any],
    workdir: Path,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="flaky-repro-") as temp_dir:
        junit_path = Path(temp_dir) / "report.xml"
        command = build_local_command(job_info, junit_path=junit_path)
        timed_out = False
        exit_code: int | None = None
        output = ""

        try:
            process = subprocess.run(
                command,
                cwd=str(workdir),
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            exit_code = process.returncode
            output = (process.stdout or "") + "\n" + (process.stderr or "")
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = exc.stdout or ""
            stderr = exc.stderr or ""
            if isinstance(stdout, bytes):
                stdout = stdout.decode("utf-8", errors="replace")
            if isinstance(stderr, bytes):
                stderr = stderr.decode("utf-8", errors="replace")
            output = stdout + "\n" + stderr
        except FileNotFoundError as exc:
            return {
                "reproduced": False,
                "error": f"command not found: {exc.filename or command[0]}",
                "duration_ms": int((time.monotonic() - started) * 1000),
            }

        duration_ms = int((time.monotonic() - started) * 1000)
        if timed_out:
            return {
                "reproduced": False,
                "timed_out": True,
                "duration_ms": duration_ms,
            }

        parsed_log = job_info_tools.parse_pytest_log(output)
        failed_tests = list(parsed_log["failed_tests"])

        if junit_path.is_file():
            try:
                parsed_junit = job_info_tools.parse_junit_documents(
                    [("local-report.xml", junit_path.read_bytes())]
                )
                if not failed_tests:
                    for failure in parsed_junit["failures"]:
                        test_name = failure.get("test")
                        if test_name and test_name not in failed_tests:
                            failed_tests.append(test_name)
            except Exception:
                pass

        result: dict[str, Any] = {
            "reproduced": exit_code != 0,
            "exit_code": exit_code,
            "duration_ms": duration_ms,
        }
        if failed_tests:
            result["failed_tests"] = failed_tests
        return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the local baseline reproduction from fetched flaky job info."
    )
    parser.add_argument(
        "--job-info",
        default=None,
        help="Path to JSON output from fetch_flaky_job_info.py (default: read stdin)",
    )
    parser.add_argument(
        "--workdir",
        default=None,
        help="Directory to run the command in (default: current working directory)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"Command timeout in seconds (default: {DEFAULT_TIMEOUT_SECONDS})",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])

    try:
        if args.job_info:
            raw_job_info = Path(args.job_info).read_text(encoding="utf-8")
        else:
            raw_job_info = sys.stdin.read()
        job_info = json.loads(raw_job_info)
        if not isinstance(job_info, dict):
            raise ValueError("job info must be a JSON object")
    except Exception as exc:
        print(f"Failed to read job info: {exc}", file=sys.stderr)
        return 1

    workdir = Path(args.workdir).resolve() if args.workdir else Path.cwd()
    if not workdir.is_dir():
        print(f"Workdir does not exist: {workdir}", file=sys.stderr)
        return 1

    try:
        result = reproduce_job(job_info, workdir=workdir, timeout_seconds=args.timeout)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1

    rendered = (
        json.dumps(result, indent=2, sort_keys=True)
        if args.pretty
        else json.dumps(result, separators=(",", ":"))
    )
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
