"""P0.6 — Recommendation dismiss + Ed25519 audit trail tests.
@req SR-REC-DISMISS-001
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS = "operator:operator:engineer|approver|viewer"
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS)

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "py_glue") not in sys.path:
    sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, recommendation_dismiss  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    recommendation_dismiss._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient) -> str:
    r = client.post(
        "/api/auth/login",
        json={"username": "operator", "password": "operator"},
    )
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# 1. POST /dismiss returns 200 with all fields populated
def test_dismiss_creates_record(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "OVERSPEED", "rationale": "within margin"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"]
    assert body["failure_code"] == "OVERSPEED"
    assert body["rationale"] == "within margin"
    assert body["dismissed_by"] == "operator"
    assert body["dismissed_at"]


# 2. Signature field is not None when key configured
def test_dismiss_has_ed25519_signature(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "SENSOR_DRIFT"},
        headers=_h(tok),
    )
    assert r.status_code == 200
    assert r.json()["signature"] is not None


# 3. Audit row written with stageId="diagnostic"
def test_dismiss_appends_audit_row(client: TestClient) -> None:
    tok = _login(client)
    client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "NAV_FAULT", "rationale": "known benign"},
        headers=_h(tok),
    )

    audit_resp = client.get("/api/audit", headers=_h(tok))
    assert audit_resp.status_code == 200
    entries = audit_resp.json()
    if isinstance(entries, dict):
        entries = entries.get("entries", [])
    diag_rows = [
        e for e in entries
        if e.get("stageId") == "diagnostic" and e.get("action") == "dismiss"
    ]
    assert diag_rows, f"no diagnostic/dismiss audit row; got {entries}"
    row = diag_rows[0]
    assert row["actor"] == "operator"
    assert "NAV_FAULT" in row["summary"]


# 4. Dismiss 2, list returns 2
def test_list_dismissed_returns_all(client: TestClient) -> None:
    tok = _login(client)
    for code in ("FAULT_A", "FAULT_B"):
        r = client.post(
            "/api/recommendations/dismiss",
            json={"failure_code": code},
            headers=_h(tok),
        )
        assert r.status_code == 200
    r = client.get("/api/recommendations/dismissed", headers=_h(tok))
    assert r.status_code == 200
    assert len(r.json()["dismissals"]) == 2


# 5. No dismissals → empty list
def test_list_dismissed_empty_initially(client: TestClient) -> None:
    tok = _login(client)
    r = client.get("/api/recommendations/dismissed", headers=_h(tok))
    assert r.status_code == 200
    assert r.json()["dismissals"] == []


# 6. Dismiss then DELETE → revoked, list returns 0
def test_revoke_removes_dismissal(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "OVERTEMP"},
        headers=_h(tok),
    )
    dismiss_id = r.json()["id"]
    r = client.delete(
        f"/api/recommendations/dismiss/{dismiss_id}", headers=_h(tok),
    )
    assert r.status_code == 200
    assert r.json()["revoked"] is True

    r = client.get("/api/recommendations/dismissed", headers=_h(tok))
    assert r.json()["dismissals"] == []


# 7. DELETE unknown id → 404
def test_revoke_unknown_returns_404(client: TestClient) -> None:
    tok = _login(client)
    r = client.delete(
        "/api/recommendations/dismiss/nonexistent-id", headers=_h(tok),
    )
    assert r.status_code == 404


# 8. Empty failure_code → 422
def test_dismiss_requires_failure_code(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": ""},
        headers=_h(tok),
    )
    assert r.status_code == 422


# 9. Rationale is stored and returned
def test_dismiss_with_rationale(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "LOW_BATT", "rationale": "spare pack installed"},
        headers=_h(tok),
    )
    assert r.status_code == 200
    assert r.json()["rationale"] == "spare pack installed"


# 10. dismissed_at is a valid ISO timestamp
def test_dismiss_record_carries_timestamp(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "GYRO_SAT"},
        headers=_h(tok),
    )
    ts = r.json()["dismissed_at"]
    parsed = datetime.fromisoformat(ts)
    assert parsed.tzinfo is not None or "+" in ts or ts.endswith("Z")


# 11. Revoke appends its own audit row
def test_revoke_appends_audit_row(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={"failure_code": "VIBRATION"},
        headers=_h(tok),
    )
    dismiss_id = r.json()["id"]
    client.delete(
        f"/api/recommendations/dismiss/{dismiss_id}", headers=_h(tok),
    )

    audit_resp = client.get("/api/audit", headers=_h(tok))
    entries = audit_resp.json()
    if isinstance(entries, dict):
        entries = entries.get("entries", [])
    revoke_rows = [
        e for e in entries
        if e.get("stageId") == "diagnostic" and e.get("action") == "revoke"
    ]
    assert revoke_rows, "revoke should produce an audit row"
    assert dismiss_id in revoke_rows[0]["notes"]


# 12. Missing body → 422
def test_dismiss_missing_body_returns_422(client: TestClient) -> None:
    tok = _login(client)
    r = client.post(
        "/api/recommendations/dismiss",
        json={},
        headers=_h(tok),
    )
    assert r.status_code == 422
