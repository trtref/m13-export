#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 end-to-end proofs for the cruise acceleration-path gains.

The probe uses a 10 ms integration step and a deliberately unsaturated
three-loop controller.  A test is invalid if guidance, control, allocation, or
the physical actuator clips; this prevents a limited command from being
misreported as a dead operator input.
"""
from __future__ import annotations

from typing import Optional

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app

from _knob_influence_helpers import (
    INFLUENCE_CONTROL_PARAMS,
    INFLUENCE_TURBOFAN,
    assert_unmasked_closed_loop,
    max_position_delta_m,
    trace_rows,
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _cruise_run(
    client: TestClient,
    *,
    cruise_alt: float = 1500.0,
    k_alt_accel: Optional[float] = None,
    k_vz_accel: Optional[float] = None,
    carrier_altitude_m: float = 1520.0,
    carrier_pitch_deg: float = 0.0,
):
    gp: dict = {"cruise_altitude_m": cruise_alt}
    if k_alt_accel is not None:
        gp["k_alt_accel_mps2_per_m"] = k_alt_accel
    if k_vz_accel is not None:
        gp["k_vz_accel_mps2_per_mps"] = k_vz_accel
    return client.post(
        "/api/runs",
        json={
            "preset": "lrasm_lite",
            "mission_type": "cruise",
            "dt": 0.01,
            "duration": 20.0,
            "strict_physics_check": True,
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": carrier_altitude_m,
                "carrier_speed_mps": 220.0,
                "carrier_pitch_deg": carrier_pitch_deg,
            },
            "propulsion_override": INFLUENCE_TURBOFAN,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": INFLUENCE_CONTROL_PARAMS,
            "allocation_backend": "fins",
            "guidance_program": [
                {
                    "law_id": "cruise",
                    "guard": "manual",
                    "force_phase_override": True,
                }
            ],
            "guidance_params": gp,
            "target_pose": {"position_ned": [60000.0, 0.0, -50.0]},
            "stop_on_ground_impact": False,
            "history_min_dt": 0.05,
        },
    )


def _first_accel_z(response) -> float:
    for row in trace_rows(response):
        guidance = row["guidance"]
        if row.get("guidance_fired") and guidance.get("has_accel_cmd"):
            return float(guidance["accel_cmd_ned"][2])
    raise AssertionError("run produced no acceleration command")


@pytest.mark.essential
def test_k_alt_accel_field_accepted_by_wire(client: TestClient) -> None:
    response = _cruise_run(client, k_alt_accel=0.5)
    assert_unmasked_closed_loop(response)


@pytest.mark.essential
def test_k_vz_accel_field_accepted_by_wire(client: TestClient) -> None:
    response = _cruise_run(
        client,
        k_vz_accel=1.5,
        carrier_altitude_m=1500.0,
        carrier_pitch_deg=-5.0,
    )
    assert_unmasked_closed_loop(response)


def test_k_alt_accel_influence_under_three_loop(client: TestClient) -> None:
    baseline = _cruise_run(client, k_alt_accel=0.5)
    perturbed = _cruise_run(client, k_alt_accel=2.0)
    assert_unmasked_closed_loop(baseline)
    assert_unmasked_closed_loop(perturbed)

    # The vehicle starts 20 m above the band.  More altitude gain must command
    # more NED-down acceleration, and that command must reach the trajectory.
    assert _first_accel_z(perturbed) > _first_accel_z(baseline)
    delta_m = max_position_delta_m(baseline, perturbed)
    assert delta_m > 0.25, f"k_alt_accel moved the path only {delta_m:.6f} m"


def test_k_vz_accel_influence_under_three_loop(client: TestClient) -> None:
    common = {"carrier_altitude_m": 1500.0, "carrier_pitch_deg": -5.0}
    baseline = _cruise_run(client, k_vz_accel=1.5, **common)
    perturbed = _cruise_run(client, k_vz_accel=0.1, **common)
    assert_unmasked_closed_loop(baseline)
    assert_unmasked_closed_loop(perturbed)

    # Positive NED vertical speed is descent.  More damping must command a
    # stronger upward (more-negative NED-z) braking acceleration.
    assert _first_accel_z(baseline) < _first_accel_z(perturbed)
    delta_m = max_position_delta_m(baseline, perturbed)
    assert delta_m > 0.25, f"k_vz_accel moved the path only {delta_m:.6f} m"


def test_k_alt_accel_same_value_yields_identical_history(client: TestClient) -> None:
    first = _cruise_run(client, k_alt_accel=0.5)
    second = _cruise_run(client, k_alt_accel=0.5)
    assert first.status_code == second.status_code == 200
    assert first.json()["history"] == second.json()["history"]


def test_k_alt_accel_negative_rejected(client: TestClient) -> None:
    assert _cruise_run(client, k_alt_accel=-1.0).status_code == 422


def test_k_vz_accel_over_envelope_rejected(client: TestClient) -> None:
    assert _cruise_run(client, k_vz_accel=999.0).status_code == 422
