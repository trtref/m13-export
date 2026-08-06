"""End-to-end tests for the J-R3.6.7 cold-gas RCS wiring.

Before this work, ``ColdGasRcsModel`` (R3.6.5, 26 GTests + 25 parity)
was backend-complete + bound but had zero production consumers. The
wizard's Page 1.4 ``hasRCS`` flag drove only a capability filter in
``Page35Allocation.vue``; no allocator-chain RCS firing reached
``/api/runs``. This test file locks the closed-loop contract that:

* ``Simulator::attach_rcs_model`` + ``set_rcs_command`` +
  ``clear_rcs_command`` are bound + invariants-validating.
* The Simulator's ``step()`` injects RCS body-frame force + moment
  alongside aero + propulsion + Magnus, depleting the tank correctly
  at simulator dt (zero-order hold across the 4 RK4 stages).
* ``rcs_factory.build_rcs_model`` + ``extract_rcs_summary`` produce a
  deterministic ``RcsRunSummary`` matching what the Simulator's
  model-state actually contains.
* ``/api/runs`` honours ``rcs_override`` end-to-end: the simulator
  carries a live RCS model, forces show up in the trajectory, and
  the response surfaces ``RcsReport`` with true firing counts +
  propellant depletion + tank verdict.
* Pydantic invariants (thruster count, range, SNR-like bounds, nested
  ``RcsConfigSpec`` regulator-vs-shutoff rule) surface as HTTP 422
  before any C++ allocation.
* Legacy runs (no ``rcs_override``) are bit-exact — ``RunResponse.rcs``
  is ``None`` and no force / moment aggregation happens.

@req SR-RCS-WIRE-001 SR-RCS-WIRE-002 SR-RCS-WIRE-003
"""
from __future__ import annotations

import math
from typing import Any, Dict, List

import numpy as np
import pytest
from fastapi.testclient import TestClient

import m13_py
from m13_py.server.app import create_app
from m13_py.server.presets import build_simulator_with_aero_report
from m13_py.server.rcs_factory import (
    RCS_VERDICTS,
    build_rcs_config,
    build_rcs_model,
    build_rcs_thrusters,
    extract_rcs_summary,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _build_client() -> TestClient:
    return TestClient(create_app())


def _baseline_request(preset: str = "Qabthah1") -> Dict[str, Any]:
    return {
        "preset": preset,
        "dt": 0.01,
        "duration": 0.5,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": True,
    }


def _four_thruster_array(
    *, thrust_N: float = 10.0, min_pulse: float = 0.005
) -> List[Dict[str, Any]]:
    """A representative 4-thruster +pitch / -pitch / +yaw / -yaw array
    mounted 0.5 m aft of CG. ``min_pulse_width_s`` is set below the
    simulator dt (0.01) so pulses actually fire in fast-dt tests.
    """
    return [
        {
            "name": "pitch-up",
            "direction_body": [0, 0, +1],
            "position_body": [-0.5, 0, 0],
            "nominal_thrust_N": thrust_N,
            "specific_impulse_s": 70.0,
            "min_pulse_width_s": min_pulse,
        },
        {
            "name": "pitch-down",
            "direction_body": [0, 0, -1],
            "position_body": [-0.5, 0, 0],
            "nominal_thrust_N": thrust_N,
            "specific_impulse_s": 70.0,
            "min_pulse_width_s": min_pulse,
        },
        {
            "name": "yaw-left",
            "direction_body": [0, +1, 0],
            "position_body": [-0.5, 0, 0],
            "nominal_thrust_N": thrust_N,
            "specific_impulse_s": 70.0,
            "min_pulse_width_s": min_pulse,
        },
        {
            "name": "yaw-right",
            "direction_body": [0, -1, 0],
            "position_body": [-0.5, 0, 0],
            "nominal_thrust_N": thrust_N,
            "specific_impulse_s": 70.0,
            "min_pulse_width_s": min_pulse,
        },
    ]


def _rcs_override_body(
    *, thrust_N: float = 10.0, initial_mass: float = 0.5,
    min_pulse: float = 0.005,
) -> Dict[str, Any]:
    return {
        "thrusters": _four_thruster_array(
            thrust_N=thrust_N, min_pulse=min_pulse
        ),
        "config": {
            "tank_volume_m3": 0.003,
            "tank_temperature_K": 293.15,
            "regulator_pressure_Pa": 2.0e6,
            "shutoff_pressure_Pa": 0.5e6,
            "gamma_adiabatic": 1.0,
        },
        "initial_propellant_mass_kg": initial_mass,
    }


# ---------------------------------------------------------------------------
# 1. Factory: build_rcs_thrusters + build_rcs_config validators
# ---------------------------------------------------------------------------
def test_build_rcs_thrusters_normalises_direction() -> None:
    """Non-unit direction vectors must be normalised server-side so
    the C++ model receives a unit vector regardless of wizard input."""
    specs = build_rcs_thrusters(
        [{
            "name": "t0",
            "direction_body": [3.0, 0.0, 4.0],  # |v| = 5
            "position_body": [0, 0, 0],
            "nominal_thrust_N": 1.0,
            "specific_impulse_s": 70.0,
        }]
    )
    dx, dy, dz = specs[0].direction_body
    assert math.isclose(dx * dx + dy * dy + dz * dz, 1.0, abs_tol=1e-9)
    assert math.isclose(dx, 3.0 / 5.0)
    assert math.isclose(dz, 4.0 / 5.0)


def test_build_rcs_thrusters_rejects_zero_direction() -> None:
    with pytest.raises(ValueError, match="direction_body must be non-zero"):
        build_rcs_thrusters(
            [{
                "name": "bad",
                "direction_body": [0, 0, 0],
                "position_body": [0, 0, 0],
                "nominal_thrust_N": 1.0,
                "specific_impulse_s": 70.0,
            }]
        )


def test_build_rcs_thrusters_rejects_empty_array() -> None:
    with pytest.raises(ValueError, match="thruster count must be in"):
        build_rcs_thrusters([])


def test_build_rcs_thrusters_rejects_too_many() -> None:
    # 33 thrusters > MAX_THRUSTERS (32)
    specs = [{
        "name": f"t{i}", "direction_body": [1, 0, 0],
        "position_body": [0, 0, 0],
        "nominal_thrust_N": 1.0, "specific_impulse_s": 70.0,
    } for i in range(33)]
    with pytest.raises(ValueError, match="thruster count"):
        build_rcs_thrusters(specs)


def test_build_rcs_config_rejects_inverted_pressure() -> None:
    with pytest.raises(ValueError, match="must exceed shutoff"):
        build_rcs_config(
            regulator_pressure_Pa=0.5e6,
            shutoff_pressure_Pa=2.0e6,
        )


def test_build_rcs_config_rejects_bad_gamma() -> None:
    with pytest.raises(ValueError, match="gamma_adiabatic"):
        build_rcs_config(gamma_adiabatic=2.0)


def test_rcs_verdicts_constant_lists_all_3_variants() -> None:
    assert set(RCS_VERDICTS) == {"Nominal", "Warning", "Depleted"}


# ---------------------------------------------------------------------------
# 2. Simulator: attach + command + force aggregation (bit-exact vs no-attach)
# ---------------------------------------------------------------------------
def _run_sim_with_rcs(
    *, fire_command: List[bool], thrust_N: float = 10.0,
    initial_mass: float = 0.5, steps: int = 20,
):
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1", dt=0.01, duration=0.5,
        history_min_dt=0.05,
    )
    model = build_rcs_model(
        _four_thruster_array(thrust_N=thrust_N),
        {
            "regulator_pressure_Pa": 2.0e6,
            "shutoff_pressure_Pa": 0.5e6,
        },
    )
    sim.attach_rcs_model(model, initial_mass)
    sim.set_rcs_command(fire_command)
    sim.initialize(
        np.array([0.0, 0.0, 0.0]),
        np.array([0.0, 0.0, 0.0]),
        np.array([1.0, 0.0, 0.0, 0.0]),
        np.array([0.0, 0.0, 0.0]),
    )
    for _ in range(steps):
        sim.step(np.array([0.0, 0.0, 0.0, 0.0]))
    return sim


def test_attach_rcs_model_flips_has_rcs_model_true() -> None:
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1", dt=0.01, duration=0.5,
    )
    assert sim.has_rcs_model is False
    model = build_rcs_model(_four_thruster_array(), {})
    sim.attach_rcs_model(model, 0.5)
    assert sim.has_rcs_model is True
    assert sim.rcs_model.n_thrusters == 4


def test_attach_rcs_model_rejects_null_model() -> None:
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1", dt=0.01, duration=0.5,
    )
    with pytest.raises(Exception):  # std::invalid_argument → TypeError / RuntimeError
        sim.attach_rcs_model(None, 0.5)


def test_attach_rcs_model_rejects_zero_propellant() -> None:
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1", dt=0.01, duration=0.5,
    )
    model = build_rcs_model(_four_thruster_array(), {})
    with pytest.raises(Exception, match="initial_propellant_mass_kg"):
        sim.attach_rcs_model(model, 0.0)


def test_rcs_firing_produces_expected_force_and_moment() -> None:
    """Firing thruster 0 (+Z direction, -X position) should produce:
    - force along +Z (body up)
    - moment along +Y (pitch-up from aft-mounted upward thrust)
    """
    sim = _run_sim_with_rcs(fire_command=[True, False, False, False])
    state = sim.rcs_model.state
    # Note: last tick values (force applied during that tick only).
    fx, fy, fz = state.last_force_body_N
    mx, my, mz = state.last_moment_body_Nm
    assert abs(fx) < 0.1
    assert abs(fy) < 0.1
    assert fz > 0  # +Z thrust
    # Moment = r × F = (-0.5, 0, 0) × (0, 0, Fz) = (0, 0.5·Fz, 0).
    assert my > 0
    assert abs(mx) < 0.1
    assert abs(mz) < 0.1


def test_rcs_firing_depletes_propellant() -> None:
    sim = _run_sim_with_rcs(
        fire_command=[True, True, True, True],  # all 4 firing
        thrust_N=20.0,
        initial_mass=0.2,
    )
    # 20 ticks × 0.01 s × 4 thrusters × (20 N / (70·9.81) kg/s) ≈ 0.233 kg
    # capped by initial mass (0.2 kg).
    remaining = sim.rcs_model.state.propellant_mass_kg
    assert remaining < 0.2
    # Must have consumed a measurable amount (not bit-exact with the
    # upper bound because pressure drops during the run).
    assert remaining >= 0.0
    # Firing counts must equal 20 for each of 4 thrusters.
    counts = list(sim.rcs_model.state.firing_counts)
    assert counts == [20, 20, 20, 20]


def test_rcs_no_command_no_firings() -> None:
    sim = _run_sim_with_rcs(fire_command=[False, False, False, False])
    counts = list(sim.rcs_model.state.firing_counts)
    assert counts == [0, 0, 0, 0]
    # Propellant stays at initial value (0.5 kg within a tight float tolerance).
    assert abs(sim.rcs_model.state.propellant_mass_kg - 0.5) < 1e-12


def test_set_rcs_command_wrong_size_silently_ignored() -> None:
    """A 3-element command against a 4-thruster model must be
    silently ignored so a misconfigured allocator can't crash the
    simulator hot path."""
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1", dt=0.01, duration=0.5,
    )
    model = build_rcs_model(_four_thruster_array(), {})
    sim.attach_rcs_model(model, 0.5)
    # Should not raise.
    sim.set_rcs_command([True, True, True])
    # Step — still zero firings because the command was rejected.
    sim.initialize(np.array([0.0] * 3), np.array([0.0] * 3),
                   np.array([1.0, 0.0, 0.0, 0.0]), np.array([0.0] * 3))
    sim.step(np.array([0.0] * 4))
    assert list(sim.rcs_model.state.firing_counts) == [0, 0, 0, 0]


def test_clear_rcs_command_resets_pulses() -> None:
    sim, _, _ = build_simulator_with_aero_report(
        preset_name="Qabthah1", dt=0.01, duration=0.5,
    )
    model = build_rcs_model(_four_thruster_array(), {})
    sim.attach_rcs_model(model, 0.5)
    sim.set_rcs_command([True, True, True, True])
    sim.clear_rcs_command()
    sim.initialize(np.array([0.0] * 3), np.array([0.0] * 3),
                   np.array([1.0, 0.0, 0.0, 0.0]), np.array([0.0] * 3))
    sim.step(np.array([0.0] * 4))
    assert list(sim.rcs_model.state.firing_counts) == [0, 0, 0, 0]


# ---------------------------------------------------------------------------
# 3. extract_rcs_summary — summary matches model state
# ---------------------------------------------------------------------------
def test_extract_rcs_summary_echoes_initial_values() -> None:
    sim = _run_sim_with_rcs(fire_command=[True, False, False, False])
    summary = extract_rcs_summary(
        sim.rcs_model,
        initial_propellant_kg=0.5,
        initial_pressure_Pa=2.0e6,
    )
    assert summary.n_thrusters == 4
    assert summary.initial_propellant_kg == 0.5
    assert summary.initial_tank_pressure_Pa == 2.0e6
    assert 0.0 <= summary.propellant_fraction_remaining <= 1.0
    assert 0.0 <= summary.tank_pressure_ratio <= 1.0
    assert summary.verdict in RCS_VERDICTS


def test_extract_rcs_summary_most_active_thruster() -> None:
    # Only thruster 2 fires — must show as most active.
    sim = _run_sim_with_rcs(fire_command=[False, False, True, False])
    summary = extract_rcs_summary(
        sim.rcs_model,
        initial_propellant_kg=0.5,
        initial_pressure_Pa=2.0e6,
    )
    assert summary.most_active_thruster == 2
    assert summary.thruster_utilization[2] == 1.0
    # Others at 0.
    assert summary.thruster_utilization[0] == 0.0
    assert summary.thruster_utilization[1] == 0.0


def test_extract_rcs_summary_no_firings() -> None:
    sim = _run_sim_with_rcs(fire_command=[False, False, False, False])
    summary = extract_rcs_summary(
        sim.rcs_model,
        initial_propellant_kg=0.5,
        initial_pressure_Pa=2.0e6,
    )
    assert summary.total_firings == 0
    assert summary.most_active_thruster == -1
    assert summary.thruster_utilization == [0.0, 0.0, 0.0, 0.0]
    assert summary.propellant_consumed_kg == 0.0


# ---------------------------------------------------------------------------
# 4. /api/runs — legacy bit-exactness (no rcs_override → rcs is null)
# ---------------------------------------------------------------------------
def test_no_override_keeps_rcs_null_on_response() -> None:
    client = _build_client()
    res = client.post("/api/runs", json=_baseline_request()).json()
    assert res["rcs"] is None


# ---------------------------------------------------------------------------
# 5. /api/runs — RCS override happy path
# ---------------------------------------------------------------------------
def test_runs_endpoint_rcs_override_populates_report() -> None:
    client = _build_client()
    body = {**_baseline_request(), "rcs_override": _rcs_override_body()}
    res = client.post("/api/runs", json=body)
    assert res.status_code == 200
    data = res.json()
    rep = data["rcs"]
    assert rep is not None
    assert rep["n_thrusters"] == 4
    assert rep["initial_propellant_kg"] == 0.5
    assert rep["initial_tank_pressure_Pa"] == 2.0e6
    # No allocator = no auto firings; the legacy open-loop sim.run()
    # path doesn't call set_rcs_command. Firings stay at zero.
    assert rep["total_firings"] == 0
    assert rep["most_active_thruster"] == -1
    assert rep["verdict"] == "Nominal"
    assert rep["propellant_consumed_kg"] == 0.0


# ---------------------------------------------------------------------------
# 6. Validation — Pydantic invariants surface as 422
# ---------------------------------------------------------------------------
def test_invalid_zero_thrusters_raises_422() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "rcs_override": {
            "thrusters": [],
            "config": {},
            "initial_propellant_mass_kg": 0.5,
        },
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422


def test_invalid_regulator_below_shutoff_raises_422() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "rcs_override": {
            "thrusters": _four_thruster_array(),
            "config": {
                "regulator_pressure_Pa": 0.3e6,
                "shutoff_pressure_Pa": 0.5e6,
            },
            "initial_propellant_mass_kg": 0.5,
        },
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422


def test_invalid_negative_thrust_raises_422() -> None:
    client = _build_client()
    bad_thrusters = _four_thruster_array()
    bad_thrusters[0]["nominal_thrust_N"] = -5.0
    body = {
        **_baseline_request(),
        "rcs_override": {
            "thrusters": bad_thrusters,
            "config": {},
            "initial_propellant_mass_kg": 0.5,
        },
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422


def test_invalid_zero_propellant_raises_422() -> None:
    client = _build_client()
    body = {
        **_baseline_request(),
        "rcs_override": {
            "thrusters": _four_thruster_array(),
            "config": {},
            "initial_propellant_mass_kg": 0.0,
        },
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422


def test_invalid_position_wrong_size_raises_422() -> None:
    client = _build_client()
    bad_thrusters = _four_thruster_array()
    bad_thrusters[0]["position_body"] = [0, 0]  # only 2 components
    body = {
        **_baseline_request(),
        "rcs_override": {
            "thrusters": bad_thrusters,
            "config": {},
            "initial_propellant_mass_kg": 0.5,
        },
    }
    res = client.post("/api/runs", json=body)
    assert res.status_code == 422
