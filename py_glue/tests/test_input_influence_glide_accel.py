#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential test for the glide acceleration-path γ gain.

The accel-path γ-tracking correction used to be a hard-coded literal ``2.0``
at three sites in ``core_cpp/src/gnc/guidance.cpp``:
  - Glide accel path        : lines 594-595
  - Cruise terminal dive    : lines 791-793

So the acceleration command consumed by the DEFAULT three-loop / pid
autopilot was insensitive to any γ-tracking tuning — only the parallel
attitude path (``GlideConfig::k_gamma``) responded.

The old test judged this gain by the minimum altitude over a 25 s window and a
generic 2% relative threshold.  That divided a real 118.7 m vertical separation
by the 8 km release altitude and failed at 1.663%, even though the full paths
separated by 227.4 m.  It also left the allocator and physical fins saturated
for every retained sample, so it could not prove the gain's direction.

This replacement runs the same production wire below every limiter and checks
the quantities the gain actually controls: initial vertical acceleration,
terminal flight-path angle, descent rate, and maximum path separation.
"""
from __future__ import annotations

import math
from typing import Optional

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app
from _knob_influence_helpers import (
    INFLUENCE_CONTROL_PARAMS,
    assert_unmasked_closed_loop,
    max_position_delta_m,
    trace_rows,
)

GLIDE_CONTROL_PARAMS = {
    **INFLUENCE_CONTROL_PARAMS,
    # More authority than the generic 0.05 probe, while remaining below every
    # controller/allocator/physical-actuator limiter for both gain values.
    "three_loop_k_a": 0.3,
}
MIN_PATH_SEPARATION_M = 1.0
MIN_FPA_SEPARATION_DEG = 0.03


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _glide_run(
    client: TestClient,
    *,
    k_gamma_accel: Optional[float] = None,
    duration_s: float = 25.0,
):
    """Run an unmasked glide differential through the real API and plant."""
    gp: dict = {"lift_drag_ratio": 3.0}
    if k_gamma_accel is not None:
        gp["k_gamma_accel"] = k_gamma_accel
    return client.post(
        "/api/runs",
        json={
            "preset": "lrasm_lite",
            "dt": 0.01,
            "duration": duration_s,
            "strict_physics_check": True,
            "launch_mode": {
                "mode": "air",
                "carrier_altitude_m": 8000.0,
                "carrier_speed_mps": 230.0,
                "carrier_pitch_deg": 0.0,
            },
            "navigation_backend": "truth",
            "control_backend": "three-loop",
            "control_params": GLIDE_CONTROL_PARAMS,
            "allocation_backend": "fins",
            # J-RULE99.GNC-KNOB-COVERAGE (2026-06-29) — migrated off the removed
            # guidance_per_phase API to guidance_program. Glide runs to
            # end-of-flight (guard: manual), exercising the glide accel-path
            # γ-tracking gain (k_gamma_accel) the test pins. Pre-migration this
            # test rotted to 422 ("guidance_per_phase was removed") while the
            # Rule #99 registry still called it `wired` — the gate checks the
            # file EXISTS, not that it PASSES (Rule #38).
            "guidance_program": [{
                "law_id": "glide",
                "guard": "manual",
                "force_phase_override": True,
            }],
            "guidance_params": gp,
            "target_pose": {"position_ned": [40000.0, 0.0, 0.0]},
            "stop_on_ground_impact": False,
            "history_min_dt": 0.05,
        },
    )


def _terminal_fpa_deg(history: list) -> float:
    if not history:
        return float("nan")
    velocity = history[-1].get(
        "vel_ned", history[-1].get("velocity_ned", [0.0, 0.0, 0.0])
    )
    horizontal = math.hypot(float(velocity[0]), float(velocity[1]))
    return math.degrees(math.atan2(-float(velocity[2]), max(horizontal, 1e-9)))


def _terminal_down_rate_mps(history: list) -> float:
    if not history:
        return float("nan")
    velocity = history[-1].get(
        "vel_ned", history[-1].get("velocity_ned", [0.0, 0.0, 0.0])
    )
    return float(velocity[2])


def _first_accel_z(response) -> float:
    for row in trace_rows(response):
        guidance = row["guidance"]
        if row.get("guidance_fired") and guidance.get("has_accel_cmd"):
            return float(guidance["accel_cmd_ned"][2])
    raise AssertionError("run produced no vertical acceleration command")


# --------------------------------------------------------------------------- #
# 1. Wire accept
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_k_gamma_accel_field_accepted_by_wire(client: TestClient) -> None:
    r = _glide_run(client, k_gamma_accel=2.0)
    assert_unmasked_closed_loop(r)


# --------------------------------------------------------------------------- #
# 2. Baseline runs
# --------------------------------------------------------------------------- #
def test_glide_baseline_runs(client: TestClient) -> None:
    r = _glide_run(client)
    assert_unmasked_closed_loop(r)
    history = r.json().get("history") or []
    assert _terminal_fpa_deg(history) < 0.0
    assert _terminal_down_rate_mps(history) > 0.0


# --------------------------------------------------------------------------- #
# 3. Influence claim — Rule #99 differential under three-loop
# --------------------------------------------------------------------------- #
def test_k_gamma_accel_influence_under_three_loop(client: TestClient) -> None:
    """A larger gain must steepen this initially level glide toward γ_ref."""
    high = _glide_run(client, k_gamma_accel=2.0)
    low = _glide_run(client, k_gamma_accel=0.2)
    assert_unmasked_closed_loop(high)
    assert_unmasked_closed_loop(low)

    # The current path is shallower than the reference. A larger gain therefore
    # reduces upward lift (more-positive NED-z acceleration), then produces a
    # more-negative flight-path angle and a larger downward speed.
    assert _first_accel_z(high) > _first_accel_z(low)
    high_history = high.json().get("history") or []
    low_history = low.json().get("history") or []
    high_fpa = _terminal_fpa_deg(high_history)
    low_fpa = _terminal_fpa_deg(low_history)
    assert high_fpa < low_fpa - MIN_FPA_SEPARATION_DEG, (
        f"k_gamma_accel changed terminal FPA in the wrong/insufficient direction: "
        f"high={high_fpa:.6f} deg, low={low_fpa:.6f} deg"
    )
    assert _terminal_down_rate_mps(high_history) > _terminal_down_rate_mps(
        low_history
    )
    delta_m = max_position_delta_m(high, low)
    assert delta_m > MIN_PATH_SEPARATION_M, (
        f"k_gamma_accel moved the unmasked path only {delta_m:.6f} m"
    )


# --------------------------------------------------------------------------- #
# 4. Same-value guard
# --------------------------------------------------------------------------- #
def test_k_gamma_accel_same_value_yields_zero_delta(client: TestClient) -> None:
    r1 = _glide_run(client, k_gamma_accel=2.0)
    r2 = _glide_run(client, k_gamma_accel=2.0)
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["history"] == r2.json()["history"]


# --------------------------------------------------------------------------- #
# 5. Envelope guard
# --------------------------------------------------------------------------- #
def test_k_gamma_accel_negative_rejected(client: TestClient) -> None:
    r = _glide_run(client, k_gamma_accel=-1.0)
    assert r.status_code == 422, (
        f"out-of-envelope k_gamma_accel must be rejected (Rule #32); "
        f"got {r.status_code}"
    )


def test_k_gamma_accel_over_envelope_rejected(client: TestClient) -> None:
    r = _glide_run(client, k_gamma_accel=999.0)
    assert r.status_code == 422, (
        f"k_gamma_accel above envelope must be rejected (Rule #32); "
        f"got {r.status_code}"
    )
