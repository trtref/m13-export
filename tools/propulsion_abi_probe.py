#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-PROP.0.1 — Propulsion ABI probe (verify-first, Rule #38).

Documents the CURRENT propulsion integration boundary BEFORE the
PROPULSION_ENGINE_MODELING_PLAN.md refactor, so the foundation work can be
proven bit-exact against a frozen anchor.

It establishes three facts:

  1. LIVE-SOURCE ABI — ``Simulator`` owns an ``IPropulsionSource`` and calls
     ``evaluate(PropulsionInputs)``.  A static ``PropulsionModel`` remains a
     bit-exact implementation of that interface for legacy vehicle curves.

  2. STAGING AUTHORITY BOUNDARY — the retired parallel
     ``MultiStageOrchestrator`` source, binding, and build entries remain
     absent. Runtime staging mass and signed GNC separation conditions are
     owned by ``MassPropertiesModel``.

  3. THRUST BASELINE — samples ``PropulsionModel.get_thrust`` on a fixed
     (t, ambient_pressure) grid and freezes the result as a JSON anchor.
     After Phase A.2 (``PropulsionModel`` implements ``IPropulsionSource``)
     and Phase B (Simulator calls ``evaluate``), re-running this probe with
     ``--check`` must reproduce the anchor bit-for-bit (Rule #20).

Usage:
    PYTHONPATH=py_glue python3 tools/propulsion_abi_probe.py            # report + write anchor if missing
    PYTHONPATH=py_glue python3 tools/propulsion_abi_probe.py --check    # fail if anchor drifts (CI / regression)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANCHOR = ROOT / "core_cpp" / "tests" / "baselines" / "propulsion_abi" / "static_curve_baseline.json"

# Files that must not reintroduce the retired parallel staging authority.
STAGING_AUTHORITY_FILES = [
    ROOT / "core_cpp" / "CMakeLists.txt",
    ROOT / "core_cpp" / "tests" / "CMakeLists.txt",
    ROOT / "py_glue" / "bindings" / "jihad_py_module.cpp",
]
RETIRED_ORCHESTRATOR_PATHS = [
    ROOT / "core_cpp" / "include" / "jihad" / "dynamics" /
    "multi_stage_orchestrator.hpp",
    ROOT / "core_cpp" / "src" / "dynamics" /
    "multi_stage_orchestrator.cpp",
    ROOT / "core_cpp" / "src" / "dynamics" /
    "multi_stage_orchestrator.deps.yaml",
]


def _structural_findings() -> dict:
    """Grep the source to document the current ABI (no imports needed)."""
    sim = (ROOT / "core_cpp" / "src" / "sim" / "simulator.cpp").read_text(encoding="utf-8")
    static_curve_call = bool(re.search(r"propulsion_->get_thrust\s*\(", sim))
    live_source_call = bool(re.search(r"propulsion_->evaluate\s*\(", sim))

    retired_references = []
    for f in STAGING_AUTHORITY_FILES:
        if not f.exists():
            continue
        if re.search(r"MultiStageOrchestrator|multi_stage_orchestrator", f.read_text(encoding="utf-8")):
            retired_references.append(str(f.relative_to(ROOT)))

    return {
        "simulator_uses_static_curve": static_curve_call,
        "simulator_uses_live_source": live_source_call,
        "simulator_propulsion_member_type": _member_type(),
        "retired_orchestrator_paths_present": [
            str(path.relative_to(ROOT))
            for path in RETIRED_ORCHESTRATOR_PATHS
            if path.exists()
        ],
        "retired_orchestrator_build_or_binding_references": retired_references,
    }


def _member_type() -> str:
    hpp = (ROOT / "core_cpp" / "include" / "jihad" / "sim" / "simulator.hpp").read_text(encoding="utf-8")
    m = re.search(r"std::shared_ptr<\s*dynamics::(\w+)\s*>\s+propulsion_;", hpp)
    return m.group(1) if m else "UNKNOWN"


def _structural_violations(findings: dict) -> list[str]:
    """Return fail-loud architecture violations for ``--check``."""
    violations = []
    if findings["simulator_propulsion_member_type"] != "IPropulsionSource":
        violations.append("Simulator propulsion member is not IPropulsionSource")
    if findings["simulator_uses_static_curve"]:
        violations.append("Simulator bypasses IPropulsionSource via get_thrust()")
    if not findings["simulator_uses_live_source"]:
        violations.append("Simulator does not call IPropulsionSource::evaluate()")
    if findings["retired_orchestrator_paths_present"]:
        violations.append("retired parallel staging authority source is present")
    if findings["retired_orchestrator_build_or_binding_references"]:
        violations.append("retired parallel staging authority is still built or bound")
    return violations


def _thrust_baseline() -> dict:
    """Sample PropulsionModel.get_thrust on a fixed grid (needs m13_py)."""
    import m13_py  # noqa: PLC0415 — optional; only needed for the numeric anchor

    # A small, fully-specified solid curve (rise → plateau → tail-off).
    time_data = [0.0, 0.1, 0.5, 1.0, 2.0, 3.0, 3.5, 4.0]
    thrust_data = [0.0, 8000.0, 9000.0, 9000.0, 8500.0, 7000.0, 2000.0, 0.0]
    pm = m13_py.propulsion.PropulsionModel(
        time_data=time_data,
        thrust_data=thrust_data,
        propellant_mass=40.0,
        nozzle_exit_area=0.01,  # exercises altitude correction
        reference_pressure=101325.0,
    )

    samples = []
    # (t, ambient_pressure) grid — covers pre-ignition, plateau, tail, post-burn,
    # and sea-level vs high-altitude ambient (altitude correction term).
    for t in [0.0, 0.05, 0.5, 1.5, 3.2, 3.9, 5.0]:
        for p_amb in [101325.0, 50000.0, 1000.0]:
            r = pm.get_thrust(t, p_amb)
            samples.append(
                {
                    "t_s": t,
                    "ambient_pressure_Pa": p_amb,
                    "thrust_N": r.thrust,
                    "thrust_base_N": r.thrust_base,
                    "thrust_pressure_gain_N": r.thrust_pressure_gain,
                    "mass_flow_kg_s": r.mass_flow,
                    "specific_impulse_s": r.specific_impulse,
                    "motor_on": r.motor_on,
                }
            )
    return {
        "spec": {
            "time_data": time_data,
            "thrust_data": thrust_data,
            "propellant_mass_kg": 40.0,
            "nozzle_exit_area_m2": 0.01,
            "reference_pressure_Pa": 101325.0,
        },
        "samples": samples,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Propulsion ABI probe (Rule #38 verify-first)")
    ap.add_argument("--check", action="store_true", help="fail if the frozen anchor drifts")
    args = ap.parse_args()

    findings = _structural_findings()
    print("=== Propulsion ABI — structural findings (J-PROP.0.1) ===")
    print(f"  Simulator propulsion member  : std::shared_ptr<dynamics::{findings['simulator_propulsion_member_type']}>")
    print(f"  Simulator calls evaluate()   : {findings['simulator_uses_live_source']}")
    print(f"  Simulator bypasses interface : {findings['simulator_uses_static_curve']}")
    print(f"  Retired staging sources      : {findings['retired_orchestrator_paths_present'] or 'NONE'}")
    print(f"  Retired build/binding refs   : {findings['retired_orchestrator_build_or_binding_references'] or 'NONE'}")

    structural_violations = _structural_violations(findings)
    if structural_violations:
        print("\nStructural contract violations:")
        for violation in structural_violations:
            print(f"  - {violation}")
        if args.check:
            return 1

    try:
        baseline = _thrust_baseline()
    except Exception as exc:  # allow-silent-except: diagnostic probe — prints the skip reason loudly to stdout then continues with structural facts only
        print(f"\n  [thrust baseline skipped] m13_py unavailable: {type(exc).__name__}: {exc}")
        print("  Run with: PYTHONPATH=py_glue python3 tools/propulsion_abi_probe.py")
        baseline = None

    if baseline is None:
        # A reporting run may still provide useful structural facts, but a CI
        # check must never turn a missing/mismatched native module into green.
        return 1 if args.check else 0

    payload = {"findings": findings, "baseline": baseline}

    if args.check:
        if not ANCHOR.exists():
            print(f"\nFAIL: anchor missing: {ANCHOR.relative_to(ROOT)} (run without --check first)")
            return 1
        frozen = json.loads(ANCHOR.read_text(encoding="utf-8"))
        if frozen.get("baseline") != baseline:
            print("\nFAIL: thrust baseline drifted from the frozen anchor (Rule #20 regression).")
            return 1
        print(f"\nOK: thrust baseline matches frozen anchor ({len(baseline['samples'])} samples).")
        return 0

    ANCHOR.parent.mkdir(parents=True, exist_ok=True)
    ANCHOR.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"\nWrote anchor: {ANCHOR.relative_to(ROOT)} ({len(baseline['samples'])} samples)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
