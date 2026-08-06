"""Rule #18 mission target ↔ rocket reach at the run endpoint (J-MIS.3.1).
A target beyond an explicitly VALIDATED upper bound, or a GROUND launch of an
air-launch-only airframe, WARNS in sandbox (default). A passive empirical sweep
never becomes a hard bound merely because it is the farthest sampled point.
and 422s under ``strict_physics_check`` — the mission analogue of the
controller↔stability + guidance↔actuator checks
(test_run_endpoint_guidance_actuator_compat.py).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from m13_py.server._warnings import (
    collect_mission_compatibility_warnings as _collect,
)

try:
    from m13_py.server.app import create_app
    _HAVE_APP = True
except Exception:  # pragma: no cover
    _HAVE_APP = False


# Synthetic validated bound plus benchmark-only and air-launch classifications.
_DERIVED_ENV = {
    "status": "derived",
    "max_range_m": 4513.5,
    "range_limit_kind": "validated_upper_bound",
}
_PASSIVE_SWEEP_ENV = {
    "status": "derived",
    "max_range_m": 4513.5,
    "range_limit_kind": "empirical_sweep_benchmark",
}
_AIR_ENV = {"status": "air_launch_required"}


# ── Unit: the collector logic ───────────────────────────────────────────────
def test_warns_target_beyond_derived_range():
    w = _collect(mission_envelope=_DERIVED_ENV,
                 target_position_ned=[10000.0, 0.0, 0.0],
                 launch_mode=None, rocket_id="Qabthah1")
    assert len(w) == 1
    assert w[0].rule == "rule-18-mission-range"
    assert w[0].severity == "error"
    assert w[0].details["max_range_m"] == 4513.5
    assert w[0].details["target_range_m"] == pytest.approx(10000.0, abs=1.0)


def test_silent_target_within_range():
    assert _collect(mission_envelope=_DERIVED_ENV,
                    target_position_ned=[2000.0, 0.0, 0.0],
                    launch_mode=None, rocket_id="Qabthah1") == []


def test_silent_target_just_inside_tolerance():
    # max_range × 1.05 = 4739.2 m; a target at 4700 m is still in-envelope.
    assert _collect(mission_envelope=_DERIVED_ENV,
                    target_position_ned=[4700.0, 0.0, 0.0],
                    launch_mode=None) == []


def test_cross_range_uses_ground_distance():
    # √(3000² + 4000²) = 5000 m > 4739 m tolerance band → warns.
    w = _collect(mission_envelope=_DERIVED_ENV,
                 target_position_ned=[3000.0, 4000.0, -10.0],
                 launch_mode=None)
    assert len(w) == 1 and w[0].rule == "rule-18-mission-range"


def test_passive_sweep_is_not_misrepresented_as_upper_bound():
    assert _collect(
        mission_envelope=_PASSIVE_SWEEP_ENV,
        target_position_ned=[10000.0, 0.0, 0.0],
        launch_mode=None,
        rocket_id="passive-sweep-rocket",
    ) == []


def test_warns_air_launch_required_on_ground():
    w = _collect(mission_envelope=_AIR_ENV,
                 target_position_ned=[1000.0, 0.0, 0.0],
                 launch_mode="ground", rocket_id="x43_lite")
    assert len(w) == 1
    assert w[0].rule == "rule-18-mission-launch"
    assert w[0].severity == "error"
    assert w[0].details["status"] == "air_launch_required"
    assert w[0].details["required_launch_mode"] == "air"


def test_blocked_status_also_warns_on_ground():
    w = _collect(mission_envelope={"status": "blocked"},
                 target_position_ned=[1000.0, 0.0, 0.0],
                 launch_mode=None)
    assert len(w) == 1 and w[0].rule == "rule-18-mission-launch"


def test_air_launch_required_silent_when_air_launched():
    assert _collect(mission_envelope=_AIR_ENV,
                    target_position_ned=[1000.0, 0.0, 0.0],
                    launch_mode="air") == []


def test_skips_without_target():
    assert _collect(mission_envelope=_DERIVED_ENV,
                    target_position_ned=None, launch_mode=None) == []


def test_skips_without_envelope():
    assert _collect(mission_envelope=None,
                    target_position_ned=[10000.0, 0.0, 0.0],
                    launch_mode=None) == []


def test_skips_unknown_status():
    assert _collect(mission_envelope={"status": "error"},
                    target_position_ned=[10000.0, 0.0, 0.0],
                    launch_mode=None) == []


# ── Wire-level: the run endpoint (FastAPI TestClient, not a mock) ───────────
@pytest.fixture(scope="module")
def client() -> TestClient:
    if not _HAVE_APP:
        pytest.skip("FastAPI app unavailable")
    return TestClient(create_app())


def _mr_warnings(body: dict, rule: str = "rule-18-mission-range") -> list:
    return [w for w in (body.get("warnings") or []) if w.get("rule") == rule]


def test_passive_catalog_sweep_does_not_raise_false_range_warning(client: TestClient):
    # Qabthah1's legacy catalog value is a finite passive sweep, not an
    # exhaustive/guided upper bound. It must not vote against a target.
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "target_pose": {"position_ned": [12000.0, 0.0, 0.0]}})
    assert r.status_code == 200, r.text
    assert _mr_warnings(r.json()) == []


def test_target_within_range_no_warning(client: TestClient):
    # (b) a 1.5 km target is comfortably inside Qabthah1's ~4.5 km envelope.
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "target_pose": {"position_ned": [1500.0, 0.0, 0.0]}})
    assert r.status_code == 200, r.text
    assert _mr_warnings(r.json()) == []


def test_passive_catalog_sweep_does_not_422_under_strict(client: TestClient):
    # Strict mode cannot promote a benchmark into an unproven upper bound.
    r = client.post("/api/runs", json={
        "preset": "Qabthah1", "dt": 0.01,
        "target_pose": {"position_ned": [12000.0, 0.0, 0.0]},
        "strict_physics_check": True})
    assert r.status_code == 200, r.text
    assert _mr_warnings(r.json()) == []


def test_air_launch_required_ground_target_warns(client: TestClient):
    # (d) x43_lite is air-launch-only; a ground launch with a target warns.
    r = client.post("/api/runs", json={
        "preset": "x43_lite", "dt": 0.01,
        "target_pose": {"position_ned": [3000.0, 0.0, 0.0]}})
    assert r.status_code == 200, r.text
    assert _mr_warnings(r.json(), "rule-18-mission-launch"), \
        "expected a rule-18-mission-launch warning for x43 ground launch"
