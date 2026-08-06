#!/usr/bin/env python3
"""check_closed_enum_policy.py — Rule #24 / J-R7.13.4 CI gate.

Scans C++ headers under scoped directories for ``enum class`` declarations
and checks that each has a ``// CLOSED-ENUM`` policy comment within the
preceding 10 lines.

Exit codes:
    0   all scanned enums have policy comments (or --report / default mode).
    1   --strict and at least one enum lacks a policy comment.

Usage:
    python3 tools/check_closed_enum_policy.py
    python3 tools/check_closed_enum_policy.py --report
    python3 tools/check_closed_enum_policy.py --strict
    python3 tools/check_closed_enum_policy.py --repo-root /path/to/repo
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import List, NamedTuple, Optional, Sequence

SCOPED_DIRS = (
    "core_cpp/include/jihad/nav",
    "core_cpp/include/jihad/gnc",
    "core_cpp/include/jihad/dynamics",
    "core_cpp/include/jihad/estimator",
    "core_cpp/include/jihad/fdir",
    "core_cpp/include/jihad/control",
    "core_cpp/include/jihad/safety",
    "core_cpp/include/jihad/mission",
    "core_cpp/include/jihad/rt",
    "core_cpp/include/jihad/command",
    "core_cpp/include/jihad/parameters",
    "core_cpp/include/jihad/bridge",
    "core_cpp/include/jihad/design",
    "core_cpp/include/jihad/sim",
    "core_cpp/include/jihad/math",
    "core_cpp/include/jihad/tuning",
    "core_cpp/include/jihad/template",
)

ENUM_RE = re.compile(r"^\s*enum\s+class\s+(\w+)")
POLICY_RE = re.compile(r"CLOSED-ENUM")
# Rule #24 comments are intentionally verbose (blast radius + DAL
# rationale + multi-line cross-references). 20 lines is the working
# upper bound observed across the codebase (mass_properties.hpp
# ::StageRole is the longest at 15 lines of header narrative).
LOOKBACK_LINES = 20


class EnumInfo(NamedTuple):
    file: Path
    line: int
    name: str
    has_policy: bool


def _scan_file(path: Path) -> List[EnumInfo]:
    """Find all enum class declarations and check for policy comments."""
    results: List[EnumInfo] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return results

    for idx, line in enumerate(lines):
        m = ENUM_RE.match(line)
        if not m:
            continue
        name = m.group(1)
        start = max(0, idx - LOOKBACK_LINES)
        preceding = "\n".join(lines[start:idx])
        has_policy = bool(POLICY_RE.search(preceding))
        results.append(EnumInfo(path, idx + 1, name, has_policy))

    return results


def _scan_repo(repo_root: Path) -> List[EnumInfo]:
    """Scan all .hpp files under scoped directories."""
    all_enums: List[EnumInfo] = []
    for rel_dir in SCOPED_DIRS:
        d = repo_root / rel_dir
        if not d.is_dir():
            continue
        for hpp in sorted(d.rglob("*.hpp")):
            all_enums.extend(_scan_file(hpp))
    return all_enums


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--report", action="store_true",
        help="Audit mode: list all missing enums, always exit 0.",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="Exit 1 if any enum lacks CLOSED-ENUM policy comment.",
    )
    parser.add_argument(
        "--repo-root", type=Path,
        default=Path(__file__).resolve().parents[1],
    )
    args = parser.parse_args(argv)

    enums = _scan_repo(args.repo_root)
    if not enums:
        print("OK: no enum class declarations found in scoped directories.")
        return 0

    with_policy = [e for e in enums if e.has_policy]
    missing = [e for e in enums if not e.has_policy]

    total = len(enums)
    ok_count = len(with_policy)
    miss_count = len(missing)

    print(f"Rule #24 — CLOSED-ENUM policy audit")
    print(f"  {ok_count}/{total} enums have CLOSED-ENUM policy ({miss_count} missing)")
    print()

    if args.report or missing:
        if with_policy:
            print(f"  ✅ Annotated ({ok_count}):")
            for e in with_policy:
                rel = e.file.relative_to(args.repo_root)
                print(f"     {rel}:{e.line}  {e.name}")
            print()

    if missing:
        label = "⚠️  Missing" if not args.strict else "❌ Missing"
        print(f"  {label} ({miss_count}):")
        for e in missing:
            rel = e.file.relative_to(args.repo_root)
            print(f"     {rel}:{e.line}  {e.name}")
        print()

    if args.strict and missing:
        print(
            f"FAIL: {miss_count} enum(s) lack CLOSED-ENUM policy comment. "
            f"See Rule #24 in AGENTS.md.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
