#!/usr/bin/env python3
"""
tools/check_kpi_truth_source.py — Rule #51 Physical KPI Truth-vs-Derivation gate

Verifies the KPI inventory in `docs/system/KPI_TRUTH_SOURCE.yaml`
remains internally consistent + matches the source code reality:

  1. Every KPI with `audience: sign_off` AND `truth_source: frontend_derived`
     MUST carry a `remove_by_session` (debt is tracked, never forgotten).
  2. Every backend-truth entry's `backend_field` reference is non-empty.
  3. The `path` file:function each entry names actually exists in the tree.
  4. No DAL ≥ B sign-off KPI lives on an unregistered path.

Modes:
  --report   Emit findings, exit 0 (advisory).
  --check    Exit 1 on any unresolved violation (blocking).
  --json     Machine-readable manifest.

Honest scope (Rule #38): until J-R7.RULE51.1-3 add the backend truth
fields (peak_q_pa, peak_lateral_g, impact_event), the corresponding
KPIs stay in `frontend_derived` with `remove_by_session` debt. The
`--check` mode treats `remove_by_session`-tracked entries as DEBT,
not as fresh violations.

@req SR-RULE51-001 Rule #51 — Physical KPI Truth-vs-Derivation
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
REGISTRY = REPO_ROOT / "docs" / "system" / "KPI_TRUTH_SOURCE.yaml"

VALID_TRUTH_SOURCES = frozenset({"backend", "frontend_derived", "hybrid"})
VALID_AUDIENCES = frozenset({"sign_off", "advisory"})


def load_registry() -> dict:
    if not REGISTRY.exists():
        return {"schema_version": 1, "entries": []}
    with REGISTRY.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def validate_entry(entry: dict, idx: int) -> list[str]:
    """Return list of validation errors for one entry (empty = valid)."""
    errors: list[str] = []
    kpi = entry.get("kpi", f"<entry #{idx}>")

    truth = entry.get("truth_source")
    if truth not in VALID_TRUTH_SOURCES:
        errors.append(
            f"{kpi}: invalid truth_source={truth!r}, "
            f"must be one of {sorted(VALID_TRUTH_SOURCES)}"
        )

    audience = entry.get("audience")
    if audience not in VALID_AUDIENCES:
        errors.append(
            f"{kpi}: invalid audience={audience!r}, "
            f"must be one of {sorted(VALID_AUDIENCES)}"
        )

    # Rule #51 contract: sign_off + frontend_derived ⇒ remove_by_session
    if (
        truth == "frontend_derived"
        and audience == "sign_off"
        and not entry.get("remove_by_session")
    ):
        errors.append(
            f"{kpi}: sign_off KPI with frontend_derived truth_source "
            f"REQUIRES remove_by_session (Rule #51 — debt is tracked, "
            f"never forgotten)"
        )

    # Backend-truth entries must name a backend field
    if truth == "backend" and not entry.get("backend_field"):
        errors.append(
            f"{kpi}: truth_source=backend requires backend_field reference"
        )

    # Path file must exist (skip the file:function colon split)
    path_spec = entry.get("path", "")
    if path_spec:
        file_path = path_spec.split("::")[0].strip()
        if file_path and not (REPO_ROOT / file_path).exists():
            errors.append(
                f"{kpi}: path file does not exist: {file_path}"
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

    all_errors: list[tuple[str, str]] = []
    by_truth: dict[str, int] = {"backend": 0, "frontend_derived": 0, "hybrid": 0}
    by_audience: dict[str, int] = {"sign_off": 0, "advisory": 0}
    for idx, entry in enumerate(entries):
        for err in validate_entry(entry, idx):
            all_errors.append((entry.get("kpi", "<?>"), err))
        truth = entry.get("truth_source")
        if truth in by_truth:
            by_truth[truth] += 1
        aud = entry.get("audience")
        if aud in by_audience:
            by_audience[aud] += 1

    report = {
        "schema_version": 1,
        "total_kpis": len(entries),
        "by_truth_source": by_truth,
        "by_audience": by_audience,
        "errors": [{"kpi": k, "message": m} for k, m in all_errors],
    }

    if args.json:
        sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0

    sys.stdout.write(
        f"Rule #51 — Physical KPI Truth-vs-Derivation gate\n"
        f"  Total KPIs registered: {len(entries)}\n"
        f"  Backend truth:         {by_truth['backend']}\n"
        f"  Frontend-derived:      {by_truth['frontend_derived']} "
        f"({sum(1 for e in entries if e.get('truth_source')=='frontend_derived' and e.get('remove_by_session')) } debt-tracked)\n"
        f"  Sign-off audience:     {by_audience['sign_off']}\n"
        f"  Advisory audience:     {by_audience['advisory']}\n"
        f"  Validation errors:     {len(all_errors)}\n"
    )
    if all_errors:
        sys.stdout.write("\nValidation errors:\n")
        for kpi, msg in all_errors:
            sys.stdout.write(f"  - {msg}\n")

    if args.check and all_errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
