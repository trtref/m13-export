#!/usr/bin/env python3
"""check_function_length.py — Rule #22 / J-R7.11.10 CI gate.

Enforces function-length limits per DAL tier (Holzmann Rule 4):

    DAL A  (burn.py, missions.py, audit.py, security.py, firmware_upload.py)
           → max 80 lines
    DAL B  (core_cpp/src/{nav,gnc,dynamics,estimator,sim,fdir,control,math}/
            + embedded/{drivers,runtime,rt,boards}/ + server factories)
           → max 150 lines
    DAL C/D (everything else in server/, tools/, web/src/)
           → max 250 lines

Detection:
  - Python: ast-based — walks FunctionDef/AsyncFunctionDef nodes.
  - C++/HPP: brace-depth heuristic — finds function-like definitions via
    regex, then counts lines until the matching closing brace.
  - Vue: extracts <script> block, then applies TS/JS function detection.

Waiver: add '# allow-long-function: <reason>' or '// allow-long-function:'
on the function's def/signature line. Waivers should be registered in
MOCK_DEBT.yaml::maintainability_debt with remove_by_session.

Exit codes (same contract as check_no_silent_except.py):
    0  — all functions within limits (or waived)
    1  — violations found

Usage:
    python3 tools/check_function_length.py                  # full scan
    python3 tools/check_function_length.py --report          # non-blocking
    python3 tools/check_function_length.py --dal B           # only DAL B
    python3 tools/check_function_length.py path/to/file.py   # single file

@req SR-MAINTAINABILITY-FLEN-001 (J-R7.11.10 — Rule #22 function length)
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

WAIVER_MARKER_PY = "allow-long-function:"
WAIVER_MARKER_CPP = "allow-long-function:"

# ── DAL classification ──────────────────────────────────────────────

DAL_A_FILES = frozenset([
    "burn.py", "missions.py", "audit.py", "security.py",
    "firmware_upload.py",
])

DAL_B_DIRS_CPP = [
    "core_cpp/src/nav", "core_cpp/src/gnc", "core_cpp/src/dynamics",
    "core_cpp/src/estimator", "core_cpp/src/sim", "core_cpp/src/fdir",
    "core_cpp/src/control", "core_cpp/src/math",
    "core_cpp/include/jihad",
    "embedded/drivers", "embedded/runtime", "embedded/rt",
    "embedded/boards", "embedded/bootloader", "embedded/bridge_daemon",
]

DAL_B_FILES_PY = frozenset([
    "gnc_factories.py", "gnc_config.py", "sim_runner.py",
    "flight_packages.py", "operational_missions.py", "presets.py", "app.py",
])

EXCLUDED_DIRS = frozenset([
    "_deps", "node_modules", "6DOF_v4_pure", "dist", "build",
    "__pycache__", ".git", ".venv", "venv",
])

EXCLUDED_SUFFIXES = frozenset(["_generated.py", "_generated.cpp", "_generated.hpp"])


@dataclass
class Violation:
    path: str
    func_name: str
    start_line: int
    length: int
    limit: int
    dal: str


def _dal_for_file(path: Path, root: Path) -> tuple[str, int]:
    """Return (dal_letter, max_lines) for a file."""
    rel = str(path.relative_to(root))
    name = path.name

    if name in DAL_A_FILES and "server/" in rel:
        return "A", 80

    if path.suffix in (".cpp", ".hpp", ".h"):
        for d in DAL_B_DIRS_CPP:
            if rel.startswith(d) or f"/{d}" in rel:
                return "B", 150
        return "D", 250

    if path.suffix == ".py":
        if name in DAL_B_FILES_PY and "server/" in rel:
            return "B", 150
        if "server/" in rel:
            return "C", 250
        return "D", 250

    if path.suffix in (".ts", ".vue"):
        return "D", 250

    return "D", 250


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_DIRS:
            return True
    for suf in EXCLUDED_SUFFIXES:
        if path.name.endswith(suf):
            return True
    if "/tests/" in str(path) or "/__tests__/" in str(path):
        return True
    if path.name.startswith("test_") or ".spec." in path.name:
        return True
    if path.name == "conftest.py":
        return True
    return False


# ── Python scanner (ast-based) ──────────────────────────────────────

def _scan_python(path: Path, root: Path) -> list[Violation]:
    dal, limit = _dal_for_file(path, root)
    violations: list[Violation] = []
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, OSError):
        return violations

    lines = source.splitlines()

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue

        start = node.lineno
        end = node.end_lineno or start
        length = end - start + 1

        if length <= limit:
            continue

        if start - 1 < len(lines):
            line_text = lines[start - 1]
            if WAIVER_MARKER_PY in line_text:
                continue

        qual = node.name
        violations.append(Violation(
            path=str(path),
            func_name=qual,
            start_line=start,
            length=length,
            limit=limit,
            dal=dal,
        ))

    return violations


# ── C++ scanner (brace-depth heuristic) ─────────────────────────────

_CPP_FUNC_RE = re.compile(
    r'^[A-Za-z_][\w:~<>*& ]*\s+'
    r'(?P<name>[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*\([^)]*\)'
    r'(?:\s*(?:const|noexcept|override|final|->[\w:&*\s]+))*'
    r'\s*\{',
    re.MULTILINE,
)


def _scan_cpp(path: Path, root: Path) -> list[Violation]:
    dal, limit = _dal_for_file(path, root)
    violations: list[Violation] = []
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return violations

    lines = source.splitlines()

    for match in _CPP_FUNC_RE.finditer(source):
        func_name = match.group("name")
        start_offset = match.start()
        start_line = source[:start_offset].count("\n") + 1

        if start_line - 1 < len(lines):
            sig_line = lines[start_line - 1]
            if WAIVER_MARKER_CPP in sig_line:
                continue

        brace_pos = match.end() - 1
        depth = 1
        pos = brace_pos + 1
        end_line = start_line

        while pos < len(source) and depth > 0:
            ch = source[pos]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            if ch == "\n":
                end_line += 1
            pos += 1

        length = end_line - start_line + 1
        if length <= limit:
            continue

        violations.append(Violation(
            path=str(path),
            func_name=func_name,
            start_line=start_line,
            length=length,
            limit=limit,
            dal=dal,
        ))

    return violations


# ── Vue scanner (extract <script>, apply TS heuristic) ──────────────

_VUE_SCRIPT_RE = re.compile(
    r'<script[^>]*>(.*?)</script>',
    re.DOTALL,
)

_TS_FUNC_RE = re.compile(
    r'(?:^|\n)\s*(?:export\s+)?(?:async\s+)?function\s+(?P<name>\w+)',
)

_TS_ARROW_RE = re.compile(
    r'(?:^|\n)\s*(?:export\s+)?(?:const|let)\s+(?P<name>\w+)\s*=\s*(?:async\s*)?\([^)]*\)\s*(?::\s*[\w<>\[\]|&\s]+)?\s*=>\s*\{',
)


def _scan_vue(path: Path, root: Path) -> list[Violation]:
    dal, limit = _dal_for_file(path, root)
    violations: list[Violation] = []
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return violations

    script_match = _VUE_SCRIPT_RE.search(source)
    if not script_match:
        return violations

    script_start_offset = script_match.start(1)
    script_text = script_match.group(1)
    script_base_line = source[:script_start_offset].count("\n") + 1
    script_lines = script_text.splitlines()

    for pat in (_TS_FUNC_RE, _TS_ARROW_RE):
        for m in pat.finditer(script_text):
            func_name = m.group("name")
            func_offset = m.end()
            rel_line = script_text[:m.start()].count("\n")
            start_line = script_base_line + rel_line

            brace_start = script_text.find("{", func_offset - 1)
            if brace_start < 0:
                continue

            depth = 1
            pos = brace_start + 1
            end_rel_line = script_text[:brace_start].count("\n")

            while pos < len(script_text) and depth > 0:
                ch = script_text[pos]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                if ch == "\n":
                    end_rel_line += 1
                pos += 1

            end_line = script_base_line + end_rel_line
            length = end_line - start_line + 1

            if length <= limit:
                continue

            sig_line = script_lines[rel_line] if rel_line < len(script_lines) else ""
            if WAIVER_MARKER_CPP in sig_line:
                continue

            violations.append(Violation(
                path=str(path),
                func_name=func_name,
                start_line=start_line,
                length=length,
                limit=limit,
                dal=dal,
            ))

    return violations


# ── Main ────────────────────────────────────────────────────────────

SCANNERS = {
    ".py": _scan_python,
    ".cpp": _scan_cpp,
    ".hpp": _scan_cpp,
    ".h": _scan_cpp,
    ".vue": _scan_vue,
}


def scan_tree(root: Path, dal_filter: str | None = None) -> list[Violation]:
    all_violations: list[Violation] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.suffix not in SCANNERS:
            continue
        if _is_excluded(path):
            continue

        scanner = SCANNERS[path.suffix]
        hits = scanner(path, root)

        if dal_filter:
            hits = [v for v in hits if v.dal == dal_filter]

        all_violations.extend(hits)

    return all_violations


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rule #22 function length checker (J-R7.11.10)",
    )
    parser.add_argument(
        "root", nargs="?", default=".",
        help="Root directory or single file to scan",
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Print findings but exit 0 (non-blocking mode)",
    )
    parser.add_argument(
        "--dal", choices=["A", "B", "C", "D"],
        help="Filter to specific DAL tier only",
    )
    args = parser.parse_args()

    root = Path(args.root).resolve()

    if root.is_file():
        scanner = SCANNERS.get(root.suffix)
        if not scanner:
            print(f"Unsupported file type: {root.suffix}")
            return 1
        violations = scanner(root, root.parent)
    else:
        violations = scan_tree(root, dal_filter=args.dal)

    violations.sort(key=lambda v: (-v.length, v.dal, v.path))

    if violations:
        print(f"\n{'='*72}")
        print(f"  Rule #22 Function Length — {len(violations)} violation(s)")
        print(f"{'='*72}\n")

        by_dal: dict[str, list[Violation]] = {}
        for v in violations:
            by_dal.setdefault(v.dal, []).append(v)

        for dal in ("A", "B", "C", "D"):
            group = by_dal.get(dal, [])
            if not group:
                continue
            limit = group[0].limit
            print(f"  ── DAL {dal} (max {limit} lines) ── {len(group)} violation(s)\n")
            for v in group:
                rel = str(Path(v.path).relative_to(root)) if root.is_dir() else v.path
                over = v.length - v.limit
                print(f"    {rel}:{v.start_line}  {v.func_name}()")
                print(f"      {v.length} lines (+{over} over limit)\n")

        print(f"  Total: {len(violations)} function(s) exceed DAL limit")
        print(f"  Fix: split into helpers, or waive with 'allow-long-function: <reason>'")
        print()
    else:
        print("✅ Rule #22 function length: all functions within DAL limits.")

    if violations and not args.report:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
