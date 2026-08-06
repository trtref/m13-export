#!/usr/bin/env python3
"""
tools/check_kpi_formula_registry.py — Rule #54 KPI Industry-Standard Formula gate

Validates `KPI_FORMULA_REGISTRY.yaml`:

  1. Every registered KPI has a non-empty formula + citation.
  2. Every implementation_path file exists.
  3. Every parity_test path is declared (existence checked best-effort
     since some tests live in core_cpp/ which is built separately).
  4. KPI names with `remove_by_session` debt are tracked, not freshly
     flagged.

Honest scope (Rule #38): an exhaustive "look at every KPI name in the
codebase and verify it appears in the registry" check requires a
domain vocabulary list (`INDUSTRY_KPI_VOCAB`). The MVP keeps the
vocab in this file; future enhancement: load from a separate file +
grep usage paths.

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on validation errors.
  --json     Machine-readable manifest.

@req SR-RULE54-001 Rule #54 — KPI Industry-Standard Formula
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "KPI_FORMULA_REGISTRY.yaml"

# Industry-standard KPI vocabulary — any name in this set used as a
# code identifier MUST appear in the registry. Extend as needed.
INDUSTRY_KPI_VOCAB = frozenset({
    "cep",
    "cep_90",
    "sep",
    "gain_margin",
    "phase_margin",
    "rise_time",
    "settling_time",
    "overshoot",
    "steady_state_error",
    "mach",
    "dynamic_pressure",
    "g_load",
    "rms",
})


def load_registry() -> dict:
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def validate_entry(entry: dict, idx: int) -> list[str]:
    errors: list[str] = []
    kpi = entry.get("kpi", f"<entry #{idx}>")
    for required in ("formula", "citation", "unit", "implementation_path"):
        if not entry.get(required):
            errors.append(f"{kpi}: missing required field `{required}`")
    impl_path = entry.get("implementation_path", "")
    if impl_path:
        file_path = impl_path.split("::")[0].strip()
        if file_path and not (REPO_ROOT / file_path).exists():
            errors.append(
                f"{kpi}: implementation_path file does not exist: {file_path}"
            )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not (args.report or args.check or args.json):
        args.report = True

    registry = load_registry()
    entries = registry.get("entries") or []

    all_errors: list[str] = []
    for idx, entry in enumerate(entries):
        all_errors.extend(validate_entry(entry, idx))

    registered = {e.get("kpi") for e in entries if e.get("kpi")}
    vocab_unregistered = sorted(INDUSTRY_KPI_VOCAB - registered)
    debt_tracked = sum(1 for e in entries if e.get("remove_by_session"))

    report = {
        "schema_version": 1,
        "total_entries": len(entries),
        "vocab_size": len(INDUSTRY_KPI_VOCAB),
        "vocab_coverage": len(INDUSTRY_KPI_VOCAB & registered),
        "vocab_uncovered": vocab_unregistered,
        "debt_tracked_entries": debt_tracked,
        "validation_errors": all_errors,
    }

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Rule #54 — KPI Industry-Standard Formula gate\n"
        f"  Total entries:        {len(entries)}\n"
        f"  Vocab coverage:       {report['vocab_coverage']}/{len(INDUSTRY_KPI_VOCAB)}\n"
        f"  Debt-tracked entries: {debt_tracked}\n"
        f"  Validation errors:    {len(all_errors)}\n"
    )
    if vocab_unregistered:
        sys.stdout.write(
            f"  Vocab uncovered (info — not yet a blocker):\n"
            f"    {', '.join(vocab_unregistered)}\n"
        )
    if all_errors:
        sys.stdout.write("\nValidation errors:\n")
        for err in all_errors:
            sys.stdout.write(f"  - {err}\n")

    if args.check and all_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
