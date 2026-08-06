#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CI gate — cross-checks FAULT_TAXONOMY.yaml and
FAULT_INJECTION_INVENTORY.yaml stay in sync.

Founded 2026-06-06 by J-FAULT.0.4-GATE (sibling of Phase 0). Closes the
"how do we keep the two YAMLs honest" gap.

Schema invariants enforced (drift in any of these = exit 1):

  (1) Every taxonomy entry has an inventory entry with the same id.
  (2) Every inventory entry has a taxonomy entry with the same id.
  (3) Count parity: |taxonomy.entries| == |inventory.inventory|.
  (4) Status values are in the canonical enum {wired, pending, deferred}.
  (5) For status=wired entries: the backend_file path must exist on disk.
  (6) For status=pending entries: planned_backend_file is non-null
      (every pending fault has SOMEWHERE to land) UNLESS it's a
      Pydantic-only toggle (F.6 inertial_only_forced).
  (7) For status=deferred entries: tracker (MOCK_DEBT id) is non-null.
  (8) Per-category counts match FAULT_INJECTION_MASTER_PLAN.md §2.1
      (A=8 B=7 C=7 D=7 E=4 F=6 G=4 H=5 I=4 J=4 K=12 L=8 M=7 N=6 O=6).

This gate ships with its own unit tests in
``tools/tests/test_check_fault_taxonomy.py`` (Rule #59 compliance).

CLI:
    python3 tools/check_fault_taxonomy.py            # default: --check (blocking)
    python3 tools/check_fault_taxonomy.py --check    # exit 1 on drift
    python3 tools/check_fault_taxonomy.py --report   # advisory only (exit 0)
    python3 tools/check_fault_taxonomy.py --json     # machine-readable manifest
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
TAXONOMY_PATH = REPO_ROOT / "docs" / "system" / "FAULT_TAXONOMY.yaml"
INVENTORY_PATH = REPO_ROOT / "docs" / "system" / "FAULT_INJECTION_INVENTORY.yaml"

# Per-category counts pinned to FAULT_INJECTION_MASTER_PLAN.md §2.1.
# Category E (Structural / flexible body) was REMOVED in v1.15 (2026-06-07)
# by operator request — catalog rockets stay rigid-body. Total dropped
# from 95 → 91 (was 56 fault + 39 dispersion; now 52 fault + 39 dispersion).
# H.5 (memory_ecc_error) was REMOVED 2026-06-19 by operator decision —
# category H dropped 5 → 4, total 91 → 90.
EXPECTED_COUNTS = {
    "A": 8, "B": 7, "C": 7, "D": 7,  # E removed v1.15
    "F": 6, "G": 4, "H": 4, "I": 4, "J": 4,  # H.5 ecc removed 2026-06-19
    "K": 12, "L": 8, "M": 7, "N": 6, "O": 6,
}
EXPECTED_TOTAL = sum(EXPECTED_COUNTS.values())  # 90 (H.5 ecc removed 2026-06-19)

VALID_STATUSES = {"wired", "pending", "deferred"}


@dataclass
class GateResult:
    """Outcome of a single invariant check.

    `severity = error` means the invariant failed and the gate must
    fail in --check mode. `severity = warning` is informational only
    (still emitted to JSON but does not affect exit code).
    """

    severity: str  # "error" | "warning"
    code: str
    detail: str


@dataclass
class GateReport:
    """Aggregate of all invariant checks for one run."""

    taxonomy_path: str = ""
    inventory_path: str = ""
    taxonomy_count: int = 0
    inventory_count: int = 0
    wired_count: int = 0
    pending_count: int = 0
    deferred_count: int = 0
    violations: list[GateResult] = field(default_factory=list)

    @property
    def errors(self) -> list[GateResult]:
        return [v for v in self.violations if v.severity == "error"]

    @property
    def warnings(self) -> list[GateResult]:
        return [v for v in self.violations if v.severity == "warning"]


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"{path} not found")
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: top-level must be a mapping, got {type(data).__name__}")
    return data


def _file_exists(repo_relative: str) -> bool:
    """Resolve a repo-relative path + check existence.

    Falsy-string handling: empty / None counts as 'does not exist'
    (the caller treats that as either missing-but-Pydantic-only or
    a drift bug, never as a valid path).
    """
    if not repo_relative:
        return False
    target = REPO_ROOT / repo_relative
    return target.exists()


# Pydantic-only fault types — backend_file legitimately null because
# the wire toggle is enforced by the resolver, no C++ injector class
# needed. Currently just F.6 (inertial_only_forced) per the master plan
# §2.7 ("في Pydantic" annotation).
PYDANTIC_ONLY_IDS = {"F.6"}


def _safe_relative(path: Path) -> str:
    """Return path relative to REPO_ROOT when possible, else the absolute
    string. Synthetic test paths under /tmp will fall through to the
    absolute form (a 'relative_to outside the root' ValueError otherwise)."""
    try:
        return str(path.relative_to(REPO_ROOT))
    except ValueError:
        return str(path)


def run_gate(
    taxonomy_path: Path = TAXONOMY_PATH,
    inventory_path: Path = INVENTORY_PATH,
) -> GateReport:
    """Execute all 8 invariants + return a structured report."""
    report = GateReport(
        taxonomy_path=_safe_relative(taxonomy_path),
        inventory_path=_safe_relative(inventory_path),
    )

    # ─── Load + parse both files ────────────────────────────────────
    tax = _load_yaml(taxonomy_path)
    inv = _load_yaml(inventory_path)

    # Use `or []` so a YAML `key:` (which loads as None) becomes
    # an empty list rather than crashing downstream on `for e in inv_entries`.
    tax_entries = tax.get("entries") or []
    inv_entries = inv.get("inventory") or []
    report.taxonomy_count = len(tax_entries)
    report.inventory_count = len(inv_entries)

    # ─── Invariant 1 — every taxonomy id has an inventory entry ────
    tax_ids = {e["id"] for e in tax_entries}
    inv_ids = {e["id"] for e in inv_entries}
    missing_in_inventory = tax_ids - inv_ids
    for missing_id in sorted(missing_in_inventory):
        report.violations.append(GateResult(
            severity="error",
            code="taxonomy-id-missing-inventory",
            detail=f"id={missing_id!r} present in FAULT_TAXONOMY but absent from FAULT_INJECTION_INVENTORY",
        ))

    # ─── Invariant 2 — every inventory id has a taxonomy entry ─────
    missing_in_taxonomy = inv_ids - tax_ids
    for missing_id in sorted(missing_in_taxonomy):
        report.violations.append(GateResult(
            severity="error",
            code="inventory-id-missing-taxonomy",
            detail=f"id={missing_id!r} present in FAULT_INJECTION_INVENTORY but absent from FAULT_TAXONOMY",
        ))

    # ─── Invariant 3 — count parity ────────────────────────────────
    if report.taxonomy_count != report.inventory_count:
        report.violations.append(GateResult(
            severity="error",
            code="count-parity",
            detail=(
                f"taxonomy entries ({report.taxonomy_count}) != inventory entries "
                f"({report.inventory_count})"
            ),
        ))

    # ─── Invariant 4 — statuses are in the canonical enum ──────────
    # ─── Invariant 5 — wired entries point at extant files ─────────
    # ─── Invariant 6 — pending entries have planned_backend_file ───
    # ─── Invariant 7 — deferred entries have a tracker ─────────────
    for e in inv_entries:
        ent_id = e.get("id", "<missing-id>")
        status = e.get("status")
        if status not in VALID_STATUSES:
            report.violations.append(GateResult(
                severity="error",
                code="invalid-status",
                detail=f"id={ent_id!r} status={status!r} not in {sorted(VALID_STATUSES)}",
            ))
            continue  # downstream invariants can't run on this entry
        if status == "wired":
            report.wired_count += 1
            backend_file = e.get("backend_file")
            if not backend_file:
                report.violations.append(GateResult(
                    severity="error",
                    code="wired-no-backend-file",
                    detail=f"id={ent_id!r} status=wired but backend_file is null/missing",
                ))
            elif not _file_exists(backend_file):
                report.violations.append(GateResult(
                    severity="error",
                    code="wired-backend-file-missing",
                    detail=(
                        f"id={ent_id!r} status=wired backend_file={backend_file!r} "
                        f"does not exist on disk"
                    ),
                ))
        elif status == "pending":
            report.pending_count += 1
            planned = e.get("planned_backend_file")
            if planned is None and ent_id not in PYDANTIC_ONLY_IDS:
                report.violations.append(GateResult(
                    severity="error",
                    code="pending-no-planned-file",
                    detail=(
                        f"id={ent_id!r} status=pending planned_backend_file is null "
                        f"(must be populated unless the type is in PYDANTIC_ONLY_IDS={sorted(PYDANTIC_ONLY_IDS)})"
                    ),
                ))
            remove_by = e.get("remove_by_session")
            if not remove_by:
                report.violations.append(GateResult(
                    severity="error",
                    code="pending-no-remove-by-session",
                    detail=f"id={ent_id!r} status=pending but remove_by_session is null/missing",
                ))
        elif status == "deferred":
            report.deferred_count += 1
            if not e.get("tracker"):
                report.violations.append(GateResult(
                    severity="error",
                    code="deferred-no-tracker",
                    detail=f"id={ent_id!r} status=deferred but tracker (MOCK_DEBT id) is null/missing",
                ))

    # ─── Invariant 8 — per-category counts match master plan §2.1 ──
    cat_counts: dict[str, int] = {}
    for e in tax_entries:
        cat = e.get("category")
        cat_counts[cat] = cat_counts.get(cat, 0) + 1
    for cat, expected in sorted(EXPECTED_COUNTS.items()):
        actual = cat_counts.get(cat, 0)
        if actual != expected:
            report.violations.append(GateResult(
                severity="error",
                code="category-count-drift",
                detail=(
                    f"category={cat!r}: expected {expected} entries per FAULT_INJECTION_MASTER_PLAN §2.1, "
                    f"got {actual}"
                ),
            ))
    for cat in cat_counts:
        if cat not in EXPECTED_COUNTS:
            report.violations.append(GateResult(
                severity="error",
                code="unknown-category",
                detail=(
                    f"category={cat!r} appears in taxonomy but is not in the master "
                    f"plan §2.1 enum {sorted(EXPECTED_COUNTS)}"
                ),
            ))

    return report


def _print_report_text(report: GateReport, mode: str) -> None:
    """Render a human-readable summary on stderr."""
    print(
        f"Fault taxonomy gate — {report.inventory_path} vs {report.taxonomy_path}",
        file=sys.stderr,
    )
    print(
        f"  taxonomy entries : {report.taxonomy_count} / expected {EXPECTED_TOTAL}",
        file=sys.stderr,
    )
    print(
        f"  inventory total  : {report.inventory_count} (wired={report.wired_count} "
        f"pending={report.pending_count} deferred={report.deferred_count})",
        file=sys.stderr,
    )
    if report.errors:
        print(f"  errors           : {len(report.errors)}", file=sys.stderr)
        for v in report.errors[:20]:
            print(f"    [{v.code}] {v.detail}", file=sys.stderr)
        if len(report.errors) > 20:
            print(
                f"    ... +{len(report.errors) - 20} more (run --json for the full list)",
                file=sys.stderr,
            )
    if mode == "check" and report.errors:
        print("FAIL — drift between FAULT_TAXONOMY and FAULT_INJECTION_INVENTORY", file=sys.stderr)
    elif mode == "report" and report.errors:
        print("ADVISORY — drift detected (gate in --report mode, not blocking)", file=sys.stderr)
    else:
        print("OK — taxonomy + inventory are in sync.", file=sys.stderr)


def _print_report_json(report: GateReport) -> None:
    """Render a machine-readable manifest on stdout."""
    print(json.dumps({
        "taxonomy_path": report.taxonomy_path,
        "inventory_path": report.inventory_path,
        "counts": {
            "taxonomy_total": report.taxonomy_count,
            "inventory_total": report.inventory_count,
            "wired": report.wired_count,
            "pending": report.pending_count,
            "deferred": report.deferred_count,
        },
        "violations": [
            {"severity": v.severity, "code": v.code, "detail": v.detail}
            for v in report.violations
        ],
    }, indent=2, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true",
                      help="exit 1 on any drift (CI default)")
    mode.add_argument("--report", action="store_true",
                      help="advisory mode — always exit 0")
    mode.add_argument("--json", action="store_true",
                      help="machine-readable manifest on stdout")
    args = p.parse_args(argv)

    if not (args.check or args.report or args.json):
        args.check = True  # default to blocking

    try:
        # Pass the module-level constants explicitly so tests that
        # monkey-patch TAXONOMY_PATH / INVENTORY_PATH see the override
        # (default-arg capture would freeze the values at def time).
        report = run_gate(TAXONOMY_PATH, INVENTORY_PATH)
    except FileNotFoundError as exc:
        print(f"FAIL — {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # allow-silent-except: prints FAIL to stderr + returns exit code 2 (fail-loud)
        print(f"FAIL — {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        _print_report_json(report)
        return 1 if report.errors else 0

    mode_name = "check" if args.check else "report"
    _print_report_text(report, mode_name)
    if mode_name == "check" and report.errors:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
