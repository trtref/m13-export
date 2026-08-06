#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-RULE99.GNC-KNOB-COVERAGE.3 — Rule #99 differential test for the
``ControlParams.pid_ki`` BROADCAST knob.

WHAT pid_ki IS
--------------
``pid_ki`` is the pid-cascade outer-loop integral gain. The wire
(``gnc_factories._apply_pid_gains``) BROADCASTS the single ``pid_ki`` to all
three rate-loop integral gains ``Ki_rate_{pitch,yaw,roll}`` unless a per-axis
``ki_pitch/ki_roll/ki_yaw`` override is supplied. The per-axis siblings are
already proven WIRED (``test_input_influence_pid_outer_knobs.py``); this test
closes the BROADCAST entry — the single knob the operator usually tunes — so
the coverage ratchet (J-RULE99.GNC-KNOB-COVERAGE) drops it out of the frozen
``coverage_baseline``.

WHY THE END-TO-END (closed-loop) PATTERN, not the controller-level helper
------------------------------------------------------------------------
Like the per-axis siblings, ``pid_ki`` probes FLAT at the controller level: a
single open-loop ``PIDCascadeAutopilot::compute()`` against a *frozen*
``NavState`` emits a fixed ``omega_cmd`` because the rate integrator
(``omega_int_``) has had no time to accumulate. It only bites once the loop
runs CLOSED and the body-rate error PERSISTS over many ticks (the integrator
winds up and pushes the actual body rotation harder). So this test drives the
full ``POST /api/runs`` closed loop.

THE ENGAGEMENT (the OUTER attitude loop works hard on all 3 axes)
-----------------------------------------------------------------
A GROUND-launched boosted interceptor (``patriot_lite``) under a PROGRAMMED
pitch-over (``pitch-program`` law, ``mode=programmed``): launched near-vertical
(γ₀ = 85°) and commanded to ramp the pitch attitude down to a 12° burnout loft
while steering a 45° target bearing (target offset equally north + east). The
ramp + bearing turn wind sustained pitch/yaw/roll rate errors, so the rate
integrator that ``pid_ki`` scales is genuinely active. The boosted launch
advances the flight phase to PoweredAscent (phase 4) so the cascade is
ACTUALLY ACTIVE — ``PIDCascadeAutopilot::compute`` short-circuits to a zero
moment while ``flight_phase <= 2`` (Armed). ``test_pid_cascade_is_active``
pins this premise.

``navigation_backend="truth"`` isolates the control causal chain — no
estimator transient — so the same gain yields a bit-exact trajectory
(Rule #20 determinism; pinned by ``test_pid_ki_same_value_yields_zero_delta``).

OBSERVABLE
----------
The PEAK BODY RATE ``max over axes of max|omega_body[axis]|`` over the run —
the direct, physically-causal output of the broadcast rate loop. A larger
broadcast integral gain winds the rate integrators harder on every axis and
drives a harder body rotation, a robustly measurable delta (observed ~302 %
for 0.05 → 8.0, ≫ the 2 % registry threshold).

NO ACCEPTANCE PATCH NEEDED
--------------------------
``compute_acceptance_report("pid-cascade", ...)`` builds cleanly today (the
attitude-controller ``command_kind`` defect described in the sibling
``test_input_influence_pid_outer_knobs.py`` is not triggered here), so
``/api/runs`` returns 200 without the surgical patch. If that defect ever
resurfaces and 500s the run, ``_peak_body_rate``'s ``assert status == 200``
fails loud (Rule #13) — a correct regression signal, not a silent skip.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app

# Mirrors the INPUT_INFLUENCE_REGISTRY.yaml convention (2 % relative change).
DELTA_THRESHOLD_REL = 0.02

# Engagement constants (probed J-RULE99.GNC-KNOB-COVERAGE.3: cascade ACTIVE,
# all 3 axes excited, broadcast 0.05 → 8.0 moves peak body rate ~302 %).
_PRESET = "patriot_lite"
_DT = 0.01
_DURATION = 22.0
_LAUNCH_PITCH_DEG = 85.0       # γ₀ near-vertical (° above horizon)
_LAUNCH_HEADING_DEG = 0.0      # launch due north; the target bearing turns it
_BURNOUT_PITCH_DEG = 12.0      # programmed pitch-over target → sustained ramp
_TARGET_NED = [20000.0, 20000.0, 0.0]  # 45° bearing → sustained yaw turn

_PID_KI_BASELINE = 0.05
_PID_KI_PERTURBED = 8.0


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _run(client: TestClient, pid_ki: float | None = None):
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
    if pid_ki is not None:
        body["control_params"] = {"pid_ki": pid_ki}
    return client.post("/api/runs", json=body)


def _peak_body_rate(resp) -> float:
    """max over axes of max |omega_body[axis]| — the broadcast rate-loop output."""
    assert resp.status_code == 200, resp.text
    hist = resp.json().get("history") or []
    assert hist, "pid-cascade run produced no history"
    return max(
        max(abs(float(s.get("omega_body", [0.0, 0.0, 0.0])[a])) for a in range(3))
        for s in hist
    )


def _rel(baseline: float, perturbed: float) -> float:
    return abs(perturbed - baseline) / max(abs(baseline), 1e-9)


# --------------------------------------------------------------------------- #
# Premise guards (Rule #59 + the whole-suite validity check).
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_pid_ki_field_accepted_by_wire(client: TestClient) -> None:
    """A pid_ki ControlParams override is accepted (not extra=forbid)."""
    resp = _run(client, _PID_KI_BASELINE)
    assert resp.status_code == 200, resp.text


@pytest.mark.essential
def test_pid_cascade_is_active(client: TestClient) -> None:
    """Premise: the boosted ascent advances to PoweredAscent so the cascade
    actually commands non-trivial body rates (else every gain is falsely FLAT)."""
    peak = _peak_body_rate(_run(client, _PID_KI_BASELINE))
    assert peak > 1e-3, (
        f"peak body rate {peak:.2e} rad/s ~ 0 — the cascade never engaged; "
        "the engagement no longer excites the attitude loop."
    )


# --------------------------------------------------------------------------- #
# The Rule #99 differential proof.
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_pid_ki_broadcast_drives_body_rate(client: TestClient) -> None:
    """Rule #99: raising the BROADCAST pid_ki (0.05 → 8.0) winds the rate
    integrators on every axis harder, measurably changing the peak body rate."""
    base = _peak_body_rate(_run(client, _PID_KI_BASELINE))
    pert = _peak_body_rate(_run(client, _PID_KI_PERTURBED))
    rel = _rel(base, pert)
    assert rel > DELTA_THRESHOLD_REL, (
        f"pid_ki is a SILENT BACKDOOR (Rule #99): broadcast 0.05 → 8.0 moved "
        f"peak body rate only {rel * 100:.3f}% (< {DELTA_THRESHOLD_REL * 100:.1f}%). "
        f"base={base:.6f} pert={pert:.6f} rad/s."
    )


def test_pid_ki_same_value_yields_zero_delta(client: TestClient) -> None:
    """Rule #20 determinism: the same pid_ki under truth nav is bit-exact."""
    a = _peak_body_rate(_run(client, _PID_KI_BASELINE))
    b = _peak_body_rate(_run(client, _PID_KI_BASELINE))
    assert a == b, f"non-deterministic peak body rate: {a!r} != {b!r}"


def test_pid_ki_envelope(client: TestClient) -> None:
    """Rule #32: pid_ki is bounded [0, 1000]; out-of-range → 422."""
    lo = _run(client, -1.0)
    hi = _run(client, 1001.0)
    assert lo.status_code == 422 and hi.status_code == 422, (
        lo.status_code,
        hi.status_code,
    )
