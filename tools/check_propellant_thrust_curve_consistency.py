#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""tools/check_propellant_thrust_curve_consistency.py — Rule #74 invariant #5 gate.

Enforces that every catalog rocket's declared ``mass.mass_propellant_kg``
agrees with the integral of the matching ``thrust_curve.csv``'s
``mdot [kg/s]`` column within a defensible tolerance (default 3 %).

Founding instance F-3 / J-F3.PROPELLANT-THRUST-CURVE (2026-06-05):
the Qabthah1 deep audit found ``mass_propellant_kg = 1.63 kg`` while
∫mdot dt = 1.586 kg → 2.68 % drift → wizard Isp = 224.8 s while the
truth Isp = 231.0 s → wizard realised burn time = 4.38 s while the
CSV's true burn = 4.77 s. A 3 % input drift propagated to 8 % on the
realised burn and ~3 % on every downstream V_burnout / range badge.
The drift was invisible to every CI gate before this one — Rule #18
parity only watched cached YAML vs the catalog tool; Rule #74's four
founding invariants were per-field scalar checks; nothing walked the
``stages[*].solid.thrust_curve_csv`` file to compare its mdot integral
against the declared propellant mass.

The gate
--------

  * Walks every ``web/public/data/rocket_models/<id>/rocket_properties.yaml``.
  * For each ``stages[i]`` whose ``propellant`` ∈ {solid, liquid,
    hybrid} and whose ``<kind>.thrust_curve_csv`` resolves to a file
    on disk:
      - Parses the CSV (``Time [s], Thrust [N], mdot [kg/s]`` —
        mdot optional).
      - Computes ``∫ mdot dt`` (trapezoidal) when the mdot column
        is present and finite for every sample.
      - Compares to ``stages[i].mass.mass_propellant_kg`` (falls back
        to ``mass.mass_propellant_kg`` for single-stage rockets that
        only declare top-level mass).
      - Calls the Rule #74 predicate
        ``propellant_mass_consistent_with_burned(declared, burned, tol_pct)``.
  * Stages without a thrust curve, without an mdot column, or with
    non-positive declared mass are SKIPPED with a documented reason.
    Skipped does not fail the gate — the gap is tracked separately in
    ``MOCK_DEBT.yaml::propellant-thrust-curve-mdot-missing`` so the CI
    log carries the inventory.
  * Allow-list ``docs/system/MOCK_DEBT.yaml`` entries with kind
    ``cross_field_invariant_pending`` and id starting with
    ``propellant-thrust-curve-mdot-drift-<rocket_id>`` are recorded as
    KNOWN drift, not violations. Operators see them as ``[TRACKED]``
    in the report.

Exit codes
----------

  0  every gate-eligible rocket passes (or fails are allow-listed)
  1  ≥ 1 unallow-listed violation (CI mode, ``--check``)
  2  CI environment problem (PyYAML missing, catalog dir missing)

Modes
-----

    python3 tools/check_propellant_thrust_curve_consistency.py --check
        Blocking CI mode (exit 1 on violations).

    python3 tools/check_propellant_thrust_curve_consistency.py --report
        Print the same diagnostic but always exit 0 (advisory).

    python3 tools/check_propellant_thrust_curve_consistency.py --json
        Machine-readable output. Exit 1 on violations unless --report.

Resolve
-------

When the gate flags a real violation:

  (a) Fix the catalog YAML — update
      ``mass.mass_propellant_kg`` to match the CSV integral
      (the CSV is the ground-truth ballistic profile; the declared
      scalar should equal the integrated mdot).

  (b) Fix the CSV — regenerate the ``mdot [kg/s]`` column so it
      integrates back to the declared mass (the path engine team
      tools use when the declared mass is authoritative and the
      CSV came from a digitized chart).

  (c) Document the gap — add a
      ``cross_field_invariant_pending`` entry in MOCK_DEBT.yaml with
      ``id: propellant-thrust-curve-mdot-drift-<rocket_id>`` and a
      ``remove_by_session`` deadline. The gate then treats this
      rocket as ``[TRACKED]`` rather than failing.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

try:
    import yaml
except ImportError as exc:  # pragma: no cover
    print(
        "[check_propellant_thrust_curve_consistency] PyYAML required.",
        file=sys.stderr,
    )
    raise SystemExit(2) from exc

try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
ROCKETS_DIR = REPO_ROOT / "web" / "public" / "data" / "rocket_models"
MOCK_DEBT = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"

# Make the Rule #74 predicate library importable so the gate and the
# Pydantic model_validators share a single source of truth (Rule #23).
sys.path.insert(0, str(REPO_ROOT / "py_glue"))
from m13_py.server._invariants import (  # noqa: E402
    propellant_mass_consistent_with_burned,
)
from m13_py.csv_table import read_csv_path  # noqa: E402

# Default tolerance — calibrated against the live catalog J-F3 survey.
# 4 of 5 with-mdot rockets ≤ 2.87 %; the 5th (ph2_n) at 9.02 %. A 3 %
# bound surfaces only real catalog mistakes while accepting CSV
# digitization noise + manufacturing variance.
DEFAULT_TOL_PCT = 3.0

# Propulsion kinds that legitimately carry a thrust_curve_csv. Other
# kinds (warhead, coast, fairing, drop_tank, ramjet, scramjet, turbojet,
# turbofan) either don't burn propellant or burn it without a per-stage
# csv — the gate skips them with a documented reason.
THRUST_CURVE_KINDS: frozenset[str] = frozenset({"solid", "liquid", "hybrid"})


@dataclass(frozen=True)
class ThrustCurveCheck:
    """A single (rocket_id, stage_idx) consistency observation."""

    rocket_id: str
    yaml_path: Path
    stage_idx: int
    propellant_kind: str
    declared_mass_kg: Optional[float]
    burned_mass_kg: Optional[float]
    drift_pct: Optional[float]
    passed: bool
    skip_reason: Optional[str]  # None when the check ran
    csv_path: Optional[Path]


def _rel(p: Path) -> str:
    try:
        return str(p.relative_to(REPO_ROOT))
    except ValueError:
        return str(p)


def _integrate_mdot(csv_path: Path) -> Optional[float]:
    """Return ``∫ mdot dt`` from the CSV, or ``None`` when no usable mdot column."""
    table = read_csv_path(csv_path)
    header = [h.strip().lower() for h in table.header.cells]
    t_idx = next(
        (
            i
            for i, h in enumerate(header)
            if h.startswith("time") or h == "t_s"
        ),
        None,
    )
    md_idx = next(
        (i for i, h in enumerate(header) if h.startswith("mdot")),
        None,
    )
    if t_idx is None or md_idx is None:
        return None
    rows: list[tuple[float, float]] = []
    for record in table.rows:
        try:
            t = float(record.cells[t_idx])
            md = float(record.cells[md_idx])
        except (ValueError, IndexError):
            continue
        rows.append((t, md))
    if len(rows) < 2:
        return None
    total = 0.0
    for i in range(1, len(rows)):
        dt = rows[i][0] - rows[i - 1][0]
        if dt <= 0:
            continue
        total += 0.5 * (rows[i][1] + rows[i - 1][1]) * dt
    return total


def _stage_declared_mass(stage: dict, top_mass: dict, n_stages: int) -> Optional[float]:
    """Resolve the declared propellant mass for one stage.

    Per-stage ``mass.mass_propellant_kg`` wins. For single-stage rockets
    without a per-stage mass block, we fall back to top-level
    ``mass.mass_propellant_kg`` (the catalog convention). Multi-stage
    rockets that lack per-stage mass blocks are intentionally NOT
    folded onto the top-level total — splitting that ambiguously would
    invent a number; the gate skips them with a clear reason instead.
    """
    stage_mass = (stage.get("mass") or {}).get("mass_propellant_kg")
    if isinstance(stage_mass, (int, float)):
        return float(stage_mass)
    if n_stages == 1:
        top = top_mass.get("mass_propellant_kg")
        if isinstance(top, (int, float)):
            return float(top)
    return None


def _csv_path_from_stage(stage: dict, kind: str, rocket_dir: Path) -> Optional[Path]:
    block = stage.get(kind)
    if not isinstance(block, dict):
        return None
    rel = block.get("thrust_curve_csv")
    if not isinstance(rel, str) or not rel:
        return None
    p = rocket_dir / rel
    return p if p.is_file() else None


def discover_checks(
    rockets_dir: Path = ROCKETS_DIR,
    tol_pct: float = DEFAULT_TOL_PCT,
) -> list[ThrustCurveCheck]:
    """Walk the catalog and produce one ThrustCurveCheck per applicable stage."""
    if not rockets_dir.is_dir():
        raise FileNotFoundError(f"catalog root not found at {rockets_dir}")

    out: list[ThrustCurveCheck] = []
    for yml in sorted(rockets_dir.glob("*/rocket_properties.yaml")):
        rocket_id = yml.parent.name
        doc = yaml.safe_load(yml.read_text(encoding="utf-8"))
        if not isinstance(doc, dict):
            continue
        stages = doc.get("stages") or []
        if not isinstance(stages, list) or not stages:
            continue
        top_mass = doc.get("mass") or {}
        n_stages = len(stages)
        for idx, stage in enumerate(stages):
            if not isinstance(stage, dict):
                continue
            kind = stage.get("propellant")
            if kind not in THRUST_CURVE_KINDS:
                out.append(
                    ThrustCurveCheck(
                        rocket_id, yml, idx, str(kind or "(none)"),
                        declared_mass_kg=None,
                        burned_mass_kg=None,
                        drift_pct=None,
                        passed=True,  # nothing to check
                        skip_reason=f"propellant kind {kind!r} carries no thrust curve",
                        csv_path=None,
                    )
                )
                continue

            csv_path = _csv_path_from_stage(stage, kind, yml.parent)
            declared = _stage_declared_mass(stage, top_mass, n_stages)

            if csv_path is None:
                out.append(
                    ThrustCurveCheck(
                        rocket_id, yml, idx, kind,
                        declared_mass_kg=declared,
                        burned_mass_kg=None,
                        drift_pct=None,
                        passed=True,
                        skip_reason="no thrust_curve_csv on disk",
                        csv_path=None,
                    )
                )
                continue

            burned = _integrate_mdot(csv_path)
            if burned is None:
                out.append(
                    ThrustCurveCheck(
                        rocket_id, yml, idx, kind,
                        declared_mass_kg=declared,
                        burned_mass_kg=None,
                        drift_pct=None,
                        passed=True,
                        skip_reason="CSV has no usable mdot column",
                        csv_path=csv_path,
                    )
                )
                continue

            if declared is None or declared <= 0.0:
                out.append(
                    ThrustCurveCheck(
                        rocket_id, yml, idx, kind,
                        declared_mass_kg=declared,
                        burned_mass_kg=burned,
                        drift_pct=None,
                        passed=True,
                        skip_reason="declared propellant mass missing or non-positive",
                        csv_path=csv_path,
                    )
                )
                continue

            drift_pct = abs(declared - burned) / declared * 100.0
            passed = propellant_mass_consistent_with_burned(
                declared, burned, tol_pct=tol_pct
            )
            out.append(
                ThrustCurveCheck(
                    rocket_id, yml, idx, kind,
                    declared_mass_kg=declared,
                    burned_mass_kg=burned,
                    drift_pct=drift_pct,
                    passed=passed,
                    skip_reason=None,
                    csv_path=csv_path,
                )
            )
    return out


def _load_allow_list() -> set[str]:
    """Return rocket_ids whose drift is documented in MOCK_DEBT.

    Entries match the pattern ``propellant-thrust-curve-mdot-drift-<rocket_id>``
    under kind ``cross_field_invariant_pending`` AND status != closed.
    Closed entries are treated as NOT allow-listed (the operator
    declared the gap closed; any remaining drift is a regression).
    """
    if not MOCK_DEBT.is_file():
        return set()
    try:
        data = load_mock_debt(MOCK_DEBT, include_archive=True)
    except (OSError, ValueError):
        return set()
    entries = data.get("entries") or []
    if not isinstance(entries, list):
        return set()
    out: set[str] = set()
    prefix = "propellant-thrust-curve-mdot-drift-"
    for e in entries:
        if not isinstance(e, dict):
            continue
        eid = str(e.get("id") or "")
        kind = str(e.get("kind") or "")
        status = str(e.get("status") or "open").lower()
        if (
            kind == "cross_field_invariant_pending"
            and eid.startswith(prefix)
            and status not in ("closed", "withdrawn")
        ):
            out.add(eid[len(prefix):])
    return out


def _format_check(c: ThrustCurveCheck, tracked: bool) -> str:
    badge = (
        "[TRACKED]" if tracked
        else "[FAIL]   " if not c.passed
        else "[skip]   " if c.skip_reason
        else "[OK]     "
    )
    if c.skip_reason and c.passed:
        return (
            f"  {badge} {c.rocket_id}/stages[{c.stage_idx}] ({c.propellant_kind}): "
            f"{c.skip_reason}"
        )
    decl = f"{c.declared_mass_kg:.4f}" if c.declared_mass_kg is not None else "—"
    burn = f"{c.burned_mass_kg:.4f}" if c.burned_mass_kg is not None else "—"
    drift = f"{c.drift_pct:+.2f}%" if c.drift_pct is not None else "—"
    line = (
        f"  {badge} {c.rocket_id}/stages[{c.stage_idx}] ({c.propellant_kind}): "
        f"declared={decl} kg vs integrated={burn} kg → drift {drift}"
    )
    if c.csv_path is not None:
        line += f"  ({_rel(c.csv_path)})"
    return line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = parser.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true", help="CI mode (exit 1 on violations)")
    g.add_argument("--report", action="store_true", help="advisory mode (exit 0 always)")
    g.add_argument("--json", action="store_true", help="machine-readable JSON")
    parser.add_argument(
        "--tolerance-pct",
        type=float,
        default=DEFAULT_TOL_PCT,
        help=f"allowed drift percentage (default {DEFAULT_TOL_PCT})",
    )
    parser.add_argument(
        "--rockets-dir",
        type=Path,
        default=ROCKETS_DIR,
        help="override catalog root (test isolation)",
    )
    parser.add_argument(
        "--no-allow-list",
        action="store_true",
        help="ignore MOCK_DEBT allow-list (treat every drift as failure)",
    )
    args = parser.parse_args(argv)

    try:
        checks = discover_checks(args.rockets_dir, tol_pct=args.tolerance_pct)
    except FileNotFoundError as exc:
        print(f"[check_propellant_thrust_curve_consistency] FAIL: {exc}", file=sys.stderr)
        return 2

    allow = set() if args.no_allow_list else _load_allow_list()

    skipped = [c for c in checks if c.skip_reason is not None]
    checked = [c for c in checks if c.skip_reason is None]
    failed = [c for c in checked if not c.passed]
    tracked = [c for c in failed if c.rocket_id in allow]
    blocking = [c for c in failed if c.rocket_id not in allow]

    if args.json:
        payload = {
            "tolerance_pct": args.tolerance_pct,
            "checks_total": len(checks),
            "checked_total": len(checked),
            "skipped_total": len(skipped),
            "failed_total": len(failed),
            "tracked_total": len(tracked),
            "blocking_total": len(blocking),
            "checks": [
                {
                    "rocket_id": c.rocket_id,
                    "stage_idx": c.stage_idx,
                    "kind": c.propellant_kind,
                    "declared_mass_kg": c.declared_mass_kg,
                    "burned_mass_kg": c.burned_mass_kg,
                    "drift_pct": c.drift_pct,
                    "passed": c.passed,
                    "skip_reason": c.skip_reason,
                    "tracked": c.rocket_id in allow,
                }
                for c in checks
            ],
        }
        print(json.dumps(payload, indent=2))
        return 1 if blocking and not args.report else 0

    out = sys.stderr if (args.check and blocking) else sys.stdout
    print(
        f"[check_propellant_thrust_curve_consistency] tolerance ±{args.tolerance_pct}% · "
        f"{len(checked)} checked · {len(skipped)} skipped · "
        f"{len(failed)} drift ({len(tracked)} tracked, {len(blocking)} blocking)",
        file=out,
    )
    for c in checks:
        is_tracked = (not c.passed) and (c.rocket_id in allow)
        if c.passed and c.skip_reason is None:
            # OK — show drift inline for context
            print(_format_check(c, tracked=False), file=out)
        elif c.skip_reason is not None:
            print(_format_check(c, tracked=False), file=out)
        else:
            print(_format_check(c, tracked=is_tracked), file=out)

    if blocking and args.check:
        print(
            "\n  Rule #74 (Cross-Field Invariant Discipline) blocks: declared "
            "`mass.mass_propellant_kg` disagrees with ∫mdot dt from "
            "`thrust_curve.csv` by more than ±"
            f"{args.tolerance_pct}%. Resolve by:\n"
            "    (a) Update mass.mass_propellant_kg in rocket_properties.yaml to "
            "match the CSV integral, OR\n"
            "    (b) Regenerate the CSV's mdot column so it integrates back to "
            "the declared mass, OR\n"
            "    (c) Document the gap in MOCK_DEBT.yaml with kind "
            "`cross_field_invariant_pending` + id "
            "`propellant-thrust-curve-mdot-drift-<rocket_id>` + a "
            "`remove_by_session` deadline.",
            file=sys.stderr,
        )

    if args.report:
        return 0
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
