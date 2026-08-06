#!/usr/bin/env python3
"""check_cmake_portability.py — Rule #21 / J-R7.11.5 CI gate.

Verifies the CMake build configuration enforces ISO C++ portability:

  1. Each build root (`core_cpp/`, `embedded/`) sets
     `CMAKE_CXX_EXTENSIONS OFF` — without it, GNU dialect extensions
     (`typeof`, VLAs, `__attribute__` shorthands) compile silently on
     GCC/Clang and break the MSVC / strict-ISO leg.

  2. Each build root enables `-Wall -Wextra -Wpedantic` — `-Wpedantic`
     is what catches non-ISO syntax at compile time.

  3. No CMake file (anywhere in scope) carries `-fpermissive`, which
     accepts non-ISO code and hides exactly the bugs (1) + (2) catch.

This is the CMake-side companion to `check_portability.py` (which scans
the C++ source). Together they close the Rule #21 enforcement gap.

Exit codes:
    0 — config OK
    1 — missing required setting or `-fpermissive` found

Usage:
    python3 tools/check_cmake_portability.py
    python3 tools/check_cmake_portability.py --report   # print, exit 0

@req SR-PORTABILITY-GATE-002 (J-R7.11.5 — Rule #21 CMake portability)
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# Build roots whose top-level CMakeLists.txt must carry the settings.
BUILD_ROOTS = ['core_cpp', 'embedded']

# Directories scanned for the -fpermissive ban.
SCAN_DIRS = ['core_cpp', 'embedded']

CMAKE_EXTENSIONS = frozenset(['.cmake'])
CMAKE_NAMES = frozenset(['CMakeLists.txt'])

EXCLUDED_PARTS = frozenset([
    '_deps', 'node_modules', '6DOF_v4_pure', '__pycache__', '.git',
])

EXTENSIONS_OFF_RE = re.compile(
    r'set\s*\(\s*CMAKE_CXX_EXTENSIONS\s+OFF\b', re.IGNORECASE)
WPEDANTIC_RE = re.compile(r'-Wpedantic\b')
WALL_RE = re.compile(r'-Wall\b')
WEXTRA_RE = re.compile(r'-Wextra\b')
FPERMISSIVE_RE = re.compile(r'-fpermissive\b')


def _is_excluded(path: Path) -> bool:
    for part in path.parts:
        if part in EXCLUDED_PARTS:
            return True
        if part == 'build' or part.startswith('build-') or part.startswith('cmake-build'):
            return True
    return False


def _non_comment_text(text: str) -> str:
    """Drop `#`-comment tails so a commented flag does not count."""
    out_lines = []
    for line in text.splitlines():
        idx = line.find('#')
        out_lines.append(line if idx == -1 else line[:idx])
    return '\n'.join(out_lines)


def check_required_settings(root: Path) -> list[str]:
    """Return a list of human-readable failures for the build roots."""
    failures: list[str] = []
    for build_root in BUILD_ROOTS:
        cml = root / build_root / 'CMakeLists.txt'
        if not cml.is_file():
            failures.append(f"{build_root}/CMakeLists.txt: missing (build root not found)")
            continue
        text = _non_comment_text(cml.read_text(encoding='utf-8', errors='replace'))
        rel = f"{build_root}/CMakeLists.txt"
        if not EXTENSIONS_OFF_RE.search(text):
            failures.append(f"{rel}: missing `set(CMAKE_CXX_EXTENSIONS OFF)`")
        if not WPEDANTIC_RE.search(text):
            failures.append(f"{rel}: missing `-Wpedantic`")
        if not WALL_RE.search(text):
            failures.append(f"{rel}: missing `-Wall`")
        if not WEXTRA_RE.search(text):
            failures.append(f"{rel}: missing `-Wextra`")
    return failures


def scan_fpermissive(root: Path) -> list[tuple[str, int, str]]:
    hits: list[tuple[str, int, str]] = []
    for scan_dir in SCAN_DIRS:
        d = root / scan_dir
        if not d.is_dir():
            continue
        for path in sorted(d.rglob('*')):
            if not path.is_file() or _is_excluded(path):
                continue
            if path.suffix not in CMAKE_EXTENSIONS and path.name not in CMAKE_NAMES:
                continue
            for lineno, raw in enumerate(
                path.read_text(encoding='utf-8', errors='replace').splitlines(), 1
            ):
                code = raw.split('#', 1)[0]
                if FPERMISSIVE_RE.search(code):
                    try:
                        rel = str(path.relative_to(root))
                    except ValueError:
                        rel = str(path)
                    hits.append((rel, lineno, raw.strip()))
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description='Rule #21 CMake portability checker')
    parser.add_argument('root', nargs='?', default='.')
    parser.add_argument('--report', action='store_true')
    args = parser.parse_args()

    root = Path(args.root).resolve()
    failures = check_required_settings(root)
    fperm = scan_fpermissive(root)

    if not failures and not fperm:
        print("✅ Rule #21 CMake portability: extensions OFF + "
              "-Wall/-Wextra/-Wpedantic present, no -fpermissive.")
        return 0

    print(f"\n{'='*70}")
    print("  Rule #21 CMake Portability Checker — FAIL")
    print(f"{'='*70}\n")
    for f in failures:
        print(f"  ✗ {f}")
    for rel, lineno, line in fperm:
        print(f"  ✗ {rel}:{lineno}: -fpermissive — {line}")
    print("\n  Fix: see AGENTS.md Rule #21 (CMake build flags).")
    print()

    return 0 if args.report else 1


if __name__ == '__main__':
    sys.exit(main())
