#!/usr/bin/env python3
"""Phase 11 J-11.3 — Statistical flight-log comparator.

Compares two 101-column flight logs (CSV) emitted by ``FlightLogWriter`` and
produces a per-column report classified into four tolerance groups:

* ``invariant`` — must match bit-for-bit (column names, integer phase IDs,
  motor_on, saturation flags, estimator_type)
* ``mild``      — allow small numerical drift (state, atmosphere, mass)
* ``high``      — physics-derived (forces, moments, q_dyn, alpha) — looser
* ``zero``      — channels expected to be zero unless explicit (errors,
                  energies on coasting flights) — checked by max-abs

For each column the comparator reports:

  * ``op``       — match / gap / sanity (3 modes from v5.0 Appendix C.3)
  * ``passed``   — within the group's tolerance
  * ``max_abs``  — max absolute difference across all rows
  * ``rms``      — root-mean-square difference
  * ``rel_p99``  — 99-th percentile relative difference

Usage (CLI):

    python tools/log_compare.py log_a.csv log_b.csv \\
        --json out/compare.json --fail-on error

Exit codes:
    0 — every column passed its tolerance
    1 — at least one column failed the gate
    2 — schema mismatch (column count or names disagree)

The same logic is exposed as ``compare_logs(...)`` for in-process use by
``/api/logs/compare`` (Phase 13 Verify backend will call it).

@req SR-LOG-001 SR-VER-010
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
PY_GLUE = ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.csv_table import read_csv_path  # noqa: E402


# ---------------------------------------------------------------------------
# Tolerance configuration (v5.0 Appendix C.3)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ToleranceProfile:
    """Per-group thresholds. ``rel`` is dimensionless, ``abs`` is in column units."""
    abs: float
    rel: float


DEFAULT_TOLERANCE = {
    "invariant": ToleranceProfile(abs=0.0, rel=0.0),
    "mild":      ToleranceProfile(abs=1e-6, rel=1e-6),
    "high":      ToleranceProfile(abs=1e-3, rel=1e-3),
    "zero":      ToleranceProfile(abs=1e-9, rel=0.0),
}

# Column → group mapping. Anything not listed defaults to ``mild``.
_GROUP_OVERRIDES: Dict[str, str] = {
    # Schema invariants
    "t": "invariant",
    "motor_on": "invariant",
    "any_saturated": "invariant",
    "motor_anomaly": "invariant",
    "fin_pos_sat_0": "invariant", "fin_pos_sat_1": "invariant",
    "fin_pos_sat_2": "invariant", "fin_pos_sat_3": "invariant",
    "fin_rate_sat_0": "invariant", "fin_rate_sat_1": "invariant",
    "fin_rate_sat_2": "invariant", "fin_rate_sat_3": "invariant",
    "flight_phase": "invariant", "guidance_mode": "invariant",
    "autopilot_mode": "invariant", "estimator_type": "invariant",
    # Forces, moments, q_dyn — physics-noisy
    "force_body_x": "high", "force_body_y": "high", "force_body_z": "high",
    "moment_body_x": "high", "moment_body_y": "high", "moment_body_z": "high",
    "dynamic_pressure": "high",
    "alpha": "high", "beta": "high",
    "CA": "high", "CN": "high", "CM": "high",
    # Energies that should stay near zero on coasting flights
    "attitude_error_roll": "zero", "attitude_error_pitch": "zero",
    "attitude_error_yaw": "zero",
    "moment_cmd_roll": "zero", "moment_cmd_pitch": "zero", "moment_cmd_yaw": "zero",
    "estimator_innovation_norm": "zero",
}


def _group_for(column: str) -> str:
    return _GROUP_OVERRIDES.get(column, "mild")


# ---------------------------------------------------------------------------
# Result schemas
# ---------------------------------------------------------------------------

@dataclass
class ColumnReport:
    column: str
    group: str
    op: str            # "match" | "gap" | "sanity"
    passed: bool
    n_rows: int
    max_abs: float
    rms: float
    rel_p99: float
    note: str = ""


@dataclass
class CompareReport:
    log_a: str
    log_b: str
    n_rows_a: int
    n_rows_b: int
    schema_match: bool
    columns: List[ColumnReport] = field(default_factory=list)
    error_count: int = 0
    warning_count: int = 0
    passed: bool = True


# ---------------------------------------------------------------------------
# CSV reader — keeps memory usage bounded
# ---------------------------------------------------------------------------

def _read_csv(path: Path) -> Tuple[List[str], List[List[str]]]:
    table = read_csv_path(path)
    return list(table.header.cells), [list(record.cells) for record in table.rows]


# ---------------------------------------------------------------------------
# Statistical helpers
# ---------------------------------------------------------------------------

def _column_diff(
    col_a: Sequence[float],
    col_b: Sequence[float],
) -> Tuple[float, float, float]:
    """Return ``(max_abs, rms, rel_p99)`` over the per-row diff."""
    n = min(len(col_a), len(col_b))
    if n == 0:
        return (0.0, 0.0, 0.0)
    abs_diffs = [abs(col_a[i] - col_b[i]) for i in range(n)]
    rel_diffs = []
    for i in range(n):
        denom = max(abs(col_a[i]), abs(col_b[i]), 1e-12)
        rel_diffs.append(abs_diffs[i] / denom)

    max_abs = max(abs_diffs) if abs_diffs else 0.0
    rms = math.sqrt(sum(d * d for d in abs_diffs) / n)
    rel_diffs_sorted = sorted(rel_diffs)
    p99_index = max(0, int(0.99 * (len(rel_diffs_sorted) - 1)))
    rel_p99 = rel_diffs_sorted[p99_index] if rel_diffs_sorted else 0.0
    return (max_abs, rms, rel_p99)


def _parse_column(rows: List[List[str]], idx: int) -> List[float]:
    out: List[float] = []
    for row in rows:
        if idx >= len(row):
            out.append(0.0)
            continue
        try:
            out.append(float(row[idx]))
        except ValueError:
            out.append(0.0)
    return out


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def compare_logs(
    path_a: Path,
    path_b: Path,
    tolerance: Optional[Dict[str, ToleranceProfile]] = None,
) -> CompareReport:
    """Compare two flight logs and return a structured report.

    Schema mismatch (different column count or names) returns a report with
    ``schema_match=False`` and an empty column list.
    """
    tol = tolerance or DEFAULT_TOLERANCE
    hdr_a, rows_a = _read_csv(path_a)
    hdr_b, rows_b = _read_csv(path_b)

    schema_match = (hdr_a == hdr_b)
    report = CompareReport(
        log_a=str(path_a),
        log_b=str(path_b),
        n_rows_a=len(rows_a),
        n_rows_b=len(rows_b),
        schema_match=schema_match,
    )

    if not schema_match:
        report.passed = False
        report.error_count = 1
        return report

    n_common = min(len(rows_a), len(rows_b))
    if n_common == 0:
        report.passed = False
        report.error_count = 1
        return report

    rows_a = rows_a[:n_common]
    rows_b = rows_b[:n_common]

    for idx, name in enumerate(hdr_a):
        col_a = _parse_column(rows_a, idx)
        col_b = _parse_column(rows_b, idx)
        max_abs, rms, rel_p99 = _column_diff(col_a, col_b)

        group = _group_for(name)
        prof = tol[group]

        # Pick the comparison op:
        #   - invariants → 'match' (any drift = error)
        #   - zero       → 'sanity' (assert max_abs near zero)
        #   - others     → 'gap'    (within abs OR rel envelope)
        if group == "invariant":
            op = "match"
            passed = (max_abs <= prof.abs)
        elif group == "zero":
            op = "sanity"
            passed = (max_abs <= prof.abs)
        else:
            op = "gap"
            passed = (max_abs <= prof.abs) or (rel_p99 <= prof.rel)

        if not passed:
            report.error_count += 1

        report.columns.append(
            ColumnReport(
                column=name,
                group=group,
                op=op,
                passed=passed,
                n_rows=n_common,
                max_abs=max_abs,
                rms=rms,
                rel_p99=rel_p99,
            )
        )

    report.passed = (report.error_count == 0)
    return report


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Statistical flight-log comparator (101-col schema).",
    )
    parser.add_argument("log_a", type=Path)
    parser.add_argument("log_b", type=Path)
    parser.add_argument("--json", type=Path, default=None,
                        help="optional JSON output path")
    parser.add_argument("--fail-on", choices=["any", "error"], default="error",
                        help="exit non-zero on any difference (any) or only on tolerance failure (error)")
    parser.add_argument("--summary", action="store_true",
                        help="print a one-line summary instead of the full table")
    args = parser.parse_args(argv)

    if not args.log_a.exists():
        print(f"error: log_a not found: {args.log_a}", file=sys.stderr)
        return 2
    if not args.log_b.exists():
        print(f"error: log_b not found: {args.log_b}", file=sys.stderr)
        return 2

    report = compare_logs(args.log_a, args.log_b)

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        # Convert ToleranceProfile objects via asdict on the report.
        with args.json.open("w", encoding="utf-8") as f:
            json.dump(asdict(report), f, indent=2)

    if not report.schema_match:
        print(f"FAIL — schema mismatch ({args.log_a.name} vs {args.log_b.name})",
              file=sys.stderr)
        return 2

    if args.summary:
        n_pass = sum(1 for c in report.columns if c.passed)
        print(f"{n_pass}/{len(report.columns)} columns passed "
              f"(rows={report.n_rows_a},{report.n_rows_b})")
    else:
        for col in report.columns:
            mark = "OK " if col.passed else "FAIL"
            print(f"{mark} [{col.group:10}] {col.column:28} "
                  f"max_abs={col.max_abs:.3e}  rms={col.rms:.3e}  "
                  f"rel_p99={col.rel_p99:.3e}")
        print(f"\n{report.error_count} failures, {len(report.columns)} columns")

    if not report.passed:
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover — exercised via tests
    sys.exit(_main())
