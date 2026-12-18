#!/usr/bin/env python3
"""Reproduce a fetched flaky GitHub job locally.

Runs the pytest command from the job info in the current working directory and
returns a compact pass/fail summary. This backs the Pi agent tool
`flaky_reproduce`, and can also be executed standalone for testing.

Standalone usage:

  # First fetch job info:
  GH_TOKEN=github_pat_... python3 agent/scripts/fetch_flaky_job_info.py \
      140171144437 --repo bartwroblewski/flaky-bench > /tmp/job-info.json

  # Then reproduce in the target repo checkout:
  cd /path/to/target-repo
  python3 /path/to/reproduce_flaky_test.py --job-info /tmp/job-info.json --pretty

  # Run a concise matrix of seeds and/or deterministic orders:
  python3 /path/to/reproduce_flaky_test.py --job-info /tmp/job-info.json \
      --seeds 1,2,3 --orders default,reverse,failed-first --pretty

  # Or pipe job info on stdin:
  cat /tmp/job-info.json | python3 /path/to/reproduce_flaky_test.py

The script reads the JSON produced by fetch_flaky_job_info.py. It prefers the
pytest command recorded there, runs it locally, and returns compact JSON:

  {"reproduced": true, "exit_code": 1, "failed_tests": ["..."], "duration_ms": 123}
"""

from __future__ import annotations

import argparse
import json
import re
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
ORDER_MODES = {"default", "reverse", "failed-first", "failed-last"}
SEED_RE = re.compile(r"--randomly-seed[=\s]+(-?\d+)")
VALUE_OPTIONS = {
    "-k",
    "-m",
    "-c",
    "-o",
    "-p",
    "--rootdir",
    "--confcutdir",
    "--maxfail",
    "--tb",
    "--capture",
    "--ignore",
    "--deselect",
}


def _split_command(raw: str | None) -> list[str] | None:
    raw = (raw or "").strip()
    if not raw or "[truncated]" in raw:
        return None
    try:
        argv = shlex.split(raw)
    except ValueError:
        return None
    return argv or None


def build_local_command(
    job_info: dict[str, Any],
    junit_path: Path | None = None,
    command_override: str | None = None,
) -> list[str]:
    raw_command = (
        command_override or ((job_info.get("pytest") or {}).get("command") or "")
    ).strip()
    argv = _split_command(raw_command) or ["pytest"]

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


def with_seed(argv: list[str], seed: int) -> list[str]:
    rebuilt: list[str] = []
    replaced = False
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg.startswith("--randomly-seed="):
            if not replaced:
                rebuilt.append(f"--randomly-seed={seed}")
                replaced = True
            index += 1
            continue
        if arg == "--randomly-seed" and index + 1 < len(argv):
            if not replaced:
                rebuilt.append(f"--randomly-seed={seed}")
                replaced = True
            index += 2
            continue
        rebuilt.append(arg)
        index += 1
    if not replaced:
        rebuilt.append(f"--randomly-seed={seed}")
    return rebuilt


def extract_seed(output: str) -> int | None:
    matches = SEED_RE.findall(output or "")
    if not matches:
        return None
    try:
        return int(matches[-1])
    except ValueError:
        return None


def _parse_pytest_command(raw: str | None) -> tuple[list[str], list[str]] | None:
    argv = _split_command(raw)
    if not argv:
        return None
    pytest_index = next(
        (i for i, token in enumerate(argv) if token == "pytest" or token.endswith("/pytest")),
        None,
    )
    if pytest_index is None:
        return None

    prefix = argv[: pytest_index + 1]
    rest = argv[pytest_index + 1 :]
    options: list[str] = []
    positionals: list[str] = []
    index = 0
    while index < len(rest):
        arg = rest[index]
        if arg.startswith("--junitxml="):
            index += 1
            continue
        if arg == "--junitxml":
            index += 2
            continue
        if arg.startswith("-"):
            options.append(arg)
            if arg in VALUE_OPTIONS and index + 1 < len(rest):
                options.append(rest[index + 1])
                index += 2
                continue
            index += 1
            continue
        positionals.append(arg)
        index += 1
    return prefix + options, positionals


def build_pytest_base(
    job_info: dict[str, Any],
    command_override: str | None = None,
    command_prefix: str | None = None,
) -> list[str]:
    if command_prefix:
        parsed = _parse_pytest_command(command_prefix)
    else:
        raw_command = (
            command_override or ((job_info.get("pytest") or {}).get("command") or "")
        ).strip()
        parsed = _parse_pytest_command(raw_command)
    if not parsed:
        return ["pytest"]
    return parsed[0]


def extract_pytest_paths(
    job_info: dict[str, Any],
    command_override: str | None = None,
    command_prefix: str | None = None,
) -> list[str]:
    if command_prefix:
        parsed = _parse_pytest_command(command_prefix)
    else:
        raw_command = (
            command_override or ((job_info.get("pytest") or {}).get("command") or "")
        ).strip()
        parsed = _parse_pytest_command(raw_command)
    if not parsed:
        return []
    return parsed[1]

def collect_tests(
    job_info: dict[str, Any],
    workdir: Path,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    command_override: str | None = None,
    command_prefix: str | None = None,
    paths: list[str] | None = None,
) -> list[str]:
    base = build_pytest_base(
        job_info,
        command_override=command_override,
        command_prefix=command_prefix,
    )
    command = [*base, "--collect-only", "-q", "-p", "no:randomly", *(paths or [])]
    process = subprocess.run(
        command,
        cwd=str(workdir),
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )
    output = (process.stdout or "") + "\n" + (process.stderr or "")
    if process.returncode not in (0, 5):
        raise RuntimeError(
            f"pytest collection failed ({process.returncode}): {output.strip()[:1000]}"
        )

    tests: list[str] = []
    for line in job_info_tools.clean_log_lines(output):
        stripped = line.strip()
        if not stripped or "::" not in stripped:
            continue
        if stripped.startswith(("=", "-", "ERROR", "WARNING")):
            continue
        if stripped not in tests:
            tests.append(stripped)
    if not tests:
        raise RuntimeError("pytest collection returned no tests")
    return tests


def order_test_ids(tests: list[str], order: str, failed_tests: list[str]) -> list[str]:
    if order == "default":
        return list(tests)
    if order == "reverse":
        return list(reversed(tests))
    if order in {"failed-first", "failed-last"}:
        failed_set = set(failed_tests)
        failed = [test for test in tests if test in failed_set]
        others = [test for test in tests if test not in failed_set]
        return (failed + others) if order == "failed-first" else (others + failed)
    raise ValueError(f"unsupported order mode: {order}")


def reproduce_explicit_tests(
    job_info: dict[str, Any],
    workdir: Path,
    ordered_tests: list[str],
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_output: bool = False,
    seed: int | None = None,
    order_label: str | None = None,
    command_override: str | None = None,
    command_prefix: str | None = None,
) -> dict[str, Any]:
    base = build_pytest_base(
        job_info,
        command_override=command_override,
        command_prefix=command_prefix,
    )
    argv = [*base]
    if order_label is not None or seed is None:
        argv.extend(["-p", "no:randomly"])
    argv.extend(ordered_tests)
    result = reproduce_job(
        job_info,
        workdir=workdir,
        timeout_seconds=timeout_seconds,
        command_override=shlex.join(argv),
        include_output=include_output,
        seed=seed,
    )
    result["test_count"] = len(ordered_tests)
    if order_label:
        result["order"] = order_label
    return result


def reproduce_ordered_tests(
    job_info: dict[str, Any],
    workdir: Path,
    ordered_tests: list[str],
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    include_output: bool = False,
    order_label: str | None = None,
    command_override: str | None = None,
    command_prefix: str | None = None,
) -> dict[str, Any]:
    return reproduce_explicit_tests(
        job_info,
        workdir,
        ordered_tests,
        timeout_seconds=timeout_seconds,
        include_output=include_output,
        seed=None,
        order_label=order_label,
        command_override=command_override,
        command_prefix=command_prefix,
    )

def reproduce_job(
    job_info: dict[str, Any],
    workdir: Path,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    command_override: str | None = None,
    include_output: bool = False,
    seed: int | None = None,
) -> dict[str, Any]:
    started = time.monotonic()
    raw_command = (
        command_override or ((job_info.get("pytest") or {}).get("command") or "")
    ).strip()
    command_fallback = _split_command(raw_command) is None
    with tempfile.TemporaryDirectory(prefix="flaky-repro-") as temp_dir:
        junit_path = Path(temp_dir) / "report.xml"
        command = build_local_command(
            job_info,
            junit_path=junit_path,
            command_override=command_override,
        )
        if seed is not None:
            command = with_seed(command, seed)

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
        observed_seed = seed if seed is not None else extract_seed(output)
        if observed_seed is not None:
            result["seed"] = observed_seed
        if failed_tests:
            result["failed_tests"] = failed_tests
        if include_output and output.strip():
            result["output"] = job_info_tools.truncate(output.strip(), 2000)
        if command_fallback:
            result["warning"] = (
                "pytest.command was missing, invalid, or truncated; "
                "fell back to default pytest command"
            )
        return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Reproduce the fetched flaky job locally."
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
        "--repeat",
        type=int,
        default=1,
        help="Number of times to run the command (default: 1)",
    )
    parser.add_argument(
        "--command",
        default=None,
        help="Override the pytest command from job info",
    )
    parser.add_argument(
        "--command-prefix",
        default=None,
        help="Structured pytest command prefix, e.g. \'pytest -q\' or \'python3 -m pytest\'",
    )
    parser.add_argument(
        "--node-ids-json",
        default=None,
        help="JSON array of pytest node IDs to run directly",
    )
    parser.add_argument(
        "--test-paths-json",
        default=None,
        help="JSON array of test file/directory paths to run directly",
    )
    parser.add_argument(
        "--order",
        choices=sorted(ORDER_MODES),
        default=None,
        help="Run collected tests in a deterministic order with pytest-randomly disabled",
    )
    parser.add_argument(
        "--orders",
        default=None,
        help="Comma-separated deterministic order modes for matrix mode",
    )
    parser.add_argument(
        "--seeds",
        default=None,
        help="Comma-separated pytest-randomly seeds to run (e.g. 1,2,3)",
    )
    parser.add_argument(
        "--include-output",
        action="store_true",
        help="Include truncated command output in the result",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    return parser.parse_args(argv)


def parse_string_list_json(raw: str | None, name: str) -> list[str]:
    if not raw:
        return []
    parsed = json.loads(raw)
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise ValueError(f"{name} must be a JSON array of strings")
    return [item.strip() for item in parsed if item.strip()]


def parse_seeds(raw: str) -> list[int]:
    seeds: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            seeds.append(int(part))
        except ValueError as exc:
            raise ValueError(f"invalid seed: {part}") from exc
    if not seeds:
        raise ValueError("--seeds must contain at least one integer seed")
    return seeds


def parse_orders(raw: str) -> list[str]:
    orders: list[str] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if part not in ORDER_MODES:
            raise ValueError(
                f"invalid order mode '{part}'; expected one of {sorted(ORDER_MODES)}"
            )
        if part not in orders:
            orders.append(part)
    if not orders:
        raise ValueError("--orders must contain at least one order mode")
    return orders


def make_matrix_row(
    result: dict[str, Any],
    *,
    seed: int | None = None,
    order: str | None = None,
) -> dict[str, Any]:
    row: dict[str, Any] = {"reproduced": bool(result.get("reproduced"))}
    if seed is not None:
        row["seed"] = seed
    if order is not None:
        row["order"] = order
    if result.get("failed_tests"):
        row["failed_tests"] = result["failed_tests"]
    if result.get("timed_out"):
        row["timed_out"] = True
    if result.get("error"):
        row["error"] = result["error"]
    return row


def aggregate_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    if len(runs) == 1:
        return runs[0]

    failed_runs = [run for run in runs if run.get("reproduced")]
    result: dict[str, Any] = {
        "reproduced": bool(failed_runs),
        "runs": len(runs),
        "failed_runs": len(failed_runs),
        "duration_ms": sum(int(run.get("duration_ms", 0)) for run in runs),
    }
    seeds = [run["seed"] for run in runs if "seed" in run]
    if seeds:
        result["seeds"] = seeds
    if "order" in runs[0]:
        result["order"] = runs[0]["order"]
    if "test_count" in runs[0]:
        result["test_count"] = runs[0]["test_count"]
    if failed_runs:
        result["first_failure"] = failed_runs[0]
    return result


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

    if args.repeat < 1 or args.repeat > 50:
        print("--repeat must be between 1 and 50", file=sys.stderr)
        return 2
    try:
        seeds = parse_seeds(args.seeds) if args.seeds else None
        orders: list[str] = []
        if args.order:
            orders.append(args.order)
        if args.orders:
            for order in parse_orders(args.orders):
                if order not in orders:
                    orders.append(order)
        node_ids = parse_string_list_json(args.node_ids_json, "--node-ids-json")
        test_paths = parse_string_list_json(args.test_paths_json, "--test-paths-json")
        explicit_tests = [*node_ids, *test_paths]
        prefix_paths = extract_pytest_paths(
            job_info,
            command_override=args.command,
            command_prefix=args.command_prefix,
        )
        effective_command = args.command or (args.command_prefix or None)

        result: dict[str, Any]
        if seeds or orders:
            matrix_rows: list[dict[str, Any]] = []
            total_duration_ms = 0
            if orders and not explicit_tests:
                collected_tests = collect_tests(
                    job_info,
                    workdir=workdir,
                    timeout_seconds=args.timeout,
                    command_override=args.command,
                    command_prefix=args.command_prefix,
                    paths=prefix_paths or None,
                )
            else:
                collected_tests = []

            if seeds:
                for seed in seeds:
                    for _ in range(args.repeat):
                        if explicit_tests:
                            run_result = reproduce_explicit_tests(
                                job_info,
                                workdir=workdir,
                                ordered_tests=explicit_tests,
                                timeout_seconds=args.timeout,
                                include_output=args.include_output,
                                seed=seed,
                                command_override=args.command,
                                command_prefix=args.command_prefix,
                            )
                        else:
                            run_result = reproduce_job(
                                job_info,
                                workdir=workdir,
                                timeout_seconds=args.timeout,
                                command_override=effective_command,
                                include_output=args.include_output,
                                seed=seed,
                            )
                        total_duration_ms += int(run_result.get("duration_ms", 0))
                        matrix_rows.append(make_matrix_row(run_result, seed=seed))

            if orders:
                failed_tests = list((job_info.get("pytest") or {}).get("failed_tests") or [])
                for order in orders:
                    tests = explicit_tests or collected_tests
                    ordered = order_test_ids(tests, order, failed_tests)
                    for _ in range(args.repeat):
                        run_result = reproduce_explicit_tests(
                            job_info,
                            workdir=workdir,
                            ordered_tests=ordered,
                            timeout_seconds=args.timeout,
                            include_output=args.include_output,
                            order_label=order,
                            command_override=args.command,
                            command_prefix=args.command_prefix,
                        )
                        total_duration_ms += int(run_result.get("duration_ms", 0))
                        matrix_rows.append(make_matrix_row(run_result, order=order))

            failed_count = sum(1 for row in matrix_rows if row.get("reproduced"))
            result = {
                "reproduced": failed_count > 0,
                "runs": len(matrix_rows),
                "failed_runs": failed_count,
                "duration_ms": total_duration_ms,
                "matrix": matrix_rows,
            }
        elif explicit_tests:
            runs = [
                reproduce_explicit_tests(
                    job_info,
                    workdir=workdir,
                    ordered_tests=explicit_tests,
                    timeout_seconds=args.timeout,
                    include_output=args.include_output,
                    seed=None,
                    command_override=args.command,
                    command_prefix=args.command_prefix,
                )
                for _ in range(args.repeat)
            ]
            result = aggregate_runs(runs)
        else:
            runs = [
                reproduce_job(
                    job_info,
                    workdir=workdir,
                    timeout_seconds=args.timeout,
                    command_override=effective_command,
                    include_output=args.include_output,
                )
                for _ in range(args.repeat)
            ]
            result = aggregate_runs(runs)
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
