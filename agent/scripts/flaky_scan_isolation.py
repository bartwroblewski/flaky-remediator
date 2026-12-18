#!/usr/bin/env python3
"""Static scan for shared mutable state and order-dependent side effects.

This backs the Pi agent tool `flaky_scan_isolation`. It is a lightweight AST
scanner for Python test suites. It reports compact findings with file/line
references; it does not execute tests.

Standalone usage:

  cd /path/to/target-repo
  python3 /path/to/flaky_scan_isolation.py --pretty

  # Scan selected paths:
  python3 /path/to/flaky_scan_isolation.py \
      --paths-json '["business_logic.py","tests"]' --pretty
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

IGNORED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    "site-packages",
    "build",
    "dist",
}
DEFAULT_MAX_FINDINGS = 200

MUTATING_METHODS = {
    "append",
    "extend",
    "insert",
    "pop",
    "remove",
    "clear",
    "update",
    "setdefault",
    "popitem",
    "add",
    "discard",
    "difference_update",
    "intersection_update",
    "symmetric_difference_update",
    "appendleft",
    "extendleft",
    "rotate",
    "sort",
    "reverse",
    "__setitem__",
    "__delitem__",
}
MUTABLE_CALL_NAMES = {
    "list",
    "dict",
    "set",
    "defaultdict",
    "OrderedDict",
    "Counter",
    "deque",
}
RESET_METHOD_HINTS = {"reset", "clear", "cleanup", "teardown", "restore"}


def is_mutable_expr(node: ast.AST | None) -> bool:
    if isinstance(node, (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)):
        return True
    if isinstance(node, ast.Call):
        name = expression_name(node.func)
        return bool(name and name.split(".")[-1] in MUTABLE_CALL_NAMES)
    return False


def expression_name(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = expression_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return None


def mutable_literal_kind(node: ast.AST | None) -> str:
    if isinstance(node, ast.List):
        return "list"
    if isinstance(node, ast.Dict):
        return "dict"
    if isinstance(node, ast.Set):
        return "set"
    if isinstance(node, ast.Call):
        name = expression_name(node.func)
        if name:
            return f"{name.split('.')[-1]}()"
    return "mutable container"


def decorator_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call):
        return decorator_name(node.func)
    return expression_name(node)


def is_fixture_decorator(node: ast.AST) -> bool:
    name = decorator_name(node) or ""
    return name == "fixture" or name.endswith(".fixture")


def function_has_teardown(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for node in ast.walk(func):
        if isinstance(node, ast.Yield):
            return True
        if isinstance(node, ast.Try) and node.finalbody:
            return True
    return False


def contains_global(func: ast.FunctionDef | ast.AsyncFunctionDef, name: str) -> bool:
    return any(name in node.names for node in ast.walk(func) if isinstance(node, ast.Global))


def call_method_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def call_base_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Attribute):
        return expression_name(node.func.value)
    return None


class FileAnalyzer:
    def __init__(self, root: Path, path: Path, tree: ast.Module) -> None:
        self.root = root
        self.path = path
        self.tree = tree
        self.rel_path = str(path.relative_to(root))
        self.class_attrs: dict[str, dict[str, int]] = {}
        self.class_mutable_attrs: dict[str, set[str]] = {}
        self.class_mutated_attrs: dict[str, set[str]] = {}
        self.class_mutator_methods: dict[str, dict[str, set[str]]] = {}
        self.class_reader_methods: dict[str, dict[str, set[str]]] = {}
        self.class_reset_methods: dict[str, set[str]] = {}
        self.module_globals: dict[str, int] = {}
        self.findings: list[dict[str, Any]] = []
        self.mutator_links: list[dict[str, Any]] = []
        self.reader_links: list[dict[str, Any]] = []
        self.reset_method_infos: list[dict[str, Any]] = []

    def add_finding(
        self,
        kind: str,
        node: ast.AST,
        symbol: str,
        detail: str,
    ) -> None:
        self.findings.append(
            {
                "kind": kind,
                "file": self.rel_path,
                "line": getattr(node, "lineno", None),
                "symbol": symbol,
                "detail": detail,
            }
        )

    def collect_symbols(self) -> None:
        self.collect_module_globals()
        self.collect_classes()

    def analyze_behavior(
        self,
        mutators: dict[str, set[str]],
        readers: dict[str, set[str]],
        shared_attrs: set[str],
    ) -> list[dict[str, Any]]:
        self.analyze_fixtures(mutators, shared_attrs)
        self.analyze_tests(mutators, readers, shared_attrs)
        self.analyze_module_global_functions()
        return self.findings

    def collect_module_globals(self) -> None:
        for node in self.tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                value = node.value
                if not isinstance(value, (ast.List, ast.Dict, ast.Set)):
                    value = node.value
                if not is_mutable_expr(value):
                    continue
                for target in targets:
                    if isinstance(target, ast.Name):
                        if target.id.startswith("__") and target.id.endswith("__"):
                            continue
                        self.module_globals[target.id] = target.lineno
                        self.add_finding(
                            "module_global",
                            target,
                            target.id,
                            f"mutable module-level {mutable_literal_kind(node.value)}",
                        )

    def collect_classes(self) -> None:
        for node in self.tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            attrs: dict[str, int] = {}
            mutable_attrs: set[str] = set()
            for item in node.body:
                if isinstance(item, (ast.Assign, ast.AnnAssign)):
                    targets = item.targets if isinstance(item, ast.Assign) else [item.target]
                    value = item.value
                    for target in targets:
                        if isinstance(target, ast.Name):
                            attrs[target.id] = target.lineno
                            if is_mutable_expr(value):
                                mutable_attrs.add(target.id)
                                self.add_finding(
                                    "shared_class_state",
                                    target,
                                    f"{node.name}.{target.id}",
                                    f"mutable class attribute {mutable_literal_kind(value)}",
                                )
            if not attrs:
                continue

            self.class_attrs[node.name] = attrs
            self.class_mutable_attrs[node.name] = mutable_attrs
            self.class_mutated_attrs[node.name] = set()
            self.class_mutator_methods[node.name] = {}
            self.class_reader_methods[node.name] = {}
            self.class_reset_methods[node.name] = set()

            for item in node.body:
                if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                mutated: set[str] = set()
                read: set[str] = set()
                is_reset = any(hint in item.name.lower() for hint in RESET_METHOD_HINTS)

                for sub in ast.walk(item):
                    if isinstance(sub, ast.Call):
                        method = call_method_name(sub)
                        base = call_base_name(sub)
                        if method in MUTATING_METHODS and base:
                            for attr in attrs:
                                if base == f"self.{attr}" or base == f"cls.{attr}" or base == f"{node.name}.{attr}":
                                    mutated.add(attr)
                    if isinstance(sub, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                        targets = (
                            sub.targets
                            if isinstance(sub, ast.Assign)
                            else [sub.target]
                        )
                        for target in targets:
                            if isinstance(target, ast.Attribute) and target.attr in attrs:
                                base = expression_name(target.value)
                                if base in ("self", "cls", node.name):
                                    mutated.add(target.attr)
                    if isinstance(sub, ast.Attribute) and sub.attr in attrs:
                        base = expression_name(sub.value)
                        if base in ("self", "cls", node.name):
                            read.add(sub.attr)

                if is_reset:
                    self.class_reset_methods[node.name].add(item.name)
                    self.reset_method_infos.append(
                        {
                            "class": node.name,
                            "symbol": f"{node.name}.{item.name}",
                            "file": self.rel_path,
                            "line": item.lineno,
                            "attrs": sorted(mutated),
                        }
                    )
                    continue
                if mutated:
                    self.class_mutator_methods[node.name][item.name] = mutated
                    self.class_mutated_attrs[node.name].update(mutated)
                    for attr in sorted(mutated):
                        self.add_finding(
                            "class_state_mutator",
                            item,
                            f"{node.name}.{item.name}",
                            f"mutates shared state {node.name}.{attr}",
                        )
                        self.mutator_links.append(
                            {
                                "shared": f"{node.name}.{attr}",
                                "mutator": f"{node.name}.{item.name}",
                                "file": self.rel_path,
                                "line": item.lineno,
                            }
                        )
                        if attr not in mutable_attrs:
                            self.add_finding(
                                "shared_class_state",
                                item,
                                f"{node.name}.{attr}",
                                f"class attribute reassigned by {node.name}.{item.name}",
                            )
                if read and not mutated:
                    self.class_reader_methods[node.name][item.name] = read
                    for attr in sorted(read):
                        self.reader_links.append(
                            {
                                "shared": f"{node.name}.{attr}",
                                "reader": f"{node.name}.{item.name}",
                                "file": self.rel_path,
                                "line": item.lineno,
                            }
                        )

    def mutator_method_map(self) -> dict[str, set[str]]:
        mapping: dict[str, set[str]] = {}
        for cls, methods in self.class_mutator_methods.items():
            for method, attrs in methods.items():
                symbol = f"{cls}.{method}"
                mapping.setdefault(method, set()).add(symbol)
        return mapping

    def reader_method_map(self) -> dict[str, set[str]]:
        mapping: dict[str, set[str]] = {}
        for cls, methods in self.class_reader_methods.items():
            for method in methods:
                mapping.setdefault(method, set()).add(f"{cls}.{method}")
        return mapping

    def analyze_fixtures(
        self, mutators: dict[str, set[str]], shared_attrs: set[str] | None = None
    ) -> None:
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not any(is_fixture_decorator(dec) for dec in node.decorator_list):
                continue
            if function_has_teardown(node):
                continue
            side_effect: str | None = None
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    method = call_method_name(sub)
                    base = call_base_name(sub)
                    if method in mutators:
                        side_effect = f"calls shared-state mutator {', '.join(sorted(mutators[method]))}"
                        break
                    if method in MUTATING_METHODS and base in self.module_globals:
                        side_effect = f"mutates module global {base}"
                        break
                    if method in MUTATING_METHODS and base:
                        last = base.split(".")[-1]
                        if last in (shared_attrs or set()):
                            side_effect = f"mutates shared state via {base}.{method}()"
                            break
                if isinstance(sub, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                    targets = sub.targets if isinstance(sub, ast.Assign) else [sub.target]
                    for target in targets:
                        if isinstance(target, ast.Name) and target.id in self.module_globals:
                            side_effect = f"mutates module global {target.id}"
                            break
                        if isinstance(target, ast.Attribute) and target.attr in (shared_attrs or set()):
                            side_effect = f"mutates shared attribute {target.attr}"
                            break
                    if side_effect:
                        break
            if side_effect:
                self.add_finding(
                    "unreset_fixture",
                    node,
                    node.name,
                    f"fixture {side_effect} without yield/finally teardown",
                )

    def analyze_tests(
        self,
        mutators: dict[str, set[str]],
        readers: dict[str, set[str]],
        shared_attrs: set[str],
    ) -> None:
        for node in ast.walk(self.tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not node.name.startswith("test_"):
                continue
            reported: set[tuple[str, str]] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    method = call_method_name(sub)
                    if method in mutators:
                        symbols = ", ".join(sorted(mutators[method]))
                        key = ("mutator", symbols)
                        if key not in reported:
                            reported.add(key)
                            self.add_finding(
                                "order_dependent_test",
                                node,
                                node.name,
                                f"calls shared-state mutator {symbols} via {method}()",
                            )
                    if method in readers:
                        symbols = ", ".join(sorted(readers[method]))
                        key = ("reader", symbols)
                        if key not in reported:
                            reported.add(key)
                            self.add_finding(
                                "order_dependent_test",
                                node,
                                node.name,
                                f"reads shared state via {symbols} using {method}()",
                            )
                if isinstance(sub, ast.Attribute) and sub.attr in shared_attrs:
                    key = ("direct_attr", sub.attr)
                    if key not in reported:
                        reported.add(key)
                        self.add_finding(
                            "order_dependent_test",
                            node,
                            node.name,
                            f"accesses shared attribute {sub.attr}",
                        )

    def analyze_module_global_functions(self) -> None:
        for node in self.tree.body:
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if node.name.startswith("test_") or any(
                is_fixture_decorator(dec) for dec in node.decorator_list
            ):
                continue
            for global_name in self.module_globals:
                if contains_global(node, global_name):
                    self.add_finding(
                        "module_global_mutation",
                        node,
                        node.name,
                        f"uses global {global_name}",
                    )


def iter_python_files(root: Path, paths: list[str] | None) -> list[Path]:
    candidates: list[Path] = []
    if paths:
        for raw in paths:
            path = (root / raw).resolve() if not Path(raw).is_absolute() else Path(raw)
            if path.is_file() and path.suffix == ".py":
                candidates.append(path)
            elif path.is_dir():
                candidates.extend(path.rglob("*.py"))
    else:
        candidates.extend(root.rglob("*.py"))

    result: list[Path] = []
    seen: set[Path] = set()
    for path in candidates:
        if path in seen:
            continue
        try:
            rel = path.resolve().relative_to(root.resolve())
        except ValueError:
            continue
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        if not path.is_file():
            continue
        seen.add(path)
        result.append(path)
    return sorted(result)


def scan_isolation(
    root: Path,
    *,
    paths: list[str] | None = None,
    max_findings: int = DEFAULT_MAX_FINDINGS,
) -> dict[str, Any]:
    files = iter_python_files(root, paths)
    findings: list[dict[str, Any]] = []
    parse_errors = 0

    analyzers: list[FileAnalyzer] = []
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except Exception:
            parse_errors += 1
            continue
        analyzer = FileAnalyzer(root, path, tree)
        analyzer.collect_symbols()
        analyzers.append(analyzer)

    mutators: dict[str, set[str]] = {}
    readers: dict[str, set[str]] = {}
    shared_attrs: set[str] = set()
    for analyzer in analyzers:
        for cls, attrs in analyzer.class_mutable_attrs.items():
            shared_attrs.update(attrs)
        for cls, attrs in analyzer.class_mutated_attrs.items():
            shared_attrs.update(attrs)
    for analyzer in analyzers:
        for method, symbols in analyzer.mutator_method_map().items():
            mutators.setdefault(method, set()).update(symbols)
        for method, symbols in analyzer.reader_method_map().items():
            # Only count readers whose method actually reads a shared attr.
            relevant = set()
            for symbol in symbols:
                cls_name = symbol.split(".", 1)[0]
                method_name = symbol.split(".", 1)[1]
                method_attrs = analyzer.class_reader_methods.get(cls_name, {}).get(method_name, set())
                if method_attrs & shared_attrs:
                    relevant.add(symbol)
            if relevant:
                readers.setdefault(method, set()).update(relevant)

    for analyzer in analyzers:
        findings.extend(analyzer.analyze_behavior(mutators, readers, shared_attrs))

    # Deduplicate identical findings and sort for deterministic output.
    unique: dict[tuple[Any, ...], dict[str, Any]] = {}
    for finding in findings:
        key = (
            finding.get("kind"),
            finding.get("file"),
            finding.get("line"),
            finding.get("symbol"),
            finding.get("detail"),
        )
        unique.setdefault(key, finding)
    ordered = sorted(
        unique.values(),
        key=lambda f: (
            f.get("file") or "",
            f.get("line") or 0,
            f.get("kind") or "",
            f.get("symbol") or "",
        ),
    )
    truncated = len(ordered) > max_findings
    ordered = ordered[:max_findings]

    summary: dict[str, int] = {}
    for finding in ordered:
        kind = finding["kind"]
        summary[kind] = summary.get(kind, 0) + 1

    all_mutator_links = [link for analyzer in analyzers for link in analyzer.mutator_links]
    all_reader_links = [link for analyzer in analyzers for link in analyzer.reader_links]
    all_reset_infos = [info for analyzer in analyzers for info in analyzer.reset_method_infos]

    mutator_to_shared: dict[str, set[str]] = {}
    for link in all_mutator_links:
        mutator_to_shared.setdefault(link["mutator"], set()).add(link["shared"])
    reader_to_shared: dict[str, set[str]] = {}
    for link in all_reader_links:
        reader_to_shared.setdefault(link["reader"], set()).add(link["shared"])

    group_map: dict[str, dict[str, Any]] = {}
    for finding in ordered:
        if finding.get("kind") != "shared_class_state":
            continue
        symbol = finding.get("symbol") or ""
        if not symbol:
            continue
        group = group_map.setdefault(
            symbol,
            {
                "shared_state": symbol,
                "file": finding.get("file"),
                "line": finding.get("line"),
                "mutators": [],
                "readers": [],
                "tests": [],
            },
        )

    for link in all_mutator_links:
        group = group_map.get(link["shared"])
        if group and link["mutator"] not in group["mutators"]:
            group["mutators"].append(link["mutator"])
    for link in all_reader_links:
        group = group_map.get(link["shared"])
        if group and link["reader"] not in group["readers"]:
            group["readers"].append(link["reader"])

    attr_to_shared: dict[str, set[str]] = {}
    for symbol in group_map:
        attr = symbol.split(".", 1)[-1]
        attr_to_shared.setdefault(attr, set()).add(symbol)

    for finding in ordered:
        if finding.get("kind") != "order_dependent_test":
            continue
        detail = finding.get("detail") or ""
        linked_shared: set[str] = set()
        match = re.match(r"calls shared-state mutator (.+) via .+\(\)$", detail)
        if match:
            for symbol in match.group(1).split(", "):
                linked_shared.update(mutator_to_shared.get(symbol, set()))
        match = re.match(r"reads shared state via (.+) using .+\(\)$", detail)
        if match:
            for symbol in match.group(1).split(", "):
                linked_shared.update(reader_to_shared.get(symbol, set()))
        match = re.match(r"accesses shared attribute (.+)$", detail)
        if match:
            linked_shared.update(attr_to_shared.get(match.group(1), set()))
        test_ref = f"{finding.get('file')}:{finding.get('line')}:{finding.get('symbol')}"
        for shared in linked_shared:
            group = group_map.get(shared)
            if group and test_ref not in group["tests"]:
                group["tests"].append(test_ref)

    for symbol, group in group_map.items():
        group["mutators"] = sorted(group["mutators"])
        group["readers"] = sorted(group["readers"])
        group["tests"] = sorted(group["tests"])
        class_name, attr = (symbol.split(".", 1) + [""])[:2]
        reset_candidates = [
            info
            for info in all_reset_infos
            if info["class"] == class_name
            and (attr in info.get("attrs", []) or not info.get("attrs"))
        ]
        if reset_candidates:
            reset_candidates.sort(key=lambda info: (0 if attr in info.get("attrs", []) else 1, info["file"], info["line"]))
            chosen = reset_candidates[0]
            group["suggested_reset"] = {
                "symbol": chosen["symbol"],
                "file": chosen["file"],
                "line": chosen["line"],
            }
        else:
            group["suggested_reset"] = {
                "hint": f"add an autouse fixture (e.g. tests/conftest.py) that resets {symbol}"
            }

    groups = sorted(group_map.values(), key=lambda group: group["shared_state"])[:max_findings]

    result: dict[str, Any] = {
        "files_scanned": len(files),
        "findings": ordered,
        "summary": summary,
    }
    if groups:
        result["groups"] = groups
    if truncated:
        result["truncated"] = True
    if parse_errors:
        result["parse_errors"] = parse_errors
    return result


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan Python tests for shared state and order-dependent side effects."
    )
    parser.add_argument(
        "--paths-json",
        default=None,
        help="Optional JSON array of files/directories to scan (default: cwd tree)",
    )
    parser.add_argument(
        "--max-findings",
        type=int,
        default=DEFAULT_MAX_FINDINGS,
        help=f"Maximum findings to return (default: {DEFAULT_MAX_FINDINGS})",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv or sys.argv[1:])
    paths: list[str] | None = None
    try:
        if args.paths_json:
            parsed = json.loads(args.paths_json)
            if not isinstance(parsed, list) or not all(isinstance(p, str) for p in parsed):
                raise ValueError("--paths-json must be a JSON array of strings")
            paths = parsed
    except Exception as exc:
        print(f"Invalid --paths-json: {exc}", file=sys.stderr)
        return 1

    if args.max_findings < 1 or args.max_findings > 1000:
        print("--max-findings must be between 1 and 1000", file=sys.stderr)
        return 2

    try:
        result = scan_isolation(
            Path.cwd(),
            paths=paths,
            max_findings=args.max_findings,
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
