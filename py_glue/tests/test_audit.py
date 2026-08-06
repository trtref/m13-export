"""Audit log integrity tests — DESIGN_VISION §15.5.  # @req SR-SEC-004

Covers the three guarantees that matter:

  1. The hash chain is well-formed: every entry pins the previous
     entry's `entryHash` in `prevHash`, with `None` only on the genesis
     row.
  2. `GET /api/audit/verify` returns `ok=True` on a clean chain and
     `ok=False` with a useful `firstBrokenId` after tampering.
  3. The DELETE method is no longer exposed — the ledger is truly
     append-only at the HTTP surface.
"""
from __future__ import annotations

import os

# Force a deterministic Ed25519 key so signature verification can be
# exercised in CI without secret management.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    # 32-byte all-zero seed — fine for tests, never use in production.
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


def _client() -> TestClient:
    app = create_app()
    return TestClient(app)


def _login(client: TestClient) -> str:
    r = client.post("/api/auth/login", json={"username": "operator", "password": "operator"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def setup_function(_fn) -> None:  # noqa: ANN001 — pytest convention
    audit._reset_for_tests()
    # Re-prime the signing key in case `audit` was imported before
    # the env var landed (typical when other tests run first).
    audit._load_signing_key(force=True)
    # Other test modules may set `JIHAD_USERS` to swap in custom
    # accounts; clear it here so this file always sees the dev seed
    # (`operator/operator`).
    os.environ.pop("JIHAD_USERS", None)
    auth._USERS, auth._ROLES = auth._seed_users()


def test_chain_links_each_entry_to_previous_hash() -> None:
    client = _client()
    token = _login(client)
    bodies = [
        {"stageId": "vehicle", "pageNumber": "1.9", "action": "approve", "summary": "approved vehicle"},
        {"stageId": "mission", "pageNumber": "2.10", "action": "approve", "summary": "approved mission"},
        {"stageId": "gnc", "pageNumber": "3.7", "action": "approve", "summary": "approved gnc"},
    ]
    posted = []
    for body in bodies:
        r = client.post("/api/audit", json=body, headers=_h(token))
        assert r.status_code == 201, r.text
        posted.append(r.json())

    # Genesis row: prevHash must be None.
    assert posted[0]["prevHash"] is None
    # Subsequent rows pin the previous entryHash exactly.
    for prev, curr in zip(posted, posted[1:]):
        assert curr["prevHash"] == prev["entryHash"], (prev, curr)
    # Every row carries an entryHash and a signature (we configured a key).
    for entry in posted:
        assert entry["entryHash"]
        assert entry["signature"]


def test_verify_endpoint_passes_on_clean_chain() -> None:
    client = _client()
    token = _login(client)
    for i in range(3):
        client.post(
            "/api/audit",
            json={
                "stageId": "verify",
                "pageNumber": "5.5",
                "action": "approve",
                "summary": f"row {i}",
            },
            headers=_h(token),
        )
    r = client.get("/api/audit/verify", headers=_h(token))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["totalEntries"] == 3
    assert body["firstBrokenId"] is None
    # Signing key is configured, so the public key surfaces.
    assert body["publicKey"]


def test_verify_detects_tampering() -> None:
    client = _client()
    token = _login(client)
    for i in range(3):
        client.post(
            "/api/audit",
            json={
                "stageId": "verify",
                "pageNumber": "5.5",
                "action": "approve",
                "summary": f"row {i}",
            },
            headers=_h(token),
        )
    # Reach into the in-memory store and mutate the second entry's
    # summary. The entryHash field stays the same, so the recompute
    # must catch the drift.
    audit._ENTRIES[1].summary = "tampered"
    r = client.get("/api/audit/verify", headers=_h(token))
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert body["firstBrokenId"] == audit._ENTRIES[1].id
    assert "drift" in (body["reason"] or "").lower()


def test_delete_endpoint_is_not_exposed() -> None:
    client = _client()
    token = _login(client)
    r = client.post(
        "/api/audit",
        json={"stageId": "vehicle", "pageNumber": "1.9", "action": "approve", "summary": "x"},
        headers=_h(token),
    )
    eid = r.json()["id"]
    # Append-only: DELETE must 404 / 405, never succeed.
    r = client.delete(f"/api/audit/{eid}", headers=_h(token))
    assert r.status_code in (404, 405), r.status_code
