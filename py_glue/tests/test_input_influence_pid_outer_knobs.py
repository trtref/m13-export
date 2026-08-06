#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-RULE99.GNC-KNOB-COVERAGE — Rule #99 differential tests for the 13
PID-cascade OUTER attitude-loop ``ControlParams`` knobs.

The 13 knobs (per-axis attitude P, per-axis attitude I, per-axis anti-windup
clamp, the leaky-integrator rate, and the per-axis rate-loop integral):

    k_att_pitch  k_att_roll  k_att_yaw
    k_att_i_pitch  k_att_i_roll  k_att_i_yaw
    att_integrator_clamp_pitch  att_integrator_clamp_roll  att_integrator_clamp_yaw
    att_integrator_leak_hz
    ki_pitch  ki_roll  ki_yaw

WHY THE END-TO-END (closed-loop) PATTERN, not the controller-level helper
------------------------------------------------------------------------
These knobs all probe FLAT at the controller level: a single open-loop
``PIDCascadeAutopilot::compute()`` against a *frozen* ``NavState`` emits a
fixed ``omega_cmd`` because the integrators (``att_int_`` / ``omega_int_``)
have had no time to accumulate and the attitude has not yet EVOLVED under the
commanded moments. They only bite once the loop runs CLOSED and the attitude
error / body-rate error PERSIST over many ticks (the integrator winds up; the
proportional gain shapes how hard the body actually rotates). So every test
below drives the full ``POST /api/runs`` closed loop.

THE ENGAGEMENT (chosen so the OUTER attitude loop works hard on all 3 axes)
--------------------------------------------------------------------------
A GROUND-launched boosted interceptor (``patriot_lite``) under a PROGRAMMED
pitch-over (``pitch-program`` law, ``mode=programmed``): launched near-vertical
(γ₀ = 85°) and commanded to ramp the pitch attitude down to a 12° burnout
loft while steering a 45° target bearing (target offset equally north + east).

  * The ramp creates a SUSTAINED pitch attitude error (the body lags the
    moving command + gravity), winding the pitch attitude/rate integrators.
  * The 45° bearing turn creates a SUSTAINED yaw attitude error.
  * The coordinated 3-D turn couples a SUSTAINED roll rate the roll loop must
    fight (commanded wings-level).

Crucially the boosted launch advances the flight phase to PoweredAscent
(phase 4) so the cascade is ACTUALLY ACTIVE — ``PIDCascadeAutopilot::compute``
short-circuits to a zero moment while ``flight_phase <= 2`` (Armed). The
``test_cascade_is_actually_active`` guard pins this premise: an air-launched
low-thrust cruise missile stays at Armed and would make every knob falsely
FLAT.

``navigation_backend="truth"`` isolates the control causal chain — no
estimator transient — so the same knobs yield a bit-exact trajectory
(Rule #20 determinism; pinned by ``test_same_control_params_yields_zero_delta``).

OBSERVABLE
----------
The per-axis PEAK BODY RATE ``max|omega_body[axis]|`` over the run — the
direct, physically-causal output of each per-axis loop. A higher per-axis
attitude/rate gain (or an active/unclamped/un-leaked integrator on that axis)
drives a harder body rotation on that axis, a robustly measurable delta
(observed 5.7 %..340 %, all ≫ the 2 % registry threshold).

CONDITIONAL KNOBS (honesty — Rule #38)
--------------------------------------
``att_integrator_clamp_{pitch,roll,yaw}`` and ``att_integrator_leak_hz`` are
operative ONLY when the attitude integrator is active (``k_att_i_<axis> > 0``;
the C++ ``integral_active`` gate). With the DEFAULT ``k_att_i=0`` the
integrator never winds, so the clamp/leak are *definitionally* inert — that is
not a backdoor, it is their documented activation condition. Each clamp/leak
test therefore activates the integrator (``k_att_i_<axis> = 25``/``15``) in
BOTH the baseline and perturbed run and varies ONLY the clamp/leak — proving
the knob bites in its operative regime.

The Rule #17 acceptance-report defect that this file once patched locally is
closed.  The fixture now uses the production application without a stale
module-level mock, so endpoint moves fail loudly instead of breaking all 18
cases during setup.
"""
from __future__ import annotations

from typing import Optional

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app


# Mirrors the INPUT_INFLUENCE_REGISTRY.yaml convention (2 % relative change).
DELTA_THRESHOLD_REL = 0.02

# omega_body element order is [roll, pitch, yaw] (matches the C++
# PIDCascadeAutopilot `Vector3 K_att(K_att_roll, K_att_pitch, K_att_yaw)`).
ROLL, PITCH, YAW = 0, 1, 2

# Engagement constants (probed: cascade ACTIVE, all 3 axes excited, ≫ 2 %).
_PRESET = "patriot_lite"
_DT = 0.01
_DURATION = 22.0
_LAUNCH_PITCH_DEG = 85.0       # γ₀ near-vertical (° above horizon)
_LAUNCH_HEADING_DEG = 0.0      # launch due north; the target bearing turns it
_BURNOUT_PITCH_DEG = 12.0      # programmed pitch-over target → big sustained ramp
_TARGET_NED = [20000.0, 20000.0, 0.0]  # 45° bearing → sustained yaw turn

# Attitude-integral gain that ACTIVATES the integrator for the conditional
# clamp/leak knobs (default k_att_i = 0 ⇒ integrator dormant ⇒ clamp/leak inert).
_KI_ACT = 25.0
_KI_ACT_LEAK = 15.0


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _run(client: TestClient, control_params: Optional[dict] = None):
    """POST a ground-launched programmed pitch-over ascent under pid-cascade."""
    body: dict = {
        "preset": _PRESET,
        "dt": _DT,
        "duration": _DURATION,
        "launch_pitch_deg": _LAUNCH_PITCH_DEG,
        "launch_heading_deg": _LAUNCH_HEADING_DEG,
        "navigation_backend": "truth",
        "control_backend": "pid-cascade",
        "allocation_backend": "fins",
        "guidance_program": [{"law_id": "pitch-program", "guard": "manual"}],
        "guidance_params": {
            "pitch_program_mode": "programmed",
            "pitch_program_burnout_pitch_deg": _BURNOUT_PITCH_DEG,
        },
        "target_pose": {"position_ned": _TARGET_NED},
        "stop_on_ground_impact": True,
        "history_min_dt": 0.1,
    }
    if control_params is not None:
        body["control_params"] = control_params
    return client.post("/api/runs", json=body)


def _peak_body_rate(resp, axis: int) -> float:
    """max |omega_body[axis]| over the run history — the per-axis loop output."""
    assert resp.status_code == 200, resp.text
    hist = resp.json().get("history") or []
    assert hist, "pid-cascade run produced no history"
    return max(abs(float(s.get("omega_body", [0.0, 0.0, 0.0])[axis])) for s in hist)


def _rel(baseline: float, perturbed: float) -> float:
    return abs(perturbed - baseline) / max(abs(baseline), 1e-9)


@pytest.fixture(scope="module")
def baseline(client: TestClient):
    """The DEFAULT-config pid-cascade ascent — reused as the baseline for the
    9 always-active knobs (the per-axis attitude P, attitude I, and rate I).
    Returns the per-axis peak body rates."""
    resp = _run(client, {})
    return {ax: _peak_body_rate(resp, ax) for ax in (ROLL, PITCH, YAW)}, resp


# --------------------------------------------------------------------------- #
# Premise guards (Rule #59 + the whole-suite validity check).
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_pid_cascade_field_accepted_by_wire(client: TestClient) -> None:
    """A pid-cascade ControlParams override is accepted (not extra=forbid)."""
    r = _run(client, {"k_att_pitch": 10.0})
    assert r.status_code == 200, r.text
    assert (r.json().get("history") or []), "run produced no history"


@pytest.mark.essential
def test_cascade_is_actually_active(baseline) -> None:
    """The premise of every differential below: the pid-cascade must run
    (flight phase advances past Armed=2 AND the fins deflect). A dormant
    cascade (e.g. an under-thrust air-launch stuck at Armed) would make every
    knob falsely FLAT — this guard pins that the controller is engaged."""
    _, resp = baseline
    hist = resp.json().get("history") or []
    phases = {int(s.get("flight_phase", -1)) for s in hist}
    assert max(phases) > 2, f"cascade dormant (phases={sorted(phases)})"
    peak_fin = max(
        max(abs(float(d)) for d in s.get("fin_deflections", [0.0])) for s in hist
    )
    assert peak_fin > 1e-3, f"cascade emitted no fin deflection ({peak_fin})"


# --------------------------------------------------------------------------- #
# Per-axis attitude PROPORTIONAL gain — k_att_{pitch,roll,yaw}.
# Higher K_att scales omega_cmd = K_att·att_err directly → harder body rate.
# --------------------------------------------------------------------------- #
def test_k_att_pitch_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"k_att_pitch": 25.0}), PITCH)
    rel = _rel(base[PITCH], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: k_att_pitch 4.0→25.0 moved peak pitch rate only "
        f"{rel * 100:.2f}% ({base[PITCH]:.5f}→{pert:.5f})"
    )


def test_k_att_roll_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"k_att_roll": 25.0}), ROLL)
    rel = _rel(base[ROLL], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: k_att_roll 4.0→25.0 moved peak roll rate only "
        f"{rel * 100:.2f}% ({base[ROLL]:.5f}→{pert:.5f})"
    )


def test_k_att_yaw_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"k_att_yaw": 25.0}), YAW)
    rel = _rel(base[YAW], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: k_att_yaw 4.0→25.0 moved peak yaw rate only "
        f"{rel * 100:.2f}% ({base[YAW]:.5f}→{pert:.5f})"
    )


# --------------------------------------------------------------------------- #
# Per-axis attitude INTEGRAL gain — k_att_i_{pitch,roll,yaw}.
# Default 0 (pure-P). Turning it on adds K_att_i·∫att_err to omega_cmd; the
# sustained ascent error winds the integrator → measurably harder body rate.
# --------------------------------------------------------------------------- #
def test_k_att_i_pitch_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"k_att_i_pitch": 15.0}), PITCH)
    rel = _rel(base[PITCH], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: k_att_i_pitch 0→15 (integrator off→on) moved peak pitch "
        f"rate only {rel * 100:.2f}% ({base[PITCH]:.5f}→{pert:.5f})"
    )


def test_k_att_i_roll_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"k_att_i_roll": 15.0}), ROLL)
    rel = _rel(base[ROLL], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: k_att_i_roll 0→15 (integrator off→on) moved peak roll "
        f"rate only {rel * 100:.2f}% ({base[ROLL]:.5f}→{pert:.5f})"
    )


def test_k_att_i_yaw_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"k_att_i_yaw": 15.0}), YAW)
    rel = _rel(base[YAW], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: k_att_i_yaw 0→15 (integrator off→on) moved peak yaw "
        f"rate only {rel * 100:.2f}% ({base[YAW]:.5f}→{pert:.5f})"
    )


# --------------------------------------------------------------------------- #
# Attitude-integrator anti-windup CLAMP — att_integrator_clamp_{pitch,roll,yaw}.
# CONDITIONAL: operative only with the integrator active (k_att_i_<axis>>0).
# Both runs hold k_att_i_<axis>=25; only the clamp varies (0.02 rad·s vs 10),
# so the winding integrator is hard-clamped vs free → different omega_cmd.
# --------------------------------------------------------------------------- #
def test_att_integrator_clamp_pitch_influence(client: TestClient) -> None:
    b = _peak_body_rate(
        _run(client, {"k_att_i_pitch": _KI_ACT, "att_integrator_clamp_pitch": 0.02}),
        PITCH,
    )
    p = _peak_body_rate(
        _run(client, {"k_att_i_pitch": _KI_ACT, "att_integrator_clamp_pitch": 10.0}),
        PITCH,
    )
    rel = _rel(b, p)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: att_integrator_clamp_pitch 0.02→10 (k_att_i_pitch=25) moved "
        f"peak pitch rate only {rel * 100:.2f}% ({b:.5f}→{p:.5f})"
    )


def test_att_integrator_clamp_roll_influence(client: TestClient) -> None:
    b = _peak_body_rate(
        _run(client, {"k_att_i_roll": _KI_ACT, "att_integrator_clamp_roll": 0.02}),
        ROLL,
    )
    p = _peak_body_rate(
        _run(client, {"k_att_i_roll": _KI_ACT, "att_integrator_clamp_roll": 10.0}),
        ROLL,
    )
    rel = _rel(b, p)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: att_integrator_clamp_roll 0.02→10 (k_att_i_roll=25) moved "
        f"peak roll rate only {rel * 100:.2f}% ({b:.5f}→{p:.5f})"
    )


def test_att_integrator_clamp_yaw_influence(client: TestClient) -> None:
    b = _peak_body_rate(
        _run(client, {"k_att_i_yaw": _KI_ACT, "att_integrator_clamp_yaw": 0.02}),
        YAW,
    )
    p = _peak_body_rate(
        _run(client, {"k_att_i_yaw": _KI_ACT, "att_integrator_clamp_yaw": 10.0}),
        YAW,
    )
    rel = _rel(b, p)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: att_integrator_clamp_yaw 0.02→10 (k_att_i_yaw=25) moved "
        f"peak yaw rate only {rel * 100:.2f}% ({b:.5f}→{p:.5f})"
    )


# --------------------------------------------------------------------------- #
# Leaky-integrator LEAK rate — att_integrator_leak_hz.
# CONDITIONAL: operative only with the integrator active. Both runs activate
# all 3 attitude integrators (k_att_i=15); leak 0 (pure integrator, winds
# fully) vs 30 Hz (fast decay, integrator stays small) → different omega_cmd.
# --------------------------------------------------------------------------- #
def test_att_integrator_leak_hz_influence(client: TestClient) -> None:
    active = {
        "k_att_i_pitch": _KI_ACT_LEAK,
        "k_att_i_roll": _KI_ACT_LEAK,
        "k_att_i_yaw": _KI_ACT_LEAK,
    }
    b = _peak_body_rate(_run(client, {**active, "att_integrator_leak_hz": 0.0}), ROLL)
    p = _peak_body_rate(_run(client, {**active, "att_integrator_leak_hz": 30.0}), ROLL)
    rel = _rel(b, p)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: att_integrator_leak_hz 0→30 (k_att_i=15) moved peak roll "
        f"rate only {rel * 100:.2f}% ({b:.5f}→{p:.5f})"
    )


# --------------------------------------------------------------------------- #
# Inner rate-loop INTEGRAL gain — ki_{pitch,roll,yaw}.
# Per-axis override of Ki_rate_<axis>; the sustained body-rate tracking error
# winds the rate integrator → measurably harder body rate.
# --------------------------------------------------------------------------- #
def test_ki_pitch_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"ki_pitch": 8.0}), PITCH)
    rel = _rel(base[PITCH], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: ki_pitch 0.05→8 moved peak pitch rate only "
        f"{rel * 100:.2f}% ({base[PITCH]:.5f}→{pert:.5f})"
    )


def test_ki_roll_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"ki_roll": 8.0}), ROLL)
    rel = _rel(base[ROLL], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: ki_roll 0.005→8 moved peak roll rate only "
        f"{rel * 100:.2f}% ({base[ROLL]:.5f}→{pert:.5f})"
    )


def test_ki_yaw_influence(client: TestClient, baseline) -> None:
    base, _ = baseline
    pert = _peak_body_rate(_run(client, {"ki_yaw": 8.0}), YAW)
    rel = _rel(base[YAW], pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"Rule #99: ki_yaw 0.05→8 moved peak yaw rate only "
        f"{rel * 100:.2f}% ({base[YAW]:.5f}→{pert:.5f})"
    )


# --------------------------------------------------------------------------- #
# Determinism guard (Rule #20) — same control_params ⇒ bit-exact observable.
# Defends the differential gate against a false positive from RNG/timing.
# --------------------------------------------------------------------------- #
def test_same_control_params_yields_zero_delta(client: TestClient) -> None:
    a = _peak_body_rate(_run(client, {"k_att_pitch": 25.0}), PITCH)
    b = _peak_body_rate(_run(client, {"k_att_pitch": 25.0}), PITCH)
    assert abs(a - b) < 1e-12, (
        f"determinism broken: same control_params produced different peak "
        f"pitch rate ({a} vs {b})"
    )


# --------------------------------------------------------------------------- #
# Envelope guards (Rule #32 / #13) — out-of-range knobs are REJECTED (422),
# never silently clamped. Confirms the ControlParams ge/le bounds are enforced.
# --------------------------------------------------------------------------- #
def test_over_envelope_knob_rejected(client: TestClient) -> None:
    # k_att_pitch le=100; ki_pitch le=1000; leak le=100.
    for cp in ({"k_att_pitch": 999.0}, {"ki_pitch": 5000.0},
               {"att_integrator_leak_hz": 999.0}):
        r = _run(client, cp)
        assert r.status_code == 422, (
            f"over-envelope {cp} must be rejected (Rule #32); got {r.status_code}"
        )


def test_negative_knob_rejected(client: TestClient) -> None:
    # All these knobs are ge=0 — a negative value must 422.
    for cp in ({"k_att_roll": -1.0}, {"k_att_i_yaw": -1.0},
               {"att_integrator_clamp_pitch": -2.0}):
        r = _run(client, cp)
        assert r.status_code == 422, (
            f"negative {cp} must be rejected (Rule #32); got {r.status_code}"
        )
