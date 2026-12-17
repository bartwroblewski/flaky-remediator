#!/usr/bin/env python3
"""Find a minimal toxic test ordering that makes a target test fail.

This backs the Pi agent tool `flaky_bisect`. It collects the test IDs, tries
deterministic full-suite orders (and pair probes if needed) with
pytest-randomly disabled, then minimizes the failing ordered subset using
delta debugging.

Standalone usage:

  cd /path/to/target-repo
  python3 /path/to/bisect_flaky_test.py \
      --job-info /tmp/job-info.json [--target TEST_ID] --pretty

  cat /tmp/job-info.json | python3 /path/to/bisect_flaky_test.py
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import reproduce_flaky_test as repro  # noqa: E402

DEFAULT_MAX_EVALS = 60


def target_failed(result: dict[str, Any], target: str) -> bool:
    failed_tests = result.get("failed_tests") or []
    return target in failed_tests


def normalize_target(
    requested_target: str | None,
    job_info: dict[str, Any],
    collected_tests: list[str],
) -> str:
    failed_tests = list((job_info.get("pytest") or {}).get("failed_tests") or [])
    target = (requested_target or (failed_tests[0] if failed_tests else "")).strip()
    if not target:
        raise ValueError(
            "No target test specified and job info has no pytest.failed_tests"
        )

    if target in collected_tests:
        return target

    matches = [
        test
        for test in collected_tests
        if test == target or test.endswith(target) or target.endswith(test)
    ]
    if len(matches) == 1:
        return matches[0]
    raise ValueError(
        f"Target test '{target}' was not found in collected tests; "
        "pass --target with an exact pytest node ID"
    )


def minimize_failing_sequence(
    target: str,
    initial_tests: list[str],
    eval_fails: Callable[[list[str]], bool],
) -> list[str]:
    current = list(initial_tests)
    if target not in current:
        raise ValueError("target must be in initial_tests")
    if len(current) <= 1:
        return current

    n = 2
    while len(current) > 1:
        chunk_size = max(1, math.ceil(len(current) / n))
        chunks = [
            current[index : index + chunk_size]
            for index in range(0, len(current), chunk_size)
        ]
        reduced = False

        for chunk in chunks:
            chunk_set = set(chunk)
            candidate = [test for test in current if test not in chunk_set]
            if target not in candidate:
                continue
            if eval_fails(candidate):
                current = candidate
                n = max(2, n - 1)
                reduced = True
                break

        if not reduced:
            if n >= len(current):
                break
            n = min(len(current), n * 2)

    return current


class Evaluator:
    def __init__(
        self,
        job_info: dict[str, Any],
        workdir: Path,
        target: str,
        *,
        timeout_seconds: int,
        max_evals: int,
    ) -> None:
        self.job_info = job_info
        self.workdir = workdir
        self.target = target
        self.timeout_seconds = timeout_seconds
        self.max_evals = max_evals
        self.evaluations = 0
        self.duration_ms = 0

    def run(self, ordered_tests: list[str], label: str) -> tuple[dict[str, Any], bool]:
        if self.evaluations >= self.max_evals:
            raise RuntimeError(
                f"evaluation budget exceeded (max_evals={self.max_evals})"
            )
        self.evaluations += 1
        result = repro.reproduce_ordered_tests(
            self.job_info,
            workdir=self.workdir,
            ordered_tests=ordered_tests,
            timeout_seconds=self.timeout_seconds,
            order_label=label,
        )
        self.duration_ms += int(result.get("duration_ms", 0))
        return result, target_failed(result, self.target)

    def fails(self, ordered_tests: list[str], label: str = "bisect-minimize") -> bool:
        _result, failed = self.run(ordered_tests, label)
        return failed


def bisect_toxic_order(
    job_info: dict[str, Any],
    workdir: Path,
    *,
    requested_target: str | None = None,
    timeout_seconds: int = repro.DEFAULT_TIMEOUT_SECONDS,
    max_evals: int = DEFAULT_MAX_EVALS,
) -> dict[str, Any]:
    started = time.monotonic()
    all_tests = repro.collect_tests(
        job_info,
        workdir=workdir,
        timeout_seconds=timeout_seconds,
    )
    target = normalize_target(requested_target, job_info, all_tests)
    evaluator = Evaluator(
        job_info,
        workdir,
        target,
        timeout_seconds=timeout_seconds,
        max_evals=max_evals,
    )

    # 1. Does the target fail by itself?
    _result, fails_alone = evaluator.run([target], "bisect-target-alone")
    if fails_alone:
        return {
            "target": target,
            "found": True,
            "fails_alone": True,
            "order_dependent": False,
            "toxic_combination": [target],
            "candidate_count": len(all_tests),
            "evaluations": evaluator.evaluations,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    failing_initial: list[str] | None = None
    initial_kind: str | None = None

    # 2. Try full suite in deterministic default and reverse order.
    full_orders = [
        ("default", list(all_tests)),
        ("reverse", list(reversed(all_tests))),
    ]
    for kind, ordered in full_orders:
        if evaluator.evaluations >= max_evals:
            break
        _result, failed = evaluator.run(ordered, f"bisect-full-{kind}")
        if failed:
            failing_initial = ordered
            initial_kind = kind
            break

    # 3. If full orders did not fail, probe direct pairs (candidate -> target).
    if failing_initial is None:
        for candidate in all_tests:
            if candidate == target:
                continue
            if evaluator.evaluations >= max_evals:
                break
            _result, failed = evaluator.run(
                [candidate, target],
                "bisect-pair",
            )
            if failed:
                failing_initial = [candidate, target]
                initial_kind = "pair"
                break

    if failing_initial is None:
        return {
            "target": target,
            "found": False,
            "candidate_count": len(all_tests),
            "evaluations": evaluator.evaluations,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    # 4. Minimize the failing ordered subset while preserving relative order.
    minimized = minimize_failing_sequence(
        target,
        failing_initial,
        lambda candidate: evaluator.fails(candidate),
    )

    result: dict[str, Any] = {
        "target": target,
        "found": True,
        "order_dependent": True,
        "initial_order": initial_kind,
        "toxic_combination": minimized,
        "candidate_count": len(all_tests),
        "evaluations": evaluator.evaluations,
        "duration_ms": int((time.monotonic() - started) * 1000),
    }

    # Confirm the minimized sequence and, when it has >1 test, the reverse order.
    _result, minimized_failed = evaluator.run(
        minimized,
        "bisect-confirm",
    )
    result["confirmed"] = minimized_failed
    if minimized_failed and len(minimized) > 1:
        _result, reverse_failed = evaluator.run(
            list(reversed(minimized)),
            "bisect-confirm-reverse",
        )
        result["reverse_order_fails"] = reverse_failed

    result["evaluations"] = evaluator.evaluations
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Find a minimal toxic test ordering for the failing test."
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
        "--target",
        default=None,
        help="Target failing pytest node ID (default: first job failed test)",
    )
    parser.add_argument(
        "--max-evals",
        type=int,
        default=DEFAULT_MAX_EVALS,
        help=f"Maximum test invocations (default: {DEFAULT_MAX_EVALS})",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=repro.DEFAULT_TIMEOUT_SECONDS,
        help=f"Timeout per invocation in seconds (default: {repro.DEFAULT_TIMEOUT_SECONDS})",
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

    if args.max_evals < 1 or args.max_evals > 500:
        print("--max-evals must be between 1 and 500", file=sys.stderr)
        return 2

    try:
        result = bisect_toxic_order(
            job_info,
            workdir=workdir,
            requested_target=args.target,
            timeout_seconds=args.timeout,
            max_evals=args.max_evals,
        )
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
