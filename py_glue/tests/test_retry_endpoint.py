"""R9.3.3 — Retry endpoint tests.

@req SR-RETRY-ENDPOINT-001
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def _reset():
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    auth._USERS, auth._ROLES = auth._seed_users()
    yield
    audit._reset_for_tests()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post("/api/auth/login", json={"username": "alice", "password": "passa"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _boost_frame(t: float) -> dict:
    return {"t": t, "phase": "boost", "altitude": t * 100, "speed": t * 50}


def _coast_frame(t: float) -> dict:
    return {"t": t, "phase": "coast", "altitude": 1000 - t * 10, "speed": 500 - t * 5}


def _frames() -> dict:
    real = [_boost_frame(float(i)) for i in range(10)]
    real += [_coast_frame(float(10 + i)) for i in range(5)]
    expected = [_boost_frame(float(i) * 1.05) for i in range(10)]
    expected += [_coast_frame(float(10 + i) * 0.95) for i in range(5)]
    return {"real_frames": real, "expected_frames": expected}


def test_retry_endpoint_returns_200(client: TestClient):
    token = _login(client)
    r = client.post("/api/design/retry", json=_frames(), headers=_h(token))
    assert r.status_code == 200, r.text


def test_retry_response_has_required_fields(client: TestClient):
    token = _login(client)
    r = client.post("/api/design/retry", json=_frames(), headers=_h(token))
    assert r.status_code == 200
    body = r.json()
    assert "final_status" in body
    assert "total_attempts" in body
    assert "original_root_cause" in body
    assert "attempts" in body
    assert "infeasibility_recommendation" in body


def test_retry_appends_audit_row(client: TestClient):
    token = _login(client)
    client.post("/api/design/retry", json=_frames(), headers=_h(token))
    r = client.get("/api/audit", headers=_h(token))
    assert r.status_code == 200
    rows = r.json()
    retry_rows = [e for e in rows if e["action"] == "retry"]
    assert len(retry_rows) >= 1
    assert retry_rows[0]["stageId"] == "design"


def test_retry_with_empty_frames_returns_422(client: TestClient):
    token = _login(client)
    payload = {"real_frames": [], "expected_frames": [_boost_frame(0.0)]}
    r = client.post("/api/design/retry", json=payload, headers=_h(token))
    assert r.status_code == 422


def test_retry_returns_attempts_list(client: TestClient):
    token = _login(client)
    r = client.post("/api/design/retry", json=_frames(), headers=_h(token))
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["attempts"], list)


def test_retry_endpoint_requires_auth(client: TestClient):
    r = client.post("/api/design/retry", json=_frames())
    assert r.status_code in (401, 403)


def test_retry_response_types(client: TestClient):
    token = _login(client)
    r = client.post("/api/design/retry", json=_frames(), headers=_h(token))
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["original_root_cause"], str)
    assert isinstance(body["final_status"], str)
    assert isinstance(body["total_attempts"], int)
    assert body["total_attempts"] >= 0
