"""J-R7.RULE70.GNC — GNC sign workflow atomicity tests (Rule #70).

Rule #70 (Workflow Atomicity Discipline) — the
`POST /api/gnc-config/drafts/{id}/sign` endpoint MUST refuse a sign
whose `expected_version` lags the server's stored `version` (concurrent
PATCH arrived between the client's last PATCH and its Sign click).

Tests:
  1. `expectedVersion == stored_version` succeeds.
  2. Omitting `expectedVersion` is OK (pre-OCC compat).
  3. `expectedVersion < stored_version` returns HTTP 409 with the
     Rule #70 detail envelope.
  4. `expectedVersion > stored_version` does NOT fail (tolerant).
  5. Double-sign returns 409.
  6. Sign non-existent draft returns 404.
  7. Signed draft has signedAt / signedBy / signedHash populated.
"""
from __future__ import annotations

import os

# Pin the audit signing key BEFORE importing server modules.
os.environ.setdefault(
    "JIHAD_AUTH_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, gnc  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


def _qualification_context() -> dict:
    return {
        "qualified_envelope": {
            "altitude_m_min": 0,
            "altitude_m_max": 100_000,
            "speed_m_s_min": 0,
            "speed_m_s_max": 3_000,
            "mach_min": 0,
            "mach_max": 10,
            "qbar_pa_min": 0,
            "qbar_pa_max": 200_000,
            "mass_kg_min": 10,
            "mass_kg_max": 1_000,
            "max_target_range_m": 200_000,
            "max_waypoints": 8,
            "allowed_launch_modes": ["ground"],
        },
        "derived_runtime_models": [],
    }


def _client() -> TestClient:
    gnc._reset_gnc_store_for_tests()
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()
    return TestClient(create_app())


def _login(c: TestClient) -> str:
    r = c.post("/api/auth/login", json={"username": "operator", "password": "operator"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create(c: TestClient, token: str, draft: dict | None = None) -> dict:
    body = draft if draft is not None else {"navigation": {"backend": "ekf15"}}
    body = {
        **body,
        "discreteCommands": {
            "schemaVersion": "m13.gnc-discrete-commands.v2",
            "transitions": [],
        },
        "flightPackageQualification": _qualification_context(),
    }
    r = c.post("/api/gnc-config/drafts", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


def _sign(c: TestClient, token: str, draft_id: str, body: dict) -> dict:
    r = c.post(
        f"/api/gnc-config/drafts/{draft_id}/sign",
        json=body,
        headers=_h(token),
    )
    return r


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------
def test_sign_with_matching_version_succeeds():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = _sign(c, token, rec["id"], {"summary": "ok", "expectedVersion": rec["version"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedAt"] is not None
    assert body["signedBy"] == "operator"
    assert body["signedHash"] is not None
    assert len(body["signedHash"]) == 64  # sha256 hex


def test_sign_without_expected_version_succeeds():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = _sign(c, token, rec["id"], {"summary": "ok"})
    assert r.status_code == 200, r.text


def test_sign_with_ahead_version_succeeds():
    """expectedVersion > stored_version is tolerated (buggy client)."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = _sign(c, token, rec["id"], {"summary": "ok", "expectedVersion": rec["version"] + 100})
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# OCC rejection
# ---------------------------------------------------------------------------
def test_sign_with_stale_version_returns_409():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Bump the version with a PATCH.
    c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"guidance": {"backend": "pn"}},
        headers=_h(token),
    )
    # Sign with the stale version → 409.
    r = _sign(c, token, rec["id"], {"summary": "ok", "expectedVersion": rec["version"]})
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "Rule #70" in detail["rule"]
    assert detail["stored_version"] == rec["version"] + 1
    assert detail["expected_version"] == rec["version"]


# ---------------------------------------------------------------------------
# Double sign
# ---------------------------------------------------------------------------
def test_double_sign_returns_409():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r1 = _sign(c, token, rec["id"], {"summary": "first", "expectedVersion": rec["version"]})
    assert r1.status_code == 200, r1.text
    signed_version = r1.json()["version"]
    r2 = _sign(c, token, rec["id"], {"summary": "second", "expectedVersion": signed_version})
    assert r2.status_code == 409, r2.text
    assert "already signed" in r2.json()["detail"].lower()


# ---------------------------------------------------------------------------
# Not found
# ---------------------------------------------------------------------------
def test_sign_nonexistent_returns_404():
    c = _client()
    token = _login(c)
    r = _sign(c, token, "nonexistent-id", {"summary": "ok"})
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------------------
# Signed draft is frozen
# ---------------------------------------------------------------------------
def test_signed_draft_cannot_be_patched():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    _sign(c, token, rec["id"], {"summary": "ok", "expectedVersion": rec["version"]})
    r = c.patch(
        f"/api/gnc-config/drafts/{rec['id']}",
        json={"control": {"backend": "lqr"}},
        headers=_h(token),
    )
    assert r.status_code == 409, r.text
