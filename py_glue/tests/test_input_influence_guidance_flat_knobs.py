#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential-test backfill — GuidanceParams knobs that are FLAT
via ``POST /api/runs`` trajectory observables (Rule #38 honest reporting).

Each knob below was probed across multiple laws / engagements / autopilots and
did NOT move a trajectory observable above the 2 % bar. The wire-accept +
envelope tests keep the literal token greppable and the run path exercised; a
``documented_flat`` test encodes the finding as a regression guard — if a
future change WIRES the knob, that guard flips (alerting that the central
registry entry should be re-classified WIRED).

FLAT findings (root cause is code-confirmed, not "didn't try hard enough"):

  - bang_bang_epsilon  ε is a DEADBAND on the switching surface s = ẏ + λ·y
                     (|s| ≤ ε ⇒ thruster OFF). Envelope max is 10, but |s| is
                     hundreds–thousands during homing, so the deadband never
                     swallows the surface at trajectory scale.
                     regimes: homing tv ±250, glancing far tv 40–60, λ 5–9,
                     u_max 4–30 → 0.0–2.0 % (boundary, not a clean pass).

NOTE — pitch_program_burnout_pitch_deg / pitch_program_mode USED to live here
as "flat", but are now proven WIRED (J-RULE99.GNC-KNOB-COVERAGE.3). The founding
flatness probe only swept three-loop / INDI / LQR / H∞ and MISSED the
attitude-tracking autopilots (pid-cascade, sliding-mode-control) that DO realize
the bare boost quat ``has_quat_cmd``. Under sliding-mode-control the burnout
pitch (85° vs 5°) and the program mode (programmed vs gravity-turn) reshape the
apogee by 76–79 %. See ``test_input_influence_pitch_program_knobs.py`` for the
differential proof; the residual three-loop/INDI quat-ignore is scoped there +
in MOCK_DEBT::gnc-pitch-program-quat-handoff-rule41.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app

DELTA_THRESHOLD_REL = 0.02


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _homing(client, *, law, gp, preset="patriot_pac3_lite", control="three-loop",
            allocation="fins", target=(14000.0, -4000.0, -1500.0),
            target_vel=(0.0, 250.0, 0.0), launch_pitch_deg=45.0, duration_s=80.0):
    tp = {"position_ned": list(target)}
    if any(target_vel):
        tp["velocity_ned"] = list(target_vel)
    return client.post("/api/runs", json={
        "preset": preset, "dt": 0.02, "duration": duration_s,
        "navigation_backend": "truth", "control_backend": control,
        "allocation_backend": allocation, "launch_pitch_deg": launch_pitch_deg,
        "guidance_program": [{"law_id": law, "guard": "manual"}],
        "guidance_params": gp, "target_pose": tp,
        "stop_on_ground_impact": True, "history_min_dt": 0.1})


def _peak_east_m(h):
    return max(abs(float(s["pos_ned"][1])) for s in h) if h else float("nan")


# =========================================================================== #
# bang_bang_epsilon — FLAT (deadband max 10 ≪ switching-surface magnitude)     #
# =========================================================================== #
@pytest.mark.essential
def test_bang_bang_epsilon_wire_accept(client: TestClient) -> None:
    r = _homing(client, law="bang-bang",
                gp={"bang_bang_epsilon": 1.0, "bang_bang_lambda": 5.0, "bang_bang_u_max_mps2": 30.0},
                allocation="blended")
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "bang-bang run produced no history"


def test_bang_bang_epsilon_documented_flat(client: TestClient) -> None:
    """FLAT: ε deadband (|s| ≤ ε ⇒ OFF) capped at 10, but |s| = ẏ + λ·y is
    hundreds during homing — the deadband never swallows the surface, so
    0.02 -> 10.0 produces no trajectory delta."""
    common = dict(allocation="blended", target_vel=(0.0, 250.0, 0.0))
    hb = _peak_east_m(_homing(client, law="bang-bang",
                              gp={"bang_bang_epsilon": 0.02, "bang_bang_lambda": 5.0, "bang_bang_u_max_mps2": 30.0},
                              **common).json().get("history") or [])
    hp = _peak_east_m(_homing(client, law="bang-bang",
                              gp={"bang_bang_epsilon": 10.0, "bang_bang_lambda": 5.0, "bang_bang_u_max_mps2": 30.0},
                              **common).json().get("history") or [])
    rel = abs(hp - hb) / max(abs(hb), 1.0)
    assert rel < DELTA_THRESHOLD_REL, (
        f"bang_bang_epsilon is no longer FLAT (peak_east delta {rel*100:.3f}% >= "
        f"{DELTA_THRESHOLD_REL*100:.1f}%) — re-register as WIRED."
    )


def test_bang_bang_epsilon_envelope(client: TestClient) -> None:
    lo = _homing(client, law="bang-bang", gp={"bang_bang_epsilon": 0.0}, allocation="blended")
    hi = _homing(client, law="bang-bang", gp={"bang_bang_epsilon": 11.0}, allocation="blended")
    assert lo.status_code == 422 and hi.status_code == 422, (lo.status_code, hi.status_code)
