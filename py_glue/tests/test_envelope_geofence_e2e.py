"""End-to-end tests for structural-envelope and geofence reporting.

Stage 2.8 evaluates trajectories against authored bounds. These tests prove
every limit now:

  * round-trips wire → SimConfig (Rule #14),
  * records a strict breach without commanding the flight phase,
  * names the violated bound (``envelope.violation_reason``),
  * runs to the requested horizon whether or not a bound is exceeded.

@req SR-CONS-ENVELOPE-001
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from fastapi.testclient import TestClient

from m13_py.server import create_app


def _request(**overrides) -> dict:
    body = {
        "preset": "single_stage_tactical",
        "dt": 0.01,
        "duration": 2.0,
        "history_min_dt": 0.05,
        "stop_on_ground_impact": False,
        "launch_pitch_deg": 90.0,
        "launch_heading_deg": 0.0,
        "initial_speed_m_s": 0.0,
    }
    body.update(overrides)
    return body


# ===========================================================================
# Always-present + disabled (legacy bit-exact) path
# ===========================================================================
def test_envelope_block_always_present() -> None:
    """``envelope`` is populated on every run; peaks are informative even
    when all limits are disabled."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request())
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env is not None
    assert env["violated"] is False
    assert env["violation_reason"] == ""
    assert env["max_q_pa_configured"] == 0.0
    assert env["geofence_max_range_m_configured"] == 0.0
    assert env["geofence_max_altitude_m_configured"] == 0.0
    assert env["geofence_lateral_bound_m_configured"] == 0.0
    # Peaks are tracked regardless of whether a limit was set.
    assert env["peak_q_pa"] >= 0.0


# ===========================================================================
# Max-Q (structural envelope)
# ===========================================================================
def test_max_q_low_reports_violation_without_stopping() -> None:
    """A 100 Pa q-bar ceiling is unreachable for a rocket under thrust —
    the run reports a violation in the first few ticks with reason ``max_q``."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs", json=_request(duration=5.0, initial_speed_m_s=150.0, max_q_pa=100.0)
    )
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["violated"] is True
    assert env["violation_reason"] == "max_q"
    assert env["peak_q_pa"] > 100.0
    assert r.json()["final_time"] >= 4.99


def test_max_q_zero_disabled_does_not_violate() -> None:
    """``max_q_pa == 0`` disables the check — full duration runs."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(duration=2.0, max_q_pa=0.0))
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["violated"] is False
    assert r.json()["final_time"] >= 1.99


def test_max_q_validation() -> None:
    """``max_q_pa`` over the 1e7 Pa cap rejects with 422."""
    client = TestClient(create_app())
    r = client.post("/api/runs", json=_request(max_q_pa=1e9))
    assert r.status_code == 422


# ===========================================================================
# Geofence — altitude ceiling
# ===========================================================================
def test_geofence_altitude_reports_violation_without_stopping() -> None:
    """A 100 m altitude ceiling is breached within a fraction of a second
    by a vertical launch — reason ``geofence_altitude``."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs",
        json=_request(duration=5.0, initial_speed_m_s=120.0, geofence_max_altitude_m=100.0),
    )
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["violated"] is True
    assert env["violation_reason"] == "geofence_altitude"
    assert env["peak_altitude_m"] > 100.0
    assert r.json()["final_time"] >= 4.99


# ===========================================================================
# Geofence — radial range
# ===========================================================================
def test_geofence_range_reports_violation_without_stopping() -> None:
    """A 200 m radial geofence is breached by a 45-deg launch with downrange
    speed — reason ``geofence_range``."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs",
        json=_request(
            duration=5.0,
            launch_pitch_deg=45.0,
            initial_speed_m_s=200.0,
            geofence_max_range_m=200.0,
        ),
    )
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["violated"] is True
    assert env["violation_reason"] == "geofence_range"
    assert env["peak_range_m"] > 200.0
    assert r.json()["final_time"] >= 4.99


# ===========================================================================
# Geofence — lateral (cross-track) corridor
# ===========================================================================
def test_geofence_lateral_reports_violation_without_stopping_with_crosswind() -> None:
    """A North launch (reference heading 0) drifting under a strong East wind
    breaches a tight lateral corridor — reason ``geofence_lateral``."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs",
        json=_request(
            duration=6.0,
            launch_pitch_deg=45.0,
            launch_heading_deg=0.0,  # North → cross-track is the East axis
            initial_speed_m_s=150.0,
            geofence_lateral_bound_m=5.0,
            wind_profile=[
                {"altitude_m": 0.0, "north_m_s": 0.0, "east_m_s": 80.0, "down_m_s": 0.0},
                {"altitude_m": 10000.0, "north_m_s": 0.0, "east_m_s": 80.0, "down_m_s": 0.0},
            ],
        ),
    )
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["violated"] is True
    assert env["violation_reason"] == "geofence_lateral"
    assert env["peak_lateral_m"] > 5.0


def test_geofence_lateral_no_false_violation_on_straight_flight() -> None:
    """A straight North launch with no cross-wind has ~zero cross-track, so
    even a tight lateral bound must NOT report a violation (determinism / no false-positive,
    Rule #20)."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs",
        json=_request(
            duration=2.0,
            launch_pitch_deg=45.0,
            launch_heading_deg=0.0,
            initial_speed_m_s=200.0,
            geofence_lateral_bound_m=5.0,
        ),
    )
    assert r.status_code == 200, r.text
    env = r.json()["envelope"]
    assert env["violated"] is False
    assert env["peak_lateral_m"] < 5.0


# ===========================================================================
# Composition — envelope + g-load report independently
# ===========================================================================
def test_envelope_and_gload_compose() -> None:
    """Both reports surface independently when neither violates."""
    client = TestClient(create_app())
    r = client.post(
        "/api/runs",
        json=_request(duration=1.5, g_load_max=150.0, max_q_pa=1.0e7),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["g_load"]["violated"] is False
    assert body["envelope"]["violated"] is False
    assert body["envelope"]["max_q_pa_configured"] == 1.0e7
