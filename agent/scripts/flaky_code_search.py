#!/usr/bin/env python3
"""Structured regex search over a repository.

This backs the Pi agent tool `flaky_search`. It is a small grep/rg alternative
with JSON output, path/glob filtering, optional context lines, and bounded
result size.

Standalone usage:

  cd /path/to/target-repo
  python3 /path/to/flaky_code_search.py 'set_default_.*' --globs-json '["*.py"]' --pretty
  python3 /path/to/flaky_code_search.py 'conftest' --paths-json '["tests"]' --context-lines 2
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from flaky_scan_isolation import IGNORED_DIRS  # noqa: E402

DEFAULT_MAX_MATCHES = 50
DEFAULT_MAX_OUTPUT_CHARS = 12_000
DEFAULT_MAX_LINE_CHARS = 240
MAX_FILE_BYTES = 2_000_000


def truncate(value: str, max_chars: int) -> str:
    if len(value) <= max_chars:
        return value
    return value[:max_chars] + "..."


def iter_files(
    root: Path,
    paths: list[str] | None,
    globs: list[str] | None,
) -> list[Path]:
    roots: list[Path] = []
    if paths:
        for raw in paths:
            candidate = Path(raw) if Path(raw).is_absolute() else root / raw
            if candidate.exists():
                roots.append(candidate)
    else:
        roots.append(root)

    files: list[Path] = []
    seen: set[Path] = set()

    def add_file(path: Path) -> None:
        resolved = path.resolve()
        if resolved in seen or not resolved.is_file():
            return
        try:
            rel = resolved.relative_to(root.resolve())
        except ValueError:
            return
        if any(part in IGNORED_DIRS for part in rel.parts):
            return
        if globs:
            rel_posix = rel.as_posix()
            if not any(
                fnmatch.fnmatch(rel_posix, pattern)
                or fnmatch.fnmatch(resolved.name, pattern)
                or Path(rel_posix).match(pattern)
                for pattern in globs
            ):
                return
        seen.add(resolved)
        files.append(resolved)

    for base in roots:
        if base.is_file():
            add_file(base)
            continue
        if not base.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [name for name in dirnames if name not in IGNORED_DIRS]
            for filename in filenames:
                add_file(Path(dirpath) / filename)

    return sorted(files)


def search_repo(
    root: Path,
    pattern: str,
    *,
    paths: list[str] | None = None,
    globs: list[str] | None = None,
    context_lines: int = 0,
    max_matches: int = DEFAULT_MAX_MATCHES,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    max_line_chars: int = DEFAULT_MAX_LINE_CHARS,
    fixed_strings: bool = False,
    case_sensitive: bool = True,
) -> dict[str, Any]:
    flags = 0 if case_sensitive else re.IGNORECASE
    regex_source = re.escape(pattern) if fixed_strings else pattern
    regex = re.compile(regex_source, flags)

    files = iter_files(root, paths, globs)
    matches: list[dict[str, Any]] = []
    truncated = False
    output_chars = 0

    for path in files:
        try:
            data = path.read_bytes()
        except Exception:
            continue
        if len(data) > MAX_FILE_BYTES or b"\x00" in data[:8192]:
            continue
        text = data.decode("utf-8", errors="replace")
        lines = text.splitlines()
        rel = path.resolve().relative_to(root.resolve()).as_posix()

        for index, line in enumerate(lines):
            if not regex.search(line):
                continue
            if len(matches) >= max_matches:
                truncated = True
                break

            match_entry: dict[str, Any] = {
                "file": rel,
                "line": index + 1,
                "text": truncate(line.strip(), max_line_chars),
            }
            if context_lines > 0:
                before = [
                    truncate(lines[i].strip(), max_line_chars)
                    for i in range(max(0, index - context_lines), index)
                ]
                after = [
                    truncate(lines[i].strip(), max_line_chars)
                    for i in range(index + 1, min(len(lines), index + 1 + context_lines))
                ]
                if before:
                    match_entry["before"] = before
                if after:
                    match_entry["after"] = after

            approx_chars = len(json.dumps(match_entry))
            if output_chars + approx_chars > max_output_chars and matches:
                truncated = True
                break
            matches.append(match_entry)
            output_chars += approx_chars

        if truncated:
            break

    result: dict[str, Any] = {
        "files_scanned": len(files),
        "match_count": len(matches),
        "matches": matches,
    }
    if truncated:
        result["truncated"] = True
    return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Structured regex search over repository files."
    )
    parser.add_argument("pattern", help="Regex or fixed string to search for")
    parser.add_argument(
        "--paths-json",
        default=None,
        help="Optional JSON array of files/directories to search",
    )
    parser.add_argument(
        "--globs-json",
        default=None,
        help="Optional JSON array of glob filters, e.g. [\"*.py\",\"tests/**\"]",
    )
    parser.add_argument(
        "--context-lines",
        type=int,
        default=0,
        help="Number of context lines before/after each match (default: 0)",
    )
    parser.add_argument(
        "--max-matches",
        type=int,
        default=DEFAULT_MAX_MATCHES,
        help=f"Maximum matches to return (default: {DEFAULT_MAX_MATCHES})",
    )
    parser.add_argument(
        "--max-output-chars",
        type=int,
        default=DEFAULT_MAX_OUTPUT_CHARS,
        help=f"Approximate maximum output chars (default: {DEFAULT_MAX_OUTPUT_CHARS})",
    )
    parser.add_argument(
        "--max-line-chars",
        type=int,
        default=DEFAULT_MAX_LINE_CHARS,
        help=f"Maximum chars per matched/context line (default: {DEFAULT_MAX_LINE_CHARS})",
    )
    parser.add_argument(
        "--fixed-strings",
        action="store_true",
        help="Treat pattern as a literal string instead of regex",
    )
    parser.add_argument(
        "--ignore-case",
        action="store_true",
        help="Case-insensitive search",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    return parser.parse_args(argv)


def parse_string_list(raw: str | None, name: str) -> list[str] | None:
    if not raw:
        return None
    parsed = json.loads(raw)
    if not isinstance(parsed, list) or not all(isinstance(item, str) for item in parsed):
        raise ValueError(f"{name} must be a JSON array of strings")
    return parsed


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    try:
        paths = parse_string_list(args.paths_json, "--paths-json")
        globs = parse_string_list(args.globs_json, "--globs-json")
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.context_lines < 0 or args.context_lines > 10:
        print("--context-lines must be between 0 and 10", file=sys.stderr)
        return 2
    if args.max_matches < 1 or args.max_matches > 500:
        print("--max-matches must be between 1 and 500", file=sys.stderr)
        return 2

    try:
        result = search_repo(
            Path.cwd(),
            args.pattern,
            paths=paths,
            globs=globs,
            context_lines=args.context_lines,
            max_matches=args.max_matches,
            max_output_chars=args.max_output_chars,
            max_line_chars=args.max_line_chars,
            fixed_strings=args.fixed_strings,
            case_sensitive=not args.ignore_case,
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
