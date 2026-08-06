"""GCS containment: retired v2 authority actions cannot mutate state/audit."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ["JIHAD_USERS"] = "fd:pwd:flight_director|engineer|viewer"

from m13_py.server import audit, auth, flight_state  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch, tmp_path) -> TestClient:
    monkeypatch.setenv("JIHAD_FLIGHTS_DIR", str(tmp_path))
    flight_state.REGISTRY._flights.clear()  # noqa: SLF001
    flight_state.REGISTRY._writers.clear()  # noqa: SLF001
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _token(client: TestClient) -> str:
    response = client.post(
        "/api/auth/login", json={"username": "fd", "password": "pwd"}
    )
    assert response.status_code == 200
    return response.json()["token"]


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("method", "path", "operation"),
    [
        ("post", "/api/gcs/flights", "gcs_create_flight"),
        ("delete", "/api/gcs/flights/legacy", "gcs_delete_flight"),
        ("post", "/api/gcs/flights/legacy/checklist", "gcs_checklist_update"),
        ("post", "/api/gcs/flights/legacy/arm", "gcs_arm"),
        ("post", "/api/gcs/flights/legacy/launch", "gcs_launch"),
    ],
)
def test_forward_authority_actions_are_stable_tombstones(
    client: TestClient, method: str, path: str, operation: str
) -> None:
    token = _token(client)
    response = getattr(client, method)(path, json={"ignored": True}, headers=_headers(token))
    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["reason"] == "flight_execution_v2_contained"
    assert detail["operation"] == operation
    assert flight_state.REGISTRY._flights == {}  # noqa: SLF001


def test_postlaunch_command_remains_an_explicit_non_transport_tombstone(
    client: TestClient,
) -> None:
    response = client.post(
        "/api/gcs/flights/legacy/command",
        json={"action": "override", "payload": {}},
        headers=_headers(_token(client)),
    )
    assert response.status_code == 410
    assert response.json()["detail"]["reason"] == "postlaunch_command_authority_removed"
