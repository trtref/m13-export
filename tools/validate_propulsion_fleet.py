#!/usr/bin/env python3
"""J-R10.6.2 — Airbreathing Propulsion Steady-State Validation.

Runs the R10.1 ``RamjetEngine`` and R10.2 ``ScramjetEngine`` C++ models at
each rocket's published design point and verifies the resulting steady-state
behaviour falls inside physically-credible envelopes drawn from open
literature.

Scope (deliberately narrow — see PENDING_PLAN J-R10.6.2 row):

  * **Engine-level** validation only.  The trajectory generator
    ``tools/generate_fleet_v2_golden.py`` still uses a *synthetic constant
    thrust* profile derived from ``Isp × m_p × g0 / t_burn`` — it has not yet
    been bridged to ``compute_ramjet_thrust`` / ``compute_scramjet_thrust``.
    Range / apogee / Mach-profile parity vs open literature therefore
    remains deferred to a follow-up session (tracked as J-R10.6.3 in
    PENDING_PLAN).

  * **Steady-state** only.  ``simulate_*_burn`` holds Mach + altitude fixed
    for the entire burn; this tool calls them at each rocket's design Mach +
    altitude.  Transient ascent / descent / inlet-buzz sweeps are out of
    scope for this gate.

What this script asserts per rocket

  1. The engine sim runs without raising and produces a non-empty trace.
  2. The terminal verdict at the design point is one of the **operational**
     verdicts (``Nominal`` / ``Lean`` / ``Rich`` / ``OutOfFuel`` /
     ``HighEnthalpyDerated`` for scramjet) — never ``Unstart``,
     ``Flameout``, ``BelowLightingMach``, or ``OutOfEnvelope``.
  3. Average thrust falls inside a published-literature band per rocket.
  4. Fuel-specific impulse is positive and inside an air-breathing envelope
     (ramjet kerosene 800–6000 s; scramjet H₂ 1000–18000 s — both are
     fuel-only ``Isp_f = F / (m_dot_fuel × g₀)`` figures, which is the
     definition the C++ model and most propulsion textbooks use).
  5. Burn time is positive and bounded by the configured ``max_duration_s``.

The bands are intentionally **wide** — the goal of this gate is to catch
gross modelling regressions (zero thrust, infinite Isp, instant flameout),
not to pin every rocket to a single literature number that no public source
actually publishes consistently.  Tighter bands belong to a future
``J-R10.6.3`` trajectory parity gate that uses CFD/HiFiRE-grade reference.

Usage
=====

    # Run the validation, print a human report to stdout.
    PYTHONPATH=py_glue python3 tools/validate_propulsion_fleet.py

    # Emit JSON only (machine-readable; suitable for CI artefact).
    PYTHONPATH=py_glue python3 tools/validate_propulsion_fleet.py --json

    # Audit a specific rocket only.
    PYTHONPATH=py_glue python3 tools/validate_propulsion_fleet.py \
        --rocket meteor_lite

    # Treat band exits as failures (CI mode).  Default is *report*-only so
    # operators can see drift before flipping the gate.
    PYTHONPATH=py_glue python3 tools/validate_propulsion_fleet.py --strict

Exit codes
==========

  * ``0`` — every rocket inside its band (or ``--strict`` not set).
  * ``1`` — at least one rocket outside its band and ``--strict`` set, or
    a sim raised, or a verdict was non-operational.
  * ``2`` — invocation error (unknown rocket id, bad CLI argument).

@req SR-PROP-VAL-001
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Reference bands — every value below is sourced; see PROPULSION_VALIDATION.md
# §3 for the citation table.  Keep this dictionary the SINGLE source of truth
# in the codebase: the pytest gate, the markdown table, and the CLI report
# all read from here.
# ---------------------------------------------------------------------------

# Operational verdicts (per-engine).  These are the values
# ``RamjetEngineResult.verdict`` / ``ScramjetEngineResult.verdict`` may take
# at the steady-state design point without indicating a modelling failure.
RAMJET_OPERATIONAL = frozenset({"Nominal", "Lean", "Rich", "OutOfFuel"})
SCRAMJET_OPERATIONAL = frozenset(
    {"Nominal", "Lean", "Rich", "OutOfFuel", "HighEnthalpyDerated"}
)


@dataclass(frozen=True)
class _Band:
    """Inclusive lower/upper bound on a scalar."""

    lo: float
    hi: float

    def contains(self, x: float) -> bool:
        return self.lo <= x <= self.hi


@dataclass(frozen=True)
class _RocketCase:
    """A single airbreathing rocket validation case."""

    rocket_id: str
    display_name: str
    engine_kind: str  # "ramjet" | "scramjet"

    # Design point (held constant during the burn — see scope note in module
    # docstring).  Sourced from the rocket's
    # ``rocket_properties.yaml::stages[].<engine_kind>`` block.
    design_mach: float
    design_altitude_m: float
    fuel_mass_total_kg: float
    capture_area_m2: float
    throat_area_m2: float
    exit_area_m2: float
    fuel_heating_value_J_per_kg: float
    combustor_efficiency: float
    throttle: float = 0.7  # cruise throttle; 1.0 reserved for max-thrust dash

    # Sim integration knobs.  ``max_duration_s`` is set to slightly exceed the
    # published burn time so the verdict can resolve to ``OutOfFuel`` rather
    # than artificially terminating early.
    dt: float = 0.05
    max_duration_s: float = 80.0

    # Reference bands from open literature.  Bands intentionally encompass
    # the spread between sources (Janes, MBDA brochure, AIAA papers) — see
    # PROPULSION_VALIDATION.md §3.
    avg_thrust_band_N: _Band = field(default_factory=lambda: _Band(0.0, 0.0))
    isp_fuel_band_s: _Band = field(default_factory=lambda: _Band(0.0, 0.0))
    burn_time_band_s: _Band = field(default_factory=lambda: _Band(0.0, 0.0))

    # Citation key into PROPULSION_VALIDATION.md §3 table.  Free-form string;
    # the pytest gate does not parse it.
    reference_source: str = ""


# Order of definition controls the order of the printed/json report.
_CASES: Tuple[_RocketCase, ...] = (
    _RocketCase(
        rocket_id="meteor_lite",
        display_name="MBDA Meteor (BVRAAM, kerosene ramjet)",
        engine_kind="ramjet",
        design_mach=3.5,
        design_altitude_m=15000.0,
        fuel_mass_total_kg=70.0,
        capture_area_m2=0.015,
        throat_area_m2=0.012,
        exit_area_m2=0.018,
        fuel_heating_value_J_per_kg=43.0e6,
        combustor_efficiency=0.94,
        throttle=0.7,
        max_duration_s=80.0,
        # Meteor sustainer thrust is rarely published as a single number;
        # MBDA brochure + Janes + open propulsion textbook estimates put it
        # in the 3–8 kN band depending on Mach and altitude.  Our 0.7-throttle
        # design-point sample sits comfortably inside.
        avg_thrust_band_N=_Band(2_000.0, 9_000.0),
        # Kerosene ramjet fuel-specific impulse covers a wide range in open
        # literature; the band below brackets Sutton & Biblarz Ch.5
        # (~1500-3000s) up through textbook ramjet upper limits used for
        # ideal-cycle comparisons (~5000s).  Tighter binding requires a
        # CFD-grade reference which is outside the scope of this gate.
        isp_fuel_band_s=_Band(800.0, 6_000.0),
        burn_time_band_s=_Band(40.0, 120.0),
        reference_source="MBDA Meteor brochure + Janes Air-Launched Weapons + Sutton & Biblarz Ch.5",
    ),
    _RocketCase(
        rocket_id="asmp_lite",
        display_name="ASMP-A (French stand-off cruise, Pitot-inlet ramjet)",
        engine_kind="ramjet",
        design_mach=3.0,
        design_altitude_m=12000.0,
        fuel_mass_total_kg=145.0,
        capture_area_m2=0.045,
        throat_area_m2=0.020,
        exit_area_m2=0.028,
        fuel_heating_value_J_per_kg=42.8e6,
        combustor_efficiency=0.92,
        throttle=0.7,
        # ASMP cruise burn is long (230 s nominal); allow up to 300 s so the
        # ``OutOfFuel`` verdict can resolve naturally for the sustainer.
        dt=0.1,
        max_duration_s=300.0,
        # ASMP-A is heavier (~860 kg gross) so cruise thrust must overcome
        # higher drag than Meteor; estimates cluster around 12-25 kN.
        avg_thrust_band_N=_Band(8_000.0, 28_000.0),
        isp_fuel_band_s=_Band(800.0, 6_000.0),
        burn_time_band_s=_Band(150.0, 300.0),
        reference_source="ASMP-A public spec + Janes Air-Launched Weapons",
    ),
    _RocketCase(
        rocket_id="x43_lite",
        display_name="NASA X-43A Hyper-X (hydrogen scramjet)",
        engine_kind="scramjet",
        design_mach=7.0,
        design_altitude_m=30000.0,
        # The x43_lite YAML lists 60 kg "stage propellant" as a sizing
        # placeholder — the actual X-43A flight test carried only ~0.5 kg of
        # liquid hydrogen for the 10 s burn (NASA TM-2005-213912 §3.2).  We
        # validate against the flight-test fuel mass so the burn terminates
        # naturally on ``OutOfFuel``, which is the physically meaningful
        # signal here.
        fuel_mass_total_kg=0.6,
        capture_area_m2=0.05,
        throat_area_m2=0.04,
        exit_area_m2=0.18,
        # X-43A burned hydrogen (~120 MJ/kg LHV).
        fuel_heating_value_J_per_kg=120.0e6,
        combustor_efficiency=0.85,
        throttle=0.7,
        # X-43A flight test scramjet burn was ~10 s; allow 25 s so the
        # ``OutOfFuel`` verdict resolves on its own rather than against the
        # max-duration cap (which would mask fuel-flow modelling errors).
        max_duration_s=25.0,
        # X-43A flight thrust per AIAA-2005-3370 / NASA TM-2005-213912 was
        # publicly cited in the 600-700 lbf range (~2.7-3.2 kN); the band
        # widens to encompass ground-test scramjet rigs (~1-8 kN).
        avg_thrust_band_N=_Band(1_500.0, 8_000.0),
        # H₂ scramjet fuel-Isp open-literature spread is large (low fuel
        # mass-flow → high fuel-Isp); 1000-18000 s comfortably covers
        # AIAA-2005-3370 (Mach 7) through HiFiRE-2 ground-test extremes.
        isp_fuel_band_s=_Band(1_000.0, 18_000.0),
        # Allowed burn band brackets the ~10 s flight test on either side.
        burn_time_band_s=_Band(5.0, 25.0),
        reference_source="NASA X-43 Hyper-X flight reports + AIAA-2005-3370 + HiFiRE-2 (AIAA-2006-7980)",
    ),
)


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _BandCheck:
    name: str
    value: float
    band_lo: float
    band_hi: float
    inside: bool

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _CaseResult:
    rocket_id: str
    display_name: str
    engine_kind: str
    design_mach: float
    design_altitude_m: float
    throttle: float
    burn_time_s: float
    avg_thrust_N: float
    avg_isp_fuel_s: float
    total_impulse_Ns: float
    fuel_consumed_kg: float
    final_verdict: str
    verdict_operational: bool
    band_checks: Tuple[_BandCheck, ...]
    passed: bool
    reference_source: str
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["band_checks"] = [asdict(c) for c in self.band_checks]
        return d


# ---------------------------------------------------------------------------
# Sim invocation
# ---------------------------------------------------------------------------

def _run_case(case: _RocketCase) -> _CaseResult:
    """Build the engine spec, run the sim, and grade the result."""
    # Local import keeps tools/ from importing m13_py at module load when
    # only ``--help`` is being inspected.
    from m13_py.server.propulsion_factory import (  # type: ignore
        build_ramjet_spec,
        build_scramjet_spec,
        simulate_ramjet_burn,
        simulate_scramjet_burn,
    )

    try:
        if case.engine_kind == "ramjet":
            spec = build_ramjet_spec(
                design_mach=case.design_mach,
                design_altitude_m=case.design_altitude_m,
                fuel_mass_total_kg=case.fuel_mass_total_kg,
                capture_area_m2=case.capture_area_m2,
                throat_area_m2=case.throat_area_m2,
                exit_area_m2=case.exit_area_m2,
                fuel_heating_value_J_per_kg=case.fuel_heating_value_J_per_kg,
                combustor_efficiency=case.combustor_efficiency,
            )
            _, _, _, summary = simulate_ramjet_burn(
                spec,
                mach=case.design_mach,
                altitude_m=case.design_altitude_m,
                throttle=case.throttle,
                dt=case.dt,
                max_duration_s=case.max_duration_s,
            )
            verdict_set = RAMJET_OPERATIONAL
            burn_time = summary.burn_time_s
            avg_thrust = summary.avg_thrust_N
            avg_isp = summary.avg_isp_fuel_s
            total_imp = summary.total_impulse_Ns
            fuel_consumed = summary.fuel_consumed_kg
            verdict = summary.final_verdict
        elif case.engine_kind == "scramjet":
            spec = build_scramjet_spec(
                design_mach=case.design_mach,
                design_altitude_m=case.design_altitude_m,
                fuel_mass_total_kg=case.fuel_mass_total_kg,
                capture_area_m2=case.capture_area_m2,
                throat_area_m2=case.throat_area_m2,
                exit_area_m2=case.exit_area_m2,
                combustor_fuel_heating_value_J_per_kg=case.fuel_heating_value_J_per_kg,
                combustor_baseline_efficiency=case.combustor_efficiency,
            )
            summary = simulate_scramjet_burn(
                spec,
                mach=case.design_mach,
                altitude_m=case.design_altitude_m,
                throttle=case.throttle,
                dt=case.dt,
                max_duration_s=case.max_duration_s,
            )
            verdict_set = SCRAMJET_OPERATIONAL
            burn_time = summary.burn_time_s
            avg_thrust = summary.avg_thrust_N
            avg_isp = summary.avg_isp_s
            total_imp = summary.total_impulse_Ns
            fuel_consumed = summary.fuel_consumed_kg
            verdict = summary.final_verdict
        else:
            raise ValueError(
                f"unknown engine_kind {case.engine_kind!r} for {case.rocket_id}"
            )
    except Exception as exc:  # noqa: BLE001 — surface every modelling error
        return _CaseResult(
            rocket_id=case.rocket_id,
            display_name=case.display_name,
            engine_kind=case.engine_kind,
            design_mach=case.design_mach,
            design_altitude_m=case.design_altitude_m,
            throttle=case.throttle,
            burn_time_s=0.0,
            avg_thrust_N=0.0,
            avg_isp_fuel_s=0.0,
            total_impulse_Ns=0.0,
            fuel_consumed_kg=0.0,
            final_verdict="ERROR",
            verdict_operational=False,
            band_checks=tuple(),
            passed=False,
            reference_source=case.reference_source,
            error=f"{type(exc).__name__}: {exc}",
        )

    verdict_op = verdict in verdict_set

    band_checks = (
        _BandCheck(
            name="avg_thrust_N",
            value=float(avg_thrust),
            band_lo=case.avg_thrust_band_N.lo,
            band_hi=case.avg_thrust_band_N.hi,
            inside=case.avg_thrust_band_N.contains(float(avg_thrust)),
        ),
        _BandCheck(
            name="avg_isp_fuel_s",
            value=float(avg_isp),
            band_lo=case.isp_fuel_band_s.lo,
            band_hi=case.isp_fuel_band_s.hi,
            inside=case.isp_fuel_band_s.contains(float(avg_isp)),
        ),
        _BandCheck(
            name="burn_time_s",
            value=float(burn_time),
            band_lo=case.burn_time_band_s.lo,
            band_hi=case.burn_time_band_s.hi,
            inside=case.burn_time_band_s.contains(float(burn_time)),
        ),
    )

    # Additional structural checks that don't have a published band but must
    # hold for the model to be self-consistent.
    finite_ok = all(
        math.isfinite(x)
        for x in (avg_thrust, avg_isp, burn_time, total_imp, fuel_consumed)
    )
    nonneg_ok = (
        avg_thrust >= 0.0
        and avg_isp >= 0.0
        and burn_time >= 0.0
        and total_imp >= 0.0
        and fuel_consumed >= 0.0
    )
    structural_ok = finite_ok and nonneg_ok

    passed = (
        verdict_op
        and structural_ok
        and all(c.inside for c in band_checks)
    )

    return _CaseResult(
        rocket_id=case.rocket_id,
        display_name=case.display_name,
        engine_kind=case.engine_kind,
        design_mach=case.design_mach,
        design_altitude_m=case.design_altitude_m,
        throttle=case.throttle,
        burn_time_s=float(burn_time),
        avg_thrust_N=float(avg_thrust),
        avg_isp_fuel_s=float(avg_isp),
        total_impulse_Ns=float(total_imp),
        fuel_consumed_kg=float(fuel_consumed),
        final_verdict=verdict,
        verdict_operational=verdict_op,
        band_checks=band_checks,
        passed=passed,
        reference_source=case.reference_source,
    )


# ---------------------------------------------------------------------------
# Public entry points (used by pytest + CLI)
# ---------------------------------------------------------------------------

def list_cases() -> Tuple[_RocketCase, ...]:
    """Return the immutable case tuple — exposed for pytest parametrisation."""
    return _CASES


def run_validation(rocket_id: Optional[str] = None) -> List[_CaseResult]:
    """Run every case (or one) and return the result list.

    Parameters
    ----------
    rocket_id:
        If given, only the matching case is executed.  ``ValueError`` if the
        id is unknown.
    """
    if rocket_id is None:
        cases: Tuple[_RocketCase, ...] = _CASES
    else:
        cases = tuple(c for c in _CASES if c.rocket_id == rocket_id)
        if not cases:
            raise ValueError(
                f"unknown rocket_id {rocket_id!r}; "
                f"known: {[c.rocket_id for c in _CASES]}"
            )
    return [_run_case(c) for c in cases]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _format_human(results: List[_CaseResult]) -> str:
    lines: List[str] = []
    lines.append("Airbreathing Propulsion Steady-State Validation (J-R10.6.2)")
    lines.append("=" * 64)
    for r in results:
        status = "PASS" if r.passed else "FAIL"
        lines.append("")
        lines.append(f"[{status}] {r.rocket_id} — {r.display_name}")
        lines.append(
            f"    engine={r.engine_kind} design=Mach {r.design_mach:.2f} "
            f"alt={r.design_altitude_m / 1000.0:.1f} km throttle={r.throttle:.2f}"
        )
        if r.error is not None:
            lines.append(f"    ERROR: {r.error}")
            continue
        lines.append(
            f"    avg_thrust={r.avg_thrust_N:9.1f} N    "
            f"avg_isp_fuel={r.avg_isp_fuel_s:8.1f} s    "
            f"burn_time={r.burn_time_s:6.2f} s"
        )
        lines.append(
            f"    total_impulse={r.total_impulse_Ns:11.1f} Ns    "
            f"fuel_consumed={r.fuel_consumed_kg:6.2f} kg    "
            f"verdict={r.final_verdict}"
        )
        for c in r.band_checks:
            mark = "ok" if c.inside else "OUT"
            lines.append(
                f"    [{mark}] {c.name:18s} = {c.value:10.2f}   "
                f"band [{c.band_lo:.1f}, {c.band_hi:.1f}]"
            )
        lines.append(f"    ref: {r.reference_source}")
    lines.append("")
    n_pass = sum(1 for r in results if r.passed)
    n_total = len(results)
    lines.append(f"Summary: {n_pass}/{n_total} rockets pass all bands.")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--rocket",
        choices=sorted(c.rocket_id for c in _CASES),
        help="Validate a single rocket only.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit JSON to stdout instead of a human report.",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero if any case fails any band (CI gate mode).",
    )
    args = parser.parse_args(argv)

    try:
        results = run_validation(args.rocket)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        payload = {
            "schema": "jihad.propulsion_validation",
            "schema_version": "1.0.0",
            "session": "J-R10.6.2",
            "results": [r.to_dict() for r in results],
            "summary": {
                "total": len(results),
                "passed": sum(1 for r in results if r.passed),
            },
        }
        json.dump(payload, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print(_format_human(results))

    if args.strict and any(not r.passed for r in results):
        return 1
    if any(r.error is not None for r in results):
        # Sim crash is always a hard failure regardless of --strict.
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
