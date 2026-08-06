"""J-R7.RULE70.MISSIONS — Mission sign workflow atomicity tests (Rule #70).

Rule #70 (Workflow Atomicity Discipline) — SG-6 / F-MIS-1 closure mirrored
from J-R7.RULE70.1 (vehicles): the ``POST /api/design/simulation-scenarios/{id}/sign``
endpoint MUST refuse a sign whose ``expected_version`` lags the server's
stored ``version`` (concurrent PATCH arrived between the client's last
PATCH and its Sign click).

The frontend layer (``useMissionStore::flush`` + ``signDraftServer``)
provides the first line of defence — it checks the flush return value
before calling sign. These tests cover the server's defence-in-depth:

  1. The new ``SignRequest.expected_version`` field is accepted as
     camelCase wire (``expectedVersion``) per Rule #14 schema parity.
  2. Omitting ``expected_version`` is OK (pre-J-R7.RULE70.MISSIONS
     compatibility — external API clients can still sign without
     opting into the concurrency guard).
  3. ``expected_version == stored_version`` succeeds.
  4. ``expected_version < stored_version`` returns HTTP 409 with the
     Rule #70 detail envelope (operator gets the actionable diagnostic:
     "reload, review, re-sign").
  5. ``expected_version > stored_version`` does NOT fail — the client's
     view of the version is ahead of the server, which can only happen
     via a buggy client; the server tolerates it rather than locking
     out an otherwise-valid sign.
  6. The 409 envelope carries every field the operator needs to act
     (stored_version, expected_version, remediation hint, rule citation).
  7. The Pydantic ``ge=1`` constraint rejects ``expected_version=0`` at
     the validation layer (versions start at 1 on creation).
  8. The full F-MIS-1 attack reproduced: PATCH from "another tab"
     bumps version → operator clicks Sign with stale expectedVersion →
     409 → reload → re-sign with correct version → 200.
  9. Backward compat: legacy clients (no expectedVersion) sign through
     the full create → patch → sign flow exactly as before.

These tests complement :file:`test_missions.py` (legacy CRUD) and
:file:`test_missions_chain.py` (signed design-evidence dependency pin).

@req SR-RULE-70-MISSIONS-001 (Rule #70 sign-time OCC, missions surface)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Pin the audit signing key + a deterministic user list BEFORE importing
# any server modules — mirrors :file:`test_missions.py` setup.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_ATOMICITY = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_ATOMICITY)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, missions, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures + helpers (mirror :file:`test_missions.py`)
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_ATOMICITY
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    missions._reset_for_tests()
    vehicles._reset_for_tests()  # J-R7.RULE75.MISSIONS — Rule #75 needs a fresh vehicle store
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "alice", password: str = "passa") -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


# Complete enough to pass the 3-item sign-off gate.
# J-R7.RULE82.MISSIONS — every authoring page visited so the
# completion-ratio gate passes on the happy path. Tests focused on
# Rule #82 itself live in `test_missions_completion_ratio.py`.
_ALL_VISITED_PAGES = sorted(missions.SIMULATION_SCENARIO_AUTHORING_PAGES)

_COMPLETE_DRAFT = {
    "missionType": "ballistic",
    "launchSite": {
        "country": "US",
        "siteName": "Test Range",
        "latDeg": 32.0,
        "lonDeg": -106.0,
        "altM": 1200.0,
    },
    "targetType": "stationary",
    "target": {
        "type": "stationary",
        "latDeg": 32.5,
        "lonDeg": -106.2,
        "altM": 1000.0,
        "facility": "AimPoint-A",
        "radiusM": 100.0,
        "cepM": 5.0,
        "totS": None,
    },
    "visitedPages": _ALL_VISITED_PAGES,
}

# J-R7.RULE75.MISSIONS — vehicle dependency for the mission sign tests.
# The sign endpoint now requires a signed vehicle pin (Rule #75).
_COMPLETE_VEHICLE = {
    "name": "TestRocket",
    "family": "single_stage_tactical",
    "source": "new",  # no cloneSource — lock isn't exercised in this file
    "missionClass": "single-stage",
    "frame": {
        "lengthM": 1.5, "diameterM": 0.13,
        "finenessRatio": 11.5, "wallThicknessMm": 2.0,
    },
    "stages": [{
        "index": 1, "name": "Booster", "finConfig": "X",
        "finCount": 4,
        "propulsion": {
            "name": "Booster", "kind": "solid",
            "dry_mass_kg": 50.0, "propellant_mass_kg": 25.0,
            "solid": {
                "nominal_thrust_N": 6000.0,
                "isp_s": 245.0,
                "burn_time_s": 10.0,
            },
        },
    }],
    "massProperties": {
        "wet": {
            "mass_kg": 75.0, "cg_x_m": 0.75,
            "inertia_kgm2": [1.0, 10.0, 10.0],
        },
        "dry": {
            "mass_kg": 50.0, "cg_x_m": 0.70,
            "inertia_kgm2": [0.8, 8.0, 8.0],
        },
    },
    "aerodynamics": {"preset": "tactical-tail"},
    "thermal": {},
}


def _create_signed_vehicle(client: TestClient, token: str) -> str:
    """J-R7.RULE75.MISSIONS helper — every mission sign needs one."""
    r = client.post("/api/vehicles", json=_COMPLETE_VEHICLE, headers=_h(token))
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    s = client.post(
        f"/api/vehicles/{vid}/sign", json={"summary": "fixture", "acknowledgePartial": True},
        headers=_h(token),
    )
    assert s.status_code == 200, s.text
    return vid


def _create(client: TestClient, token: str, draft: dict | None = None) -> dict:
    """Create a mission. Defaults to a complete + vehicle-pinned draft
    so the sign endpoint (Rule #75) accepts it without extra setup."""
    if draft is None:
        vid = _create_signed_vehicle(client, token)
        body = {**_COMPLETE_DRAFT, "vehicleId": vid}
    else:
        body = draft
    r = client.post("/api/design/simulation-scenarios", json=body, headers=_h(token))
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# Schema acceptance — Rule #14 wire-level parity
# ---------------------------------------------------------------------------
def test_sign_accepts_expected_version_camel_case(client: TestClient) -> None:
    """The new ``expectedVersion`` field MUST round-trip cleanly through
    the camelCase wire — Rule #14 parity for the SignRequest envelope."""
    token = _login(client)
    rec = _create(client, token)
    # version=1 at creation; expectedVersion=1 must succeed.
    r = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "ok", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    assert r.json()["signedHash"]


def test_sign_without_expected_version_still_works(client: TestClient) -> None:
    """Pre-J-R7.RULE70.MISSIONS callers (external API clients, scripts)
    did not pass the field. The server MUST keep accepting their sign
    requests — Rule #70 is opt-in concurrency, not a hard gate. The
    frontend opts in; everyone else stays compatible (mirrors the
    vehicles.py contract added in J-R7.RULE70.1)."""
    token = _login(client)
    rec = _create(client, token)
    r = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "no version sent"},
        headers=_h(token),
    )
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------------------
# Happy path — version matches → sign proceeds
# ---------------------------------------------------------------------------
def test_sign_succeeds_when_expected_version_matches_stored(
    client: TestClient,
) -> None:
    """The canonical workflow: PATCH lands → client knows version 2 →
    sign with expectedVersion=2 → 200."""
    token = _login(client)
    rec = _create(client, token)
    # PATCH to bump version: 1 → 2 (using a valid missionType enum value)
    r_patch = client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token),
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["version"] == 2

    r_sign = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "after change", "expectedVersion": 2},
        headers=_h(token),
    )
    assert r_sign.status_code == 200, r_sign.text


# ---------------------------------------------------------------------------
# The Rule #70 contract: stale version → 409
# ---------------------------------------------------------------------------
def test_sign_rejects_when_expected_version_is_stale(client: TestClient) -> None:
    """The headline F-MIS-1 scenario: client believes the draft is at
    version 1, the server actually advanced to version 2 (another tab /
    session PATCHed, OR the local PATCH from the inflight save the
    frontend gate missed). The sign MUST be refused — silently signing
    version 2 would mean the operator approved bytes they never saw."""
    token = _login(client)
    rec = _create(client, token)
    # Server PATCH lands while the client's tab is still showing
    # version 1. Simulate by issuing a PATCH that bumps version to 2,
    # then the client tries to sign expecting version 1.
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token),
    )
    r_sign = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "stale", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r_sign.status_code == 409, r_sign.text
    detail = r_sign.json()["detail"]
    assert detail["message"] == (
        "sign blocked: draft version mismatch (concurrent edit detected)"
    )
    assert "Rule #70" in detail["rule"]
    assert detail["stored_version"] == 2
    assert detail["expected_version"] == 1
    # The operator-facing diagnostic must name the remediation.
    assert "reload" in detail["reason"].lower()
    # Crucially: after the rejection, the record is STILL unsigned —
    # no half-applied sign state leaked through.
    r_get = client.get(f"/api/design/simulation-scenarios/{rec['id']}", headers=_h(token))
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["signedAt"] is None
    assert body["signedHash"] is None


def test_sign_409_envelope_carries_all_actionable_fields(
    client: TestClient,
) -> None:
    """The 409 detail MUST include ``stored_version``, ``expected_version``,
    ``rule``, ``message``, ``reason`` — every field a UI can render to
    walk the operator through the recovery steps without a separate
    documentation lookup. Same wire shape as vehicles (Rule #23 — shared
    envelope so `formatSignError` parses both with the same code path)."""
    token = _login(client)
    rec = _create(client, token)
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token),
    )
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "ballistic"},
        headers=_h(token),
    )
    r = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "stale", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r.status_code == 409
    detail = r.json()["detail"]
    required = {"message", "reason", "rule", "stored_version", "expected_version"}
    assert required.issubset(detail.keys()), (
        f"missing fields: {required - detail.keys()}"
    )
    assert detail["stored_version"] == 3
    assert detail["expected_version"] == 1


# ---------------------------------------------------------------------------
# Edge cases — tolerance + boundary
# ---------------------------------------------------------------------------
def test_sign_tolerates_client_version_ahead_of_server(
    client: TestClient,
) -> None:
    """The client claims ``expectedVersion=5`` but the server only has
    version 1. This can only happen via a buggy client (or misconfigured
    replay). The server MUST tolerate it rather than block an
    otherwise-valid sign — the contract is "refuse a STALE client",
    not "refuse any version mismatch in either direction"."""
    token = _login(client)
    rec = _create(client, token)
    r = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "ahead", "expectedVersion": 5},
        headers=_h(token),
    )
    # Either 200 (tolerated, signed) — the server is forgiving.
    # NOT 409 — that would lock out the operator for no safety gain.
    assert r.status_code == 200, r.text


def test_sign_rejects_zero_version_via_pydantic(client: TestClient) -> None:
    """``ge=1`` Pydantic constraint on ``expected_version`` — version 0
    is structurally impossible (versions start at 1 on creation).
    Pydantic catches this BEFORE the handler sees it (422, not 409)."""
    token = _login(client)
    rec = _create(client, token)
    r = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "bad", "expectedVersion": 0},
        headers=_h(token),
    )
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------------------
# The F-MIS-1 attack reproduced + verified blocked
# ---------------------------------------------------------------------------
def test_f_mis_1_scenario_concurrent_patch_then_sign(client: TestClient) -> None:
    """End-to-end reproduction of the F-MIS-1 finding (sibling of SG-6
    on vehicles, now mirrored on missions):

      1. Client opens Page 2.4 (target type), changes targetType to
         'maneuvering' (PATCH inflight).
      2. Client navigates to Page 2.10 (review), clicks Sign (with the
         expectedVersion=1 they had when the inflight PATCH started).
      3. The server has already received a concurrent PATCH from
         another tab that bumped version to 2 with missionType=anti_air.
      4. Without Rule #70: sign succeeds, signedHash pins
         missionType=anti_air (NOT the local draft the operator was
         working on). Operator sees green; ledger records bytes the
         operator never approved (DO-178C certification chain compromised).
      5. With Rule #70: sign returns 409, operator reloads, sees the
         new state, decides whether to merge or replace, signs again
         with the correct expectedVersion.
    """
    token = _login(client)
    rec = _create(client, token)  # version=1, missionType=ballistic

    # Step 1 + 3 — the concurrent PATCH from "another tab" lands
    # (using a valid missionType enum value: ballistic, glide, cruise,
    # intercept, data-collection).
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "intercept"},
        headers=_h(token),
    )

    # Step 2 + 4 — operator (the test) clicks Sign with the version
    # they think they're on (1), not the version the server now has (2).
    r_sign = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "operator clicked sign", "expectedVersion": 1},
        headers=_h(token),
    )
    assert r_sign.status_code == 409, (
        f"F-MIS-1 not blocked! Got {r_sign.status_code}: {r_sign.text}"
    )

    # Step 5 — operator reloads, sees stored_version=2, re-signs.
    r_view = client.get(f"/api/design/simulation-scenarios/{rec['id']}", headers=_h(token))
    assert r_view.json()["version"] == 2
    assert r_view.json()["draft"]["missionType"] == "intercept"

    r_resign = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "operator re-signed after review", "expectedVersion": 2},
        headers=_h(token),
    )
    assert r_resign.status_code == 200, r_resign.text


# ---------------------------------------------------------------------------
# Backward compat — pre-Rule #70 happy paths still pass
# ---------------------------------------------------------------------------
def test_existing_sign_flow_unchanged_when_no_expected_version_sent(
    client: TestClient,
) -> None:
    """Test legacy clients (no ``expectedVersion``) sign through the full
    create → patch → sign flow exactly as before. The wire shape is
    unchanged for them — Rule #14 backward compat — and the response
    matches the pre-J-R7.RULE70.MISSIONS behaviour byte-for-byte."""
    token = _login(client)
    rec = _create(client, token)
    client.patch(
        f"/api/design/simulation-scenarios/{rec['id']}/draft",
        json={"missionType": "glide"},
        headers=_h(token),
    )
    r = client.post(
        f"/api/design/simulation-scenarios/{rec['id']}/sign",
        json={"summary": "legacy sign"},  # no expectedVersion
        headers=_h(token),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedHash"]
    assert body["draft"]["missionType"] == "glide"
