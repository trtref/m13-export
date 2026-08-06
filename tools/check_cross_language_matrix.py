#!/usr/bin/env python3
"""
tools/check_cross_language_matrix.py — Rule #64 meta-gate

Rule #64 (Cross-Language Parity Universal) says: the system has SIX cross-language
boundaries, and EACH must either be guarded by an active gate (`status: wired`)
or carry tracked debt (`status: partial`/`pending` with a `mock_debt_id` +
`remove_by_session`). Before this meta-gate existed, only TS↔Python (Rule #14)
was catalogued; the other five boundaries could drift silently because nothing
asserted they were either guarded or honestly tracked (the F64 fault class).

This meta-gate reads `docs/system/CROSS_LANGUAGE_PARITY_MATRIX.yaml` and:

  1. Schema-validates every boundary entry (required keys + status taxonomy).
  2. Asserts all SIX canonical boundary ids are present (no boundary may be
     silently dropped by a future edit).
  3. For `status: wired`  → the `gate` path MUST exist on disk.
  4. For `status: partial`/`pending` → `mock_debt_id` + `remove_by_session`
     are REQUIRED (the gap must be tracked, not silent).
  5. Reports an honest coverage summary (N wired / M partial / K pending).

Modes:
  --check    Exit 1 on any inconsistency (CI default). Ships blocking + clean.
  --report   Emit findings, always exit 0 (advisory — local nudges).
  --json     Machine-readable manifest, exit 0 always.

@req SR-RULE64-001 Rule #64 — Cross-Language Parity Universal
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #64 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

REPO_ROOT = Path(__file__).resolve().parent.parent
MATRIX = REPO_ROOT / "docs" / "system" / "CROSS_LANGUAGE_PARITY_MATRIX.yaml"

VALID_STATUS = {"wired", "partial", "pending"}

# The six canonical boundaries. A future edit MUST NOT silently drop any of
# these — the meta-gate fails if one disappears from the matrix.
CANONICAL_BOUNDARY_IDS = {
    "ts_python_pydantic",
    "cpp_header_pybind",
    "cpp_wasm_embind",
    "cpp_enum_ts",
    "json_schema_ts",
    "yaml_pydantic",
}

REQUIRED_KEYS = {"id", "description", "source", "target", "status"}


def classify_entry(entry: dict[str, Any]) -> list[str]:
    """Return a list of issue strings for one boundary entry (empty == clean)."""
    issues: list[str] = []
    bid = entry.get("id", "<no-id>")

    missing = REQUIRED_KEYS - set(entry)
    if missing:
        issues.append(f"{bid}: missing required keys {sorted(missing)}")

    status = entry.get("status")
    if status not in VALID_STATUS:
        issues.append(
            f"{bid}: status '{status}' not in taxonomy {sorted(VALID_STATUS)}"
        )

    if status == "wired":
        gate = entry.get("gate")
        if not gate:
            issues.append(f"{bid}: status=wired but no `gate` declared")
        elif not (REPO_ROOT / str(gate)).is_file():
            issues.append(
                f"{bid}: status=wired but gate file missing on disk: {gate}"
            )
    elif status in {"partial", "pending"}:
        if not entry.get("mock_debt_id"):
            issues.append(
                f"{bid}: status={status} requires a `mock_debt_id` (tracked debt)"
            )
        if not entry.get("remove_by_session"):
            issues.append(
                f"{bid}: status={status} requires a `remove_by_session`"
            )

    return issues


def run_checks(matrix_path: Path = MATRIX) -> dict[str, Any]:
    """Pure check: load the matrix, classify every entry, aggregate."""
    if not matrix_path.is_file():
        return {
            "ok": False,
            "issues": [f"matrix file not found: {matrix_path}"],
            "wired": 0,
            "partial": 0,
            "pending": 0,
            "boundaries": [],
        }

    data = yaml.safe_load(matrix_path.read_text(encoding="utf-8")) or {}
    boundaries = data.get("boundaries", []) or []

    issues: list[str] = []
    seen_ids: list[str] = []
    counts = {"wired": 0, "partial": 0, "pending": 0}

    for entry in boundaries:
        if not isinstance(entry, dict):
            issues.append(f"non-mapping boundary entry: {entry!r}")
            continue
        bid = entry.get("id", "<no-id>")
        if bid in seen_ids:
            issues.append(f"duplicate boundary id: {bid}")
        seen_ids.append(bid)
        issues.extend(classify_entry(entry))
        st = entry.get("status")
        if st in counts:
            counts[st] += 1

    # No canonical boundary may be silently dropped.
    missing_canonical = CANONICAL_BOUNDARY_IDS - set(seen_ids)
    if missing_canonical:
        issues.append(
            f"canonical boundaries missing from matrix: {sorted(missing_canonical)}"
        )

    return {
        "ok": not issues,
        "issues": issues,
        "wired": counts["wired"],
        "partial": counts["partial"],
        "pending": counts["pending"],
        "boundaries": seen_ids,
    }


def _print_human(summary: dict[str, Any]) -> None:
    total = summary["wired"] + summary["partial"] + summary["pending"]
    print("Rule #64 — Cross-Language Parity Matrix")
    print(
        f"  {total} boundaries: {summary['wired']} wired, "
        f"{summary['partial']} partial, {summary['pending']} pending"
    )
    if summary["issues"]:
        print("  ISSUES:")
        for issue in summary["issues"]:
            print(f"    - {issue}")
    else:
        print("  OK: every boundary is either gated or tracked-as-debt.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rule #64 cross-language parity meta-gate")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="exit 1 on any issue (CI)")
    g.add_argument("--report", action="store_true", help="advisory, always exit 0")
    g.add_argument("--json", action="store_true", help="machine-readable, exit 0")
    args = ap.parse_args(argv)

    summary = run_checks()

    if args.json:
        print(json.dumps(summary, indent=2))
        return 0

    _print_human(summary)

    if args.check:
        return 1 if summary["issues"] else 0
    return 0  # --report / default


if __name__ == "__main__":
    raise SystemExit(main())
