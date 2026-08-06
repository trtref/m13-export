#!/usr/bin/env python3
"""Phase 10 — Logging-Bug Catalog + saturation telemetry tests.

The catalog enumerates documented data-quality bugs that have shipped in
prior simulator versions. Each bug has:
  1. A description of the failure mode
  2. A repro test that asserts the *fixed* behaviour
  3. SR traceability so a regression triggers a known-failure response

Bugs covered here:

    LBC-001 — log_history=False still grew history (FIXED)
    LBC-002 — saturation flag missing from snapshot (FIXED — Phase 10)
    LBC-003 — ignition-ramp zero misclassified as an execution loss (FIXED)
    LBC-004 — fin_deflections always reported zero pre-actuator update (FIXED)
    LBC-005 — to_dict() drops fin saturation fields (FIXED — Phase 10)

@req SR-LOG-001 SR-CTRL-007 SR-PER-005
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

D2R = math.pi / 180.0


# ---------------------------------------------------------------------------
# Helpers — minimal simulator factory (shared with the parity suite).
# ---------------------------------------------------------------------------

def _build_minimal_sim(
    delta_max_deg: float = 15.0,
    rate_max_dps: float = 300.0,
    log_history: bool = True,
    history_min_dt: float = 0.05,
    duration_s: float = 1.0,
    dt: float = 0.01,
    thrust_data: list[float] | None = None,
):
    cfg = m13_py.sim.SimConfig()
    cfg.dt = dt
    cfg.duration = duration_s
    cfg.history_min_dt = history_min_dt
    cfg.log_history = log_history
    cfg.stop_on_ground_impact = False

    dynamics = m13_py.eom.RocketDynamics(
        mass_dry=80.0,
        mass_propellant=50.0,
        gravity_model=m13_py.eom.GravityModel.Constant,
        use_inertia_derivative=True,
        inertia_derivative_max_norm=0.0,
        inertia_derivative_dt=1e-3,
        mass_properties_model=m13_py.mass_properties.MassPropertiesModel(
            stages=[
                dict(
                    mass_dry=80.0, mass_propellant=50.0,
                    Ixx_full=5.0, Iyy_full=60.0, Izz_full=60.0,
                    Ixx_empty=3.5, Iyy_empty=35.0, Izz_empty=35.0,
                    xcg_full=1.5, xcg_empty=1.2, burn_time=6.0,
                )
            ],
        ),
    )
    atmosphere = m13_py.atmosphere.AtmosphereModel(
        altitude_m=[0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0],
        pressure_Pa=[101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032],
        temperature_K=[288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08],
        density_kg_m3=[1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7],
        speed_of_sound_m_s=[340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0],
        latitude_rad=24.5 * D2R,
    )
    propulsion = m13_py.propulsion.PropulsionModel(
        time_data=[0.0, 0.1, 1.0, 4.0, 5.5, 6.0],
        thrust_data=(
            thrust_data
            if thrust_data is not None
            else [0.0, 1500.0, 1900.0, 1700.0, 200.0, 0.0]
        ),
        propellant_mass=50.0,
    )
    mach = [0.5, 1.0, 1.5, 2.0, 3.0, 5.0]
    alpha = [0.0, 5.0, 10.0, 15.0, 20.0]

    def grid(fn):
        return (
            np.array([[fn(m, a) for a in alpha] for m in mach])
            .flatten()
            .tolist()
        )

    aero = m13_py.aerodynamics.AerodynamicsModel(
        S_ref=0.05, L_ref=0.20, D_body=0.20,
        ca=m13_py.aerodynamics.BoundedGridInterpolator(
            [mach, alpha],
            grid(lambda m, a: 0.30 + 0.20 * math.exp(-((m - 1.0) ** 2) / 0.5)
                              - 0.002 * a),
        ),
        ca_has_reynolds=False,
        cn=m13_py.aerodynamics.BoundedGridInterpolator(
            [mach, alpha],
            grid(lambda m, a: 0.05 * a * (1.5 - 0.1 * m)),
        ),
        cm=m13_py.aerodynamics.BoundedGridInterpolator(
            [mach, alpha],
            grid(lambda m, a: -0.04 * a * (1.5 - 0.05 * m)),
        ),
        compute_fin_drag=False,
    )
    actuator = m13_py.actuator.ActuatorModel(
        tau_servo=0.025,
        delta_max=delta_max_deg * D2R,
        delta_min=-delta_max_deg * D2R,
        rate_max=rate_max_dps * D2R,
        n_actuators=4,
    )
    flight_phase = m13_py.flight_phase.FlightPhaseManager(
        burnout_time=6.0,
        launch_hold_s=0.0,
        burnout_phase_hold_s=0.0,
        stage_burnout_times=[6.0],
        auto_arm=True,
    )
    sim = m13_py.sim.Simulator(
        config=cfg,
        dynamics=dynamics,
        atmosphere=atmosphere,
        propulsion=propulsion,
        aerodynamics=aero,
        actuator=actuator,
        flight_phase=flight_phase,
    )
    half = math.pi / 4.0
    quat = np.array([math.cos(half), 0.0, math.sin(half), 0.0])
    sim.initialize(np.zeros(3), np.zeros(3), quat, np.zeros(3))
    return sim


# ---------------------------------------------------------------------------
# LBC-002 / LBC-005 — saturation telemetry exposed and accurate
# ---------------------------------------------------------------------------

def test_saturation_flags_zero_when_unstressed() -> None:
    """LBC-002 fix: snapshot exposes saturation booleans, defaulted False."""
    sim = _build_minimal_sim(delta_max_deg=15.0, rate_max_dps=300.0)
    sim.step([0.0, 0.0, 0.0, 0.0])
    snap = sim.snapshot
    assert hasattr(snap, "fin_pos_saturated")
    assert hasattr(snap, "fin_rate_saturated")
    assert hasattr(snap, "any_saturated")
    assert len(snap.fin_pos_saturated) == 4
    assert all(not b for b in snap.fin_pos_saturated)
    assert all(not b for b in snap.fin_rate_saturated)
    assert snap.any_saturated is False


def test_saturation_position_flag_set_when_clipped() -> None:
    """LBC-002 fix: commanding > delta_max trips the position bit."""
    # ±15° actuator, command ±25° → must clip and set the bit.
    sim = _build_minimal_sim(delta_max_deg=15.0, rate_max_dps=2000.0)
    cmd = 25.0 * D2R  # > delta_max
    # Need several steps for the first-order servo to reach saturation.
    for _ in range(50):
        sim.step([cmd, cmd, cmd, cmd])
    snap = sim.snapshot
    assert snap.any_saturated is True
    assert all(b for b in snap.fin_pos_saturated), \
        f"expected all 4 fins position-saturated; got {list(snap.fin_pos_saturated)}"


def test_saturation_rate_flag_set_under_aggressive_command() -> None:
    """LBC-002 fix: a step from -dmax to +dmax exceeds rate_max → flag set."""
    # Tight rate limit (50°/s) with 2 dt = 0.01 s steps from -15° to +15° → 30°
    # / 0.01 = 3000°/s rate demand, far above 50°/s → rate-saturated.
    sim = _build_minimal_sim(delta_max_deg=15.0, rate_max_dps=50.0)
    # Settle at -15° first.
    for _ in range(100):
        sim.step([-15.0 * D2R] * 4)
    # One aggressive step toward +15°.
    sim.step([15.0 * D2R] * 4)
    snap = sim.snapshot
    assert snap.any_saturated is True


def test_to_dict_includes_saturation_fields() -> None:
    """LBC-005 fix: ``snapshot.to_dict()`` exposes the new fields."""
    sim = _build_minimal_sim()
    sim.step([0.0, 0.0, 0.0, 0.0])
    d = sim.snapshot.to_dict()
    assert "fin_pos_saturated" in d
    assert "fin_rate_saturated" in d
    assert "any_saturated" in d
    assert "motor_anomaly" in d
    assert isinstance(d["fin_pos_saturated"], list)
    assert len(d["fin_pos_saturated"]) == 4


# ---------------------------------------------------------------------------
# LBC-003 — motor anomaly detection
# ---------------------------------------------------------------------------

def test_zero_thrust_at_profile_start_is_not_motor_anomaly() -> None:
    """A legal ignition ramp is not an execution-loss diagnostic.

    Time-based ``motor_on`` flips on at t=0 while a physical thrust curve may
    still start at 0 N.  ``motor_anomaly`` is reserved for the distinct case
    where the propulsion source requested positive base thrust but execution
    delivered no finite thrust.
    """
    sim = _build_minimal_sim(
        duration_s=0.5,
        thrust_data=[0.0, 0.0, 1900.0, 1700.0, 200.0, 0.0],
    )
    sim.step([0.0] * 4)
    snap = sim.snapshot
    # Snapshot is captured at t=0 (before integration): the motor schedule is
    # active, but the thrust authority itself has not risen above zero yet.
    assert snap.motor_on is True
    assert snap.thrust < 1e-9
    assert snap.motor_anomaly is False


def test_motor_anomaly_clears_once_thrust_ramps_up() -> None:
    """After a few steps, thrust > 0 and motor_anomaly resets to False."""
    sim = _build_minimal_sim(duration_s=0.5, dt=0.01)
    # Run 20 steps → t ≈ 0.2 s, well into the steady-thrust region.
    for _ in range(20):
        sim.step([0.0] * 4)
    snap = sim.snapshot
    assert snap.motor_on is True
    assert snap.thrust > 100.0  # well above zero-flag threshold
    assert snap.motor_anomaly is False


def test_motor_anomaly_false_when_motor_off() -> None:
    """After burnout, motor_on=False → anomaly stays False even with 0 thrust."""
    # Run past burnout (6 s).
    sim = _build_minimal_sim(duration_s=10.0, dt=0.05)
    sim.run(lambda _: [0.0] * 4)
    last_snap = sim.history[-1]
    assert last_snap.motor_on is False
    assert last_snap.motor_anomaly is False


# ---------------------------------------------------------------------------
# LBC-001 — log_history toggle
# ---------------------------------------------------------------------------

def test_history_disabled_does_not_grow() -> None:
    """LBC-001 fix: ``log_history=False`` keeps history empty."""
    sim = _build_minimal_sim(log_history=False, duration_s=0.5)
    sim.run(lambda _: [0.0] * 4)
    assert len(sim.history) == 0


def test_history_enabled_grows_with_min_dt() -> None:
    """``log_history=True`` + ``history_min_dt`` bounds the row count."""
    duration = 1.0
    min_dt = 0.1
    sim = _build_minimal_sim(
        log_history=True,
        history_min_dt=min_dt,
        duration_s=duration,
    )
    sim.run(lambda _: [0.0] * 4)
    n = len(sim.history)
    expected_max = int(duration / min_dt) + 2  # initial + final wiggle room
    assert 0 < n <= expected_max, f"history too long: {n} > {expected_max}"


# ---------------------------------------------------------------------------
# LBC-004 — fin_deflections reported correctly
# ---------------------------------------------------------------------------

def test_fin_deflections_track_command() -> None:
    """LBC-004 fix: snapshot reports the actuator-updated fin angle."""
    sim = _build_minimal_sim(delta_max_deg=15.0, rate_max_dps=2000.0)
    cmd = 5.0 * D2R
    for _ in range(50):
        sim.step([cmd, cmd, cmd, cmd])
    snap = sim.snapshot
    fin = np.asarray(snap.fin_deflections)
    # τ=0.025 s → after 0.5 s should be very close to commanded value.
    assert np.allclose(fin, cmd, atol=0.05 * D2R)
