#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential-test backfill — GuidanceParams *CLOS / pursuit /
bang-bang* knobs.

Knobs covered (literal tokens — the Rule #99 gate greps these):
  - clos_kp                (law clos)          obs terminal_fpa_deg ~5.9 %
  - clos_kd                (law clos)          obs terminal_fpa_deg ~8.9 %
  - pure_pursuit_k         (law pure-pursuit)  obs peak_east_m      ~19.7 %
  - bang_bang_lambda       (law bang-bang)     obs switch schedule + RCS path
  - bang_bang_u_max_mps2   (law bang-bang)     obs command/pulses + RCS path

CLOS uses a moving crossing target; pure-pursuit uses a gentle static offset
(so the proportional gain bites un-saturated). Bang-bang uses a six-thruster
physical RCS whose declared 0.03 N.m authority equals force times moment arm
(10 N * 0.003 m). This keeps the controller unmasked and lets the test observe
the law's decision surface, switch timing, pulses, and resulting path directly.
``navigation_backend: "truth"`` for a clean causal chain.

Rule #59 (each knob): wire-accept + baseline + influence + determinism +
envelope-low + envelope-high.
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
    effective_accel_norms,
    max_position_delta_m,
    physical_six_axis_rcs_override,
    trace_rows,
)

@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _run(client: TestClient, *, law: str, gp: dict, allocation: str = "fins",
         target=(14000.0, -4000.0, -1500.0), target_vel=(0.0, 250.0, 0.0),
         launch_pitch_deg: float = 45.0, duration_s: float = 80.0):
    tp = {"position_ned": list(target)}
    if any(target_vel):
        tp["velocity_ned"] = list(target_vel)
    return client.post(
        "/api/runs",
        json={
            "preset": "patriot_pac3_lite",
            "dt": 0.02,
            "duration": duration_s,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "allocation_backend": allocation,
            "launch_pitch_deg": launch_pitch_deg,
            "guidance_program": [{"law_id": law, "guard": "manual"}],
            "guidance_params": gp,
            "target_pose": tp,
            "stop_on_ground_impact": True,
            "history_min_dt": 0.1,
        },
    )


def _clos_run(client: TestClient, *, kp: float, kd: float):
    return client.post(
        "/api/runs",
        json={
            "preset": "patriot_pac3_lite",
            "dt": 0.01,
            "duration": 20.0,
            "strict_physics_check": True,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": INFLUENCE_CONTROL_PARAMS,
            "allocation_backend": "fins",
            "launch_pitch_deg": 6.115,
            "guidance_program": [{
                "law_id": "clos",
                "guard": "manual",
                "force_phase_override": True,
            }],
            "guidance_params": {
                "clos_kp": kp,
                "clos_kd": kd,
                "accel_cmd_max": 500.0,
            },
            "target_pose": {
                "position_ned": [14000.0, 0.0, -1500.0],
                "velocity_ned": [0.0, 5.0, 0.0],
            },
            "stop_on_ground_impact": False,
            "history_min_dt": 0.05,
        },
    )


def _pure_pursuit_run(client: TestClient, *, gain: float):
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
                "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 220.0,
                "carrier_pitch_deg": 0.0,
            },
            "propulsion_override": INFLUENCE_TURBOFAN,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": INFLUENCE_CONTROL_PARAMS,
            "allocation_backend": "fins",
            "guidance_program": [{
                "law_id": "pure-pursuit",
                "guard": "manual",
                "force_phase_override": True,
            }],
            "guidance_params": {
                "pure_pursuit_k": gain,
                "accel_cmd_max": 100.0,
            },
            "target_pose": {"position_ned": [16000.0, 300.0, -6000.0]},
            "stop_on_ground_impact": False,
            "history_min_dt": 0.05,
        },
    )


_BANG_BANG_TARGET_POSITION = (5000.0, 100.0, -6000.0)
_BANG_BANG_TARGET_VELOCITY = (220.0, -10.0, 0.0)
_BANG_BANG_RCS_THRUST_N = 10.0
_BANG_BANG_RCS_ARM_M = 0.003
_BANG_BANG_RCS_MOMENT_NM = _BANG_BANG_RCS_THRUST_N * _BANG_BANG_RCS_ARM_M


def _bang_bang_rcs_override() -> dict:
    return physical_six_axis_rcs_override(
        thrust_n=_BANG_BANG_RCS_THRUST_N,
        arm_m=_BANG_BANG_RCS_ARM_M,
    )


def _bang_bang_run(client: TestClient, *, lam: float, u_max: float):
    return client.post(
        "/api/runs",
        json={
            "preset": "lrasm_lite",
            "mission_type": "cruise",
            "dt": 0.01,
            "duration": 10.0,
            "strict_physics_check": True,
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": 6000.0,
                "carrier_speed_mps": 220.0,
                "carrier_pitch_deg": 0.0,
            },
            "propulsion_override": INFLUENCE_TURBOFAN,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": {
                "three_loop_k_a": 0.05,
                "three_loop_k_q": 1.0,
                "three_loop_k_d": 0.5,
                "three_loop_q_cmd_max": 0.0,
                "three_loop_moment_max": [1.0, 5.0, 5.0],
            },
            "allocation_backend": "rcs",
            "allocation_params": {
                "rcs_moment_per_thruster_nm": _BANG_BANG_RCS_MOMENT_NM,
                "rcs_deadband_nm": 0.0,
            },
            "guidance_program": [{
                "law_id": "bang-bang",
                "guard": "manual",
                "force_phase_override": True,
            }],
            "guidance_params": {
                "bang_bang_lambda": lam,
                "bang_bang_u_max_mps2": u_max,
                "bang_bang_epsilon": 0.01,
            },
            "target_pose": {
                "position_ned": list(_BANG_BANG_TARGET_POSITION),
                "velocity_ned": list(_BANG_BANG_TARGET_VELOCITY),
            },
            "rcs_override": _bang_bang_rcs_override(),
            "stop_on_ground_impact": False,
            "history_min_dt": 0.02,
        },
    )


def _bang_bang_rows(response) -> list[dict]:
    rows = [
        row for row in trace_rows(response)
        if row.get("guidance_fired")
        and row["guidance"].get("has_bang_bang_diagnostics")
        and row["guidance"].get("has_accel_cmd")
    ]
    assert rows, "bang-bang run exposed no decision diagnostics"
    return rows


def _axis_durations_s(rows: list[dict], axis: int) -> dict[int, float]:
    durations = {-1: 0.0, 0: 0.0, 1: 0.0}
    for row in rows:
        state = int(row["guidance"]["bang_bang_axis_state"][axis])
        durations[state] += 0.02
    return durations


def _first_axis_transition_time_s(rows: list[dict], axis: int) -> Optional[float]:
    initial = int(rows[0]["guidance"]["bang_bang_axis_state"][axis])
    for row in rows[1:]:
        state = int(row["guidance"]["bang_bang_axis_state"][axis])
        if state != initial:
            return float(row["gnc_input_time_s"])
    return None


def _peak_east_m(history: list) -> float:
    if not history:
        return float("nan")
    return max(abs(float(s.get("pos_ned", s.get("position_ned", [0, 0, 0]))[1]))
               for s in history)


# =========================================================================== #
# clos_kp / clos_kd  (law clos — command-to-LOS beam-rider PD gains)           #
# =========================================================================== #
@pytest.mark.essential
def test_clos_wire_accept(client: TestClient) -> None:
    assert_unmasked_closed_loop(_clos_run(client, kp=0.01, kd=0.0))


def test_clos_kp_influence(client: TestClient) -> None:
    baseline = _clos_run(client, kp=0.01, kd=0.0)
    perturbed = _clos_run(client, kp=0.10, kd=0.0)
    assert_unmasked_closed_loop(baseline)
    assert_unmasked_closed_loop(perturbed)
    assert max(effective_accel_norms(perturbed)) > max(effective_accel_norms(baseline))
    delta_m = max_position_delta_m(baseline, perturbed)
    assert delta_m > 0.1, f"clos_kp moved the path only {delta_m:.6f} m"


def test_clos_kp_determinism(client: TestClient) -> None:
    first = _clos_run(client, kp=0.01, kd=0.0)
    second = _clos_run(client, kp=0.01, kd=0.0)
    assert first.json()["history"] == second.json()["history"]


def test_clos_kp_envelope(client: TestClient) -> None:
    lo = _run(client, law="clos", gp={"clos_kp": 0.0})
    hi = _run(client, law="clos", gp={"clos_kp": 101.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


def test_clos_kd_influence(client: TestClient) -> None:
    baseline = _clos_run(client, kp=0.01, kd=0.0)
    perturbed = _clos_run(client, kp=0.01, kd=0.5)
    assert_unmasked_closed_loop(baseline)
    assert_unmasked_closed_loop(perturbed)
    assert max(effective_accel_norms(perturbed)) > max(effective_accel_norms(baseline))
    delta_m = max_position_delta_m(baseline, perturbed)
    assert delta_m > 0.1, f"clos_kd moved the path only {delta_m:.6f} m"


def test_clos_kd_determinism(client: TestClient) -> None:
    first = _clos_run(client, kp=0.01, kd=0.5)
    second = _clos_run(client, kp=0.01, kd=0.5)
    assert first.json()["history"] == second.json()["history"]


def test_clos_kd_envelope(client: TestClient) -> None:
    lo = _run(client, law="clos", gp={"clos_kd": -1.0})
    hi = _run(client, law="clos", gp={"clos_kd": 101.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# pure_pursuit_k  (law pure-pursuit — velocity-realignment gain)               #
# Gentle static offset so the gain bites below the accel-cap saturation.       #
# =========================================================================== #
@pytest.mark.essential
def test_pure_pursuit_wire_accept(client: TestClient) -> None:
    assert_unmasked_closed_loop(_pure_pursuit_run(client, gain=0.3))


def test_pure_pursuit_k_influence(client: TestClient) -> None:
    baseline = _pure_pursuit_run(client, gain=0.3)
    perturbed = _pure_pursuit_run(client, gain=8.0)
    assert_unmasked_closed_loop(baseline)
    assert_unmasked_closed_loop(perturbed)
    assert max(effective_accel_norms(perturbed)) > max(effective_accel_norms(baseline))
    assert _peak_east_m(perturbed.json()["history"]) > _peak_east_m(baseline.json()["history"])
    delta_m = max_position_delta_m(baseline, perturbed)
    assert delta_m > 1.0, f"pure_pursuit_k moved the path only {delta_m:.6f} m"


def test_pure_pursuit_k_determinism(client: TestClient) -> None:
    first = _pure_pursuit_run(client, gain=2.0)
    second = _pure_pursuit_run(client, gain=2.0)
    assert first.json()["history"] == second.json()["history"]


def test_pure_pursuit_k_envelope(client: TestClient) -> None:
    lo = _run(client, law="pure-pursuit", gp={"pure_pursuit_k": 0.0})
    hi = _run(client, law="pure-pursuit", gp={"pure_pursuit_k": 21.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# bang_bang_lambda / bang_bang_u_max_mps2  (law bang-bang, blended allocator)  #
# Switching surface s = ẏ + λ·y; u = ±u_max outside the deadband.              #
# =========================================================================== #
@pytest.mark.essential
def test_bang_bang_wire_accept(client: TestClient) -> None:
    response = _bang_bang_run(client, lam=0.2, u_max=0.4)
    assert_unmasked_closed_loop(response)
    rows = _bang_bang_rows(response)
    assert rows[0]["guidance"]["diagnostic_kind"] == 3
    assert response.json()["rcs"]["total_firings"] > 0


def test_bang_bang_lambda_influence(client: TestClient) -> None:
    low = _bang_bang_run(client, lam=0.05, u_max=0.4)
    high = _bang_bang_run(client, lam=0.2, u_max=0.4)
    assert_unmasked_closed_loop(low)
    assert_unmasked_closed_loop(high)
    low_rows = _bang_bang_rows(low)
    high_rows = _bang_bang_rows(high)

    # At release: y_east=100 m and ydot_east=-10 m/s, so
    # s=-10+lambda*100. The low gain must select minus-fire (-5), while
    # the high gain must select plus-fire (+10). These values are emitted by
    # the exact C++ law invocation, not reconstructed from down-sampled state.
    low_first = low_rows[0]["guidance"]
    high_first = high_rows[0]["guidance"]
    assert low_first["bang_bang_switching_surface"][1] == pytest.approx(-5.0)
    assert high_first["bang_bang_switching_surface"][1] == pytest.approx(10.0)
    assert low_first["bang_bang_axis_state"][1] == -1
    assert high_first["bang_bang_axis_state"][1] == 1
    assert low_first["accel_cmd_ned"][1] == pytest.approx(-0.4)
    assert high_first["accel_cmd_ned"][1] == pytest.approx(0.4)

    low_durations = _axis_durations_s(low_rows, axis=1)
    high_durations = _axis_durations_s(high_rows, axis=1)
    assert low_durations[-1] > 9.5 and low_durations[1] == 0.0
    assert 4.0 < high_durations[1] < 6.0
    assert 4.0 < high_durations[-1] < 6.0
    assert _first_axis_transition_time_s(low_rows, axis=1) is None
    high_transition = _first_axis_transition_time_s(high_rows, axis=1)
    assert high_transition is not None and 4.0 < high_transition < 6.0

    # Thrusters 4/5 are the declared +yaw/-yaw pair. The low-lambda run fires
    # only one direction; the high-lambda run fires both around the switch.
    low_firings = low.json()["rcs"]["firing_counts"]
    high_firings = high.json()["rcs"]["firing_counts"]
    assert low_firings[4] == 0 and low_firings[5] > 900
    assert high_firings[4] > 400 and high_firings[5] > 400

    delta_m = max_position_delta_m(low, high)
    assert delta_m > 0.5, f"bang_bang_lambda moved the RCS path only {delta_m:.6f} m"


def test_bang_bang_lambda_determinism(client: TestClient) -> None:
    first = _bang_bang_run(client, lam=0.2, u_max=0.4).json()
    second = _bang_bang_run(client, lam=0.2, u_max=0.4).json()
    assert first["history"] == second["history"]
    assert first["rcs"] == second["rcs"]


def test_bang_bang_lambda_envelope(client: TestClient) -> None:
    lo = _run(client, law="bang-bang", gp={"bang_bang_lambda": 0.0}, allocation="blended")
    hi = _run(client, law="bang-bang", gp={"bang_bang_lambda": 11.0}, allocation="blended")
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


def test_bang_bang_u_max_mps2_influence(client: TestClient) -> None:
    low = _bang_bang_run(client, lam=0.2, u_max=0.1)
    high = _bang_bang_run(client, lam=0.2, u_max=2.0)
    assert_unmasked_closed_loop(low)
    assert_unmasked_closed_loop(high)
    low_rows = _bang_bang_rows(low)
    high_rows = _bang_bang_rows(high)

    # U_max must scale the emitted acceleration without changing the initial
    # switching decision itself.
    low_first = low_rows[0]["guidance"]
    high_first = high_rows[0]["guidance"]
    assert low_first["bang_bang_switching_surface"] == pytest.approx(
        high_first["bang_bang_switching_surface"]
    )
    assert low_first["bang_bang_axis_state"] == high_first["bang_bang_axis_state"]
    assert low_first["accel_cmd_ned"][1] == pytest.approx(0.1)
    assert high_first["accel_cmd_ned"][1] == pytest.approx(2.0)

    # The low request stays below the RCS valve threshold on yaw; the high
    # request produces real +yaw/-yaw firings and therefore a physical delta.
    low_firings = low.json()["rcs"]["firing_counts"]
    high_firings = high.json()["rcs"]["firing_counts"]
    assert low_firings[4] == 0 and low_firings[5] == 0
    assert high_firings[4] > 400 and high_firings[5] > 400
    assert high.json()["rcs"]["propellant_consumed_kg"] > low.json()["rcs"]["propellant_consumed_kg"]

    delta_m = max_position_delta_m(low, high)
    assert delta_m > 0.2, f"bang_bang_u_max_mps2 moved the RCS path only {delta_m:.6f} m"


def test_bang_bang_u_max_mps2_determinism(client: TestClient) -> None:
    first = _bang_bang_run(client, lam=0.2, u_max=2.0).json()
    second = _bang_bang_run(client, lam=0.2, u_max=2.0).json()
    assert first["history"] == second["history"]
    assert first["rcs"] == second["rcs"]


def test_bang_bang_u_max_mps2_envelope(client: TestClient) -> None:
    lo = _run(client, law="bang-bang", gp={"bang_bang_u_max_mps2": 0.0}, allocation="blended")
    hi = _run(client, law="bang-bang", gp={"bang_bang_u_max_mps2": 201.0}, allocation="blended")
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)
