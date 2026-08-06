#!/usr/bin/env python3
"""Block CSV readers that bypass the shared comment/header envelope."""

from __future__ import annotations

import argparse
import ast
import re
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
PYTHON_ROOTS = (Path("py_glue/m13_py"), Path("tools"))
PYTHON_SHARED_READER = Path("py_glue/m13_py/csv_table.py")
TS_SHARED_READER = Path("web/src/lib/csvTable.ts")
TS_NON_TABLE_ALLOWLIST = {
    Path("web/src/composers/pitchSchedule.ts"),
}

_RAW_SPLITLINES_HEADER = re.compile(
    r"\.read_text\([^)]*\)\s*\.splitlines\(\)\s*"
    r"\[\s*(?:0|1\s*:)\s*\]"
)
_TS_LINE_SPLIT = re.compile(r"\.split\(\s*/\\r\?\\n/")


def _python_reader_calls(path: Path, text: str) -> list[int]:
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        return [exc.lineno or 1]

    module_aliases: set[str] = set()
    direct_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "csv":
                    module_aliases.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module == "csv":
            for alias in node.names:
                if alias.name in {"reader", "DictReader"}:
                    direct_names.add(alias.asname or alias.name)

    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if (
            isinstance(function, ast.Attribute)
            and function.attr in {"reader", "DictReader"}
            and isinstance(function.value, ast.Name)
            and function.value.id in module_aliases
        ):
            lines.append(node.lineno)
        elif isinstance(function, ast.Name) and function.id in direct_names:
            lines.append(node.lineno)
    return sorted(set(lines))


def _production_python_files(root: Path) -> Iterable[Path]:
    for relative_root in PYTHON_ROOTS:
        folder = root / relative_root
        if not folder.exists():
            continue
        for path in folder.rglob("*.py"):
            relative = path.relative_to(root)
            if "tests" in relative.parts or "__pycache__" in relative.parts:
                continue
            yield path


def audit_root(root: Path = ROOT) -> list[str]:
    issues: list[str] = []

    for path in _production_python_files(root):
        relative = path.relative_to(root)
        text = path.read_text(encoding="utf-8")
        if relative != PYTHON_SHARED_READER:
            for line in _python_reader_calls(relative, text):
                issues.append(
                    f"{relative}:{line}: raw csv.reader/DictReader bypasses "
                    "m13_py.csv_table"
                )
        if ".csv" in text.lower():
            for match in _RAW_SPLITLINES_HEADER.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                issues.append(
                    f"{relative}:{line}: positional splitlines CSV header "
                    "bypasses m13_py.csv_table"
                )

    web_root = root / "web/src"
    if web_root.exists():
        for path in web_root.rglob("*.ts"):
            relative = path.relative_to(root)
            if "tests" in relative.parts or "__tests__" in relative.parts:
                continue
            if relative == TS_SHARED_READER or relative in TS_NON_TABLE_ALLOWLIST:
                continue
            text = path.read_text(encoding="utf-8")
            for match in _TS_LINE_SPLIT.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                issues.append(
                    f"{relative}:{line}: raw line-split CSV reader bypasses "
                    "@/lib/csvTable"
                )

    return sorted(issues)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="CI blocking mode")
    parser.parse_args(argv)

    issues = audit_root()
    if issues:
        print("CSV reader contract: FAIL")
        for issue in issues:
            print(f"  - {issue}")
        return 1
    print("CSV reader contract: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
