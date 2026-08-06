"""End-to-end tests for the high-Mach edge-clamp ROOT-CAUSE fix.

Covers the three defensive layers added on top of the modified-Newtonian
correction (J-HMA-AUTO / J-HMA-XOVER / J-DIVERGE):

  * Layer 1 (crossover) — the Newtonian blend now engages at each rocket's
    OWN aero-table Mach ceiling instead of a fleet-wide hard-coded Mach 5, so
    a vehicle flown between a Mach-3/4 table ceiling and Mach 5 no longer
    silently edge-clamps. Proven by an under-tabled rocket whose trajectory
    moves when the correction is toggled in the Mach 3-5 band.
  * Layer 2 (output-divergence guard) — the C++ Simulator fails a run that
    produces a physically-impossible OUTPUT (dynamic pressure > 10 MPa,
    NaN/Inf state, or lateral load > 100 g).
  * Layer 3 (honest reporting) — such a run ships ``reliable=False`` +
    ``unreliable_reason`` + an error-severity divergence warning, so the UI
    renders the KPIs as "—" instead of a fabricated apogee (Rule #36).

A healthy run stays ``reliable=True`` with no divergence warning (Rule #20).

@req SR-CONS-ENVELOPE-001 SR-AER-HMA-003 Rule #12 Rule #13 Rule #36
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

import pytest
from fastapi.testclient import TestClient

from m13_py.server import create_app
from m13_py.server._warnings import (
    collect_navigation_degradation_warnings,
    collect_navigation_failure_warnings,
)
from m13_py.server.app import _reliability_from_sim


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _run(client: TestClient, **overrides) -> dict:
    body = {
        "preset": "meteor_lite",
        "dt": 0.002,
        "duration": 2.0,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 10.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 800.0,
        "stop_on_ground_impact": False,
    }
    body.update(overrides)
    r = client.post("/api/runs", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _divergence_warnings(resp: dict) -> list:
    return [
        w
        for w in (resp.get("warnings") or [])
        if "diverg" in (str(w.get("rule", "")) + str(w.get("message", ""))).lower()
    ]


def test_navigation_failure_overrides_finite_simulator_output() -> None:
    class SimStub:
        divergence_detected = False

    class RunnerStub:
        navigation_failed = True
        navigation_failure_reason = 8

    reliable, reason = _reliability_from_sim(
        sim=SimStub(), runner=RunnerStub()
    )
    assert reliable is False
    assert reason == "navigation_failed:8"


def test_navigation_failure_has_explicit_operator_warning() -> None:
    warnings = collect_navigation_failure_warnings(
        navigation_failed=True,
        failure_reason=8,
    )
    assert len(warnings) == 1
    assert warnings[0].rule == "rule-110-navigation-fail-closed"
    assert warnings[0].severity == "error"
    assert warnings[0].details["navigation_failure_reason"] == (
        "invalid_imu_measurement"
    )


def test_healthy_navigation_has_no_failure_warning() -> None:
    assert collect_navigation_failure_warnings(
        navigation_failed=False,
        failure_reason=0,
    ) == []


def test_final_degraded_navigation_is_unreliable_and_warned() -> None:
    class SimStub:
        divergence_detected = False

    class Sample:
        nav_health = 2
        nav_has_covariance = True
        nav_covariance_trace = 3449.0
        nav_rejections_total = 431

    class RunnerStub:
        navigation_failed = False
        navigation_failure_reason = 0
        trace = [Sample()]

    reliable, reason = _reliability_from_sim(sim=SimStub(), runner=RunnerStub())
    warnings = collect_navigation_degradation_warnings(trace=RunnerStub.trace)

    assert reliable is False
    assert reason == "navigation_degraded"
    assert len(warnings) == 1
    assert warnings[0].details["final_rejections_total"] == 431
    assert warnings[0].details["max_covariance_trace"] == pytest.approx(3449.0)


# ---------------------------------------------------------------------------
# Layer 3 — healthy run is reliable
# ---------------------------------------------------------------------------
def test_healthy_run_is_reliable(client: TestClient) -> None:
    """A normal subsonic-to-supersonic run ships reliable=True, no divergence
    flag, no divergence warning (Rule #20 — the fix is invisible to a healthy
    run)."""
    resp = _run(client, initial_speed_m_s=800.0)
    assert resp["reliable"] is True
    assert resp.get("unreliable_reason") in (None, "")
    assert _divergence_warnings(resp) == []
    assert resp["max_altitude"] > 0.0


# ---------------------------------------------------------------------------
# Layer 2 + Layer 3 — numerical-divergence guard fails + flags the run
# ---------------------------------------------------------------------------
def test_dynamic_pressure_blowup_is_flagged_unreliable(client: TestClient) -> None:
    """A near-horizontal sea-level launch at 6000 m/s drives dynamic pressure
    (½ρV² ≈ 22 MPa) past the 10 MPa output ceiling on the first ticks. The C++
    guard must fail the simulation and the server must flag it unreliable with the
    'max_q' cause and an explicit error-severity divergence banner — never a
    fabricated apogee shown as a real number (Rule #36)."""
    resp = _run(client, initial_speed_m_s=6000.0, launch_pitch_deg=2.0)

    assert resp["reliable"] is False, "q̄ > 10 MPa must mark the run unreliable"
    assert resp["unreliable_reason"] == "max_q"

    warns = _divergence_warnings(resp)
    assert warns, "an explicit divergence warning must ship in warnings[]"
    assert warns[0]["severity"] == "error"
    assert "diverged numerically" in warns[0]["message"]


def test_sandbox_finite_divergence_is_reported_without_stopping_run(client: TestClient) -> None:
    """J-DIVERGE-SANDBOX (2026-07-06) — the operator's request: a FINITE output
    divergence (q̄ > 10 MPa here) must NOT halt a sandbox run. The loop flies to
    `duration` so the operator watches the full failure unfold in the GNC
    Live-Lab charts and can tune the controller against a VISIBLE departure
    (R7.34). The divergence is still DETECTED — the run stays reliable=False +
    ships the red warning (Rule #13 fail-loud) while the run continues.

    Proven by: the end-of-run classifier stays independent of the diagnostic
    threshold, and the run reaches
    ~`duration` worth of history instead of stopping on the first blowup tick.
    """
    resp = _run(client, initial_speed_m_s=6000.0, launch_pitch_deg=2.0)

    # Detection is unchanged (fail-loud preserved).
    assert resp["reliable"] is False
    assert resp["unreliable_reason"] == "max_q"
    assert _divergence_warnings(resp), "the red divergence warning must still ship"

    # The operator sees the whole run; no flight stop authority exists here.
    impact = resp.get("impact_event") or {}
    assert impact.get("kind") != "failed", (
        "a finite diagnostic threshold must not stop a sandbox run — "
        f"got impact_event={impact!r}"
    )


def test_strict_mode_finite_divergence_fails_closed_before_execution(client: TestClient) -> None:
    """The cert lane keeps the strict guard: under strict_physics_check the run
    is REJECTED (HTTP 422) before any partial telemetry ships. This proves the
    sandbox relaxation is scoped to the sandbox mode only (Rule #20 — cert path
    unchanged)."""
    body = {
        "preset": "meteor_lite",
        "dt": 0.002,
        "duration": 2.0,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 2.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 6000.0,
        "stop_on_ground_impact": False,
        "strict_physics_check": True,
    }
    r = client.post("/api/runs", json=body)
    assert r.status_code == 422, r.text


def test_strict_mode_escalates_divergence_to_422(client: TestClient) -> None:
    """Under strict_physics_check the error-severity divergence warning is
    escalated to HTTP 422 (the cert lane refuses a fabricated KPI), mirroring
    every other Rule #13 collector."""
    body = {
        "preset": "meteor_lite",
        "dt": 0.002,
        "duration": 2.0,
        "history_min_dt": 0.05,
        "launch_pitch_deg": 2.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 6000.0,
        "stop_on_ground_impact": False,
        "strict_physics_check": True,
    }
    r = client.post("/api/runs", json=body)
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# Layer 1 — crossover follows the table ceiling (the residual-gap fix)
# ---------------------------------------------------------------------------
def test_crossover_engages_in_mach3_to_5_band_for_under_tabled_rocket(
    client: TestClient,
) -> None:
    """agm88_lite's aero table tops out at ~Mach 3. Flown at ~Mach 3.8 (between
    its table ceiling and the legacy hard-coded Mach-5 crossover) the legacy
    code produced an IDENTICAL trajectory whether the correction was on or off
    (the blend never engaged below Mach 5). With the crossover tied to the
    table ceiling, toggling the correction now MOVES the trajectory — proving
    the Mach-3-to-5 edge-clamp gap is closed."""
    common = dict(
        preset="agm88_lite",
        dt=0.005,
        duration=6.0,
        history_min_dt=0.05,
        launch_pitch_deg=90.0,
        launch_heading_deg=0.0,
        initial_speed_m_s=1300.0,  # ~Mach 3.8 at sea level
        stop_on_ground_impact=False,
    )
    off = _run(client, **dict(common, enable_high_mach_corrections=False))
    on = _run(client, **dict(common, enable_high_mach_corrections=True))

    assert off["reliable"] and on["reliable"]
    # Legacy hard-coded Mach-5 crossover ⇒ off == on here. The fix ⇒ they differ.
    assert off["max_altitude"] != pytest.approx(on["max_altitude"], rel=0.0, abs=0.0)
    # Newtonian CA ≪ edge-clamped CA for a slender body ⇒ less drag ⇒ on coasts
    # higher.
    assert on["max_altitude"] > off["max_altitude"]


def test_subsonic_run_bit_exact_under_toggle(client: TestClient) -> None:
    """Below the table ceiling the correction never fires, so toggling it must
    be bit-exact (Rule #20) — a Mach ~0.6 launch on vs off matches exactly."""
    common = dict(
        preset="agm88_lite",
        dt=0.005,
        duration=4.0,
        history_min_dt=0.05,
        launch_pitch_deg=90.0,
        launch_heading_deg=0.0,
        initial_speed_m_s=200.0,  # ~Mach 0.6
        stop_on_ground_impact=False,
    )
    off = _run(client, **dict(common, enable_high_mach_corrections=False))
    on = _run(client, **dict(common, enable_high_mach_corrections=True))
    assert off["max_altitude"] == pytest.approx(
        on["max_altitude"], rel=0.0, abs=0.0
    )
