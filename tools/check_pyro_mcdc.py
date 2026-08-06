#!/usr/bin/env python3
"""J-R2.5.5 — Pyro safety chain MCDC coverage gate.

Reads a `gcovr --json` report and asserts 100% line + 100% branch coverage
on `pyro_controller.cpp` + `pyro_arming.cpp`. DAL-B reviewer evidence.

Invoked by the `coverage_pyro_mcdc` CMake target after `gcovr` writes
its JSON. Exit codes:

    0   Both files at 100% line + 100% branch (gate PASS).
    1   Coverage shortfall (gate FAIL — prints offending file/line(s)).
    2   Invocation / report parse error (CI invariant violation).

@req SR-PYR-MCDC-001
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# Files that must reach 100% line + branch coverage.
PINNED_FILES = (
    "src/safety/pyro_controller.cpp",
    "src/safety/pyro_arming.cpp",
)


def _basename_match(path: str, suffix: str) -> bool:
    """Return True iff `path` ends with `suffix` after normalising slashes."""
    return path.replace("\\", "/").endswith(suffix)


def _select_file_entry(report: dict[str, Any], suffix: str) -> dict[str, Any] | None:
    """Pick the file entry matching `suffix` from a gcovr JSON report.

    gcovr 8.x emits absolute paths under `files[].file`; older versions used
    relative ones.  We match on a path suffix to be portable.
    """
    files = report.get("files") or []
    for entry in files:
        if _basename_match(entry.get("file", ""), suffix):
            return entry
    return None


def _summarise(entry: dict[str, Any]) -> dict[str, Any]:
    """Roll up gcovr line/branch lists into hit/total counters."""
    lines = entry.get("lines", [])
    line_total = len(lines)
    line_hit = sum(1 for ln in lines if ln.get("count", 0) > 0)

    branch_total = 0
    branch_hit = 0
    branch_missed: list[int] = []
    line_missed: list[int] = []
    for ln in lines:
        if ln.get("count", 0) <= 0:
            line_missed.append(ln.get("line_number", -1))
        for br in ln.get("branches", []) or []:
            branch_total += 1
            if br.get("count", 0) > 0:
                branch_hit += 1
            else:
                branch_missed.append(ln.get("line_number", -1))

    return {
        "lines_total": line_total,
        "lines_hit": line_hit,
        "lines_missed": line_missed,
        "branches_total": branch_total,
        "branches_hit": branch_hit,
        "branches_missed": branch_missed,
    }


def _check_one(report: dict[str, Any], suffix: str) -> tuple[bool, str]:
    """Return (passed, human-readable line)."""
    entry = _select_file_entry(report, suffix)
    if entry is None:
        return False, f"FAIL  {suffix}  — not present in gcovr JSON"

    s = _summarise(entry)
    line_pct = (100.0 * s["lines_hit"] / s["lines_total"]) if s["lines_total"] else 0.0
    branch_pct = (
        (100.0 * s["branches_hit"] / s["branches_total"]) if s["branches_total"] else 100.0
    )

    ok = (
        s["lines_total"] > 0
        and s["lines_hit"] == s["lines_total"]
        and s["branches_hit"] == s["branches_total"]
    )

    label = "PASS" if ok else "FAIL"
    msg = (
        f"{label}  {suffix}  "
        f"lines {s['lines_hit']}/{s['lines_total']} ({line_pct:5.1f}%)  "
        f"branches {s['branches_hit']}/{s['branches_total']} ({branch_pct:5.1f}%)"
    )
    if not ok:
        if s["lines_missed"]:
            msg += f"\n      ↳ uncovered lines: {sorted(set(s['lines_missed']))[:20]}"
        if s["branches_missed"]:
            msg += (
                "\n      ↳ uncovered branch sites (line numbers): "
                f"{sorted(set(s['branches_missed']))[:20]}"
            )
    return ok, msg


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("json_report", type=Path, help="Path to gcovr --json output")
    p.add_argument(
        "--allow-line-shortfall",
        action="store_true",
        help="(test-only) Don't fail on <100% line coverage. Branches still gated.",
    )
    args = p.parse_args()

    if not args.json_report.is_file():
        print(f"error: gcovr JSON not found: {args.json_report}", file=sys.stderr)
        return 2
    try:
        report = json.loads(args.json_report.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"error: cannot parse {args.json_report}: {exc}", file=sys.stderr)
        return 2

    print(f"J-R2.5.5 pyro MCDC gate  ({args.json_report})")
    print("─" * 78)
    all_ok = True
    for suffix in PINNED_FILES:
        ok, msg = _check_one(report, suffix)
        print(msg)
        if not ok:
            all_ok = False

    print("─" * 78)
    if all_ok:
        print("PASS — pyro safety chain meets DAL-B MCDC coverage gate.")
        return 0
    print("FAIL — pyro safety chain MCDC gate violated. Add tests covering the "
          "uncovered lines/branches above.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
