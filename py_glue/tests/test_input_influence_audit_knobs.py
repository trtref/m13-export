#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential-test backfill — J-AUDIT-GREEN (2026-07-04).

Covers the 11 operator GNC run-wire knobs the 2026-07-04 audit found
new-uncovered (added by the J-QABTHAH1-3500M / J-M130 waves without
registry entries). Each test proves that perturbing ONE knob (within its
Rule #32 envelope) measurably moves a closed-loop observable via
``POST /api/runs`` with ``navigation_backend: "truth"`` (differential
isolation).

Knobs covered (literal tokens — the Rule #99 gate greps these):
  ControlParams (pid-cascade, control.cpp):
    - alpha_trim_ff_gain              obs peak_east
    - alpha_ff_limit_rad              obs peak_east   (needs trim gain > 0)
    - integral_authority_qbar_coeff   obs peak_east
    - moment_max_qbar_coeff           obs peak_east
  ControlParams (three-loop, three_loop_autopilot.cpp):
    - three_loop_q_cmd_max                    obs peak_east
    - three_loop_accel_authority_qbar_coeff   obs peak_east
    - three_loop_accel_authority_floor_mps2   obs peak_east (needs coeff > 0)
  GuidanceParams (pn-biased, guidance.cpp PnBiasedGuidance):
    - impact_angle_deg                obs terminal flight-path angle at CPA
    - tau_bias_s                      obs terminal flight-path angle at CPA
  GuidanceParams (boost-alt-hold, guidance.cpp BoostAltHoldGuidance):
    - boost_alt_hold_altitude_m       obs peak_altitude
    - boost_alt_hold_direct_fin_output obs peak_altitude
"""
from __future__ import annotations

import math
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from m13_py.server import scenario_run_builder
from m13_py.server.catalog_scenarios import (
    CatalogScenarioCreate,
    build_catalog_scenario,
)

DELTA_THRESHOLD_REL = 0.02  # 2 % — registry standard


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


# --------------------------------------------------------------------------- #
# Run helpers                                                                  #
# --------------------------------------------------------------------------- #
def _run(client: TestClient, payload: dict):
    base = {
        "dt": 0.02,
        "navigation_backend": "truth",
        "stop_on_ground_impact": True,
        "history_min_dt": 0.1,
        # These controller-only differential tests author a local NED target.
        # Pin the local frame explicitly so they do not accidentally opt into
        # the unrelated geodetic-origin + SRTM contract.
        "integration_frame": "flat_ned",
    }
    base.update(payload)
    return client.post("/api/runs", json=base)


def _homing_payload(*, law: str, gp: Optional[dict] = None,
                    cp: Optional[dict] = None,
                    control: str = "three-loop",
                    preset: str = "patriot_pac3_lite",
                    duration_s: float = 80.0) -> dict:
    return {
        "preset": preset,
        "duration": duration_s,
        "control_backend": control,
        "allocation_backend": "fins",
        "launch_pitch_deg": 45.0,
        "guidance_program": [{"law_id": law, "guard": "manual"}],
        "guidance_params": gp or {},
        "control_params": cp or {},
        "target_pose": {
            "position_ned": [14000.0, -4000.0, -1500.0],
            "velocity_ned": [0.0, 250.0, 0.0],
        },
    }


def _peak_east_m(history: list) -> float:
    if not history:
        return float("nan")
    return max(
        abs(float(s.get("pos_ned", s.get("position_ned", [0, 0, 0]))[1]))
        for s in history
    )


def _peak_altitude_m(history: list) -> float:
    if not history:
        return float("nan")
    return max(
        -float(s.get("pos_ned", s.get("position_ned", [0, 0, 0]))[2])
        for s in history
    )


def _qabthah1_pn_biased_payload(patch: dict[str, float]) -> dict:
    """Return the catalog's real, intercepting Qabthah1 request.

    The old PN-biased audit used a Patriot trajectory that never reached its
    target and then judged an impact-angle law by apogee.  This request is the
    production catalog projection: it reaches a resolved CPA and retains every
    integration sample, so the terminal flight-path angle can be measured at
    the event the field actually controls.
    """
    scenario = build_catalog_scenario(
        "Qabthah1", CatalogScenarioCreate(mode="customize")
    )
    request = scenario_run_builder.build_run_request(scenario)
    payload = request.model_dump(by_alias=True, exclude_none=True)
    payload["history_min_dt"] = payload["dt"]
    payload.setdefault("guidance_params", {}).update(patch)
    return payload


def _terminal_flight_path_angle_deg(client: TestClient, patch: dict[str, float],
                                    token: str) -> tuple[float, dict]:
    payload = _qabthah1_pn_biased_payload(patch)
    response = client.post("/api/runs", json=payload)
    assert response.status_code == 200, f"{token}: {response.text[:400]}"
    body = response.json()
    miss = body.get("miss") or {}
    assert miss.get("intercepted") is True, (
        f"{token}: terminal angle is undefined without a resolved CPA"
    )
    assert miss.get("hit") is True, (
        f"{token}: the differential left the catalog accuracy envelope: {miss}"
    )
    cpa_s = float(miss["time_of_cpa_s"])
    history = body.get("history") or []
    assert history, f"{token}: no trajectory history"
    sample = min(history, key=lambda row: abs(float(row["t"]) - cpa_s))
    assert abs(float(sample["t"]) - cpa_s) <= float(payload["dt"]) + 1e-9
    v_north, v_east, v_down = map(float, sample["vel_ned"])
    gamma_deg = math.degrees(
        math.atan2(-v_down, math.hypot(v_north, v_east))
    )
    assert math.isfinite(gamma_deg)
    return gamma_deg, miss


def _differential(client, base_payload: dict, pert_payload: dict,
                  observable, token: str) -> None:
    rb = _run(client, base_payload)
    rp = _run(client, pert_payload)
    assert rb.status_code == 200, f"{token} baseline: {rb.text[:400]}"
    assert rp.status_code == 200, f"{token} perturbed: {rp.text[:400]}"
    ob = observable(rb.json().get("history") or [])
    op = observable(rp.json().get("history") or [])
    rel = abs(op - ob) / max(abs(ob), 1.0)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: {token} perturbation produced only "
        f"{rel * 100:.3f}% delta ({ob:.1f} -> {op:.1f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%)."
    )


# --------------------------------------------------------------------------- #
# three-loop autopilot knobs                                                   #
# --------------------------------------------------------------------------- #
def test_three_loop_q_cmd_max_influences_trajectory(client):
    # 0 (unset ⇒ limiter OFF) vs a tight 0.3 rad/s rate-command cap.
    b = _homing_payload(law="pn")
    p = _homing_payload(law="pn", cp={"three_loop_q_cmd_max": 0.3})
    _differential(client, b, p, _peak_east_m, "three_loop_q_cmd_max")


def test_three_loop_accel_authority_qbar_coeff_influences_trajectory(client):
    # Limiter ON in both runs (floor pinned tiny so coeff·q̄ dominates):
    # a starving 1e-6 coeff (~0.1 m/s² cap at homing q̄) vs a generous 1e-3
    # (~100 m/s²). Only the coeff differs — Rule #99 differential isolation.
    cp_common = {"three_loop_accel_authority_floor_mps2": 0.1}
    b = _homing_payload(
        law="pn",
        cp={**cp_common, "three_loop_accel_authority_qbar_coeff": 1.0e-6})
    p = _homing_payload(
        law="pn",
        cp={**cp_common, "three_loop_accel_authority_qbar_coeff": 1.0e-3})
    _differential(client, b, p, _peak_east_m,
                  "three_loop_accel_authority_qbar_coeff")


def test_three_loop_accel_authority_floor_mps2_influences_trajectory(client):
    # With a negligible coeff the raw coeff·q̄ term is always below the floor
    # ⇒ the floor IS the authority. 0.5 m/s² (starved) vs 50 m/s² (generous).
    cp_common = {"three_loop_accel_authority_qbar_coeff": 1.0e-8}
    b = _homing_payload(
        law="pn",
        cp={**cp_common, "three_loop_accel_authority_floor_mps2": 0.5})
    p = _homing_payload(
        law="pn",
        cp={**cp_common, "three_loop_accel_authority_floor_mps2": 50.0})
    _differential(client, b, p, _peak_east_m,
                  "three_loop_accel_authority_floor_mps2")


# --------------------------------------------------------------------------- #
# pid-cascade knobs (control.cpp q̄/trim authority block)                      #
# --------------------------------------------------------------------------- #
def _pid_payload(cp: dict) -> dict:
    # Rule #104: tactical airframes run pid-cascade with roll-off.
    roll_off = {"kp_roll": 0.0, "ki_roll": 0.0, "kd_roll": 0.0,
                "k_att_roll": 0.0}
    return _homing_payload(law="pn", control="pid-cascade",
                           cp={**roll_off, **cp})


# Expert-pinned aero for the alpha-hold FF differentials (the factory would
# otherwise derive these from the catalog — pinning both runs makes the test
# hermetic + strong enough to move the trajectory; only the tested knob
# differs between runs).
_PINNED_AERO = {
    "cm_alpha_per_rad": -60.0,
    "cn_beta_per_rad": 60.0,
    "ref_area_m2": 0.2,
    "ref_length_m": 5.0,
    # Un-mask the FF: the 5 N·m default output clamp would clip both runs to
    # the same saturated moment and hide the knob (0.000% observed pre-fix).
    "moment_max_pitch": 1000.0,
    "moment_max_yaw": 1000.0,
}


def test_alpha_trim_ff_gain_influences_trajectory(client):
    # 0 ⇒ feedforward OFF vs full weathercock cancellation with pinned aero.
    b = _pid_payload({**_PINNED_AERO})
    p = _pid_payload({**_PINNED_AERO, "alpha_trim_ff_gain": 1.0})
    _differential(client, b, p, _peak_east_m, "alpha_trim_ff_gain")


def test_alpha_ff_limit_rad_influences_trajectory(client):
    # Active only when the trim FF is on. In a PN homing run the FF holds α
    # near zero, so a small-but-nonzero clamp never binds (bit-identical
    # trajectories observed for 0.005 vs 1.0). The honest envelope-edge
    # differential: limit 0.0 fully closes the α gate (FF moment ≡ 0) vs 1.0
    # rad fully open — same FF path, only the tested knob differs.
    common = {**_PINNED_AERO, "alpha_trim_ff_gain": 1.0}
    b = _pid_payload({**common, "alpha_ff_limit_rad": 0.0})
    p = _pid_payload({**common, "alpha_ff_limit_rad": 1.0})
    _differential(client, b, p, _peak_east_m, "alpha_ff_limit_rad")


def test_integral_authority_qbar_coeff_influences_trajectory(client):
    # The knob RAISES the integrator clamp: with a starved static clamp
    # (0.01 rad) + a hot Ki the baseline I-term is pinned at Ki·0.01 = 1 N·m;
    # the q̄-scaled authority frees it. Only the coeff differs between runs.
    common = {"ki_pitch": 100.0, "ki_yaw": 100.0,
              "integrator_clamp_pitch": 0.01, "integrator_clamp_yaw": 0.01}
    b = _pid_payload({**common})
    p = _pid_payload({**common, "integral_authority_qbar_coeff": 1.0})
    _differential(client, b, p, _peak_east_m, "integral_authority_qbar_coeff")


def test_moment_max_qbar_coeff_influences_trajectory(client):
    # The knob RAISES the output clamp above the static moment_max: with a hot
    # Kp the demand saturates the 5 N·m default clamp in the baseline; the
    # q̄-aware authority (10·q̄·S·d) un-saturates the pitch/yaw channel.
    common = {"kp_pitch": 500.0, "kp_yaw": 500.0,
              "moment_max_pitch": 5.0, "moment_max_yaw": 5.0}
    b = _pid_payload({**common})
    p = _pid_payload({**common, "moment_max_qbar_coeff": 10.0})
    _differential(client, b, p, _peak_east_m, "moment_max_qbar_coeff")


# --------------------------------------------------------------------------- #
# pn-biased guidance knobs (M130 biased-PN impact-angle law)                   #
# --------------------------------------------------------------------------- #
def test_impact_angle_deg_influences_trajectory(client):
    shallow_deg, shallow_miss = _terminal_flight_path_angle_deg(
        client, {"impact_angle_deg": -20.0}, "impact_angle_deg shallow"
    )
    steep_deg, steep_miss = _terminal_flight_path_angle_deg(
        client, {"impact_angle_deg": -70.0}, "impact_angle_deg steep"
    )

    # Negative is down. A much steeper commanded impact angle must therefore
    # produce a materially more negative achieved terminal flight-path angle.
    # The physical controller may saturate, so this checks the correct causal
    # direction rather than falsely demanding that command == achievement.
    assert steep_deg < shallow_deg - 5.0, (
        "impact_angle_deg did not steepen terminal approach: "
        f"shallow={shallow_deg:.3f}°, steep={steep_deg:.3f}°"
    )
    assert shallow_miss["miss_distance_m"] <= shallow_miss["success_radius_m"]
    assert steep_miss["miss_distance_m"] <= steep_miss["success_radius_m"]


def test_tau_bias_s_influences_trajectory(client):
    fast_deg, fast_miss = _terminal_flight_path_angle_deg(
        client, {"tau_bias_s": 3.0}, "tau_bias_s fast"
    )
    slow_deg, slow_miss = _terminal_flight_path_angle_deg(
        client, {"tau_bias_s": 50.0}, "tau_bias_s slow"
    )

    # The direct C++ law test pins the state meaning: tau=3 s closes the Bref
    # residual faster than tau=50 s. This end-to-end assertion proves that the
    # difference survives controller, fin allocation, and plant dynamics.
    assert fast_deg < slow_deg - 3.0, (
        "tau_bias_s did not reshape terminal approach in the declared decay "
        f"direction: fast={fast_deg:.3f}°, slow={slow_deg:.3f}°"
    )
    assert fast_miss["miss_distance_m"] <= fast_miss["success_radius_m"]
    assert slow_miss["miss_distance_m"] <= slow_miss["success_radius_m"]


# --------------------------------------------------------------------------- #
# boost-alt-hold guidance knobs (M130 altitude autopilot law)                  #
# --------------------------------------------------------------------------- #
def _boost_alt_payload(gp: dict) -> dict:
    return {
        "preset": "Qabthah1",
        "duration": 30.0,
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "launch_pitch_deg": 70.0,
        "guidance_program": [{"law_id": "boost-alt-hold", "guard": "manual"}],
        "guidance_params": gp,
    }


def test_boost_alt_hold_altitude_m_influences_trajectory(client):
    b = _boost_alt_payload({"boost_alt_hold_altitude_m": 300.0})
    p = _boost_alt_payload({"boost_alt_hold_altitude_m": 2500.0})
    _differential(client, b, p, _peak_altitude_m, "boost_alt_hold_altitude_m")


def test_boost_alt_hold_direct_fin_output_influences_trajectory(client):
    gp = {"boost_alt_hold_altitude_m": 800.0}
    b = _boost_alt_payload({**gp, "boost_alt_hold_direct_fin_output": False})
    p = _boost_alt_payload({**gp, "boost_alt_hold_direct_fin_output": True})
    _differential(client, b, p, _peak_altitude_m,
                  "boost_alt_hold_direct_fin_output")
