#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-RULE99.GNC-KNOB-COVERAGE — Rule #99 differential test for the
proportional-navigation ratio ``pn_gain`` (N').

``pn_gain`` is the single most-cited GNC knob — Rule #93 was founded on its
``N > 2`` convergence floor. It is the proportionality constant in
proportional navigation: the commanded lateral acceleration is
``a_cmd = N' · V_c · λ̇`` (closing speed × LOS rate). Scaling N' directly
scales how aggressively the homing loop pulls toward the collision triangle,
so a higher N' produces a tighter, higher-acceleration intercept geometry —
a measurable trajectory delta.

This is the founding *closure* of the Rule #99 coverage ratchet
(``check_input_influence.py --coverage``): the ratchet caught ``pn_gain`` as
an uncovered operator knob, and this test promotes it from frozen-debt to a
WIRED registry entry — proving the ratchet's catch → test → register → green
loop and shrinking the GNC-knob debt 86 → 85.

Engagement: an air-launched homing run under the DEFAULT three-loop autopilot
with PN active across coast + terminal, against a target offset laterally AND
in altitude so PN MUST maneuver (a head-on co-altitude shot would null the
LOS rate and starve the N' term). Perturbing N' from 3.0 → 5.0 moves the peak
altitude by more than the registered threshold.

Rule #59 ≥ 5 cases: (1) wire-accept, (2) baseline runs, (3) perturbed differs
(the influence claim), (4) same-value determinism guard, (5) out-of-envelope
rejection (the Rule #93 N > 2 strict floor + the upper bound).
"""
from __future__ import annotations

from typing import Optional

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


# Mirrors INPUT_INFLUENCE_REGISTRY.yaml::pn-gain-influence.
DELTA_THRESHOLD_REL = 0.02  # 2% relative change in observable


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _pn_run(
    client: TestClient,
    *,
    pn_gain: Optional[float] = None,
):
    """POST an air-launched lrasm_lite PN homing run under the DEFAULT
    three-loop autopilot, against a far CROSS-RANGE target (40 km down-range,
    12 km east). PN guides from release to end-of-flight; with the target
    offset 12 km east, the proportional-navigation loop commands a sustained
    lateral pull whose magnitude scales directly with N' (``a = N'·V_c·λ̇``).
    Over the long (120 s) flight that lateral authority accumulates into a
    large, robustly N'-sensitive east excursion — the differential observable.

    truth navigation isolates the pn_gain causal chain (no estimator
    transient), so the same N' yields a bit-exact trajectory (Rule #20).
    """
    gp: dict = {}
    if pn_gain is not None:
        gp["pn_gain"] = pn_gain
    body: dict = {
        "preset": "lrasm_lite",
        "dt": 0.02,
        "duration": 120.0,
        "launch_mode": {
            "mode": "air",
            "carrier_altitude_m": 8000.0,
            "carrier_speed_mps": 240.0,
            "carrier_pitch_deg": 0.0,
        },
        "navigation_backend": "truth",
        "control_backend": "three-loop",
        "allocation_backend": "fins",
        "guidance_program": [{"law_id": "pn", "guard": "manual"}],
        "target_pose": {"position_ned": [40000.0, 12000.0, -100.0]},
        "stop_on_ground_impact": True,
        "history_min_dt": 0.2,
    }
    if gp:
        body["guidance_params"] = gp
    return client.post("/api/runs", json=body)


def _peak_east_m(history: list) -> float:
    """Peak lateral (east) excursion magnitude over the run — the PN-steering
    observable. The whole east displacement is PN turning toward the offset
    target; a higher N' pulls a harder turn → a measurably larger peak."""
    if not history:
        return float("nan")
    return max(abs(float(s.get("pos_ned", s.get("position_ned", [0, 0, 0]))[1]))
               for s in history)


# --------------------------------------------------------------------------- #
# 1. Wire accept — pn_gain is not rejected by extra=forbid.
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_pn_gain_field_accepted_by_wire(client: TestClient) -> None:
    r = _pn_run(client, pn_gain=3.0)
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "pn run produced no history"


# --------------------------------------------------------------------------- #
# 2. Baseline runs — default N' produces a finite, sensible trajectory.
# --------------------------------------------------------------------------- #
def test_pn_baseline_runs(client: TestClient) -> None:
    r = _pn_run(client)  # default pn_gain
    assert r.status_code == 200, r.text
    east = _peak_east_m(r.json().get("history") or [])
    assert east > 0.0 and east < 5_000.0, f"baseline peak east {east} out of range"


# --------------------------------------------------------------------------- #
# 3. Influence claim — perturbing N' MOVES the observable (Rule #99).
# --------------------------------------------------------------------------- #
def test_pn_gain_influence_under_three_loop(client: TestClient) -> None:
    """Perturbing pn_gain from 3.0 → 5.0 must move the peak lateral excursion
    by more than the registered threshold. N' scales the PN acceleration
    command (a = N'·V_c·λ̇), so a higher N' pulls a harder lateral turn."""
    r_base = _pn_run(client, pn_gain=3.0)
    r_pert = _pn_run(client, pn_gain=5.0)
    assert r_base.status_code == 200 and r_pert.status_code == 200

    e_base = _peak_east_m(r_base.json().get("history") or [])
    e_pert = _peak_east_m(r_pert.json().get("history") or [])
    rel = abs(e_pert - e_base) / max(abs(e_base), 1.0)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99 violation: pn_gain swap (3.0 → 5.0) produced only "
        f"{rel * 100:.3f}% delta in peak_east_m ({e_base:.2f} → {e_pert:.2f}; "
        f"threshold {DELTA_THRESHOLD_REL * 100:.1f}%). PN is insensitive to "
        f"N' — the proportional-navigation gain is a silent backdoor."
    )


# --------------------------------------------------------------------------- #
# 4. Same-value guard — determinism (Rule #20): same N' = bit-exact output.
# --------------------------------------------------------------------------- #
def test_pn_gain_same_value_yields_zero_delta(client: TestClient) -> None:
    r1 = _pn_run(client, pn_gain=4.0)
    r2 = _pn_run(client, pn_gain=4.0)
    e1 = _peak_east_m(r1.json().get("history") or [])
    e2 = _peak_east_m(r2.json().get("history") or [])
    assert abs(e1 - e2) < 1e-9, (
        f"determinism broken: same pn_gain produced different "
        f"peak_east_m ({e1} vs {e2})"
    )


# --------------------------------------------------------------------------- #
# 5. Envelope guard — Rule #93 strict N > 2 floor + upper bound (Rule #32).
# --------------------------------------------------------------------------- #
def test_pn_gain_at_floor_rejected(client: TestClient) -> None:
    """N' = 2.0 is the boundary the Rule #93 strict floor (gt=2.0) forbids —
    PN convergence requires N' > 2 (the homing-loop characteristic polynomial
    gains a positive real root at N = 2 exactly)."""
    r = _pn_run(client, pn_gain=2.0)
    assert r.status_code == 422, (
        f"pn_gain == 2.0 must be rejected by the Rule #93 strict floor "
        f"(gt=2.0); got {r.status_code}"
    )


def test_pn_gain_over_envelope_rejected(client: TestClient) -> None:
    r = _pn_run(client, pn_gain=999.0)
    assert r.status_code == 422, (
        f"pn_gain above envelope must be rejected (Rule #32); "
        f"got {r.status_code}"
    )
