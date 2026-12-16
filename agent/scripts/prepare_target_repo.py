#!/usr/bin/env python3
"""Check out the fetched job's commit in an already-present target repo checkout.

Reads job info JSON (from fetch_flaky_job_info.py) via --job-info or stdin and
checks out its `sha` locally in the current working directory. Assumes the
target repo checkout/commit is already present in the sandbox image/workdir;
this step performs no GitHub/network access.

Standalone usage:

  cd /path/to/target-repo
  python3 /path/to/prepare_target_repo.py --job-info /tmp/job-info.json --pretty

  # Or pipe job info on stdin:
  cat /tmp/job-info.json | python3 /path/to/prepare_target_repo.py
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def run_git(
    args: list[str],
    cwd: Path,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    process = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=False,
    )
    if check and process.returncode != 0:
        detail = (process.stderr or process.stdout or "unknown git error").strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {detail[:1000]}")
    return process


def prepare_target_repo(job_info: dict[str, Any], workdir: Path) -> dict[str, Any]:
    sha = (job_info.get("sha") or "").strip()
    if not sha:
        raise ValueError("job info does not contain sha")

    top = run_git(["rev-parse", "--show-toplevel"], cwd=workdir, check=False)
    if top.returncode != 0:
        raise RuntimeError(
            f"Workdir is not a git repository: {workdir}. "
            "The target repo checkout must already be present."
        )
    toplevel = Path(top.stdout.strip()).resolve()
    if toplevel != workdir.resolve():
        raise RuntimeError(
            f"Workdir {workdir} is not the git repository root ({toplevel})."
        )

    run_git(["checkout", "--force", "--detach", sha], cwd=workdir)
    head = run_git(["rev-parse", "HEAD"], cwd=workdir).stdout.strip()
    if head != sha:
        raise RuntimeError(f"checked out HEAD {head} does not match job sha {sha}")

    return {
        "checked_out": True,
        "sha": sha,
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Check out the fetched job commit in an existing target repo checkout."
    )
    parser.add_argument(
        "--job-info",
        default=None,
        help="Path to JSON output from fetch_flaky_job_info.py (default: read stdin)",
    )
    parser.add_argument(
        "--workdir",
        default=None,
        help="Target repo workdir (default: current working directory)",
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
        result = prepare_target_repo(job_info, workdir=workdir)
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
