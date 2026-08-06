"""J-R7.RULE70.1 — Vehicle sign workflow atomicity tests (Rule #70).

Rule #70 (Workflow Atomicity Discipline) — SG-6 closure: the
`POST /api/vehicles/{id}/sign` endpoint MUST refuse a sign whose
`expected_version` lags the server's stored `version` (concurrent
PATCH arrived between the client's last PATCH and its Sign click).

The frontend layer (`useVehicleStore::flush` + `signDraftServer`)
provides the first line of defence — it checks the flush return
value before calling sign. These tests cover the server's
defence-in-depth check:

  1. The new `SignRequest.expected_version` field is accepted as
     camelCase wire (`expectedVersion`) per Rule #14 schema parity.
  2. Omitting `expected_version` is OK (pre-J-R7.RULE70.1
     compatibility — external API clients can still sign without
     opting into the concurrency guard).
  3. `expected_version == stored_version` succeeds.
  4. `expected_version < stored_version` returns HTTP 409 with the
     Rule #70 detail envelope (operator gets the actionable
     diagnostic: "reload, review, re-sign").
  5. `expected_version > stored_version` does NOT fail — the client's
     view of the version is ahead of the server, which can only
     happen via a buggy client; the server tolerates it rather than
     locking out an otherwise-valid sign.
  6. The 409 envelope carries every field the operator needs to act
     (stored_version, expected_version, remediation hint, rule
     citation).

These tests complement `test_vehicles.py` (legacy CRUD), 
`test_vehicles_provenance.py` (Rule #67), and
`test_catalog_integrity.py` (Rule #68).
"""
from __future__ import annotations

import os

# Pin the audit signing key BEFORE importing server modules.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


def _client() -> TestClient:
    vehicles._reset_for_tests()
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


def _complete_draft(name: str = "Atomic") -> dict:
    """Minimal valid draft (passes the 5-item completeness gate)."""
    return {
        "name": name,
        "family": "single_stage_tactical",
        "source": "new",
        "missionClass": "single-stage",
        # J-R7.RULE82.WIDER-SWEEP — full coverage so the sign passes the
        # completion-ratio gate (these tests exercise Rule #70 concurrency,
        # not Rule #82 authoring completeness).
        "visitedPages": sorted(vehicles.VEHICLE_AUTHORING_PAGES),
        "frame": {
            "lengthM": 1.5,
            "diameterM": 0.155,
            "finenessRatio": 9.677,
            "wallThicknessMm": 3.0,
        },
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "propulsion": {
                    "name": "Booster",
                    "kind": "solid",
                    "dry_mass_kg": 50.0,
                    "propellant_mass_kg": 200.0,
                    "solid": {
                        "nominal_thrust_N": 5000.0,
                        "isp_s": 240.0,
                        "burn_time_s": 30.0,
                    },
                },
            }
        ],
    }


def _create(client: TestClient, token: str, draft: dict | None = None) -> dict:
    body = draft if draft is not None else _complete_draft()
    r = client.post("/api/vehicles", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Schema acceptance — Rule #14 wire-level parity
# ---------------------------------------------------------------------------
def test_sign_accepts_expected_version_camel_case():
    """The new `expectedVersion` field MUST round-trip cleanly through
    the camelCase wire — Rule #14 parity for the SignRequest envelope."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # version=1 at creation; expectedVersion=1 must succeed.
    r = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "ok", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["signedHash"]


def test_sign_without_expected_version_still_works():
    """Pre-J-R7.RULE70.1 callers (external API clients, scripts) did
    not pass the field. The server MUST keep accepting their sign
    requests — Rule #70 is opt-in concurrency, not a hard gate. The
    frontend opts in; everyone else stays compatible."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "no version sent"},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text


def test_patch_signed_record_uses_record_frozen_conflict_code():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    signed = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "freeze code", "expectedVersion": 1},
        headers=_h(token),
    )
    assert signed.status_code == 200, signed.text

    response = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "must not land"},
        headers=_h(token),
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "record_frozen"
    assert detail["stored_version"] == 1


def test_resign_uses_already_signed_conflict_code():
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    first = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "first", "expectedVersion": 1},
        headers=_h(token),
    )
    assert first.status_code == 200, first.text

    response = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "second", "expectedVersion": 1},
        headers=_h(token),
    )

    assert response.status_code == 409, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "already_signed"
    assert detail["stored_version"] == 1


# ---------------------------------------------------------------------------
# Happy path — version matches → sign proceeds
# ---------------------------------------------------------------------------
def test_sign_succeeds_when_expected_version_matches_stored():
    """The canonical workflow: PATCH lands → client knows version 2 →
    sign with expectedVersion=2 → 200."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # PATCH to bump version: 1 → 2
    r_patch = c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "Renamed"},
        headers=_h(token),
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["version"] == 2

    r_sign = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "after rename", "expectedVersion": 2},
        headers=_h(token),
    )
    assert r_sign.status_code == 200, r_sign.text


# ---------------------------------------------------------------------------
# The Rule #70 contract: stale version → 409
# ---------------------------------------------------------------------------
def test_sign_rejects_when_expected_version_is_stale():
    """The headline SG-6 scenario: client believes the draft is at
    version 1, the server actually advanced to version 2 (another
    tab / session PATCHed). The sign MUST be refused — silently
    signing version 2 would mean the operator approved bytes they
    never saw."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    # Server PATCH lands while the client's tab is still showing
    # version 1. Simulate by issuing a PATCH that bumps version to 2,
    # then the client tries to sign expecting version 1.
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "Concurrent rename"},
        headers=_h(token),
    )
    r_sign = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "stale", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r_sign.status_code == 409, r_sign.text
    detail = r_sign.json()["detail"]
    assert detail["message"] == (
        "sign blocked: draft version mismatch (concurrent edit detected)"
    )
    assert detail["code"] == "version_conflict"
    assert "Rule #70" in detail["rule"]
    assert detail["stored_version"] == 2
    assert detail["expected_version"] == 1
    # The operator-facing diagnostic must name the remediation.
    assert "reload" in detail["reason"].lower()
    # Crucially: after the rejection, the record is STILL unsigned —
    # no half-applied sign state leaked through.
    r_get = c.get(f"/api/vehicles/{rec['id']}", headers=_h(token))
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["signedAt"] is None
    assert body["signedHash"] is None


def test_sign_409_envelope_carries_all_actionable_fields():
    """The 409 detail MUST include `stored_version`, `expected_version`,
    `rule`, `message`, `reason` — every field a UI can render to walk
    the operator through the recovery steps without a separate
    documentation lookup."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "v2"},
        headers=_h(token),
    )
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "v3"},
        headers=_h(token),
    )
    r = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "stale", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    required = {
        "code",
        "message",
        "reason",
        "rule",
        "stored_version",
        "expected_version",
    }
    assert required.issubset(detail.keys()), (
        f"missing fields: {required - detail.keys()}"
    )
    assert detail["stored_version"] == 3
    assert detail["expected_version"] == 1


# ---------------------------------------------------------------------------
# Edge cases — tolerance + boundary
# ---------------------------------------------------------------------------
def test_sign_tolerates_client_version_ahead_of_server():
    """The client claims `expectedVersion=5` but the server only has
    version 1. This can only happen via a buggy client (or
    misconfigured replay). The server MUST tolerate it rather than
    block an otherwise-valid sign — the contract is "refuse a STALE
    client", not "refuse any version mismatch in either direction"."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "ahead", "expectedVersion": 5},
        headers=_h(token),
    )
    # Either 200 (tolerated, signed) — the server is forgiving.
    # NOT 409 — that would lock out the operator for no safety gain.
    assert r.status_code == 200, r.text


def test_sign_rejects_zero_version_via_pydantic():
    """`ge=1` Pydantic constraint on `expected_version` — version 0 is
    structurally impossible (versions start at 1 on creation).
    Pydantic catches this BEFORE the handler sees it."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    r = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "bad", "expectedVersion": 0},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# The SG-6 attack reproduced + verified blocked
# ---------------------------------------------------------------------------
def test_sg6_scenario_concurrent_patch_then_sign():
    """End-to-end reproduction of the SG-6 finding the user surfaced:

      1. Client opens Page 1.3, types `warhead=200` (PATCH inflight).
      2. Client navigates to Page 1.9, clicks Sign (with the
         expectedVersion=1 they had when the inflight PATCH started).
      3. The server has already received a concurrent PATCH from
         another tab that bumped version to 2 with `warhead=150`.
      4. Without Rule #70: sign succeeds, signedHash pins warhead=150
         (NOT the 200 the operator typed). Operator sees green; ledger
         records bytes the operator never approved.
      5. With Rule #70: sign returns 409, operator reloads, sees the
         new state, decides whether to merge or replace, signs again
         with the correct expectedVersion.
    """
    c = _client()
    token = _login(c)
    rec = _create(c, token)  # version=1 with default name "Atomic"

    # Step 1 + 3 — the concurrent PATCH from "another tab" lands.
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "Set by other tab to v2"},
        headers=_h(token),
    )

    # Step 2 + 4 — operator (the test) clicks Sign with the version
    # they think they're on (1), not the version the server now has (2).
    r_sign = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "operator clicked sign", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r_sign.status_code == 409, (
        f"SG-6 not blocked! Got {r_sign.status_code}: {r_sign.text}"
    )

    # Step 5 — operator reloads, sees stored_version=2, re-signs.
    r_view = c.get(f"/api/vehicles/{rec['id']}", headers=_h(token))
    assert r_view.json()["version"] == 2
    assert r_view.json()["draft"]["name"] == "Set by other tab to v2"

    r_resign = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "operator re-signed after review", "expectedVersion": 2},
        headers=_h(token),
    )
    assert r_resign.status_code == 200, r_resign.text


# ---------------------------------------------------------------------------
# Backward compat — pre-Rule #70 happy paths still pass
# ---------------------------------------------------------------------------
def test_existing_sign_flow_unchanged_when_no_expected_version_sent():
    """Test legacy clients (no `expectedVersion`) sign through the full
    create → patch → sign flow exactly as before."""
    c = _client()
    token = _login(c)
    rec = _create(c, token)
    c.patch(
        f"/api/vehicles/{rec['id']}/draft",
        json={"name": "Updated"},
        headers=_h(token),
    )
    r = c.post(
        f"/api/vehicles/{rec['id']}/sign",
        json={"summary": "legacy sign"},  # no expectedVersion
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedHash"]
    assert body["draft"]["name"] == "Updated"
