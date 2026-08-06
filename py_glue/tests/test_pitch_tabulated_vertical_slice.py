#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-GNC-PITCHTAB — Rule #5 vertical slice for the Tabulated pitch program.

Proves the operator-authored multi-point θ(t) schedule travels the WHOLE run
pipeline — schema validation → ``gnc_factories.build_chain_for_request`` →
C++ ``PitchProgramGuidance`` (Tabulated) → the 6-DOF ``ClosedLoopRunner`` — and
genuinely RESHAPES the flight. This is the non-default-choice end-to-end test
Rule #5 demands: a schedule the operator could type in Stage 3.3 changes the
runtime trajectory, not just a stored field.

THE ENGAGEMENT
--------------
A GROUND-launched ``iskander_lite`` TBM under the ``pitch-program`` law with
``navigation_backend="truth"`` (isolates the control chain, bit-exact —
Rule #20) and ``control_backend="sliding-mode-control"`` (the attitude-tracking
autopilot that REALIZES a bare boost quaternion, control.cpp / SMC). The only
varied input between the two runs is the Tabulated schedule.

OBSERVABLE
----------
The apogee ``max(-pos_ned[2])`` — the direct loft outcome of the boost attitude
program. A schedule that climbs to near-vertical (85°) lofts high; one that
levels off earlier (66°) trades vertical thrust for downrange and lofts lower.

@req SR-GUI-PITCHPROG-002 SR-FLIGHT-PITCHTAB-001
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app

_PRESET = "iskander_lite"
_DT = 0.01
_DURATION = 120.0
_LAUNCH_PITCH_DEG = 50.0
_TARGET_NED = [80000.0, 0.0, 0.0]
_DELTA_THRESHOLD_REL = 0.02

# Both schedules start at the launch angle γ₀ = 50° (Rule #41 continuity) and
# ramp UP toward vertical over the boost (staying on the stable side of the
# default-gain SMC envelope for this synthetic airframe). STEEP climbs to 85°
# and lofts high; MODERATE climbs only to 66° and lofts materially lower — the
# only difference between the two runs is the authored θ(t) knots.
_SCHED_S = [0.0, 3.0, 6.0, 9.0, 12.0]
_SCHED_STEEP_DEG = [50.0, 59.0, 68.0, 77.0, 85.0]
_SCHED_MODERATE_DEG = [50.0, 54.0, 58.0, 62.0, 66.0]


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _run(client: TestClient, *, sched_deg: list[float]):
    """POST a ground-launched Tabulated pitch-program ascent under SMC."""
    return client.post(
        "/api/runs",
        json={
            "preset": _PRESET,
            "dt": _DT,
            "duration": _DURATION,
            "launch_pitch_deg": _LAUNCH_PITCH_DEG,
            "navigation_backend": "truth",
            "control_backend": "sliding-mode-control",
            "allocation_backend": "fins",
            "guidance_program": [{"law_id": "pitch-program", "guard": "manual"}],
            "guidance_params": {
                "pitch_program_mode": "tabulated",
                "pitch_program_schedule_s": _SCHED_S,
                "pitch_program_schedule_deg": sched_deg,
            },
            "target_pose": {"position_ned": _TARGET_NED},
            "stop_on_ground_impact": True,
            "history_min_dt": 0.1,
        },
    )


def _apogee_m(resp) -> float:
    assert resp.status_code == 200, resp.text
    hist = resp.json().get("history") or []
    assert hist, "tabulated pitch-program run produced no history"
    return max(-float(s["pos_ned"][2]) for s in hist)


def _rel(baseline: float, perturbed: float) -> float:
    return abs(perturbed - baseline) / max(abs(baseline), 1e-9)


# --------------------------------------------------------------------------- #
# Premise guard (Rule #59): the run pipeline accepts the tabulated schedule.
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_tabulated_schedule_run_succeeds(client: TestClient) -> None:
    r = _run(client, sched_deg=_SCHED_STEEP_DEG)
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "no history returned"


# --------------------------------------------------------------------------- #
# Rule #5 vertical slice: the authored schedule reshapes the runtime flight.
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_tabulated_schedule_content_reshapes_apogee(client: TestClient) -> None:
    """Two schedules differing ONLY in their θ(t) knots must produce
    materially different apogees — the operator's table drives the flight."""
    apogee_steep = _apogee_m(_run(client, sched_deg=_SCHED_STEEP_DEG))
    apogee_moderate = _apogee_m(_run(client, sched_deg=_SCHED_MODERATE_DEG))

    assert apogee_steep > apogee_moderate, (
        "a schedule climbing to near-vertical must loft HIGHER than one that "
        f"levels off earlier (steep={apogee_steep:.1f} m, "
        f"moderate={apogee_moderate:.1f} m)"
    )
    assert _rel(apogee_steep, apogee_moderate) > _DELTA_THRESHOLD_REL, (
        "the tabulated schedule content must move the apogee by more than "
        f"{_DELTA_THRESHOLD_REL:.0%}; got "
        f"{_rel(apogee_steep, apogee_moderate):.1%} "
        f"(steep={apogee_steep:.1f} m, moderate={apogee_moderate:.1f} m)"
    )


# --------------------------------------------------------------------------- #
# Rule #20: the same authored schedule is bit-for-bit reproducible.
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_tabulated_schedule_run_is_deterministic(client: TestClient) -> None:
    a = _apogee_m(_run(client, sched_deg=_SCHED_MODERATE_DEG))
    b = _apogee_m(_run(client, sched_deg=_SCHED_MODERATE_DEG))
    assert a == b, (
        f"identical tabulated schedules must be byte-deterministic "
        f"(a={a!r}, b={b!r})"
    )
