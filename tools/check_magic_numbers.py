#!/usr/bin/env python3
"""check_magic_numbers.py — Rule #25 / J-R7.14.1 CI gate.

Scans Python files in py_glue/m13_py/server/ for magic number comparisons —
literal numeric values used directly in comparisons without a named constant.

Detection (AST-based):
  Walk all ast.Compare nodes. If a comparator is ast.Constant with a numeric
  value NOT in the allow-list {0, 1, -1, 2, 0.5, 0.0, 1.0, -1.0, 2.0,
  True, False}, and the enclosing function is not __init__ / __post_init__,
  flag it.

Exit codes:
  0  report mode (default) — prints hits, always exits 0.
  1  --strict mode and hits found.
  2  usage error (missing directory).

Lines with ``# noqa: magic`` are skipped.

Usage:
    python3 tools/check_magic_numbers.py [--strict] [--repo-root PATH]
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

ALLOWED_VALUES: frozenset[int | float | bool] = frozenset(
    {0, 1, -1, 2, 0.5, 0.0, 1.0, -1.0, 2.0, True, False}
)

SKIP_FUNCTIONS: frozenset[str] = frozenset({"__init__", "__post_init__"})

EXCLUDE_DIRS: frozenset[str] = frozenset({"tests", "__pycache__"})
EXCLUDE_FILES: frozenset[str] = frozenset({"conftest.py"})


def _enclosing_function(node: ast.AST, parents: dict[int, ast.AST]) -> str | None:
    """Walk up the parent chain to find the enclosing function name."""
    cur = node
    while True:
        parent = parents.get(id(cur))
        if parent is None:
            return None
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return parent.name
        cur = parent


def _is_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def scan_file(
    path: Path, source_lines: list[str]
) -> list[tuple[int, str, object]]:
    """Return list of (lineno, line_text, magic_value) for hits in one file."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (SyntaxError, OSError):
        return []

    parents: dict[int, ast.AST] = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[id(child)] = node

    hits: list[tuple[int, str, object]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue

        all_operands = [node.left, *node.comparators]
        for operand in all_operands:
            if not isinstance(operand, ast.Constant):
                continue
            if not _is_numeric(operand.value):
                continue
            if operand.value in ALLOWED_VALUES:
                continue

            lineno = operand.lineno
            if lineno < 1 or lineno > len(source_lines):
                continue
            line_text = source_lines[lineno - 1]

            if "# noqa: magic" in line_text:
                continue

            func_name = _enclosing_function(node, parents)
            if func_name in SKIP_FUNCTIONS:
                continue

            hits.append((lineno, line_text.rstrip(), operand.value))
    return hits


def scan_directory(root: Path) -> list[tuple[Path, int, str, object]]:
    """Scan all .py files under root, returning (path, lineno, line, value)."""
    all_hits: list[tuple[Path, int, str, object]] = []
    for py_file in sorted(root.rglob("*.py")):
        if any(ex in py_file.parts for ex in EXCLUDE_DIRS):
            continue
        if py_file.name in EXCLUDE_FILES:
            continue
        try:
            lines = py_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for lineno, line_text, value in scan_file(py_file, lines):
            all_hits.append((py_file, lineno, line_text, value))
    return all_hits


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 1 if any magic numbers found (CI blocker mode).",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=Path(__file__).resolve().parents[1],
        help="Repository root (defaults to parent of this script's dir).",
    )
    args = parser.parse_args()

    target = args.repo_root / "py_glue" / "m13_py" / "server"
    if not target.is_dir():
        print(f"error: {target} does not exist", file=sys.stderr)
        return 2

    all_hits = scan_directory(target)

    if not all_hits:
        print("OK: no magic number comparisons found in py_glue/m13_py/server/")
        return 0

    files_seen: set[Path] = set()
    for path, lineno, line_text, value in all_hits:
        rel = path.relative_to(args.repo_root)
        files_seen.add(rel)
        print(f"  {rel}:{lineno}: {line_text.strip()}  [value={value}]")

    print(
        f"\nFound {len(all_hits)} magic number comparison(s) "
        f"in {len(files_seen)} file(s)."
    )

    if args.strict:
        print(
            "FAIL: Rule #25 (J-R7.14.1) — replace magic literals with "
            "named constants.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
