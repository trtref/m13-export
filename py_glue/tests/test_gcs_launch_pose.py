"""Recorded GCS launch-pose wire and persistence contracts."""
from __future__ import annotations

import csv
import os
from pathlib import Path

os.environ.setdefault("JIHAD_AUDIT_SIGNING_KEY", "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402

_USERS_ENV = "operator:pwd:flight_director|engineer|viewer"


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    monkeypatch.setenv("JIHAD_USERS", _USERS_ENV)
    flight_state.REGISTRY._flights.clear()  # type: ignore[attr-defined]
    flight_state.REGISTRY._writers.clear()  # type: ignore[attr-defined]
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _headers(client: TestClient) -> dict[str, str]:
    response = client.post("/api/auth/login", json={"username": "operator", "password": "pwd"})
    assert response.status_code == 200
    return {"Authorization": f"Bearer {response.json()['token']}"}


def _flight(client: TestClient, headers: dict[str, str]) -> str:
    response = client.post(
        "/api/gcs/flights",
        headers=headers,
        json={"rocketId": "raj", "missionName": "recorded-release"},
    )
    assert response.status_code == 200
    return response.json()["flightId"]


def test_first_complete_recorded_pose_and_explicit_vector_reach_wire(client: TestClient) -> None:
    headers = _headers(client)
    flight_id = _flight(client, headers)
    registry = flight_state.REGISTRY
    registry.record_telemetry(flight_id, {"t": 0.0, "speed": 2.0, "phase": "boost", "mock": True})
    registry.record_telemetry(
        flight_id,
        {
            "t": 0.125,
            "speed": 186.0,
            "pitch": 34.0,
            "roll": -12.0,
            "yaw": 127.0,
            "vel_n": -92.4,
            "vel_e": 137.8,
            "vel_d": -84.1,
            "phase": "boost",
            "mock": True,
        },
    )
    response = client.get(
        f"/api/gcs/flights/{flight_id}/diagnostics/launch-pose",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {
        "available": True,
        "reason": None,
        "flight_id": flight_id,
        "sample_index": 1,
        "sample_time_s": 0.125,
        "heading_deg": 127.0,
        "pitch_deg": 34.0,
        "roll_deg": -12.0,
        "speed_m_s": 186.0,
        "release_vector_ned_m_s": {
            "north_m_s": -92.4,
            "east_m_s": 137.8,
            "down_m_s": -84.1,
        },
        "release_vector_reason": None,
        "provenance": "sim",
        "derivation": (
            "attitude and scalar speed are recorded telemetry; release vector "
            "uses recorded launch-local NED velocity components without derivation"
        ),
    }


def test_scalar_speed_does_not_fabricate_ned_vector(client: TestClient) -> None:
    headers = _headers(client)
    flight_id = _flight(client, headers)
    flight_state.REGISTRY.record_telemetry(
        flight_id,
        {"t": 0.2, "speed": 50.0, "pitch": 20.0, "roll": 3.0, "yaw": 42.0, "mock": False},
    )
    body = client.get(
        f"/api/gcs/flights/{flight_id}/diagnostics/launch-pose", headers=headers
    ).json()
    assert body["available"] is True
    assert body["release_vector_ned_m_s"] is None
    assert "no explicit NED" in body["release_vector_reason"]


def test_empty_log_is_explicitly_unavailable(client: TestClient) -> None:
    headers = _headers(client)
    flight_id = _flight(client, headers)
    response = client.get(
        f"/api/gcs/flights/{flight_id}/diagnostics/launch-pose", headers=headers
    )
    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["reason"]


def test_malformed_persisted_pose_fails_loud(client: TestClient) -> None:
    headers = _headers(client)
    flight_id = _flight(client, headers)
    writer = flight_state.REGISTRY._writers[flight_id]  # type: ignore[attr-defined]
    with writer.csv_path.open("a", newline="") as stream:
        csv.writer(stream).writerow([
            "0.1", "", "186", "", "", "", "", "34", "-12", "nan",
            "", "", "boost", "", "", "", "", "", "false",
        ])
    response = client.get(
        f"/api/gcs/flights/{flight_id}/diagnostics/launch-pose", headers=headers
    )
    assert response.status_code == 422
    assert "non-finite" in response.json()["detail"]
