#!/usr/bin/env python3
"""Deterministic pre-agent bootstrap for a failed GitHub Actions pytest job.

Reads:
  GH_TOKEN            GitHub token with read access to Actions/job logs/artifacts (required)
  FLAKY_JOB_ID        Job ID when not passed via --job-id
  GITHUB_REPOSITORY   owner/repo; falls back to FLAKY_REPO or git origin remote
  FLAKY_CONTEXT_DIR   Where to write compact context artifacts (default: /tmp/flaky-context)

Writes compact artifacts into the context directory:
  job.json
  failures.json
  job.log.trimmed
  report.xml          (when a JUnit XML artifact is found)

Prints compact JSON to stdout. Exits nonzero on failure.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

API_BASE = "https://api.github.com"
DEFAULT_CONTEXT_DIR = "/tmp/flaky-context"
DEFAULT_MAX_LOG_BYTES = 8000

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
GITHUB_LOG_TIMESTAMP_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?"
)
FAILED_LINE_RE = re.compile(r"^\s*(?:FAILED|ERROR)\s+([^\s]+)")
MARKER_RE = re.compile(r"^=+\s*(?:FAILURES|ERRORS|short test summary info)\s*=+", re.IGNORECASE)
SEED_PATTERNS = [
    re.compile(r"--randomly-seed[=\s]+(-?\d+)", re.IGNORECASE),
    re.compile(r"\brandomly[- ]?seed\b[=:\s]+(-?\d+)", re.IGNORECASE),
    re.compile(r"\brandom(?:\s+)?seed\b[=:\s]+(-?\d+)", re.IGNORECASE),
]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text or "")


def clean_log_lines(text: str) -> list[str]:
    clean = strip_ansi(text or "")
    return [GITHUB_LOG_TIMESTAMP_RE.sub("", line) for line in clean.splitlines()]


def truncate(value: str, max_chars: int) -> str:
    if len(value) <= max_chars:
        return value
    return value[:max_chars] + "\n... [truncated]"


def parse_repo_from_remote(url: str) -> str | None:
    url = (url or "").strip()
    patterns = [
        r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$",
        r"^git@github\.com:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$",
        r"^ssh://git@github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$",
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", url):
        return url
    return None


def resolve_repo(explicit: str | None) -> str:
    candidate = (explicit or os.environ.get("GITHUB_REPOSITORY") or os.environ.get("FLAKY_REPO") or "").strip()
    if candidate:
        repo = parse_repo_from_remote(candidate)
        if repo:
            return repo
        raise RuntimeError(
            f"Could not parse repository '{candidate}'. Expected OWNER/REPO."
        )

    try:
        remote = subprocess.check_output(
            ["git", "remote", "get-url", "origin"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except Exception as exc:
        raise RuntimeError(
            "Repository is unknown. Set GITHUB_REPOSITORY=OWNER/REPO or pass --repo."
        ) from exc

    repo = parse_repo_from_remote(remote)
    if not repo:
        raise RuntimeError(f"Could not derive OWNER/REPO from git origin remote: {remote}")
    return repo


class GitHubClient:
    def __init__(self, token: str) -> None:
        if not token:
            raise RuntimeError("GH_TOKEN environment variable is required.")
        self.token = token

    def _request(self, url: str, accept: str | None = None) -> urllib.request.Request:
        headers = {
            "Accept": accept or "application/vnd.github+json",
            "User-Agent": "flaky-remediator-agent",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if url.startswith(API_BASE):
            headers["Authorization"] = f"Bearer {self.token}"
        return urllib.request.Request(url, headers=headers)

    def get_bytes(self, path_or_url: str, accept: str | None = None) -> bytes:
        url = path_or_url if path_or_url.startswith("http") else f"{API_BASE}{path_or_url}"
        opener = urllib.request.build_opener(_NoRedirect)

        for _ in range(6):
            request = self._request(url, accept=accept)
            try:
                with opener.open(request, timeout=60) as response:
                    return response.read()
            except urllib.error.HTTPError as exc:
                if exc.code in (301, 302, 303, 307, 308):
                    location = exc.headers.get("Location")
                    if not location:
                        raise RuntimeError(f"Redirect without Location header for {url}") from exc
                    url = urllib.parse.urljoin(url, location)
                    continue
                body = exc.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError(
                    f"GitHub API request failed ({exc.code}) for {url}: {body}"
                ) from exc

        raise RuntimeError(f"Too many redirects while fetching {path_or_url}")

    def get_json(self, path: str) -> dict[str, Any]:
        raw = self.get_bytes(path).decode("utf-8", errors="replace")
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"GitHub API returned invalid JSON for {path}: {raw[:300]}") from exc
        if not isinstance(value, dict):
            raise RuntimeError(f"Expected JSON object from {path}")
        return value


def extract_pytest_command(lines: list[str]) -> str | None:
    excluded = re.compile(
        r"(collecting|test session starts|rootdir:|plugins:|cachedir:|configfile:|"
        r"platform |short test summary|FAILED |ERROR |assert |import pytest)",
        re.IGNORECASE,
    )
    command_re = re.compile(
        r"((?:python(?:\d+(?:\.\d+)?)?\s+-m\s+)?pytest(?:\s+[^\r\n]+)?)"
    )
    candidates: list[str] = []
    for raw_line in lines:
        line = raw_line.strip()
        if "pytest" not in line or excluded.search(line):
            continue
        match = command_re.search(line)
        if not match:
            continue
        candidate = match.group(1).strip()
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    if not candidates:
        return None
    return truncate(candidates[0], 500)


def parse_pytest_log(log_text: str) -> dict[str, Any]:
    lines = clean_log_lines(log_text)
    clean = "\n".join(lines)

    failed_tests: list[str] = []
    for line in lines:
        match = FAILED_LINE_RE.match(line)
        if match:
            test_name = match.group(1).strip()
            if test_name and test_name not in failed_tests:
                failed_tests.append(test_name)

    seed: int | None = None
    for pattern in SEED_PATTERNS:
        for match in pattern.finditer(clean):
            try:
                seed = int(match.group(1))
                break
            except ValueError:
                continue
        if seed is not None:
            break

    return {
        "command": extract_pytest_command(lines),
        "seed": seed,
        "failed_tests": failed_tests,
    }


def trim_failure_log(log_text: str, max_chars: int = DEFAULT_MAX_LOG_BYTES) -> str:
    lines = clean_log_lines(log_text)
    start_index: int | None = None
    for index, line in enumerate(lines):
        if MARKER_RE.match(line.strip()):
            start_index = index
            break
    if start_index is None:
        start_index = max(0, len(lines) - 200)

    selected = "\n".join(lines[start_index:]).strip()
    if not selected and lines:
        selected = "\n".join(lines[-100:]).strip()
    return truncate(selected, max_chars)


def parse_junit_documents(documents: list[tuple[str, bytes]]) -> dict[str, Any]:
    failures: list[dict[str, Any]] = []
    tests_total = 0
    for _label, content in documents:
        try:
            root = ElementTree.fromstring(content)
        except Exception:
            continue

        for testcase in root.iter("testcase"):
            tests_total += 1
            for kind in ("failure", "error"):
                node = testcase.find(kind)
                if node is None:
                    continue
                classname = (testcase.attrib.get("classname") or "").strip()
                name = (testcase.attrib.get("name") or "").strip()
                full_name = ".".join(part for part in (classname, name) if part)
                message = (node.attrib.get("message") or node.text or "").strip()
                failures.append(
                    {
                        "test": full_name or name,
                        "file": testcase.attrib.get("file"),
                        "line": testcase.attrib.get("line"),
                        "type": node.attrib.get("type"),
                        "message": truncate(message, 500),
                    }
                )
    return {"tests_total": tests_total, "failures": failures}


def fetch_artifacts(
    client: GitHubClient,
    repo: str,
    run_id: int,
) -> tuple[list[dict[str, Any]], list[tuple[str, bytes]], list[str]]:
    warnings: list[str] = []
    metadata: list[dict[str, Any]] = []
    xml_documents: list[tuple[str, bytes]] = []

    try:
        payload = client.get_json(
            f"/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100"
        )
    except Exception as exc:
        return metadata, xml_documents, [f"artifact lookup failed: {exc}"]

    for artifact in payload.get("artifacts", []):
        name = artifact.get("name") or ""
        expired = bool(artifact.get("expired"))
        metadata.append(
            {
                "name": name,
                "size_in_bytes": artifact.get("size_in_bytes"),
                "expired": expired,
            }
        )
        if expired or not re.search(r"(test|pytest|junit|report|result)", name, re.IGNORECASE):
            continue

        try:
            archive = client.get_bytes(
                artifact.get("archive_download_url") or "",
            )
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                for info in zf.infolist():
                    if not info.filename.lower().endswith(".xml"):
                        continue
                    if info.file_size > 10_000_000:
                        warnings.append(f"skipped large XML artifact member {name}:{info.filename}")
                        continue
                    content = zf.read(info)
                    if b"testsuite" not in content[:20000]:
                        continue
                    xml_documents.append((f"{name}:{info.filename}", content))
        except Exception as exc:
            warnings.append(f"failed to download/read artifact '{name}': {exc}")

    return metadata, xml_documents, warnings


def build_context(
    client: GitHubClient,
    repo: str,
    job_id: int,
    context_dir: Path,
    refresh: bool,
    max_log_chars: int,
) -> dict[str, Any]:
    job_json_path = context_dir / "job.json"
    if not refresh and job_json_path.is_file():
        try:
            cached = json.loads(job_json_path.read_text(encoding="utf-8"))
            cached_repo = (cached.get("repo") or {}).get("full_name")
            if str((cached.get("job") or {}).get("id")) == str(job_id) and cached_repo == repo:
                cached["cached"] = True
                return cached
        except Exception:
            pass

    job = client.get_json(f"/repos/{repo}/actions/jobs/{job_id}")
    run_id_raw = job.get("run_id")
    run: dict[str, Any] = {}
    run_warnings: list[str] = []
    if run_id_raw is not None:
        try:
            run = client.get_json(f"/repos/{repo}/actions/runs/{int(run_id_raw)}")
        except Exception as exc:
            run_warnings.append(f"run lookup failed: {exc}")

    log_text = ""
    log_warning: str | None = None
    try:
        log_text = client.get_bytes(
            f"/repos/{repo}/actions/jobs/{job_id}/logs"
        ).decode("utf-8", errors="replace")
    except Exception as exc:
        log_warning = str(exc)

    parsed_log = parse_pytest_log(log_text)
    trimmed_log = trim_failure_log(log_text, max_chars=max_log_chars)

    artifact_metadata: list[dict[str, Any]] = []
    xml_documents: list[tuple[str, bytes]] = []
    artifact_warnings: list[str] = []
    if run_id_raw is not None:
        artifact_metadata, xml_documents, artifact_warnings = fetch_artifacts(
            client, repo, int(run_id_raw)
        )

    junit = parse_junit_documents(xml_documents)
    failures = junit["failures"]

    # Merge failed test identifiers from the log and JUnit XML.
    failed_tests = list(parsed_log["failed_tests"])
    for failure in failures:
        test_name = failure.get("test")
        if test_name and test_name not in failed_tests:
            failed_tests.append(test_name)

    failed_steps = []
    for step in job.get("steps") or []:
        if step.get("conclusion") in {"failure", "cancelled", "timed_out", "action_required"}:
            failed_steps.append(
                {
                    "name": step.get("name"),
                    "status": step.get("status"),
                    "conclusion": step.get("conclusion"),
                }
            )

    pull_requests = []
    for pr in run.get("pull_requests") or []:
        pull_requests.append(
            {
                "number": pr.get("number"),
                "url": pr.get("html_url") or pr.get("url"),
            }
        )

    warnings = [w for w in [*run_warnings, *artifact_warnings] if w]
    if log_warning:
        warnings.append(f"job log download failed: {log_warning}")

    result: dict[str, Any] = {
        "job": {
            "id": job.get("id", job_id),
            "name": job.get("name"),
            "status": job.get("status"),
            "conclusion": job.get("conclusion"),
            "url": job.get("html_url") or job.get("url"),
            "started_at": job.get("started_at"),
            "completed_at": job.get("completed_at"),
            "failed_steps": failed_steps,
        },
        "repo": {
            "full_name": repo,
            "url": f"https://github.com/{repo}",
        },
        "run": {
            "id": run_id_raw,
            "url": run.get("html_url") or job.get("run_url"),
            "name": run.get("name"),
            "event": run.get("event"),
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "branch": run.get("head_branch"),
            "sha": run.get("head_sha") or job.get("head_sha"),
            "pull_requests": pull_requests,
        },
        "pytest": {
            "command": parsed_log["command"],
            "seed": parsed_log["seed"],
            "failed_tests": failed_tests,
        },
        "failures": failures,
        "artifacts": artifact_metadata,
        "failure_excerpt": trimmed_log,
        "warnings": warnings,
        "context_dir": str(context_dir),
        "cached": False,
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    }

    context_dir.mkdir(parents=True, exist_ok=True)
    (context_dir / "job.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (context_dir / "failures.json").write_text(
        json.dumps(failures, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (context_dir / "job.log.trimmed").write_text(trimmed_log + "\n", encoding="utf-8")
    if xml_documents:
        (context_dir / "report.xml").write_bytes(xml_documents[0][1])

    return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch and summarize a failed GitHub Actions pytest job."
    )
    parser.add_argument(
        "job_id",
        nargs="?",
        default=None,
        help="GitHub Actions job ID (defaults to FLAKY_JOB_ID)",
    )
    parser.add_argument("--job-id", dest="job_id_opt", default=None, help=argparse.SUPPRESS)
    parser.add_argument("--repo", default=None, help="Repository in OWNER/REPO form")
    parser.add_argument(
        "--context-dir",
        default=None,
        help=f"Directory for context artifacts (default: FLAKY_CONTEXT_DIR or {DEFAULT_CONTEXT_DIR})",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore cached context and fetch fresh GitHub data",
    )
    parser.add_argument(
        "--max-log-chars",
        type=int,
        default=DEFAULT_MAX_LOG_BYTES,
        help=f"Maximum chars of failure log excerpt (default: {DEFAULT_MAX_LOG_BYTES})",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    job_id_raw = args.job_id_opt or args.job_id or os.environ.get("FLAKY_JOB_ID") or ""
    if not str(job_id_raw).strip():
        print(
            "Job ID is required. Pass it as an argument or set FLAKY_JOB_ID.",
            file=sys.stderr,
        )
        return 2

    try:
        job_id = int(str(job_id_raw).strip())
    except ValueError:
        print(f"Invalid job ID: {job_id_raw}", file=sys.stderr)
        return 2

    token = (os.environ.get("GH_TOKEN") or "").strip()
    context_dir = Path(
        args.context_dir
        or os.environ.get("FLAKY_CONTEXT_DIR")
        or DEFAULT_CONTEXT_DIR
    )

    try:
        repo = resolve_repo(args.repo)
        client = GitHubClient(token)
        result = build_context(
            client=client,
            repo=repo,
            job_id=job_id,
            context_dir=context_dir,
            refresh=bool(args.refresh),
            max_log_chars=args.max_log_chars,
        )
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print(json.dumps(result, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
