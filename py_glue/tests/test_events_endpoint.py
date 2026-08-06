"""R9.1.3 — GET /api/gcs/flights/{id}/telemetry-events endpoint tests.

Verifies that the telemetry-event extraction endpoint:
  1. Returns a list of extracted events for a flight with recorded frames.
  2. Returns 404 for an unknown flight or one with no frames.
  3. Events are sorted ascending by ``t``.
  4. At least ``phase_transition`` appears in any multi-phase run.
  5. Every event dict carries the five required fields.
  6. Unauthenticated requests are rejected.

Frame injection uses ``POST /api/gcs/flights/{id}/telemetry`` (the same
ingest path the engine bridge uses), so the test exercises the full
black-box CSV round-trip without touching the simulator.

@req SR-EVENTS-ENDPOINT-001
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

_USERS_ENV = (
    "fd:pwd:flight_director|engineer|viewer,"
    "eng:pwd:engineer|viewer,"
    "view:pwd:viewer"
)

_REQUIRED_FIELDS = {"kind", "t", "severity", "detail", "metadata"}


def _login(client: TestClient, user: str, pwd: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(tmp_path, monkeypatch) -> TestClient:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv("JIHAD_USERS", _USERS_ENV)
    flight_state.REGISTRY._flights.clear()
    flight_state.REGISTRY._writers.clear()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _create_flight(client: TestClient, token: str) -> str:
    r = client.post(
        "/api/gcs/flights",
        json={"rocketId": "Qabthah1", "missionName": "event-test"},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    return r.json()["flightId"]


def _nominal_frames() -> List[Dict[str, Any]]:
    """Synthetic boost → coast → apogee → terminal trajectory."""
    frames: List[Dict[str, Any]] = []
    dt = 0.1
    idx = 0
    for i in range(60):
        frac = i / 59
        frames.append({
            "t": idx * dt, "alt": 5000.0 * frac, "speed": 400.0 * frac,
            "vz": 300.0 * frac, "g": 3.0, "q": 40000.0 * frac,
            "thrust": 2000.0, "pitch": 88.0, "roll": 0.0, "yaw": 0.0,
            "lat": 24.71, "lon": 46.67, "phase": "boost",
        })
        idx += 1
    for i in range(40):
        frac = i / 39
        frames.append({
            "t": idx * dt, "alt": 5000.0 + 3000.0 * (1 - frac), "speed": 250.0 * (1 - frac),
            "vz": -50.0 * frac, "g": 1.0, "q": 5000.0 * (1 - frac),
            "thrust": 0.0, "pitch": 70.0 - 30.0 * frac, "roll": 0.0, "yaw": 0.0,
            "lat": 24.71, "lon": 46.67,
            "phase": "coast" if frac < 0.4 else ("apogee" if frac < 0.6 else "terminal"),
        })
        idx += 1
    return frames


def _inject_frames(client: TestClient, flight_id: str, token: str) -> None:
    for f in _nominal_frames():
        r = client.post(
            f"/api/gcs/flights/{flight_id}/telemetry",
            json=f,
            headers=_h(token),
        )
        assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# 1. Happy path
# ---------------------------------------------------------------------------

def test_events_endpoint_returns_list(client: TestClient) -> None:
    token = _login(client, "fd", "pwd")
    fid = _create_flight(client, token)
    _inject_frames(client, fid, token)
    r = client.get(f"/api/gcs/flights/{fid}/telemetry-events", headers=_h(token))
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body, list)
    assert len(body) >= 1


# ---------------------------------------------------------------------------
# 2. 404 on unknown flight
# ---------------------------------------------------------------------------

def test_events_endpoint_404_on_unknown_flight(client: TestClient) -> None:
    token = _login(client, "fd", "pwd")
    r = client.get("/api/gcs/flights/nonexistent/telemetry-events", headers=_h(token))
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# 3. Events sorted by time
# ---------------------------------------------------------------------------

def test_events_sorted_by_time(client: TestClient) -> None:
    token = _login(client, "fd", "pwd")
    fid = _create_flight(client, token)
    _inject_frames(client, fid, token)
    r = client.get(f"/api/gcs/flights/{fid}/telemetry-events", headers=_h(token))
    events = r.json()
    timestamps = [e["t"] for e in events]
    assert timestamps == sorted(timestamps)


# ---------------------------------------------------------------------------
# 4. Expected kinds present
# ---------------------------------------------------------------------------

def test_events_contain_expected_kinds(client: TestClient) -> None:
    token = _login(client, "fd", "pwd")
    fid = _create_flight(client, token)
    _inject_frames(client, fid, token)
    r = client.get(f"/api/gcs/flights/{fid}/telemetry-events", headers=_h(token))
    kinds = {e["kind"] for e in r.json()}
    assert "phase_transition" in kinds


# ---------------------------------------------------------------------------
# 5. Required fields present
# ---------------------------------------------------------------------------

def test_events_have_required_fields(client: TestClient) -> None:
    token = _login(client, "fd", "pwd")
    fid = _create_flight(client, token)
    _inject_frames(client, fid, token)
    r = client.get(f"/api/gcs/flights/{fid}/telemetry-events", headers=_h(token))
    for ev in r.json():
        assert _REQUIRED_FIELDS <= set(ev.keys()), f"missing fields in {ev}"


# ---------------------------------------------------------------------------
# 6. Auth required
# ---------------------------------------------------------------------------

def test_events_endpoint_requires_auth(client: TestClient) -> None:
    r = client.get("/api/gcs/flights/any/telemetry-events")
    assert r.status_code in (401, 403)


# ---------------------------------------------------------------------------
# 7. Viewer role is sufficient
# ---------------------------------------------------------------------------

def test_events_endpoint_viewer_access(client: TestClient) -> None:
    fd_token = _login(client, "fd", "pwd")
    fid = _create_flight(client, fd_token)
    _inject_frames(client, fid, fd_token)
    view_token = _login(client, "view", "pwd")
    r = client.get(f"/api/gcs/flights/{fid}/telemetry-events", headers=_h(view_token))
    assert r.status_code == 200
