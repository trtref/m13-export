#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Rule #99 differential tests for the boost-attitude pitch-program knobs.

``PitchProgramGuidance`` emits an attitude quaternion, not an acceleration
command. The tests therefore use an attitude-domain controller, prove the
exact authored pitch at the guidance output, and independently require a
material physical-path change. They do not infer command sign from apogee:
the current untuned SMC/airframe engagement is nonlinear under large attitude
steps, so its apogee is not monotonic in commanded pitch (Rule #38/#99).

An acceleration-only controller such as ``three-loop`` is not a consumer for
this law. Request validation must reject that incompatible command-domain pair
with 422 instead of accepting data that the controller cannot use (Rule
#13/#111).
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from m13_py.server.app import create_app

DELTA_THRESHOLD_REL = 0.02

_PRESET = "iskander_lite"
_DT = 0.01
_DURATION = 120.0
_LAUNCH_PITCH_DEG = 50.0
_TARGET_NED = [80000.0, 0.0, 0.0]

# Programmed boost pitch held steep (85°) vs ramped shallow (5°).
_BURNOUT_STEEP = 85.0
_BURNOUT_SHALLOW = 5.0


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app(), raise_server_exceptions=False)


def _run(client: TestClient, *, gp: dict, control: str = "sliding-mode-control"):
    """POST a ground-launched pitch-program ascent under the given autopilot."""
    return client.post(
        "/api/runs",
        json={
            "preset": _PRESET,
            "dt": _DT,
            "duration": _DURATION,
            "launch_pitch_deg": _LAUNCH_PITCH_DEG,
            "navigation_backend": "truth",
            "control_backend": control,
            "allocation_backend": "fins",
            "guidance_program": [{"law_id": "pitch-program", "guard": "manual"}],
            "guidance_params": gp,
            "target_pose": {"position_ned": _TARGET_NED},
            "stop_on_ground_impact": True,
            "history_min_dt": 0.1,
        },
    )


def _apogee_m(resp) -> float:
    """max(-pos_ned[2]) over the run history — the loft outcome."""
    assert resp.status_code == 200, resp.text
    hist = resp.json().get("history") or []
    assert hist, "pitch-program run produced no history"
    return max(-float(s["pos_ned"][2]) for s in hist)


def _rel(baseline: float, perturbed: float) -> float:
    return abs(perturbed - baseline) / max(abs(baseline), 1e-9)


def _guidance_pitch_deg_at(resp, time_s: float) -> float:
    """Return commanded body-X elevation above the NED horizon."""
    assert resp.status_code == 200, resp.text
    trace = resp.json().get("gnc_trace") or []
    assert trace, "pitch-program run produced no GNC trace"
    row = min(trace, key=lambda sample: abs(float(sample["t"]) - time_s))
    guidance = row["guidance"]
    assert guidance["has_quat_cmd"] is True
    w, x, y, z = (float(value) for value in guidance["quat_cmd"])
    sin_pitch = max(-1.0, min(1.0, 2.0 * (w * y - z * x)))
    return math.degrees(math.asin(sin_pitch))


def _programmed(burnout_deg: float) -> dict:
    return {
        "pitch_program_mode": "programmed",
        "pitch_program_burnout_pitch_deg": burnout_deg,
    }


# --------------------------------------------------------------------------- #
# Premise guards (Rule #59).
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_pitch_program_field_accepted_by_wire(client: TestClient) -> None:
    """The pitch-program GuidanceParams overrides are accepted (not forbid)."""
    resp = _run(client, gp=_programmed(_BURNOUT_STEEP))
    assert resp.status_code == 200, resp.text


@pytest.mark.essential
def test_smc_realizes_boost_quat(client: TestClient) -> None:
    """Premise: under sliding-mode-control the boost ascent reaches a
    non-trivial apogee (the quat command is actually realized)."""
    apogee = _apogee_m(_run(client, gp=_programmed(_BURNOUT_STEEP)))
    assert apogee > 1000.0, (
        f"apogee {apogee:.1f} m too low — the SMC boost-quat chain no longer "
        "lofts the vehicle; the engagement premise is broken."
    )


# --------------------------------------------------------------------------- #
# Rule #99 differential proofs (WIRED under an attitude-tracking autopilot).
# --------------------------------------------------------------------------- #
@pytest.mark.essential
def test_burnout_pitch_deg_reshapes_apogee(client: TestClient) -> None:
    """The authored pitch reaches the quaternion and changes the flown loft."""
    steep_resp = _run(client, gp=_programmed(_BURNOUT_STEEP))
    shallow_resp = _run(client, gp=_programmed(_BURNOUT_SHALLOW))
    steep_cmd = _guidance_pitch_deg_at(steep_resp, 30.0)
    shallow_cmd = _guidance_pitch_deg_at(shallow_resp, 30.0)
    assert steep_cmd == pytest.approx(_BURNOUT_STEEP, abs=0.05)
    assert shallow_cmd == pytest.approx(_BURNOUT_SHALLOW, abs=0.05)
    assert steep_cmd > shallow_cmd + 70.0

    steep = _apogee_m(steep_resp)
    shallow = _apogee_m(shallow_resp)
    rel = _rel(steep, shallow)
    assert rel > DELTA_THRESHOLD_REL, (
        f"pitch_program_burnout_pitch_deg is a SILENT BACKDOOR (Rule #99): "
        f"85° → 5° moved apogee only {rel * 100:.3f}% "
        f"(< {DELTA_THRESHOLD_REL * 100:.1f}%). steep={steep:.1f} "
        f"shallow={shallow:.1f} m."
    )


@pytest.mark.essential
def test_pitch_program_mode_reshapes_apogee(client: TestClient) -> None:
    """Rule #99: under SMC, switching the mode programmed(85°) → gravity-turn
    measurably changes the apogee (different boost attitude schedule)."""
    programmed = _apogee_m(_run(client, gp=_programmed(_BURNOUT_STEEP)))
    gravity = _apogee_m(_run(client, gp={"pitch_program_mode": "gravity-turn"}))
    rel = _rel(programmed, gravity)
    assert rel > DELTA_THRESHOLD_REL, (
        f"pitch_program_mode is a SILENT BACKDOOR (Rule #99): programmed(85°) "
        f"→ gravity-turn moved apogee only {rel * 100:.3f}% "
        f"(< {DELTA_THRESHOLD_REL * 100:.1f}%). programmed={programmed:.1f} "
        f"gravity={gravity:.1f} m."
    )


def test_pitch_program_same_inputs_yield_zero_delta(client: TestClient) -> None:
    """Rule #20 determinism: the same program under truth nav is bit-exact."""
    a = _apogee_m(_run(client, gp=_programmed(_BURNOUT_STEEP)))
    b = _apogee_m(_run(client, gp=_programmed(_BURNOUT_STEEP)))
    assert a == b, f"non-deterministic apogee: {a!r} != {b!r}"


def test_burnout_pitch_deg_envelope(client: TestClient) -> None:
    """Rule #32: pitch_program_burnout_pitch_deg is bounded [-90, 90]."""
    lo = _run(client, gp=_programmed(-91.0))
    hi = _run(client, gp=_programmed(91.0))
    assert lo.status_code == 422 and hi.status_code == 422, (
        lo.status_code,
        hi.status_code,
    )


# --------------------------------------------------------------------------- #
# Command-domain guard: an acceleration-only controller must not accept an
# attitude-only guidance law and silently discard its command.
# --------------------------------------------------------------------------- #
def test_three_loop_rejects_attitude_only_pitch_program(client: TestClient) -> None:
    """Rule #13/#111: reject the incompatible domain pair at the wire."""
    resp = _run(
        client,
        gp=_programmed(_BURNOUT_STEEP),
        control="three-loop",
    )
    assert resp.status_code == 422, resp.text
    detail = resp.text.lower()
    assert "incompatible guidance/control command domains" in detail
    assert "attitude_quaternion" in detail
    assert "acceleration_ned" in detail


# --------------------------------------------------------------------------- #
# Tabulated θ(t) schedule (J-GNC-PITCHTAB, SR-GUI-PITCHPROG-002).
# The multi-point schedule is the same knob family as burnout_pitch_deg: a
# steep-held table lofts high; a shallow table lofts low. Same SMC realization.
# --------------------------------------------------------------------------- #
def _tabulated(times: list[float], pitches: list[float]) -> dict:
    return {
        "pitch_program_mode": "tabulated",
        "pitch_program_schedule_s": times,
        "pitch_program_schedule_deg": pitches,
    }


# A steep-held schedule (near vertical through the boost) vs a shallow one that
# tips over gently. Both are valid, strictly increasing, in-envelope tables and
# start near the launch angle (γ₀=50°) so the SMC boost tracker stays stable
# (an early aggressive tip-over diverges the default-gain autopilot — a
# controller-gain limit, not a guidance issue).
_TAB_STEEP = _tabulated([0.0, 10.0, 20.0, 30.0], [78.0, 76.0, 74.0, 72.0])
_TAB_SHALLOW = _tabulated([0.0, 10.0, 20.0, 30.0], [50.0, 42.0, 34.0, 26.0])


@pytest.mark.essential
def test_tabulated_schedule_accepted_by_wire(client: TestClient) -> None:
    """A valid Tabulated θ(t) schedule is accepted end-to-end (not 422)."""
    resp = _run(client, gp=_TAB_STEEP)
    assert resp.status_code == 200, resp.text


@pytest.mark.essential
def test_tabulated_schedule_reshapes_apogee(client: TestClient) -> None:
    """Both tables reach the quaternion and separate the physical paths."""
    steep_resp = _run(client, gp=_TAB_STEEP)
    shallow_resp = _run(client, gp=_TAB_SHALLOW)
    steep_cmd = _guidance_pitch_deg_at(steep_resp, 20.0)
    shallow_cmd = _guidance_pitch_deg_at(shallow_resp, 20.0)
    assert steep_cmd == pytest.approx(74.0, abs=0.05)
    assert shallow_cmd == pytest.approx(34.0, abs=0.05)
    assert steep_cmd > shallow_cmd + 35.0

    steep = _apogee_m(steep_resp)
    shallow = _apogee_m(shallow_resp)
    rel = _rel(steep, shallow)
    assert rel > DELTA_THRESHOLD_REL, (
        f"pitch_program_schedule is a SILENT BACKDOOR (Rule #99): a steep vs "
        f"shallow θ(t) table moved apogee only {rel * 100:.3f}% "
        f"(< {DELTA_THRESHOLD_REL * 100:.1f}%). steep={steep:.1f} "
        f"shallow={shallow:.1f} m."
    )


def test_tabulated_schedule_deterministic(client: TestClient) -> None:
    """Rule #20: the same Tabulated table under truth nav is bit-exact."""
    a = _apogee_m(_run(client, gp=_TAB_STEEP))
    b = _apogee_m(_run(client, gp=_TAB_STEEP))
    assert a == b, f"non-deterministic tabulated apogee: {a!r} != {b!r}"


def test_tabulated_schedule_differs_from_programmed(client: TestClient) -> None:
    """Rule #16: a Tabulated table that is NOT a straight ramp produces a
    different loft than the single-ramp Programmed mode with the same
    endpoints — proving the intermediate knots are honoured, not collapsed."""
    # Programmed ramps linearly γ₀ → 45°; the table holds steep, then eases down
    # to the same 45° endpoint — same terminus, different interior, so a
    # different apogee (gentle rates keep the SMC boost tracker stable).
    ramp = _apogee_m(_run(client, gp=_programmed(45.0)))
    kinked = _apogee_m(
        _run(client, gp=_tabulated([0.0, 20.0, 30.0], [78.0, 74.0, 45.0]))
    )
    assert _rel(ramp, kinked) > DELTA_THRESHOLD_REL, (
        f"Tabulated interior knots collapsed to the Programmed ramp "
        f"(apogee delta {_rel(ramp, kinked) * 100:.3f}%) — the piecewise-linear "
        "schedule is not being honoured."
    )


@pytest.mark.parametrize(
    "gp",
    [
        # Mismatched column lengths.
        _tabulated([0.0, 1.0, 2.0], [80.0, 50.0]),
        # Non-monotonic (equal) times.
        _tabulated([0.0, 1.0, 1.0], [80.0, 50.0, 30.0]),
        # Non-monotonic (decreasing) times.
        _tabulated([0.0, 2.0, 1.0], [80.0, 50.0, 30.0]),
        # Pitch out of the [-90, 90] envelope.
        _tabulated([0.0, 1.0], [80.0, 91.0]),
        _tabulated([0.0, 1.0], [-91.0, 50.0]),
        # Too many points (> 256, the fixed C++/mission-wire capacity).
        _tabulated(
            [float(i) for i in range(257)],
            [80.0 - 0.1 * float(i) for i in range(257)],
        ),
        # Only one column present.
        {"pitch_program_mode": "tabulated", "pitch_program_schedule_s": [0.0, 1.0]},
    ],
)
def test_tabulated_invalid_schedule_rejected_422(client: TestClient, gp: dict) -> None:
    """Rule #12/#32/#74/#94: malformed θ(t) tables are rejected at the wire
    with 422 — never silently truncated or accepted. (A non-finite value cannot
    be represented in standard JSON so it never reaches the wire; finiteness is
    guarded at the schema field-validator + the C++ constructor instead.)"""
    resp = _run(client, gp=gp)
    assert resp.status_code == 422, (
        f"invalid tabulated schedule was NOT rejected (status "
        f"{resp.status_code}): {gp!r}\n{resp.text}"
    )
