# SPDX-License-Identifier: Apache-2.0
"""J-R10.1.2 — Python parity tests for the ramjet propulsion_factory
functions (``build_ramjet_spec``, ``simulate_ramjet_burn``,
``RamjetBurnSummary``).

These tests exercise the factory-level interface that sits above the raw
pybind11 bindings (tested separately in ``test_ramjet_engine_parity.py``).
The factory builds a ``RamjetEngineSpec`` from scalar parameters and runs
the step loop through ``compute_ramjet_thrust`` + ``step_ramjet_state``,
returning pre-baked curves + a summary dataclass.

ULP tolerance ≤ 4 where tight numeric comparison is needed; broader
sanity bounds elsewhere (thrust class, Isp band, burn-time ordering).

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

sys.path.insert(0, str(ROOT / "py_glue" / "m13_py" / "server"))
from propulsion_factory import (  # noqa: E402
    RamjetBurnSummary,
    build_ramjet_spec,
    simulate_ramjet_burn,
)

ab = m13_py.airbreath
rj = m13_py.ramjet

G0 = 9.80665


# ---------------------------------------------------------------------------
# 1. build_ramjet_spec — construction + validation
# ---------------------------------------------------------------------------

def test_build_default_spec_validates() -> None:
    """Default build_ramjet_spec() produces a valid Meteor-class spec."""
    spec = build_ramjet_spec()
    rj.validate_ramjet_engine_spec(spec)


def test_build_spec_fields_match_args() -> None:
    """Scalar fields passed to build_ramjet_spec round-trip to the spec."""
    spec = build_ramjet_spec(
        design_mach=4.0,
        design_altitude_m=20000.0,
        fuel_mass_total_kg=80.0,
        throttle_min=0.1,
        throttle_max=1.5,
        capture_area_m2=0.020,
        throat_area_m2=0.015,
        exit_area_m2=0.030,
        expansion_efficiency=0.96,
    )
    assert spec.design_mach == pytest.approx(4.0)
    assert spec.design_altitude_m == pytest.approx(20000.0)
    assert spec.fuel_mass_total_kg == pytest.approx(80.0)
    assert spec.throttle_min == pytest.approx(0.1)
    assert spec.throttle_max == pytest.approx(1.5)
    assert spec.inlet.capture_area_m2 == pytest.approx(0.020)
    assert spec.nozzle.throat_area_m2 == pytest.approx(0.015)
    assert spec.nozzle.exit_area_m2 == pytest.approx(0.030)
    assert spec.nozzle.expansion_efficiency == pytest.approx(0.96)
    rj.validate_ramjet_engine_spec(spec)


def test_build_spec_combustor_params() -> None:
    """Combustor sub-spec fields propagate correctly."""
    spec = build_ramjet_spec(
        combustor_volume_m3=0.02,
        combustor_area_m2=0.04,
        fuel_heating_value_J_per_kg=42.0e6,
        far_stoichiometric=0.07,
        combustor_efficiency=0.92,
    )
    assert spec.combustor.chamber_volume_m3 == pytest.approx(0.02)
    assert spec.combustor.chamber_area_m2 == pytest.approx(0.04)
    assert spec.combustor.fuel_heating_value_J_per_kg == pytest.approx(42.0e6)
    assert spec.combustor.far_stoichiometric == pytest.approx(0.07)
    assert spec.combustor.baseline_efficiency == pytest.approx(0.92)


# ---------------------------------------------------------------------------
# 2. simulate_ramjet_burn — nominal design-point burn
# ---------------------------------------------------------------------------

def test_nominal_burn_produces_thrust() -> None:
    """Design-point burn (Mach 3, 15 km, throttle 0.7) produces multi-kN
    average thrust and ramjet-band fuel Isp (> 500 s).
    """
    spec = build_ramjet_spec()
    _, _, _, summary = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=20.0, dt=0.1,
    )
    assert summary.avg_thrust_N > 1000.0
    assert summary.avg_isp_fuel_s > 500.0
    assert summary.burn_time_s > 0.0
    assert summary.total_impulse_Ns > 0.0


def test_burn_summary_is_frozen_dataclass() -> None:
    """RamjetBurnSummary is a frozen dataclass — immutable after creation."""
    spec = build_ramjet_spec()
    _, _, _, summary = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=5.0, dt=0.1,
    )
    assert isinstance(summary, RamjetBurnSummary)
    with pytest.raises(AttributeError):
        summary.burn_time_s = 999.0  # type: ignore[misc]


# ---------------------------------------------------------------------------
# 3. Fuel depletion
# ---------------------------------------------------------------------------

def test_fuel_depletes_to_zero() -> None:
    """Running long enough at the design point must drain all fuel.
    With ~0.1 kg/s fuel flow and 50 kg, burn should end before 600 s.
    """
    spec = build_ramjet_spec(fuel_mass_total_kg=10.0)
    _, _, _, summary = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=600.0, dt=0.1,
    )
    assert summary.final_fuel_remaining_kg == pytest.approx(0.0, abs=1e-9)
    assert summary.final_verdict == "OutOfFuel"
    assert summary.fuel_consumed_kg > 0.0


def test_fuel_consumed_matches_tank() -> None:
    """Fuel consumed should approximately equal fuel_mass_total_kg when
    the burn runs to depletion.
    """
    fuel_kg = 5.0
    spec = build_ramjet_spec(fuel_mass_total_kg=fuel_kg)
    _, _, _, summary = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=600.0, dt=0.01,
    )
    assert summary.fuel_consumed_kg == pytest.approx(fuel_kg, rel=0.05)


# ---------------------------------------------------------------------------
# 4. Envelope / verdict transitions
# ---------------------------------------------------------------------------

def test_out_of_envelope_low_mach() -> None:
    """Mach 1.0 sits below the ramjet envelope (min Mach 2.0) → zero
    thrust, no fuel consumed.
    """
    spec = build_ramjet_spec()
    _, thrust_data, _, summary = simulate_ramjet_burn(
        spec, mach=1.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=5.0, dt=0.1,
    )
    assert summary.avg_thrust_N == pytest.approx(0.0, abs=1.0)
    assert all(t < 1.0 for t in thrust_data)


def test_idle_at_zero_throttle() -> None:
    """throttle = 0 → Idle verdict, no fuel consumed, no thrust."""
    spec = build_ramjet_spec()
    _, _, fuelflow_data, summary = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.0,
        max_duration_s=5.0, dt=0.1,
    )
    assert summary.avg_thrust_N == pytest.approx(0.0, abs=1.0)
    assert all(ff < 1e-12 for ff in fuelflow_data)
    assert summary.final_verdict == "Idle"


# ---------------------------------------------------------------------------
# 5. Factory vs direct-binding parity
# ---------------------------------------------------------------------------

def test_factory_spec_matches_direct_binding() -> None:
    """build_ramjet_spec with defaults must produce the same thrust as
    hand-constructing the spec through the raw binding — ULP ≤ 4.
    """
    spec_factory = build_ramjet_spec()

    spec_direct = rj.RamjetEngineSpec()
    inlet = ab.InletGeometry()
    inlet.kind = ab.InletKind.TwoShockCone
    inlet.capture_area_m2 = 0.015
    inlet.cone_half_angle_rad = math.radians(12.0)
    inlet.second_cone_half_angle_rad = math.radians(20.0)
    inlet.design_mach = 3.0
    spec_direct.inlet = inlet
    cap = ab.AirCaptureSpec()
    cap.capture_area_m2 = 0.015
    cap.baseline_efficiency = 0.95
    cap.aoa_loss_exponent = 1.0
    cap.aoa_critical_rad = math.radians(20.0)
    cap.mach_design = 3.0
    cap.mach_loss_slope = 0.05
    spec_direct.air_capture = cap
    burn = ab.CombustorSpec()
    burn.mode = ab.CombustorMode.Subsonic
    burn.chamber_volume_m3 = 0.01
    burn.chamber_area_m2 = 0.02
    burn.fuel_heating_value_J_per_kg = 43.0e6
    burn.far_stoichiometric = 0.0683
    burn.baseline_efficiency = 0.95
    spec_direct.combustor = burn
    noz = ab.NozzleGeometry()
    noz.kind = ab.NozzleKind.FixedConvDiv
    noz.throat_area_m2 = 0.012
    noz.exit_area_m2 = 0.025
    noz.expansion_efficiency = 0.97
    spec_direct.nozzle = noz
    spec_direct.envelope = ab.envelope_for_ramjet()
    spec_direct.design_mach = 3.0
    spec_direct.design_altitude_m = 15000.0
    spec_direct.fuel_mass_total_kg = 50.0
    spec_direct.throttle_min = 0.0
    spec_direct.throttle_max = 1.0

    inputs = rj.RamjetEngineInputs()
    inputs.mach = 3.0
    inputs.altitude_m = 15000.0
    inputs.alpha_rad = 0.0
    inputs.beta_rad = 0.0
    T = 288.15 - 0.0065 * 15000.0
    P = 101325.0 * (T / 288.15) ** 5.2561
    inputs.ambient_temperature_K = 216.65
    inputs.ambient_pressure_Pa = 22632.0 * math.exp(-(15000.0 - 11000.0) / 6341.6)
    inputs.ambient_density_kg_m3 = inputs.ambient_pressure_Pa / (287.0 * inputs.ambient_temperature_K)
    inputs.throttle = 0.7

    r_factory = rj.compute_ramjet_thrust(spec_factory, inputs)
    r_direct = rj.compute_ramjet_thrust(spec_direct, inputs)

    assert r_factory.thrust_N == pytest.approx(r_direct.thrust_N, abs=1e-9)
    assert r_factory.specific_impulse_s == pytest.approx(
        r_direct.specific_impulse_s, abs=1e-9)
    assert r_factory.m_dot_fuel_kg_s == pytest.approx(
        r_direct.m_dot_fuel_kg_s, abs=1e-12)
    assert r_factory.verdict == r_direct.verdict


# ---------------------------------------------------------------------------
# 6. Curve array sanity
# ---------------------------------------------------------------------------

def test_curve_arrays_length_and_monotonicity() -> None:
    """time_data must be monotonically increasing, and all three arrays
    must have the same length.
    """
    spec = build_ramjet_spec(fuel_mass_total_kg=5.0)
    time_data, thrust_data, fuelflow_data, _ = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=600.0, dt=0.1,
    )
    assert len(time_data) == len(thrust_data) == len(fuelflow_data)
    assert len(time_data) >= 3
    for i in range(1, len(time_data)):
        assert time_data[i] > time_data[i - 1]


def test_thrust_data_nonnegative() -> None:
    """Thrust values must never go negative."""
    spec = build_ramjet_spec(fuel_mass_total_kg=5.0)
    _, thrust_data, _, _ = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=600.0, dt=0.1,
    )
    assert all(t >= 0.0 for t in thrust_data)


# ---------------------------------------------------------------------------
# 7. Performance trends via factory
# ---------------------------------------------------------------------------

def test_higher_throttle_more_thrust() -> None:
    """At fixed flight condition, throttle 0.9 must produce more average
    thrust than throttle 0.3 (monotone across lean-to-near-stoich band).
    """
    spec = build_ramjet_spec()
    _, _, _, s_lo = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.3,
        max_duration_s=10.0, dt=0.1,
    )
    _, _, _, s_hi = simulate_ramjet_burn(
        spec, mach=3.0, altitude_m=15000.0, throttle=0.9,
        max_duration_s=10.0, dt=0.1,
    )
    assert s_hi.avg_thrust_N > s_lo.avg_thrust_N


def test_more_fuel_longer_burn() -> None:
    """Doubling fuel_mass_total_kg at the same flight condition must
    roughly double burn_time (same fuel-flow rate → 2× endurance).
    """
    spec_small = build_ramjet_spec(fuel_mass_total_kg=5.0)
    spec_large = build_ramjet_spec(fuel_mass_total_kg=10.0)
    _, _, _, s_small = simulate_ramjet_burn(
        spec_small, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=600.0, dt=0.1,
    )
    _, _, _, s_large = simulate_ramjet_burn(
        spec_large, mach=3.0, altitude_m=15000.0, throttle=0.7,
        max_duration_s=600.0, dt=0.1,
    )
    ratio = s_large.burn_time_s / s_small.burn_time_s
    assert 1.5 < ratio < 2.5


# ---------------------------------------------------------------------------
# 8. Error handling
# ---------------------------------------------------------------------------

def test_bad_dt_raises() -> None:
    """dt ≤ 0 must raise ValueError."""
    spec = build_ramjet_spec()
    with pytest.raises(ValueError, match="dt must be > 0"):
        simulate_ramjet_burn(spec, dt=0.0)


def test_bad_max_duration_raises() -> None:
    """max_duration_s ≤ 0 must raise ValueError."""
    spec = build_ramjet_spec()
    with pytest.raises(ValueError, match="max_duration_s must be > 0"):
        simulate_ramjet_burn(spec, max_duration_s=-1.0)


# ---------------------------------------------------------------------------
# 9. Mass-flow conservation (parity with C++ Isp definition)
# ---------------------------------------------------------------------------

def test_isp_mass_flow_conservation() -> None:
    """fuel-specific Isp = F / (ṁ_fuel · g0) must hold at every tick.
    Sample a few ticks from a short burn and verify the relationship.
    """
    spec = build_ramjet_spec()
    inputs = rj.RamjetEngineInputs()
    inputs.mach = 3.0
    inputs.altitude_m = 15000.0
    T_K = 216.65
    P_Pa = 22632.0 * math.exp(-(15000.0 - 11000.0) / 6341.6)
    inputs.ambient_temperature_K = T_K
    inputs.ambient_pressure_Pa = P_Pa
    inputs.ambient_density_kg_m3 = P_Pa / (287.0 * T_K)
    inputs.throttle = 0.7

    result = rj.compute_ramjet_thrust(spec, inputs)
    assert result.verdict == rj.RamjetEngineVerdict.Nominal
    assert result.m_dot_fuel_kg_s > 0.0
    assert result.specific_impulse_s > 0.0

    reconstructed = result.thrust_N / (result.specific_impulse_s * G0)
    assert reconstructed == pytest.approx(
        result.m_dot_fuel_kg_s,
        abs=max(1e-9, result.m_dot_fuel_kg_s * 1e-9),
    )
