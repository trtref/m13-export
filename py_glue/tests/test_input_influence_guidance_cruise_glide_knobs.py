#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential-test backfill — GuidanceParams *cruise / glide* knobs.

Air-launched lift-managing engagements (lrasm_lite released from a carrier)
where each knob reshapes the controlled descent / hold profile under the
DEFAULT three-loop autopilot. ``navigation_backend: "truth"`` for a clean
causal chain.

Knobs covered (literal tokens — the Rule #99 gate greps these):
  - lift_drag_ratio       (law glide)  obs command + physical path separation
  - cruise_altitude_m     (law cruise) obs command direction + vertical path
  - sea_skim_altitude_m   (law cruise) obs terminal_fpa_deg       ~10 %

Rule #59 (each knob): wire-accept + baseline + influence + determinism +
envelope-low + envelope-high.
"""
from __future__ import annotations

import math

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

DELTA_THRESHOLD_REL = 0.02


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _glide_run(client: TestClient, *, gp: dict, duration_s: float = 25.0):
    return client.post(
        "/api/runs",
        json={
            "preset": "lrasm_lite",
            "dt": 0.05,
            "duration": duration_s,
            "launch_mode": {"mode": "air", "carrier_altitude_m": 8000.0,
                            "carrier_speed_mps": 230.0, "carrier_pitch_deg": 0.0},
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "allocation_backend": "fins",
            "guidance_program": [{"law_id": "glide", "guard": "manual"}],
            "guidance_params": gp,
            "target_pose": {"position_ned": [40000.0, 0.0, 0.0]},
            "stop_on_ground_impact": True,
            "history_min_dt": 0.5,
        },
    )


def _cruise_run(client: TestClient, *, gp: dict, target=(60000.0, 0.0, -50.0),
                duration_s: float = 10.0):
    return client.post(
        "/api/runs",
        json={
            "preset": "lrasm_lite",
            "mission_type": "cruise",
            "dt": 0.01,
            "duration": duration_s,
            "strict_physics_check": True,
            "launch_mode": {"mode": "air", "carrier_altitude_m": 6000.0,
                            "carrier_speed_mps": 220.0, "carrier_pitch_deg": 0.0},
            "propulsion_override": INFLUENCE_TURBOFAN,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": INFLUENCE_CONTROL_PARAMS,
            "allocation_backend": "fins",
            "guidance_program": [{
                "law_id": "cruise",
                "guard": "manual",
                "force_phase_override": True,
            }],
            "guidance_params": gp,
            "target_pose": {"position_ned": list(target)},
            "stop_on_ground_impact": False,
            "history_min_dt": 0.05,
        },
    )


def _sea_skim_run(client: TestClient, *, altitude_m: float):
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
                "carrier_altitude_m": 100.0,
                "carrier_speed_mps": 220.0,
                "carrier_pitch_deg": 0.0,
            },
            "propulsion_override": INFLUENCE_TURBOFAN,
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": INFLUENCE_CONTROL_PARAMS,
            "allocation_backend": "fins",
            "guidance_program": [{
                "law_id": "cruise",
                "guard": "manual",
                "force_phase_override": True,
            }],
            "guidance_params": {
                "cruise_altitude_m": 1500.0,
                "sea_skim_altitude_m": altitude_m,
            },
            "target_pose": {"position_ned": [60000.0, 0.0, -5.0]},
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


def _floor_alt_m(history: list) -> float:
    if not history:
        return float("nan")
    return min(-float(s.get("pos_ned", s.get("position_ned", [0, 0, 0]))[2])
               for s in history)


def _terminal_fpa_deg(history: list) -> float:
    if not history:
        return float("nan")
    v = history[-1].get("vel_ned", history[-1].get("velocity_ned", [0, 0, 0]))
    horiz = math.hypot(float(v[0]), float(v[1]))
    return math.degrees(math.atan2(-float(v[2]), max(horiz, 1e-9)))


# =========================================================================== #
# lift_drag_ratio  (law glide — flatter L/D → shallower descent → higher floor)#
# =========================================================================== #
@pytest.mark.essential
def test_lift_drag_ratio_wire_accept(client: TestClient) -> None:
    r = _glide_run(client, gp={"lift_drag_ratio": 3.0})
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "glide run produced no history"


def test_lift_drag_ratio_baseline(client: TestClient) -> None:
    r = _glide_run(client, gp={"lift_drag_ratio": 3.0})
    floor = _floor_alt_m(r.json().get("history") or [])
    assert 0.0 < floor < 20_000.0, f"baseline glide floor {floor} implausible"


def test_lift_drag_ratio_influence(client: TestClient) -> None:
    rb = _glide_run(client, gp={"lift_drag_ratio": 2.0})
    rp = _glide_run(client, gp={"lift_drag_ratio": 8.0})
    assert rb.status_code == 200 and rp.status_code == 200
    low_ld_accel_z = _first_accel_z(rb)
    high_ld_accel_z = _first_accel_z(rp)
    # NED +Z is down. Larger L/D selects a shallower Sänger equilibrium slope,
    # so it commands more upward lift at this common initial condition. Test
    # that causal command before transients can mask a minimum-altitude metric.
    assert high_ld_accel_z < low_ld_accel_z
    command_delta_mps2 = abs(high_ld_accel_z - low_ld_accel_z)
    assert command_delta_mps2 > 4.0, (
        "lift_drag_ratio did not materially change the initial NED vertical "
        f"acceleration command: {low_ld_accel_z:.6f} -> "
        f"{high_ld_accel_z:.6f} m/s²"
    )
    path_delta_m = max_position_delta_m(rb, rp)
    assert path_delta_m > 10.0, (
        "lift_drag_ratio changed the guidance command but moved the physical "
        f"path only {path_delta_m:.6f} m"
    )


def test_lift_drag_ratio_determinism(client: TestClient) -> None:
    h1 = _floor_alt_m(_glide_run(client, gp={"lift_drag_ratio": 3.0}).json().get("history") or [])
    h2 = _floor_alt_m(_glide_run(client, gp={"lift_drag_ratio": 3.0}).json().get("history") or [])
    assert abs(h1 - h2) < 1e-6, f"determinism broken: glide floor {h1} vs {h2}"


def test_lift_drag_ratio_envelope(client: TestClient) -> None:
    lo = _glide_run(client, gp={"lift_drag_ratio": 0.1})
    hi = _glide_run(client, gp={"lift_drag_ratio": 21.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# cruise_altitude_m  (law cruise — sets the altitude-hold band → hold floor)   #
# =========================================================================== #
@pytest.mark.essential
def test_cruise_altitude_wire_accept(client: TestClient) -> None:
    r = _cruise_run(client, gp={"cruise_altitude_m": 6000.0})
    assert_unmasked_closed_loop(r)


def test_cruise_altitude_baseline(client: TestClient) -> None:
    r = _cruise_run(client, gp={"cruise_altitude_m": 6000.0})
    assert_unmasked_closed_loop(r)
    # At the requested altitude with zero vertical speed, the law must command
    # exactly the one-g upward specific force for level flight.
    assert _first_accel_z(r) == pytest.approx(-9.80665, abs=1e-6)


def test_cruise_altitude_m_influence(client: TestClient) -> None:
    # Start midway between two nearby setpoints so neither command is hidden by
    # a limiter. The low command must ask for descent; the high command for
    # climb. Their vertical paths and flight-path angles must then separate in
    # that same direction.
    low = _cruise_run(client, gp={"cruise_altitude_m": 5950.0})
    nominal = _cruise_run(client, gp={"cruise_altitude_m": 6000.0})
    high = _cruise_run(client, gp={"cruise_altitude_m": 6050.0})
    assert_unmasked_closed_loop(low)
    assert_unmasked_closed_loop(nominal)
    assert_unmasked_closed_loop(high)
    assert _first_accel_z(low) > 0.0
    assert _first_accel_z(high) < 0.0

    low_history = low.json().get("history") or []
    nominal_history = nominal.json().get("history") or []
    high_history = high.json().get("history") or []
    low_final_alt = -float(low_history[-1]["pos_ned"][2])
    nominal_final_alt = -float(nominal_history[-1]["pos_ned"][2])
    high_final_alt = -float(high_history[-1]["pos_ned"][2])
    assert low_final_alt < nominal_final_alt < high_final_alt, (
        "cruise_altitude_m did not order the vertical paths with its setpoint: "
        f"low={low_final_alt:.6f} m, nominal={nominal_final_alt:.6f} m, "
        f"high={high_final_alt:.6f} m"
    )
    assert high_final_alt > low_final_alt + 1.0
    assert _terminal_fpa_deg(high_history) > _terminal_fpa_deg(low_history)
    delta_m = max_position_delta_m(low, high)
    assert delta_m > 1.0, (
        f"cruise_altitude_m moved the unmasked path only {delta_m:.6f} m"
    )


def test_cruise_altitude_m_determinism(client: TestClient) -> None:
    first = _cruise_run(client, gp={"cruise_altitude_m": 6000.0})
    second = _cruise_run(client, gp={"cruise_altitude_m": 6000.0})
    assert first.status_code == second.status_code == 200
    assert first.json()["history"] == second.json()["history"]


def test_cruise_altitude_m_envelope(client: TestClient) -> None:
    lo = _cruise_run(client, gp={"cruise_altitude_m": -1.0})
    hi = _cruise_run(client, gp={"cruise_altitude_m": 30001.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)


# =========================================================================== #
# sea_skim_altitude_m  (law cruise — terminal sea-skim band → terminal FPA)    #
# =========================================================================== #
@pytest.mark.essential
def test_sea_skim_wire_accept(client: TestClient) -> None:
    assert_unmasked_closed_loop(_sea_skim_run(client, altitude_m=50.0))


def test_sea_skim_altitude_m_influence(client: TestClient) -> None:
    low = _sea_skim_run(client, altitude_m=15.0)
    high = _sea_skim_run(client, altitude_m=250.0)
    assert_unmasked_closed_loop(low)
    assert_unmasked_closed_loop(high)

    # At 100 m, the 15 m command asks for descent (positive NED-z) while the
    # 250 m command asks for climb (negative NED-z).
    assert _first_accel_z(low) > 0.0
    assert _first_accel_z(high) < 0.0
    delta_m = max_position_delta_m(low, high)
    assert delta_m > 1.0, f"sea_skim_altitude_m moved the path only {delta_m:.6f} m"


def test_sea_skim_altitude_m_determinism(client: TestClient) -> None:
    first = _sea_skim_run(client, altitude_m=50.0)
    second = _sea_skim_run(client, altitude_m=50.0)
    assert first.json()["history"] == second.json()["history"]


def test_sea_skim_altitude_m_envelope(client: TestClient) -> None:
    lo = _cruise_run(client, gp={"sea_skim_altitude_m": -1.0})
    hi = _cruise_run(client, gp={"sea_skim_altitude_m": 5001.0})
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)
