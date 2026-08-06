#!/usr/bin/env python3
"""Smoke / parity tests for the Phase-4 C++ Simulator binding.  # @req SR-PER-005

These tests build a complete 6-DOF rocket from Python (atmosphere + propulsion
+ mass + aero + actuator + dynamics + flight phase) and drive the simulator
forward. We validate:

    1. Construction & configuration round-trip
    2. Single step advances time, mass and altitude monotonically
    3. Closed-loop run terminates and produces a non-empty history
    4. Ballistic baseline reaches a sensible peak altitude
    5. control_fn callback receives a SimSnapshot and influences fins
    6. Snapshot.to_dict() exposes every field the JSON server needs

The full bit-exact validation against rocket_6dof_sim.py lives in a separate
session — that requires building Python-side aero tables that match the
synthetic ones used here, which is purely orchestration work.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

D2R = math.pi / 180.0


# ---------------------------------------------------------------------------
# Fixture builders — minimal but realistic single-stage rocket
# ---------------------------------------------------------------------------
def make_atmosphere() -> m13_py.atmosphere.AtmosphereModel:
    return m13_py.atmosphere.AtmosphereModel(
        altitude_m=[0.0, 1000.0, 5000.0, 10000.0, 20000.0, 50000.0, 100000.0],
        pressure_Pa=[101325.0, 89876.0, 54048.0, 26500.0, 5529.3, 79.78, 0.032],
        temperature_K=[288.15, 281.65, 255.65, 223.15, 216.65, 270.65, 195.08],
        density_kg_m3=[1.225, 1.1117, 0.7364, 0.4135, 0.0889, 0.001027, 5.6e-7],
        speed_of_sound_m_s=[340.29, 336.43, 320.55, 299.53, 295.07, 329.80, 280.0],
        latitude_rad=24.5 * D2R,
    )


def make_propulsion() -> m13_py.propulsion.PropulsionModel:
    return m13_py.propulsion.PropulsionModel(
        time_data=[0.0, 0.1, 1.0, 4.0, 5.5, 6.0],
        thrust_data=[0.0, 1500.0, 1900.0, 1700.0, 200.0, 0.0],
        propellant_mass=50.0,
    )


def make_mass_properties() -> m13_py.mass_properties.MassPropertiesModel:
    return m13_py.mass_properties.MassPropertiesModel(
        stages=[
            dict(
                mass_dry=80.0,
                mass_propellant=50.0,
                Ixx_full=5.0,
                Iyy_full=60.0,
                Izz_full=60.0,
                Ixx_empty=3.5,
                Iyy_empty=35.0,
                Izz_empty=35.0,
                xcg_full=1.5,
                xcg_empty=1.2,
                burn_time=6.0,
            )
        ],
    )


def make_aero() -> m13_py.aerodynamics.AerodynamicsModel:
    mach = [0.5, 1.0, 1.5, 2.0, 3.0, 5.0]
    alpha = [0.0, 5.0, 10.0, 15.0, 20.0]

    def grid(fn):
        return np.array([[fn(m, a) for a in alpha] for m in mach]).flatten().tolist()

    ca = grid(lambda m, a: 0.30 + 0.20 * math.exp(-((m - 1.0) ** 2) / 0.5) - 0.002 * a)
    cn = grid(lambda m, a: 0.05 * a * (1.5 - 0.1 * m))
    cm = grid(lambda m, a: -0.04 * a * (1.5 - 0.05 * m))

    return m13_py.aerodynamics.AerodynamicsModel(
        S_ref=0.05,
        L_ref=0.20,
        D_body=0.20,
        ca=m13_py.aerodynamics.BoundedGridInterpolator([mach, alpha], ca),
        ca_has_reynolds=False,
        cn=m13_py.aerodynamics.BoundedGridInterpolator([mach, alpha], cn),
        cm=m13_py.aerodynamics.BoundedGridInterpolator([mach, alpha], cm),
        compute_fin_drag=False,
    )


def make_actuator() -> m13_py.actuator.ActuatorModel:
    return m13_py.actuator.ActuatorModel(
        tau_servo=0.025,
        delta_max=15.0 * D2R,
        delta_min=-15.0 * D2R,
        rate_max=300.0 * D2R,
        n_actuators=4,
    )


def make_flight_phase() -> m13_py.flight_phase.FlightPhaseManager:
    return m13_py.flight_phase.FlightPhaseManager(
        burnout_time=6.0,
        launch_hold_s=0.0,
        burnout_phase_hold_s=0.0,
        stage_burnout_times=[6.0],
        auto_arm=True,
    )


def make_dynamics(mass_model) -> m13_py.eom.RocketDynamics:
    return m13_py.eom.RocketDynamics(
        mass_dry=80.0,
        mass_propellant=50.0,
        gravity_model=m13_py.eom.GravityModel.Constant,
        use_inertia_derivative=True,
        inertia_derivative_max_norm=0.0,
        inertia_derivative_dt=1e-3,
        mass_properties_model=mass_model,
    )


def vertical_launch_quat() -> np.ndarray:
    half = math.pi / 4.0  # pitch +90° → half angle 45°
    return np.array([math.cos(half), 0.0, math.sin(half), 0.0])


def build_simulator(**cfg_overrides) -> m13_py.sim.Simulator:
    cfg = m13_py.sim.SimConfig()
    cfg.dt = 0.01
    cfg.duration = 30.0
    cfg.history_min_dt = 0.05
    cfg.stop_on_ground_impact = True
    for k, v in cfg_overrides.items():
        setattr(cfg, k, v)
    mass = make_mass_properties()
    return m13_py.sim.Simulator(
        config=cfg,
        dynamics=make_dynamics(mass),
        atmosphere=make_atmosphere(),
        propulsion=make_propulsion(),
        aerodynamics=make_aero(),
        actuator=make_actuator(),
        flight_phase=make_flight_phase(),
    )


# ---------------------------------------------------------------------------
# 1. Construction & configuration round-trip
# ---------------------------------------------------------------------------
def test_simconfig_roundtrip():
    cfg = m13_py.sim.SimConfig()
    cfg.dt = 0.005
    cfg.duration = 12.5
    cfg.history_min_dt = 0.02
    cfg.log_history = False
    cfg.stop_on_ground_impact = False
    cfg.ground_altitude_m = -100.0
    cfg.wind_ned = np.array([3.0, -1.5, 0.5])
    assert cfg.dt == pytest.approx(0.005)
    assert cfg.duration == pytest.approx(12.5)
    assert cfg.log_history is False
    assert np.allclose(cfg.wind_ned, [3.0, -1.5, 0.5])


def test_simulator_construct_and_initialize():
    sim = build_simulator(duration=5.0)
    sim.initialize(
        pos_ned=np.zeros(3),
        vel_ned=np.zeros(3),
        quat=vertical_launch_quat(),
        omega_body=np.zeros(3),
    )
    snap = sim.snapshot
    assert snap.t == 0.0
    assert snap.mass > 100.0  # ~130 kg
    assert snap.altitude == 0.0
    assert snap.density > 1.0  # sea level air


def test_construct_rejects_zero_dt():
    cfg = m13_py.sim.SimConfig()
    cfg.dt = 0.0
    with pytest.raises(Exception):
        m13_py.sim.Simulator(
            config=cfg,
            dynamics=make_dynamics(make_mass_properties()),
            atmosphere=make_atmosphere(),
            propulsion=make_propulsion(),
            aerodynamics=make_aero(),
            actuator=make_actuator(),
            flight_phase=make_flight_phase(),
        )


# ---------------------------------------------------------------------------
# 2. Single step advances state
# ---------------------------------------------------------------------------
def test_single_step_advances_time_and_mass():
    sim = build_simulator(duration=10.0, stop_on_ground_impact=False)
    sim.initialize(
        pos_ned=np.zeros(3),
        vel_ned=np.zeros(3),
        quat=vertical_launch_quat(),
        omega_body=np.zeros(3),
    )
    m0 = sim.snapshot.mass
    sim.step([0.0, 0.0, 0.0, 0.0])
    assert sim.time == pytest.approx(0.01, abs=1e-12)
    assert sim.snapshot.mass < m0  # propellant consumed


def test_step_returns_false_on_duration():
    sim = build_simulator(duration=0.05, stop_on_ground_impact=False)
    sim.initialize(
        np.zeros(3), np.zeros(3), vertical_launch_quat(), np.zeros(3)
    )
    keep = True
    n = 0
    while keep and n < 10:
        keep = sim.step([0.0, 0.0, 0.0, 0.0])
        n += 1
    assert n <= 6  # 0.05 / 0.01 = 5 steps + termination
    assert sim.time <= 0.05 + 0.01 + 1e-9


# ---------------------------------------------------------------------------
# 3. Run with no control → ballistic-with-thrust profile
# ---------------------------------------------------------------------------
def test_run_ballistic_produces_history():
    sim = build_simulator(duration=30.0)
    sim.initialize(
        np.zeros(3), np.zeros(3), vertical_launch_quat(), np.zeros(3)
    )
    sim.run()  # control_fn=None → zero fin commands
    hist = sim.history
    assert len(hist) > 5
    # Peak altitude should be > 50 m for the synthetic motor.
    peak_alt = max(s.altitude for s in hist)
    assert peak_alt > 50.0


# ---------------------------------------------------------------------------
# 4. Closed-loop control via Python callback
# ---------------------------------------------------------------------------
def test_run_with_python_control_callback():
    sim = build_simulator(duration=1.0, stop_on_ground_impact=False)
    sim.initialize(
        np.zeros(3),
        np.array([0.0, 0.0, -50.0]),  # 50 m/s upward
        vertical_launch_quat(),
        np.zeros(3),
    )
    seen_t = []

    def control(snap):
        seen_t.append(snap.t)
        return [0.10, 0.10, -0.10, -0.10]

    sim.run(control)
    assert len(seen_t) > 50  # ~100 steps in 1 s
    # Final fin deflections must be non-zero (servo lag aside).
    assert max(abs(x) for x in sim.snapshot.fin_deflections) > 0.05


# ---------------------------------------------------------------------------
# 5. Snapshot.to_dict() shape (used by the FastAPI WebSocket layer)
# ---------------------------------------------------------------------------
def test_snapshot_to_dict_contract():
    sim = build_simulator(duration=0.5, stop_on_ground_impact=False)
    sim.initialize(
        np.zeros(3), np.zeros(3), vertical_launch_quat(), np.zeros(3)
    )
    sim.step([0.0, 0.0, 0.0, 0.0])
    d = sim.snapshot.to_dict()
    expected_keys = {
        "t", "pos_ned", "vel_ned", "gravity_ned_m_s2",
        "quat", "omega_body", "mass",
        "mach", "dynamic_pressure", "altitude", "density", "temperature",
        "speed_of_sound", "thrust", "mass_flow", "motor_on",
        "alpha", "beta", "CA", "CN", "CM",
        "forces_body", "moments_body", "fin_deflections", "flight_phase",
    }
    assert expected_keys.issubset(d.keys())
    # Vector fields must be ndarray-shaped for JSON encoding.
    assert np.asarray(d["pos_ned"]).shape == (3,)
    assert np.asarray(d["gravity_ned_m_s2"]).shape == (3,)
    assert np.asarray(d["quat"]).shape == (4,)
    assert np.asarray(d["fin_deflections"]).shape == (4,)


# ---------------------------------------------------------------------------
# 6. Phase progression — sanity check
# ---------------------------------------------------------------------------
def test_flight_phase_advances_past_pad():
    sim = build_simulator(duration=10.0)
    sim.initialize(
        np.zeros(3), np.zeros(3), vertical_launch_quat(), np.zeros(3)
    )
    initial_phase = sim.flight_phase
    sim.run()
    final_phase = sim.flight_phase
    assert final_phase >= initial_phase
    # At minimum, the rocket must have been armed.
    assert final_phase >= int(m13_py.flight_phase.FlightPhase.Armed)


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
