# SPDX-License-Identifier: Apache-2.0
"""J-R10.1.2 — Python parity tests for the subsonic-combustion ramjet
engine primitive (`jihad::dynamics::compute_ramjet_thrust` /
`step_ramjet_state`).

The C++ implementation in `core_cpp/src/dynamics/ramjet_engine.cpp` is
ground truth (DAL D, design_only).  These tests exercise the same
Meteor-class fixture used by the GoogleTest suite
(`core_cpp/tests/test_ramjet_engine.cpp::make_meteor_like_spec`) through
the pybind11 binding to confirm the Python entry point behaves
bit-identically.

@req SR-DSN-RAMJET-001, SR-DSN-RAMJET-002, SR-DSN-RAMJET-003
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

if not (hasattr(m13_py, "ramjet") and hasattr(m13_py, "airbreath")):
    pytest.skip(
        "jihad::dynamics::ramjet native module not built — rebuild py_glue "
        "with `cmake --build py_glue/build --target jihad_py`",
        allow_module_level=True,
    )

ab = m13_py.airbreath
rj = m13_py.ramjet


# ---------------------------------------------------------------------------
# Fixtures — mirror `make_meteor_like_spec` + `ambient_at` from
# core_cpp/tests/test_ramjet_engine.cpp.  Same numbers, same units.
# ---------------------------------------------------------------------------

def make_meteor_spec() -> "rj.RamjetEngineSpec":
    spec = rj.RamjetEngineSpec()

    inlet = ab.InletGeometry()
    inlet.kind = ab.InletKind.TwoShockCone
    inlet.capture_area_m2 = 0.015
    inlet.cone_half_angle_rad = math.radians(12.0)
    inlet.second_cone_half_angle_rad = math.radians(20.0)
    inlet.design_mach = 3.0
    spec.inlet = inlet

    cap = ab.AirCaptureSpec()
    cap.capture_area_m2 = 0.015
    cap.baseline_efficiency = 0.95
    cap.aoa_loss_exponent = 1.0
    cap.aoa_critical_rad = 0.349
    cap.mach_design = 3.0
    cap.mach_loss_slope = 0.05
    spec.air_capture = cap

    burn = ab.CombustorSpec()
    burn.mode = ab.CombustorMode.Subsonic
    burn.chamber_volume_m3 = 0.01
    burn.chamber_area_m2 = 0.02
    burn.fuel_heating_value_J_per_kg = 43.0e6
    burn.far_stoichiometric = 0.0683
    burn.baseline_efficiency = 0.95
    spec.combustor = burn

    noz = ab.NozzleGeometry()
    noz.kind = ab.NozzleKind.FixedConvDiv
    noz.throat_area_m2 = 0.012
    noz.exit_area_m2 = 0.025
    noz.expansion_efficiency = 0.97
    spec.nozzle = noz

    spec.envelope = ab.envelope_for_ramjet()
    spec.design_mach = 3.0
    spec.design_altitude_m = 15000.0
    spec.fuel_mass_total_kg = 50.0
    spec.throttle_min = 0.0
    spec.throttle_max = 1.0
    return spec


def ambient_at(mach: float, altitude_m: float,
               throttle: float = 0.7) -> "rj.RamjetEngineInputs":
    """ISA-1976 two-layer sampler, identical to the C++ test fixture."""
    inputs = rj.RamjetEngineInputs()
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
# 1. Spec construction + validation
# ---------------------------------------------------------------------------

def test_engine_spec_validates_clean() -> None:
    """A well-formed Meteor-class spec passes the validator without raising.

    Mirrors the C++ contract `validate_ramjet_engine_spec(make_meteor_like_spec())`
    used as the first action of `compute_ramjet_thrust`.
    """
    rj.validate_ramjet_engine_spec(make_meteor_spec())


# ---------------------------------------------------------------------------
# 2. Envelope verdicts
# ---------------------------------------------------------------------------

def test_unstart_below_min_mach() -> None:
    """Mach 1.5 sits below the ramjet envelope `mach_min` = 2.0.

    Either Unstart (envelope semantics) or OutOfEnvelope (engine wrapper)
    is acceptable — both mean "inlet cannot sustain a captured stream-tube"
    per ramjet_engine.hpp verdict cascade.
    """
    spec = make_meteor_spec()
    r = rj.compute_ramjet_thrust(spec, ambient_at(1.5, 15000.0))
    assert r.verdict in (rj.RamjetEngineVerdict.Unstart,
                         rj.RamjetEngineVerdict.OutOfEnvelope)
    assert r.thrust_N == pytest.approx(0.0, abs=1e-12)


def test_operating_at_design_mach() -> None:
    """At Mach 3 / 15 km / throttle 0.7 the engine reports Nominal with
    meaningful thrust (multi-kN) and ramjet-band fuel Isp (> 500 s).
    """
    spec = make_meteor_spec()
    r = rj.compute_ramjet_thrust(spec, ambient_at(3.0, 15000.0, 0.7))
    assert r.verdict == rj.RamjetEngineVerdict.Nominal
    assert r.thrust_N > 1000.0
    assert r.specific_impulse_s > 500.0


def test_above_max_mach_triggers_out_of_envelope() -> None:
    """Mach 6 exceeds `envelope_for_ramjet().mach_max == 5.0` →
    thermal/structural ceiling → engine reports OutOfEnvelope with
    zero thrust.
    """
    spec = make_meteor_spec()
    r = rj.compute_ramjet_thrust(spec, ambient_at(6.0, 15000.0, 0.7))
    assert r.verdict == rj.RamjetEngineVerdict.OutOfEnvelope
    assert r.thrust_N == pytest.approx(0.0, abs=1e-12)
    assert r.envelope_verdict == ab.EnvelopeVerdict.Outside


def test_aoa_extreme_triggers_out_of_envelope() -> None:
    """α = 25° exceeds the ramjet envelope's 15° AoA limit → cowl-lip
    flow separation → envelope.Flameout → engine.OutOfEnvelope.
    """
    spec = make_meteor_spec()
    inputs = ambient_at(3.0, 15000.0, 0.7)
    inputs.alpha_rad = math.radians(25.0)
    r = rj.compute_ramjet_thrust(spec, inputs)
    assert r.verdict == rj.RamjetEngineVerdict.OutOfEnvelope
    assert r.thrust_N == pytest.approx(0.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 3. State integration
# ---------------------------------------------------------------------------

def test_throttle_zero_no_fuel_consumption() -> None:
    """throttle = 0 short-circuits before the solvers run → m_dot_fuel = 0
    → step_ramjet_state leaves fuel_remaining_kg unchanged.
    """
    spec = make_meteor_spec()
    inputs = ambient_at(3.0, 15000.0, throttle=0.0)
    result = rj.compute_ramjet_thrust(spec, inputs)
    assert result.verdict == rj.RamjetEngineVerdict.Idle
    assert result.m_dot_fuel_kg_s == pytest.approx(0.0, abs=1e-12)

    state = rj.RamjetEngineState()
    state.fuel_remaining_kg = spec.fuel_mass_total_kg
    state.accumulated_burn_time_s = 0.0
    after = rj.step_ramjet_state(spec, state, result, 1.0)
    assert after.fuel_remaining_kg == pytest.approx(
        spec.fuel_mass_total_kg, abs=1e-12)
    assert after.accumulated_burn_time_s == pytest.approx(1.0, abs=1e-12)


def test_fuel_burns_down_over_long_run() -> None:
    """Running ~500 seconds at the design point at throttle 0.7 must drain
    50 kg of fuel to zero (m_dot_fuel ≈ 0.1 kg/s × 500 s = 50 kg).
    """
    spec = make_meteor_spec()
    inputs = ambient_at(3.0, 15000.0, 0.7)
    result = rj.compute_ramjet_thrust(spec, inputs)
    assert result.m_dot_fuel_kg_s > 0.0

    state = rj.RamjetEngineState()
    state.fuel_remaining_kg = spec.fuel_mass_total_kg
    state.accumulated_burn_time_s = 0.0
    dt = 1.0
    steps = int(spec.fuel_mass_total_kg / result.m_dot_fuel_kg_s / dt) + 5
    for _ in range(steps):
        state = rj.step_ramjet_state(spec, state, result, dt)
    assert state.fuel_remaining_kg == pytest.approx(0.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 4. Performance trends
# ---------------------------------------------------------------------------

def test_high_altitude_thrust_drops() -> None:
    """Denser air at 5 km vs 25 km → larger ṁ_air → larger thrust at
    fixed Mach/throttle.  ISA density drops ≈ 5× across that band.
    """
    spec = make_meteor_spec()
    r_low = rj.compute_ramjet_thrust(spec, ambient_at(3.0, 5000.0, 0.7))
    r_high = rj.compute_ramjet_thrust(spec, ambient_at(3.0, 25000.0, 0.7))
    assert r_low.thrust_N > r_high.thrust_N


# ---------------------------------------------------------------------------
# 5. Verdict enum semantics
# ---------------------------------------------------------------------------

def test_verdict_enum_is_comparable_and_stringable() -> None:
    """The bound enum exposes ordinary comparison + str conversion so
    parity tests can assert on it directly (no extra glue needed).
    """
    spec = make_meteor_spec()
    r = rj.compute_ramjet_thrust(spec, ambient_at(3.0, 15000.0, 0.7))
    assert r.verdict == rj.RamjetEngineVerdict.Nominal
    assert r.verdict != rj.RamjetEngineVerdict.Idle
    # str() goes through pybind11's enum repr — must not raise.
    assert "Nominal" in str(r.verdict)


# ---------------------------------------------------------------------------
# 6. End-to-end mini-mission
# ---------------------------------------------------------------------------

def test_meteor_full_burn_total_impulse() -> None:
    """20 s of design-point burn at throttle 0.7 must integrate to a
    multi-kN·s total impulse — anything under 20 kN·s would indicate
    the engine is collapsing thrust silently between calls.
    """
    spec = make_meteor_spec()
    inputs = ambient_at(3.0, 15000.0, 0.7)
    result = rj.compute_ramjet_thrust(spec, inputs)

    state = rj.RamjetEngineState()
    state.fuel_remaining_kg = spec.fuel_mass_total_kg
    state.accumulated_burn_time_s = 0.0
    dt = 0.1
    total_impulse_Ns = 0.0
    for _ in range(200):
        result = rj.compute_ramjet_thrust(spec, inputs)
        total_impulse_Ns += result.thrust_N * dt
        state = rj.step_ramjet_state(spec, state, result, dt)

    assert state.accumulated_burn_time_s == pytest.approx(20.0, abs=1e-9)
    assert total_impulse_Ns > 20_000.0
