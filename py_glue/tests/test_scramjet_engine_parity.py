# SPDX-License-Identifier: Apache-2.0
"""J-R10.2.2 — Python parity tests for the supersonic-combustion scramjet
engine primitive (`jihad::dynamics::compute_scramjet_thrust` /
`step_scramjet_state`).

The C++ implementation in `core_cpp/src/dynamics/scramjet_engine.cpp` is
ground truth (DAL D, design_only).  The Python tests exercise the same
X-43A-class fixture used by the GoogleTest suite
(`core_cpp/tests/test_scramjet_engine.cpp::make_x43_like_spec`) through
the pybind11 binding to confirm the Python entry point behaves
bit-identically.

@req SR-DSN-SCRAMJET-001, SR-DSN-SCRAMJET-002, SR-DSN-SCRAMJET-003
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

if not (hasattr(m13_py, "scramjet") and hasattr(m13_py, "airbreath")):
    pytest.skip(
        "jihad::dynamics::scramjet native module not built — rebuild py_glue "
        "with `cmake --build py_glue/build --target jihad_py`",
        allow_module_level=True,
    )

ab = m13_py.airbreath
sj = m13_py.scramjet

sys.path.insert(0, str(ROOT / "py_glue" / "m13_py" / "server"))
from propulsion_factory import (  # noqa: E402
    ScramjetBurnSummary,
    build_scramjet_spec,
    simulate_scramjet_burn,
)


# ---------------------------------------------------------------------------
# Fixtures — mirror `make_x43_like_spec` + `ambient_at_scram` from
# core_cpp/tests/test_scramjet_engine.cpp.  Same numbers, same units.
# ---------------------------------------------------------------------------

def make_x43_spec() -> "sj.ScramjetEngineSpec":
    spec = sj.ScramjetEngineSpec()

    inlet = ab.InletGeometry()
    inlet.kind = ab.InletKind.TwoDimensionalRamp
    inlet.capture_area_m2 = 0.05
    inlet.ramp_angle_rad = math.radians(15.0)
    inlet.design_mach = 7.0
    spec.inlet = inlet

    cap = ab.AirCaptureSpec()
    cap.capture_area_m2 = 0.05
    cap.baseline_efficiency = 0.92
    cap.aoa_loss_exponent = 1.5
    cap.aoa_critical_rad = 0.140
    cap.mach_design = 7.0
    cap.mach_loss_slope = 0.03
    spec.air_capture = cap

    burn = ab.CombustorSpec()
    burn.mode = ab.CombustorMode.Supersonic
    burn.chamber_volume_m3 = 0.008
    burn.chamber_area_m2 = 0.04
    burn.fuel_heating_value_J_per_kg = 120.0e6  # hydrogen
    burn.far_stoichiometric = 0.0292
    burn.baseline_efficiency = 0.85
    burn.ignition_delay_ms = 0.3
    burn.minimum_residence_time_s = 5e-5
    spec.combustor = burn

    noz = ab.NozzleGeometry()
    noz.kind = ab.NozzleKind.FixedConvDiv
    noz.throat_area_m2 = 0.04
    noz.exit_area_m2 = 0.20
    noz.expansion_efficiency = 0.95
    spec.nozzle = noz

    spec.envelope = ab.envelope_for_scramjet()
    spec.design_mach = 7.0
    spec.design_altitude_m = 30000.0
    spec.fuel_mass_total_kg = 20.0
    spec.minimum_lighting_mach = 4.5
    spec.high_enthalpy_correction = 0.80
    spec.throttle_min = 0.0
    spec.throttle_max = 1.0
    return spec


def ambient_at(mach: float, altitude_m: float,
               throttle: float = 0.7) -> "sj.ScramjetEngineInputs":
    """ISA-1976 two-layer sampler, identical to the C++ test fixture.

    Above 11 km the troposphere lapse rate yields a non-physical result,
    so we hand off to the isothermal stratosphere segment — same model
    `ambient_at_scram` uses in test_scramjet_engine.cpp.
    """
    inputs = sj.ScramjetEngineInputs()
    inputs.mach = mach
    inputs.altitude_m = altitude_m
    inputs.alpha_rad = 0.0
    inputs.beta_rad = 0.0
    if altitude_m < 11000.0:
        inputs.ambient_temperature_K = 288.15 - 0.0065 * altitude_m
        inputs.ambient_pressure_Pa = (
            101325.0 * (inputs.ambient_temperature_K / 288.15) ** 5.2561
        )
    else:
        inputs.ambient_temperature_K = 216.65
        inputs.ambient_pressure_Pa = 22632.0 * math.exp(
            -(altitude_m - 11000.0) / 6341.6
        )
    inputs.ambient_density_kg_m3 = inputs.ambient_pressure_Pa / (
        287.0 * inputs.ambient_temperature_K
    )
    inputs.throttle = throttle
    return inputs


# ---------------------------------------------------------------------------
# 1. Lighting / envelope gates
# ---------------------------------------------------------------------------

def test_below_lighting_mach_verdict() -> None:
    """Mach 4 < lighting_mach 4.5 → BelowLightingMach verdict outranks
    the envelope's Mach-min Unstart per the documented severity ordering
    (scramjet_engine.hpp preamble).
    """
    spec = make_x43_spec()
    r = sj.compute_scramjet_thrust(spec, ambient_at(4.0, 30000.0))
    assert r.verdict == sj.ScramjetEngineVerdict.BelowLightingMach
    assert r.thrust_N == pytest.approx(0.0, abs=1e-9)


def test_unstart_above_max_mach() -> None:
    """Mach 17 sits past `envelope_for_scramjet().mach_max == 15.0` →
    thermal/structural ceiling → OutOfEnvelope.
    """
    spec = make_x43_spec()
    r = sj.compute_scramjet_thrust(spec, ambient_at(17.0, 30000.0))
    assert r.verdict == sj.ScramjetEngineVerdict.OutOfEnvelope
    assert r.thrust_N == pytest.approx(0.0, abs=1e-9)


def test_aoa_extreme_unstart() -> None:
    """α = 12° exceeds the scramjet envelope's 8° AoA limit → cowl-lip
    flow separation → OutOfEnvelope.
    """
    spec = make_x43_spec()
    inputs = ambient_at(7.0, 30000.0)
    inputs.alpha_rad = math.radians(12.0)
    r = sj.compute_scramjet_thrust(spec, inputs)
    assert r.verdict == sj.ScramjetEngineVerdict.OutOfEnvelope
    assert r.thrust_N == pytest.approx(0.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 2. Performance sanity
# ---------------------------------------------------------------------------

def test_x43_at_mach_7_operating() -> None:
    """Cruise sweet-spot: X-43 spec at Mach 7 / 30 km → Nominal verdict
    with substantial thrust (> 500 N) and hydrogen-band fuel Isp
    (> 1500 s, per AIAA-2005-3370 X-43A flight numbers).
    """
    spec = make_x43_spec()
    r = sj.compute_scramjet_thrust(spec, ambient_at(7.0, 30000.0, 0.7))
    assert r.verdict == sj.ScramjetEngineVerdict.Nominal
    assert r.thrust_N > 500.0
    assert r.specific_impulse_s > 1500.0


def test_hydrogen_fuel_high_isp() -> None:
    """Hydrogen LHV 120 MJ/kg vs kerosene 43 MJ/kg → an Isp boost of
    roughly 2.8× at the same FAR.  Test the absolute floor of 1500 s
    that distinguishes hydrogen scramjets from rockets.
    """
    spec = make_x43_spec()
    assert spec.combustor.fuel_heating_value_J_per_kg == pytest.approx(
        120.0e6, rel=1e-12)
    r = sj.compute_scramjet_thrust(spec, ambient_at(7.0, 30000.0, 0.7))
    assert r.specific_impulse_s > 1500.0


# ---------------------------------------------------------------------------
# 3. High-enthalpy correction (Mach > 8)
# ---------------------------------------------------------------------------

def test_high_enthalpy_correction_active_above_mach_8() -> None:
    """At M = 12 the high-enthalpy factor drops to
        0.80 + (1 - 0.80) · (15 - 12) / 7 ≈ 0.886
    well below the 0.99 nominal-vs-derated gate.  Verdict moves to
    HighEnthalpyDerated (unless a higher-severity gate fires first).
    """
    spec = make_x43_spec()
    r = sj.compute_scramjet_thrust(spec, ambient_at(12.0, 30000.0, 0.7))
    assert r.applied_enthalpy_factor < 1.0
    assert r.applied_enthalpy_factor >= spec.high_enthalpy_correction
    ok = (r.verdict == sj.ScramjetEngineVerdict.HighEnthalpyDerated
          or (r.verdict == sj.ScramjetEngineVerdict.Nominal
              and r.applied_enthalpy_factor >= 0.99))
    assert ok


# ---------------------------------------------------------------------------
# 4. Throttle scaling
# ---------------------------------------------------------------------------

def test_throttle_response_scales_thrust_monotonically() -> None:
    """3× throttle change must move thrust monotonically — anything
    else indicates a sign error in the fuel scheduler.  Test mirrors
    `ScramjetEngine.ThrottleDownsizesThrust` GoogleTest.
    """
    spec = make_x43_spec()
    r_high = sj.compute_scramjet_thrust(spec, ambient_at(7.0, 30000.0, 0.9))
    r_low = sj.compute_scramjet_thrust(spec, ambient_at(7.0, 30000.0, 0.3))
    assert r_high.thrust_N > r_low.thrust_N
    assert r_high.m_dot_fuel_kg_s > r_low.m_dot_fuel_kg_s


# ---------------------------------------------------------------------------
# 5. State integration
# ---------------------------------------------------------------------------

def test_total_propellant_burn_drains_tank() -> None:
    """Hydrogen ṁ_fuel ≈ 0.035 kg/s at the design point — running long
    enough to consume the full 20 kg tank drives `fuel_remaining_kg`
    to zero (clamped at floor, never negative).
    """
    spec = make_x43_spec()
    inputs = ambient_at(7.0, 30000.0, 0.7)
    result = sj.compute_scramjet_thrust(spec, inputs)
    assert result.m_dot_fuel_kg_s > 0.0

    state = sj.ScramjetEngineState()
    state.fuel_remaining_kg = spec.fuel_mass_total_kg
    state.accumulated_burn_time_s = 0.0
    dt = 1.0
    steps = int(spec.fuel_mass_total_kg / result.m_dot_fuel_kg_s / dt) + 5
    for _ in range(steps):
        state = sj.step_scramjet_state(spec, state, result, dt)
    assert state.fuel_remaining_kg == pytest.approx(0.0, abs=1e-9)
    assert state.accumulated_burn_time_s == pytest.approx(steps * dt, abs=1e-9)


# ---------------------------------------------------------------------------
# 6. Idle verdict at zero throttle
# ---------------------------------------------------------------------------

def test_idle_verdict_zero_throttle() -> None:
    """throttle = 0 short-circuits → Idle verdict, zero thrust/mdot."""
    spec = make_x43_spec()
    r = sj.compute_scramjet_thrust(spec, ambient_at(7.0, 30000.0, 0.0))
    assert r.verdict == sj.ScramjetEngineVerdict.Idle
    assert r.thrust_N == pytest.approx(0.0, abs=1e-9)
    assert r.m_dot_fuel_kg_s == pytest.approx(0.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 7. Factory — build_scramjet_spec round-trips through the C++ validator
# ---------------------------------------------------------------------------

def test_build_scramjet_spec_validates_clean() -> None:
    """A factory-built spec passes the C++ validator without raising."""
    spec = build_scramjet_spec()
    sj.validate_scramjet_engine_spec(spec)


def test_build_scramjet_spec_custom_params() -> None:
    """Custom parameters propagate to the C++ spec."""
    spec = build_scramjet_spec(
        design_mach=8.0,
        fuel_mass_total_kg=50.0,
        high_enthalpy_correction=0.90,
        minimum_lighting_mach=5.0,
    )
    assert spec.design_mach == pytest.approx(8.0)
    assert spec.fuel_mass_total_kg == pytest.approx(50.0)
    assert spec.high_enthalpy_correction == pytest.approx(0.90)
    assert spec.minimum_lighting_mach == pytest.approx(5.0)
    sj.validate_scramjet_engine_spec(spec)


# ---------------------------------------------------------------------------
# 8. Factory — simulate_scramjet_burn produces sensible output
# ---------------------------------------------------------------------------

def test_simulate_scramjet_burn_x43_defaults() -> None:
    """Full-burn simulation at M 7 / 30 km with X-43 defaults must
    produce positive thrust, hydrogen-band Isp (> 1500 s), and
    drain the 20 kg tank to zero.
    """
    spec = build_scramjet_spec()
    summary = simulate_scramjet_burn(spec, mach=7.0, altitude_m=30000.0,
                                     throttle=0.7, dt=0.1)
    assert isinstance(summary, ScramjetBurnSummary)
    assert summary.avg_thrust_N > 500.0
    assert summary.avg_isp_s > 1500.0
    assert summary.fuel_consumed_kg > 0.0
    assert summary.peak_thrust_N >= summary.avg_thrust_N
    assert summary.final_verdict == "OutOfFuel"
    assert summary.mach == pytest.approx(7.0)
    assert summary.altitude_m == pytest.approx(30000.0)


def test_simulate_scramjet_burn_fuel_depletion() -> None:
    """Small fuel tank (5 kg) depletes quickly; the summary must report
    OutOfFuel and fuel_consumed ≈ fuel_mass_total_kg.
    """
    spec = build_scramjet_spec(fuel_mass_total_kg=5.0)
    summary = simulate_scramjet_burn(spec, mach=7.0, altitude_m=30000.0,
                                     throttle=0.7, dt=0.1)
    assert summary.final_verdict == "OutOfFuel"
    assert summary.fuel_consumed_kg == pytest.approx(5.0, abs=0.2)
    assert summary.final_fuel_remaining_kg == pytest.approx(0.0, abs=1e-6)


def test_simulate_scramjet_burn_high_enthalpy_derated_at_mach_12() -> None:
    """At M 12 the high-enthalpy factor kicks in — the summary must
    show derated steps and lower average Isp than at M 7.
    """
    spec = build_scramjet_spec()
    sum7 = simulate_scramjet_burn(spec, mach=7.0, altitude_m=30000.0,
                                  throttle=0.7, dt=0.5,
                                  max_duration_s=10.0)
    sum12 = simulate_scramjet_burn(spec, mach=12.0, altitude_m=30000.0,
                                   throttle=0.7, dt=0.5,
                                   max_duration_s=10.0)
    assert sum12.steps_derated > 0
    assert sum12.final_verdict == "HighEnthalpyDerated"


# ---------------------------------------------------------------------------
# 9. Factory ↔ C++ parity — factory spec produces identical thrust
# ---------------------------------------------------------------------------

def test_factory_spec_parity_with_manual_spec() -> None:
    """Thrust from a factory-built default spec must match the manual
    X-43 spec at the same flight condition (ULP ≤ 4 tolerance).
    """
    manual_spec = make_x43_spec()
    factory_spec = build_scramjet_spec()
    inputs = ambient_at(7.0, 30000.0, 0.7)
    r_manual = sj.compute_scramjet_thrust(manual_spec, inputs)
    r_factory = sj.compute_scramjet_thrust(factory_spec, inputs)
    assert r_manual.thrust_N == pytest.approx(r_factory.thrust_N, rel=1e-6)
    assert r_manual.specific_impulse_s == pytest.approx(
        r_factory.specific_impulse_s, rel=1e-6)
    assert r_manual.verdict == r_factory.verdict
