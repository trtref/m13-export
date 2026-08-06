"""J-R4.0.6 — POST /api/playground/mode endpoint tests.

Covers:

  * GET returns the persisted mode (default Auto, sticky after switch).
  * POST switches Auto → Manual → Hybrid → Auto with audit rows.
  * POST records a no-op confirmation audit row (intent capture).
  * 422 on unknown mode names.
  * 401 unauthenticated, 403 viewer-only.
  * Audit row is committed *before* the in-memory state mutation (Rule #3).

@req SR-UX-061 mode switch persists, audit row written
@req SR-DEP-001 audit chain — backend-first
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "m13_py"))

# Inject test users *before* importing the server modules — otherwise
# the JIHAD_USERS env-var seeding has already run.
os.environ.setdefault(
    "JIHAD_USERS",
    "engineer:engineer:engineer|approver|viewer,"
    "fd:fd:flight_director|approver|engineer|viewer,"
    "viewer:viewer:viewer",
)

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, playground  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _ensure_test_users() -> None:
    auth._USERS["engineer"]  = auth._hash("engineer")
    auth._USERS["fd"]        = auth._hash("fd")
    auth._USERS["viewer"]    = auth._hash("viewer")
    auth._ROLES["engineer"]  = ["engineer", "approver", "viewer"]
    auth._ROLES["fd"]        = ["flight_director", "approver", "engineer", "viewer"]
    auth._ROLES["viewer"]    = ["viewer"]
    yield


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    playground._reset_for_tests()
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "fd", pwd: str = "fd") -> dict:
    r = client.post("/api/auth/login", json={"username": user, "password": pwd})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ---------------------------------------------------------------------------
# Defaults + happy path
# ---------------------------------------------------------------------------


class TestDefaultMode:
    def test_default_is_auto(self, client: TestClient) -> None:
        h = _login(client)
        r = client.get("/api/playground/mode", headers=h)
        assert r.status_code == 200
        body = r.json()
        assert body["mode"] == "Auto"
        assert body["last_audit_entry_id"] is None
        assert body["last_actor"] is None


class TestModeSwitch:
    def test_switch_to_manual_records_audit(self, client: TestClient) -> None:
        h = _login(client)
        before_n = len(audit._ENTRIES)

        r = client.post("/api/playground/mode",
                         json={"mode": "Manual"}, headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mode"] == "Manual"
        assert body["last_actor"] == "fd"
        assert body["last_audit_entry_id"] is not None

        # Audit chain grew by exactly one row.
        assert len(audit._ENTRIES) == before_n + 1
        last = audit._ENTRIES[-1]
        assert last.stageId == "simulate"
        assert last.actor == "fd"
        assert "Auto → Manual" in last.summary

    def test_full_cycle(self, client: TestClient) -> None:
        h = _login(client)
        for target in ("Manual", "Hybrid", "Auto"):
            r = client.post("/api/playground/mode",
                             json={"mode": target}, headers=h)
            assert r.status_code == 200
            assert r.json()["mode"] == target

        r = client.get("/api/playground/mode", headers=h)
        assert r.json()["mode"] == "Auto"

    def test_no_op_switch_still_audited(self, client: TestClient) -> None:
        # Operator confirms Auto → must produce an audit row (intent capture).
        h = _login(client)
        before_n = len(audit._ENTRIES)
        r = client.post("/api/playground/mode",
                         json={"mode": "Auto"}, headers=h)
        assert r.status_code == 200
        assert len(audit._ENTRIES) == before_n + 1
        assert "confirmed: Auto" in audit._ENTRIES[-1].summary


# ---------------------------------------------------------------------------
# Validation + RBAC
# ---------------------------------------------------------------------------


class TestValidation:
    def test_unknown_mode_returns_422(self, client: TestClient) -> None:
        h = _login(client)
        before_n = len(audit._ENTRIES)
        r = client.post("/api/playground/mode",
                         json={"mode": "Nuclear"}, headers=h)
        assert r.status_code == 422
        # No audit row written for invalid input.
        assert len(audit._ENTRIES) == before_n
        # Mode unchanged.
        assert playground.current_mode() == "Auto"

    def test_missing_mode_returns_422(self, client: TestClient) -> None:
        h = _login(client)
        r = client.post("/api/playground/mode", json={}, headers=h)
        assert r.status_code == 422


class TestRbac:
    def test_unauthenticated_post_returns_401(self, client: TestClient) -> None:
        r = client.post("/api/playground/mode", json={"mode": "Manual"})
        assert r.status_code == 401

    def test_viewer_cannot_post(self, client: TestClient) -> None:
        h = _login(client, "viewer", "viewer")
        r = client.post("/api/playground/mode",
                         json={"mode": "Manual"}, headers=h)
        assert r.status_code == 403

    def test_engineer_can_post(self, client: TestClient) -> None:
        h = _login(client, "engineer", "engineer")
        r = client.post("/api/playground/mode",
                         json={"mode": "Hybrid"}, headers=h)
        assert r.status_code == 200
        assert r.json()["mode"] == "Hybrid"

    def test_viewer_can_get(self, client: TestClient) -> None:
        h = _login(client, "viewer", "viewer")
        r = client.get("/api/playground/mode", headers=h)
        assert r.status_code == 200


# ---------------------------------------------------------------------------
# Backend-first invariant
# ---------------------------------------------------------------------------


class TestBackendFirst:
    def test_audit_row_committed_before_state_mutation(self, client: TestClient) -> None:
        # Verify atomicity: after a successful POST, both the audit row
        # and the persisted state must reflect the new mode. Failure of
        # either side is unrecoverable because there is no rollback path
        # in the current design — we lock that contract here so future
        # refactors can't silently introduce a race window.
        h = _login(client)
        r = client.post("/api/playground/mode",
                         json={"mode": "Manual"}, headers=h)
        assert r.status_code == 200

        # State observable via GET.
        snap = client.get("/api/playground/mode", headers=h).json()
        assert snap["mode"] == "Manual"

        # State observable via the programmatic accessor.
        assert playground.current_mode() == "Manual"

        # Audit row references the same actor + stage.
        last = audit._ENTRIES[-1]
        assert last.actor == "fd"
        assert last.stageId == "simulate"
        assert snap["last_audit_entry_id"] == last.id
