"""Tests for ``vehicles.py`` — Phase 10.5 J-10.5.1.

Covers the contract the Stage-1 wizard depends on:

  * Create + GET round-trip (camelCase wire format).
  * PATCH partial merges + cross-validator enforcement.
  * Sign-off freezes the draft, blocks subsequent PATCHes, and writes
    an ``approve`` row to the audit chain.
  * List filters (family / signed / owner).

Auth — every mutating endpoint uses :func:`current_user`, so tests must
log in via ``/api/auth/login`` before hitting them.

@req SR-PERSIST-001 @req SR-PERSIST-002
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

# Pin auth + audit env BEFORE importing anything that touches them.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_VEHICLES = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer,"
    "eve:passe:engineer|viewer,"
    "operator:operator"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_VEHICLES)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset() -> None:
    # Force-reset the shared env vars — other test files (notably
    # test_approvals.py) overwrite ``JIHAD_USERS`` at import time with
    # their own fixture users. Without this, running the full suite
    # leaves alice/bob absent from the in-memory user table.
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_VEHICLES
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    vehicles._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str, password: str) -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _create_with_recorded_visits(
    client: TestClient,
    token: str,
    draft: dict,
) -> str:
    """Create a vehicle, then reproduce the wizard's explicit route visits.

    ``visitedPages`` in a draft fixture is intent for the test journey, not
    server authority. The create endpoint deliberately discards it; each page
    must be recorded through the dedicated authenticated evidence endpoint.
    """

    created = client.post("/api/vehicles", json=draft, headers=_h(token))
    assert created.status_code == 201, created.text
    vehicle_id = created.json()["id"]
    for page_slug in draft.get("visitedPages", []):
        visit = client.post(
            f"/api/vehicles/{vehicle_id}/visits/{page_slug}",
            headers=_h(token),
        )
        assert visit.status_code == 200, visit.text
    return vehicle_id


# A minimal but *complete* draft — passes every sign-off gate. Tests
# that need to exercise sign() use this; tests that need an incomplete
# draft strip individual fields.
# J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency).
# Every authoring page slug; included in the canonical signable drafts so
# legacy tests that POST /sign do not need to negotiate the partial-sign
# gate explicitly (they simulate the happy path where the operator walked
# through every page). Mirrors `test_missions.py::_ALL_VISITED_PAGES`.
_ALL_VISITED_PAGES = sorted(vehicles.VEHICLE_AUTHORING_PAGES)

_COMPLETE_DRAFT = {
    "name": "TestRocket1",
    "family": "single_stage_tactical",
    "source": "new",
    "missionClass": "single-stage",
    "visitedPages": _ALL_VISITED_PAGES,
    "frame": {
        "lengthM": 1.5,
        "diameterM": 0.13,
        "finenessRatio": 11.5,
        "wallThicknessMm": 2.0,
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
                "propellant_mass_kg": 25.0,
                "solid": {
                    "nominal_thrust_N": 6000.0,
                    "isp_s": 245.0,
                    "burn_time_s": 10.0,
                },
            },
        }
    ],
    "massProperties": {
        "wet": {
            "mass_kg": 75.0,
            "cg_x_m": 0.75,
            "inertia_kgm2": [1.0, 10.0, 10.0],
        },
        "dry": {
            "mass_kg": 50.0,
            "cg_x_m": 0.70,
            "inertia_kgm2": [0.8, 8.0, 8.0],
        },
    },
    "aerodynamics": {"preset": "tactical-tail"},
    "thermal": {},
}


# J-R7.7.5.24 — Full-fidelity draft that exercises every nested-blob
# field the wizard's Page 1.3 actually authors (canard panel +
# propulsion composer + per-stage fin_location). Pre-J-R7.7.5.24 the
# test suite only proved that minimal drafts (tail-only booster, no
# canard, no propulsion) round-tripped through `/api/vehicles`; the
# audit (Rule #5) called out that the wire-level test coverage missed
# every wizard-authored inner shape. This fixture is the wire-level
# proof that all three Pydantic models tightened in J-R7.8.5
# (CanardGeomSpec + StagePreviewInput + SeekerOverride) accept the
# real wizard shape end-to-end.
_FULL_FIDELITY_DRAFT = {
    "name": "FullFidelityRocket",
    "family": "single_stage_tactical",
    "source": "new",
    "visitedPages": _ALL_VISITED_PAGES,
    "missionClass": "single-stage",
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
            "finLocation": "canard",
            "canardGeom": {
                "root_chord_m": 0.10,
                "tip_chord_m": 0.06,
                "span_m": 0.08,
                "sweep_deg": 25.0,
                "thickness_m": 0.004,
                "position_from_tail_m": 1.40,
            },
            "propulsion": {
                "name": "Booster",
                "kind": "solid",
                "dry_mass_kg": 50.0,
                "propellant_mass_kg": 200.0,
                "solid": {
                    "nominal_thrust_N": 6000.0,
                    "isp_s": 245.0,
                    "burn_time_s": 30.0,
                },
            },
        }
    ],
    "massProperties": {
        "wet": {
            "mass_kg": 250.0,
            "cg_x_m": 0.75,
            "inertia_kgm2": [3.0, 30.0, 30.0],
        },
        "dry": {
            "mass_kg": 50.0,
            "cg_x_m": 0.70,
            "inertia_kgm2": [1.0, 10.0, 10.0],
        },
    },
    "aerodynamics": {"preset": "tactical-canard"},
    "thermal": {},
    "seekerConfig": {
        "kind": "IR",
        "fov_half_angle_rad": 0.087,
        "max_range_m": 10000.0,
        "snr_threshold_db": 8.0,
    },
}


# ---------------------------------------------------------------------------
# 1. Create + GET round-trip
# ---------------------------------------------------------------------------


def test_create_then_get_round_trips_camelcase(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    r = client.post("/api/vehicles", json={"name": "PartialDraft"}, headers=_h(tok))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["id"]
    assert body["ownerActor"] == "alice"
    assert body["draft"]["name"] == "PartialDraft"
    assert body["draft"]["createdAt"]
    assert body["draft"]["lastEditedAt"]
    assert body["version"] == 1
    assert body["signedAt"] is None

    r2 = client.get(f"/api/vehicles/{body['id']}")
    assert r2.status_code == 200
    assert r2.json()["draft"]["name"] == "PartialDraft"


def _simulate_restart() -> None:
    """Drop the in-memory cache + the init flag but KEEP the on-disk DB,
    so the next access reloads from SQLite (mimics a server restart).

    @req SR-PERSIST-001 @req SR-PERSIST-002
    """
    with vehicles._LOCK:
        vehicles._STORE.clear()
    vehicles._DB_INITIALIZED = False


def test_create_and_patch_survive_restart(client: TestClient) -> None:
    """J-R7.7.4-VEHICLE-FOLLOWUP — vehicle records persist to SQLite, so a
    server restart no longer drops them (closes MOCK_DEBT
    ``vehicle-storage-in-memory``). Mirrors the missions.py write-through
    behaviour proven in J-R7.7.4."""
    tok = _login(client, "alice", "passa")
    vid = client.post(
        "/api/vehicles", json={"name": "PersistMe"}, headers=_h(tok)
    ).json()["id"]

    # A PATCH must also be durable, not just the initial create.
    r = client.patch(
        f"/api/vehicles/{vid}/draft", json={"name": "PersistMe2"}, headers=_h(tok)
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2

    _simulate_restart()

    # GET after the restart reloads the record from SQLite (the in-memory
    # cache was cleared above) with the patched name + bumped version.
    r2 = client.get(f"/api/vehicles/{vid}")
    assert r2.status_code == 200, r2.text
    assert r2.json()["draft"]["name"] == "PersistMe2"
    assert r2.json()["version"] == 2

    # And it is back in the listing after the reload.
    listing = client.get("/api/vehicles").json()
    assert any(v["id"] == vid for v in listing)


def test_get_unknown_returns_404(client: TestClient) -> None:
    r = client.get("/api/vehicles/no-such-id")
    assert r.status_code == 404


def test_create_requires_authentication(client: TestClient) -> None:
    r = client.post("/api/vehicles", json={"name": "X"})
    assert r.status_code == 401


# ---------------------------------------------------------------------------
# 2. PATCH semantics
# ---------------------------------------------------------------------------


def test_patch_merges_and_bumps_version(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json={"name": "Stub"}, headers=_h(tok)
    ).json()["id"]

    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={"family": "single_stage_tactical", "missionClass": "single-stage"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["version"] == 2
    assert body["draft"]["family"] == "single_stage_tactical"
    assert body["draft"]["missionClass"] == "single-stage"
    # Untouched fields stay put.
    assert body["draft"]["name"] == "Stub"


def test_patch_rejects_invalid_cross_validator(client: TestClient) -> None:
    """J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — the legacy 2-arm
    ``source='clone' requires cloneSource`` check is replaced by the
    3-arm invariant. PATCHing ``{"source": "clone"}`` onto a default-
    scratch draft now trips the scratch-arm guard (scratch requires
    source='new') — same 422 outcome, more honest error copy."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json={"name": "Stub"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={"source": "clone"},  # missing cloneSource AND lineage stays scratch
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "scratch" in str(r.json()["detail"]).lower()


def test_patch_rejects_duplicate_stage_indices(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json={"name": "Stub"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={
            "stages": [
                {"index": 1, "name": "A", "finConfig": "X",
                 "finCount": 4},
                {"index": 1, "name": "B", "finConfig": "X",
                 "finCount": 4},
            ]
        },
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "stage indices must be unique" in str(r.json()["detail"])


def test_patch_rejects_empty_body(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json={"name": "Stub"}, headers=_h(tok)
    ).json()["id"]
    r = client.patch(f"/api/vehicles/{rec_id}/draft", json={}, headers=_h(tok))
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# 2b. J-R7.8.5 — Nested-blob shape validation (Rule #14)
#
# Pre-J-R7.8.5 the wizard's `/api/vehicles` endpoint accepted any dict
# under `canard_geom`, `propulsion`, and `seeker_config` because the
# fields were typed `Dict[str, Any]`. A malformed inner shape would be
# saved, listed, and signed without any validation — only the run
# pipeline (`/api/runs`) caught these on a separate envelope. These
# tests pin the tightened persistence-boundary behaviour: bad inner
# shape → 422, well-formed shape → 201/200.
#
# Each test exercises both POST /api/vehicles (create) and PATCH
# /api/vehicles/{id}/draft (merge) so the gate is symmetric.
# ---------------------------------------------------------------------------


def _canard_payload(sweep_deg: float = 25.0) -> dict:
    return {
        "name": "CanardRocket",
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "finLocation": "canard",
                "canardGeom": {
                    "root_chord_m": 0.10,
                    "tip_chord_m": 0.06,
                    "span_m": 0.08,
                    "sweep_deg": sweep_deg,
                    "thickness_m": 0.004,
                    "position_from_tail_m": 1.40,
                },
            }
        ],
    }


def test_canard_geom_inner_shape_validated_on_create(client: TestClient) -> None:
    """Well-formed canard geometry → 201."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles", json=_canard_payload(sweep_deg=25.0), headers=_h(tok)
    )
    assert r.status_code == 201, r.text
    body = r.json()
    cg = body["draft"]["stages"][0]["canardGeom"]
    assert cg["sweep_deg"] == 25.0


def test_canard_geom_sweep_out_of_range_rejected(client: TestClient) -> None:
    """`sweep_deg` > 80 violates Pydantic `le=80.0` on CanardGeomSpec."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles", json=_canard_payload(sweep_deg=95.0), headers=_h(tok)
    )
    assert r.status_code == 422, r.text
    detail = str(r.json())
    assert "sweep_deg" in detail or "less than or equal" in detail.lower()


def test_canard_geom_negative_chord_rejected(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    payload = _canard_payload()
    payload["stages"][0]["canardGeom"]["root_chord_m"] = -0.1
    r = client.post("/api/vehicles", json=payload, headers=_h(tok))
    assert r.status_code == 422


def test_canard_geom_unknown_field_rejected(client: TestClient) -> None:
    """`CanardGeomSpec` ships with `extra='forbid'` — unknown keys 422."""
    tok = _login(client, "alice", "passa")
    payload = _canard_payload()
    payload["stages"][0]["canardGeom"]["fake_field"] = 1.0
    r = client.post("/api/vehicles", json=payload, headers=_h(tok))
    assert r.status_code == 422
    assert "fake_field" in str(r.json()) or "extra" in str(r.json()).lower()


def test_propulsion_inner_shape_validated_on_create(client: TestClient) -> None:
    """Well-formed solid propulsion → 201."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "SolidRocket",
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
        },
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    p = r.json()["draft"]["stages"][0]["propulsion"]
    assert p["kind"] == "solid"
    assert p["solid"]["nominal_thrust_N"] == 5000.0


def test_propulsion_bad_kind_rejected(client: TestClient) -> None:
    """`kind` is a Literal — typo → 422."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "BadKindRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "propulsion": {
                        "name": "Booster",
                        "kind": "atomic",  # ← invalid
                        "dry_mass_kg": 50.0,
                        "propellant_mass_kg": 200.0,
                    },
                }
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "kind" in str(r.json())


def test_propulsion_missing_required_field_rejected(client: TestClient) -> None:
    """`dry_mass_kg` is required — omit → 422."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "MissingMassRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "propulsion": {
                        "name": "Booster",
                        "kind": "solid",
                        # dry_mass_kg missing
                        "propellant_mass_kg": 200.0,
                    },
                }
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "dry_mass_kg" in str(r.json())


# ──────────────────────────────────────────────────────────────────────
# J-R7.11.1 — StageSpec Schema v3 extensions (Phase B)
#
# Locks the wire shape for the 4 new optional StageSpec fields +
# the 'coast' propellant kind. Backward compatibility: every existing
# pre-J-R7.11.1 test must still pass without setting any new field.
# ──────────────────────────────────────────────────────────────────────


def test_v3_stage_role_round_trips(client: TestClient) -> None:
    """`stages[].role` accepts the 8 StageRole enum values + round-trips
    as camelCase `role` on the wire."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "RoleRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "role": "boost",
                    "separationMode": "cold",
                },
                {
                    "index": 2,
                    "name": "Sustainer",
                    "finConfig": "X",
                    "finCount": 4,
                    "role": "sustain",
                    "separationMode": "cold",
                },
                {
                    "index": 3,
                    "name": "Glide",
                    "finConfig": "X",
                    "finCount": 4,
                    "role": "coast",
                },
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    stages = r.json()["draft"]["stages"]
    assert stages[0]["role"] == "boost"
    assert stages[0]["separationMode"] == "cold"
    assert stages[1]["role"] == "sustain"
    assert stages[2]["role"] == "coast"


def test_v3_stage_role_unknown_value_rejected(client: TestClient) -> None:
    """Roles outside the 8-value StageRole enum must 422."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "BadRoleRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "role": "interceptor",  # not in StageRole enum
                },
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "role" in str(r.json()).lower()


def test_v3_separation_mode_unknown_value_rejected(client: TestClient) -> None:
    """Separation modes outside the 5-value enum must 422."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "BadSepModeRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "separationMode": "explosive",  # not in enum
                },
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_v3_vehicle_rejects_retired_ignition_delay(client: TestClient) -> None:
    """Vehicle owns physical topology; GNC owns ignition timing."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "HotStageRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                },
                {
                    "index": 2,
                    "name": "Sustainer",
                    "role": "sustain",
                    "finConfig": "X",
                    "finCount": 4,
                    "separationMode": "hot",
                    "ignitionDelayS": -1.5,
                },
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 422
    assert "ignitionDelayS" in r.text


def test_physical_staging_fields_are_optional(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "LegacyRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    # No role or separationMode set.
                },
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    stage = r.json()["draft"]["stages"][0]
    assert stage.get("role") is None
    assert stage.get("separationMode") is None
    assert "ignitionDelayS" not in stage
    assert "coastDurationS" not in stage


def test_v3_coast_stage_propulsion_round_trips(client: TestClient) -> None:
    """`propulsion.kind='coast'` with propellant_mass_kg=0 is now
    accepted at the persistence boundary (J-R7.11.1 Phase B)."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "CoastRocket",
            "stages": [
                {
                    "index": 1,
                    "name": "Coast",
                    "finConfig": "X",
                    "finCount": 4,
                    "role": "coast",
                    "propulsion": {
                        "name": "Coast",
                        "kind": "coast",
                        "dry_mass_kg": 30.0,
                        "propellant_mass_kg": 0.0,
                    },
                },
            ],
        },
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    stage = r.json()["draft"]["stages"][0]
    assert stage["propulsion"]["kind"] == "coast"
    assert stage["propulsion"]["propellant_mass_kg"] == 0.0


def test_seeker_config_inner_shape_validated_on_create(client: TestClient) -> None:
    """Well-formed seeker config → 201."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "SeekerRocket",
            "seekerConfig": {
                "kind": "IR",
                "fov_half_angle_rad": 0.087,
                "max_range_m": 10000.0,
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    sc = r.json()["draft"]["seekerConfig"]
    assert sc["kind"] == "IR"


def test_seeker_config_bad_kind_rejected(client: TestClient) -> None:
    """`kind` outside the IR/RFActive/... literal → 422."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "BadSeekerRocket",
            "seekerConfig": {"kind": "psychic"},  # ← invalid
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_seeker_config_fov_out_of_range_rejected(client: TestClient) -> None:
    """`fov_half_angle_rad` > π violates Pydantic bounds."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={
            "name": "BadFovRocket",
            "seekerConfig": {
                "kind": "IR",
                "fov_half_angle_rad": 10.0,  # ← > π
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


def test_patch_canard_inner_shape_validated(client: TestClient) -> None:
    """PATCH boundary applies the same inner-shape validation as POST."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json={"name": "PatchCanard"}, headers=_h(tok)
    ).json()["id"]
    # Bad sweep_deg on PATCH must also be rejected.
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={
            "stages": [
                {
                    "index": 1,
                    "name": "Booster",
                    "finConfig": "X",
                    "finCount": 4,
                    "finLocation": "canard",
                    "canardGeom": {
                        "root_chord_m": 0.10,
                        "tip_chord_m": 0.06,
                        "span_m": 0.08,
                        "sweep_deg": 200.0,  # ← out of range
                        "thickness_m": 0.004,
                        "position_from_tail_m": 1.40,
                    },
                }
            ]
        },
        headers=_h(tok),
    )
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# 2c. J-R7.7.5.24 — Full-fidelity wire round-trip (Rule #5)
#
# Mission Journey test class for the persistence boundary. Pre-J-
# R7.7.5.24 the wire-level test suite (`test_vehicles.py`) used the
# minimal `_COMPLETE_DRAFT` (tail-only booster, no canard, no
# propulsion, no seeker). The audit (Rule #5) called out that no
# test ever proved the full Page 1.3 wizard authoring (canardGeom +
# propulsion + finLocation + seekerConfig) survived a POST → GET →
# PATCH → sign round-trip through `/api/vehicles`. These tests close
# the gap.
# ---------------------------------------------------------------------------


def test_full_fidelity_draft_round_trips_camelcase(client: TestClient) -> None:
    """POST → GET preserves every nested-blob field the wizard authors."""
    tok = _login(client, "alice", "passa")
    r = client.post("/api/vehicles", json=_FULL_FIDELITY_DRAFT, headers=_h(tok))
    assert r.status_code == 201, r.text
    rec_id = r.json()["id"]
    fetched = client.get(f"/api/vehicles/{rec_id}", headers=_h(tok)).json()["draft"]
    # Stage-level canard preserved.
    stage = fetched["stages"][0]
    assert stage["finLocation"] == "canard"
    cg = stage["canardGeom"]
    assert cg["root_chord_m"] == 0.10
    assert cg["sweep_deg"] == 25.0
    assert cg["position_from_tail_m"] == 1.40
    # Stage-level propulsion preserved.
    p = stage["propulsion"]
    assert p["kind"] == "solid"
    assert p["dry_mass_kg"] == 50.0
    assert p["solid"]["nominal_thrust_N"] == 6000.0
    assert p["solid"]["burn_time_s"] == 30.0
    # Draft-level seeker config preserved.
    sc = fetched["seekerConfig"]
    assert sc["kind"] == "IR"
    assert sc["fovHalfAngleRad"] == 0.087


def test_full_fidelity_draft_patch_partial_update(client: TestClient) -> None:
    """PATCH on a sub-block (sweep_deg bump) preserves siblings."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json=_FULL_FIDELITY_DRAFT, headers=_h(tok)
    ).json()["id"]
    # Bump the canard sweep angle.
    bumped = {
        "stages": [
            {
                **_FULL_FIDELITY_DRAFT["stages"][0],
                "canardGeom": {
                    **_FULL_FIDELITY_DRAFT["stages"][0]["canardGeom"],
                    "sweep_deg": 30.0,
                },
            }
        ]
    }
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft", json=bumped, headers=_h(tok)
    )
    assert r.status_code == 200, r.text
    final = client.get(f"/api/vehicles/{rec_id}", headers=_h(tok)).json()["draft"]
    assert final["stages"][0]["canardGeom"]["sweep_deg"] == 30.0
    # Sibling fields untouched.
    assert final["stages"][0]["canardGeom"]["root_chord_m"] == 0.10
    assert final["stages"][0]["propulsion"]["kind"] == "solid"
    assert final["seekerConfig"]["kind"] == "IR"


def test_full_fidelity_draft_signs_successfully(client: TestClient) -> None:
    """The full-fidelity draft passes the sign-off completeness gate.

    Confirms that nothing about the canard / propulsion / seeker
    fields being populated breaks the existing sign-off invariants
    (`test_sign_succeeds_for_complete_draft_and_writes_audit` covers
    the minimal-draft case; this covers the multi-block case).
    """
    tok = _login(client, "alice", "passa")
    rec_id = _create_with_recorded_visits(client, tok, _FULL_FIDELITY_DRAFT)
    r = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "Full-fidelity test rocket — Rule #5 journey"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedAt"] is not None
    assert body["signedHash"]
    assert body["signedBy"] == "alice"


def test_full_fidelity_draft_canard_geom_in_signed_hash(
    client: TestClient,
) -> None:
    """The signed hash MUST change when the canard sweep angle changes.

    Sign-off freezes a deterministic hash of the draft. If `canardGeom`
    were silently dropped by the persistence boundary (the pre-J-R7.8.5
    Dict[str, Any] passthrough case), the hash would be identical for
    drafts that differ only in canard dimensions — meaning two rockets
    with different geometries could share a sign-off. This test pins
    the inverse: same body + different `sweep_deg` ⇒ different hash.
    """
    tok = _login(client, "alice", "passa")
    # Draft A — sweep_deg = 25.
    rec_a = _create_with_recorded_visits(client, tok, _FULL_FIDELITY_DRAFT)
    sig_a = client.post(
        f"/api/vehicles/{rec_a}/sign",
        json={"summary": "A"}, headers=_h(tok),
    ).json()["signedHash"]
    # Draft B — same body, sweep_deg = 30.
    draft_b = {
        **_FULL_FIDELITY_DRAFT,
        "name": "FullFidelityRocketB",
        "stages": [
            {
                **_FULL_FIDELITY_DRAFT["stages"][0],
                "canardGeom": {
                    **_FULL_FIDELITY_DRAFT["stages"][0]["canardGeom"],
                    "sweep_deg": 30.0,
                },
            }
        ],
    }
    rec_b = _create_with_recorded_visits(client, tok, draft_b)
    sig_b = client.post(
        f"/api/vehicles/{rec_b}/sign",
        json={"summary": "B"}, headers=_h(tok),
    ).json()["signedHash"]
    assert sig_a != sig_b, (
        "Signed hashes are identical despite different canard sweep_deg — "
        "canard geometry is being dropped before hash computation. "
        "Pre-J-R7.8.5 Dict[str, Any] passthrough would have caused this."
    )


# ---------------------------------------------------------------------------
# 3. Sign-off
# ---------------------------------------------------------------------------


def test_sign_rejects_incomplete_draft(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles",
        json={"name": "PartialOnly"},
        headers=_h(tok),
    ).json()["id"]
    r = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "trying"},
        headers=_h(tok),
    )
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    fields = {g["field"] for g in detail["gaps"]}
    # Should flag every blocking missing piece (name set).
    assert {"family", "missionClass", "frame", "stages"}.issubset(fields)


def test_sign_requires_approver_or_flight_director(client: TestClient) -> None:
    """An engineer/viewer may author, but may not approve a vehicle."""

    tok = _login(client, "eve", "passe")
    rec_id = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    response = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "must be forbidden"},
        headers=_h(tok),
    )
    assert response.status_code == 403, response.text
    stored = client.get(f"/api/vehicles/{rec_id}", headers=_h(tok)).json()
    assert stored["signedAt"] is None
    assert stored["signedHash"] is None


def test_default_operator_keeps_all_roles_and_can_sign(client: TestClient) -> None:
    """The requested all-role operator account remains an approver."""

    tok = _login(client, "operator", "operator")
    me = client.get("/api/auth/me", headers=_h(tok))
    assert me.status_code == 200
    assert set(me.json()["roles"]) == {
        "viewer",
        "engineer",
        "approver",
        "flight_director",
    }
    rec_id = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    signed = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "operator all-role approval"},
        headers=_h(tok),
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["signedBy"] == "operator"


def test_sign_rejects_canard_topology_without_geometry(
    client: TestClient,
) -> None:
    """A missing canard planform must not sign as a wingless airframe."""
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "name": "MissingCanardGeometry",
        "stages": [
            {
                **_COMPLETE_DRAFT["stages"][0],
                "finLocation": "canard",
                "canardGeom": None,
            }
        ],
    }
    rec_id = client.post(
        "/api/vehicles", json=draft, headers=_h(tok)
    ).json()["id"]
    response = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "must fail"},
        headers=_h(tok),
    )
    assert response.status_code == 400, response.text
    fields = {gap["field"] for gap in response.json()["detail"]["gaps"]}
    assert "stages[0].canardGeom" in fields


# ── Stage-1 physical-authority boundary ────────────────────────────────
#
# Propulsion, mass, aero, and TPS are all part of the executable vehicle
# identity. They are blocking so a signed vehicle cannot silently inherit
# unreviewed engine defaults.

_AUTHORED_SOLID = {
    "name": "Sustainer",
    "kind": "solid",
    "dry_mass_kg": 30.0,
    "propellant_mass_kg": 40.0,
    # NOT the SOLID_DEFAULTS sentinel (5000 / 240 / 30) → counts as authored.
    "solid": {"nominal_thrust_N": 8000.0, "isp_s": 245.0, "burn_time_s": 5.0},
}


def _two_stage_draft(*, sustainer_propulsion: dict | None) -> dict:
    """Two-stage draft with an authored booster; the sustainer's
    propulsion is the caller's choice. Deliberately carries NO per-stage
    mass / aero / TPS blocks — used to prove they block sign-off."""
    sustainer = {
        "index": 2,
        "name": "Sustainer",
        "role": "sustain",
        "finConfig": "X",
        "finCount": 4,
    }
    if sustainer_propulsion is not None:
        sustainer["propulsion"] = sustainer_propulsion
    return {
        **_COMPLETE_DRAFT,
        "name": "MultistageSignParity",
        "missionClass": "two-stage",
        "massProperties": None,
        "aerodynamics": None,
        "thermal": None,
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "propulsion": {**_AUTHORED_SOLID, "name": "Booster"},
            },
            sustainer,
        ],
    }


def test_sign_rejects_multistage_without_mass_aero_tps(client: TestClient) -> None:
    """Missing executable physics inputs must fail closed."""
    tok = _login(client, "alice", "passa")
    draft = _two_stage_draft(sustainer_propulsion={**_AUTHORED_SOLID})
    rec_id = client.post("/api/vehicles", json=draft, headers=_h(tok)).json()["id"]
    r = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "multistage, propulsion-only completeness"},
        headers=_h(tok),
    )
    assert r.status_code == 400, r.text
    fields = {gap["field"] for gap in r.json()["detail"]["gaps"]}
    assert "stages[0].massProperties" in fields
    assert "stages[1].massProperties" in fields
    assert "stages[0].aerodynamics" in fields
    assert "stages[1].aerodynamics" in fields
    assert "stages[0].thermal" in fields
    assert "stages[1].thermal" in fields


def test_sign_rejects_multistage_missing_stage_propulsion(client: TestClient) -> None:
    """Per-stage propulsion IS the blocking gate (mirrored exactly).

    The sustainer omits propulsion → sign-off must 400 with a gap on
    `stages[1].propulsion`; the other missing physical fields remain visible
    in the same structured response.
    """
    tok = _login(client, "alice", "passa")
    draft = _two_stage_draft(sustainer_propulsion=None)
    rec_id = client.post("/api/vehicles", json=draft, headers=_h(tok)).json()["id"]
    r = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "multistage, sustainer unauthored"},
        headers=_h(tok),
    )
    assert r.status_code == 400, r.text
    fields = {g["field"] for g in r.json()["detail"]["gaps"]}
    assert "stages[1].propulsion" in fields
    assert "stages[0].propulsion" not in fields  # booster IS authored
    assert any("massProperties" in f for f in fields)
    assert any("aerodynamics" in f for f in fields)
    assert any("thermal" in f for f in fields)


def test_sign_succeeds_for_complete_draft_and_writes_audit(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)

    r = client.post(
        f"/api/vehicles/{rec_id}/sign",
        json={"summary": "ready for verify"},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedAt"]
    assert body["signedBy"] == "alice"
    # SHA-256 hex = 64 chars.
    assert len(body["signedHash"]) == 64

    # Audit chain has the approval row.
    a = client.get("/api/audit?stageId=vehicle", headers=_h(tok))
    assert a.status_code == 200
    rows = a.json()
    matching_rows = [
        row
        for row in rows
        if (
            row["action"] == "approve"
            and row["artifactHash"] == body["signedHash"]
        )
    ]
    assert len(matching_rows) == 1


def test_sign_locks_subsequent_patches(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    client.post(f"/api/vehicles/{rec_id}/sign", json={}, headers=_h(tok))

    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={"name": "Renamed"},
        headers=_h(tok),
    )
    assert r.status_code == 409


def test_sign_retry_by_same_approver_is_idempotent(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    rec_id = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    r1 = client.post(f"/api/vehicles/{rec_id}/sign", json={}, headers=_h(tok))
    assert r1.status_code == 200
    r2 = client.post(f"/api/vehicles/{rec_id}/sign", json={}, headers=_h(tok))
    assert r2.status_code == 200
    assert r2.json()["signedHash"] == r1.json()["signedHash"]

    rows = client.get(
        "/api/audit?stageId=vehicle", headers=_h(tok)
    ).json()
    assert len(
        [
            row
            for row in rows
            if row["action"] == "approve"
            and row["artifactHash"] == r1.json()["signedHash"]
        ]
    ) == 1


def test_sign_retry_by_different_approver_is_rejected(
    client: TestClient,
) -> None:
    alice = _login(client, "alice", "passa")
    bob = _login(client, "bob", "passb")
    rec_id = _create_with_recorded_visits(client, alice, _COMPLETE_DRAFT)
    assert client.post(
        f"/api/vehicles/{rec_id}/sign", json={}, headers=_h(alice)
    ).status_code == 200

    retry = client.post(
        f"/api/vehicles/{rec_id}/sign", json={}, headers=_h(bob)
    )
    assert retry.status_code == 409


def test_signed_hash_is_deterministic_for_identical_drafts(client: TestClient) -> None:
    """Two records with byte-identical drafts must produce the same hash."""
    tok = _login(client, "alice", "passa")
    id1 = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    id2 = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    h1 = client.post(f"/api/vehicles/{id1}/sign", json={}, headers=_h(tok)).json()["signedHash"]
    h2 = client.post(f"/api/vehicles/{id2}/sign", json={}, headers=_h(tok)).json()["signedHash"]
    assert h1 == h2


# ---------------------------------------------------------------------------
# 4. Listing + filters
# ---------------------------------------------------------------------------


def test_list_filters_by_family_and_signed_state(client: TestClient) -> None:
    tok_a = _login(client, "alice", "passa")
    tok_b = _login(client, "bob", "passb")

    # alice creates a tactical (signed)
    rid_a = _create_with_recorded_visits(client, tok_a, _COMPLETE_DRAFT)
    client.post(f"/api/vehicles/{rid_a}/sign", json={}, headers=_h(tok_a))

    # bob creates a second tactical draft (unsigned) — sounding_rocket removed J-R7.7.5.23
    second = {**_COMPLETE_DRAFT, "name": "Bravo", "family": "anti_tank_atgm"}
    client.post("/api/vehicles", json=second, headers=_h(tok_b)).json()["id"]

    # All
    assert len(client.get("/api/vehicles").json()) == 2

    # Filter by family (canonical value — single_stage_tactical in the tactical display group)
    tactical_only = client.get("/api/vehicles?family=single_stage_tactical").json()
    assert len(tactical_only) == 1
    assert tactical_only[0]["draft"]["family"] == "single_stage_tactical"

    # Filter by signed state
    signed = client.get("/api/vehicles?signed=true").json()
    unsigned = client.get("/api/vehicles?signed=false").json()
    assert len(signed) == 1 and signed[0]["signedAt"] is not None
    assert len(unsigned) == 1 and unsigned[0]["signedAt"] is None

    # Filter by owner
    by_bob = client.get("/api/vehicles?owner=bob").json()
    assert len(by_bob) == 1
    assert by_bob[0]["ownerActor"] == "bob"


def test_list_signed_dedupes_by_hash_when_requested(client: TestClient) -> None:
    tok = _login(client, "alice", "passa")
    id1 = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    id2 = _create_with_recorded_visits(client, tok, _COMPLETE_DRAFT)
    client.post(f"/api/vehicles/{id1}/sign", json={}, headers=_h(tok))
    client.post(f"/api/vehicles/{id2}/sign", json={}, headers=_h(tok))

    signed = client.get("/api/vehicles?signed=true").json()
    deduped = client.get("/api/vehicles?signed=true&dedupe_by_hash=true").json()

    assert len(signed) >= 2
    assert len(deduped) == 1
    assert deduped[0]["signedHash"] == signed[0]["signedHash"]


# ---------------------------------------------------------------------------
# Rule #14 — StageSpec.length_m + aerodynamics round-trip
# ---------------------------------------------------------------------------


def test_stage_length_m_round_trips(client: TestClient) -> None:
    """POST /api/vehicles accepts StageSpec.length_m (Rule #14 closure).

    Pre-fix, this field existed only in the TS interface — the Pydantic
    StageSpec had no ``length_m`` field, so ``extra='forbid'`` caused a
    silent 422 on every multi-stage draft that carried per-stage body
    lengths. The fix adds the field in vehicles.py::StageSpec.
    """
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "name": "MultistageLengthRoundTrip",
        "missionClass": "two-stage",
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "lengthM": 4.0,
            },
            {
                "index": 2,
                "name": "Sustainer",
                "role": "sustain",
                "finConfig": "X",
                "finCount": 4,
                "lengthM": 2.0,
            },
        ],
    }
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 201, f"POST rejected StageSpec.lengthM: {r.text}"
    rid = r.json()["id"]

    g = client.get(f"/api/vehicles/{rid}", headers=_h(tok))
    assert g.status_code == 200
    stages = g.json()["draft"]["stages"]
    assert stages[0]["lengthM"] == 4.0
    assert stages[1]["lengthM"] == 2.0


def test_stage_length_m_null_accepted(client: TestClient) -> None:
    """StageSpec.length_m == null is the legacy default (no per-stage length)."""
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "lengthM": None,
            }
        ],
    }
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 201, r.text
    stages = r.json()["draft"]["stages"]
    assert stages[0]["lengthM"] is None


def test_stage_length_m_negative_rejected(client: TestClient) -> None:
    """StageSpec.length_m must be >= 0.05 when set.

    J-R7.31.11 (Page 1.2 Gap C closure) tightened the bound from
    ``gt=0.0`` to ``ge=0.05`` to match the registry's
    `vehicle-stage-axial-length::min` value.
    """
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "lengthM": -1.0,
            }
        ],
    }
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 422


# ──────────────────────────────────────────────────────────────────────
# J-R7.31.11 — Save-path lower-bound parity (Page 1.2 Gap C closure).
#
# Mirror of the run-path tests in test_run_endpoint_geometry_override.py
# / test_run_endpoint_perstage_length.py, but exercises the save wire
# (/api/vehicles) where FrameSpec + StageSpec live. Without these tests
# the registry could re-drift on the save side (where `le=50.0` is
# wider than the runtime's `le=30.0` for legitimate reasons), and the
# `ge=<registry-min>` defense could silently regress.
# ──────────────────────────────────────────────────────────────────────


def test_frame_length_at_registry_min_accepted(client: TestClient) -> None:
    """FrameSpec.length_m == 0.1 m (registry min) → 201 (inclusive)."""
    tok = _login(client, "alice", "passa")
    draft = {**_COMPLETE_DRAFT, "name": "FrameMinLength"}
    draft["frame"] = {**draft["frame"], "lengthM": 0.1, "finenessRatio": 0.1 / draft["frame"]["diameterM"]}
    draft["massProperties"] = {
        **draft["massProperties"],
        "wet": {**draft["massProperties"]["wet"], "cg_x_m": 0.05},
        "dry": {**draft["massProperties"]["dry"], "cg_x_m": 0.04},
    }
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 201, r.text


def test_frame_length_below_registry_min_rejected(client: TestClient) -> None:
    """FrameSpec.length_m < 0.1 m → 422 (Gap C wire-side defense)."""
    tok = _login(client, "alice", "passa")
    draft = {**_COMPLETE_DRAFT, "name": "FrameBelowMin"}
    draft["frame"] = {**draft["frame"], "lengthM": 0.05}
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 422
    assert "lengthM" in r.text or "length_m" in r.text


def test_frame_diameter_below_registry_min_rejected(client: TestClient) -> None:
    """FrameSpec.diameter_m < 0.01 m → 422 (Gap C wire-side defense)."""
    tok = _login(client, "alice", "passa")
    draft = {**_COMPLETE_DRAFT, "name": "FrameDiamBelowMin"}
    draft["frame"] = {**draft["frame"], "diameterM": 0.005}
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 422
    assert "diameterM" in r.text or "diameter_m" in r.text


def test_frame_wall_thickness_below_registry_min_rejected(client: TestClient) -> None:
    """FrameSpec.wall_thickness_mm < 0.1 mm → 422 (Gap C wire-side defense)."""
    tok = _login(client, "alice", "passa")
    draft = {**_COMPLETE_DRAFT, "name": "FrameWallBelowMin"}
    draft["frame"] = {**draft["frame"], "wallThicknessMm": 0.05}
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 422
    assert "wallThicknessMm" in r.text or "wall_thickness_mm" in r.text


def test_stage_length_m_below_registry_min_rejected(client: TestClient) -> None:
    """StageSpec.length_m < 0.05 m → 422 (Gap C wire-side defense).

    Mirrors the runtime guard in StageOverrideSpec.length_m; without
    this test the save path could silently regress to ``gt=0.0`` and
    persist sub-credible drafts that the runtime would later reject
    with a less helpful error.
    """
    tok = _login(client, "alice", "passa")
    draft = {
        **_COMPLETE_DRAFT,
        "name": "StageBelowMin",
        "stages": [
            {
                "index": 1,
                "name": "Booster",
                "finConfig": "X",
                "finCount": 4,
                "lengthM": 0.01,
            }
        ],
    }
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 422
    assert "lengthM" in r.text or "length_m" in r.text


def test_aerodynamics_round_trips(client: TestClient) -> None:
    """POST/GET preserves every persisted AerodynamicsSpec field (Rule #14)."""
    tok = _login(client, "alice", "passa")
    aero = {
        "preset": "tactical-tail",
        "csvFilename": None,
        "csvGrid": None,
        "aeroTableOverrides": [
            {
                "kind": "damping_coeffs",
                "header": ["Mach", "alpha_deg", "Cmq", "Cnq", "Clp"],
                "rows": [[1.5, 0.0, -8.0, 0.08, -0.25]],
                "sourceFilename": "round-trip-damping.csv",
            }
        ],
        "dampingUnits": "per_degree",
        "caMultiplier": 1.5,
        "referenceDiameterM": 0.222,
        "referenceAreaM2": 0.123,
        "sideslipAnglePolicy": "axial_yaw_plane",
        "caAnglePolicy": "pitch_plane_alpha",
        "enableHighMachCorrections": True,
        "highMachConeHalfAngleDeg": 15.0,
        "stabilizationMode": "spin",
        "initialSpinRateRadS": 600.0,
        "spinBodyDiameterM": 0.155,
        "spinMagnusCoefficient": 0.25,
        "spinRollingDampingCoefficient": -0.003,
    }
    draft = {**_COMPLETE_DRAFT, "name": "AeroRoundTrip", "aerodynamics": aero}
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 201, f"POST rejected aerodynamics: {r.text}"
    rid = r.json()["id"]

    g = client.get(f"/api/vehicles/{rid}", headers=_h(tok))
    assert g.status_code == 200
    got = g.json()["draft"]["aerodynamics"]
    assert got["preset"] == "tactical-tail"
    assert got["aeroTableOverrides"] == aero["aeroTableOverrides"]
    assert got["dampingUnits"] == "per_degree"
    assert got["caMultiplier"] == 1.5
    assert got["referenceDiameterM"] == pytest.approx(0.222)
    assert got["referenceAreaM2"] == pytest.approx(0.123)
    assert got["sideslipAnglePolicy"] == "axial_yaw_plane"
    assert got["caAnglePolicy"] == "pitch_plane_alpha"
    assert got["enableHighMachCorrections"] is True
    assert got["highMachConeHalfAngleDeg"] == 15.0
    assert got["stabilizationMode"] == "spin"
    assert got["initialSpinRateRadS"] == 600.0
    assert got["spinBodyDiameterM"] == 0.155
    assert got["spinMagnusCoefficient"] == 0.25
    assert got["spinRollingDampingCoefficient"] == -0.003


# ---------------------------------------------------------------------------
# J-R7.31.12 — `cgAuthored` UI-state metadata round-trip (Rule #14 F10 closure)
# ---------------------------------------------------------------------------
#
# Pre-fix (J-R7.31.7 closure shipped the TS field without a Python mirror):
#   * `Page16Mass.vue::patchAnchor` calls `vehicle.update({ ..., cgAuthored: true })`
#     the first time the operator types a CG number.
#   * `useVehicleStore.ensureCreated` / `flush` POST the entire draft to
#     `/api/vehicles` (or PATCH to `/api/vehicles/{id}/draft`).
#   * Python `VehicleDraft(_AliasModel)` rejected the field via
#     `extra="forbid"` → 422 silently caught in the Vue store, leaving
#     `serverState='error'` with no in-flow user feedback.
#
# Post-fix: the Python model accepts the boolean (no server consumer reads
# it — it is operator intent that lives on the draft envelope so a fresh
# browser session can restore the Page 1.2 auto-scale skip behaviour).
# These tests pin three contracts simultaneously:
#
#   1. POST that includes `cgAuthored: true` succeeds (201).
#   2. GET round-trips the flag back to the wire as `cgAuthored: true`.
#   3. PATCH `cgAuthored: true` on a fresh draft persists.
#   4. PATCH `cgAuthored: false` correctly resets the flag.
#   5. Snake-case input (`cg_authored`) is accepted via `populate_by_name`
#      and emitted as camelCase on the wire (Rule #14 alias contract).
#   6. Bogus values (e.g. a string) still 422 — the field is `bool | None`.
#
# Together these block the pre-fix silent-422 regression and document the
# wire contract for any future TS-side reader/writer.


def test_cg_authored_round_trip_via_post(client: TestClient) -> None:
    """POST with `cgAuthored: true` succeeds and GET echoes it back."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={"name": "CgAuthoredCreate", "cgAuthored": True},
        headers=_h(tok),
    )
    assert r.status_code == 201, (
        f"POST silently rejected `cgAuthored` — Rule #14 F10 regression: {r.text}"
    )
    rid = r.json()["id"]
    assert r.json()["draft"]["cgAuthored"] is True

    g = client.get(f"/api/vehicles/{rid}", headers=_h(tok))
    assert g.status_code == 200
    assert g.json()["draft"]["cgAuthored"] is True


def test_cg_authored_round_trip_via_patch(client: TestClient) -> None:
    """A fresh draft starts with `cgAuthored: None`; PATCH flips it true."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles", json={"name": "CgAuthoredPatch"}, headers=_h(tok)
    ).json()["id"]
    # Fresh draft: flag is absent (None) — matches TS `cgAuthored?: boolean`.
    g0 = client.get(f"/api/vehicles/{rec_id}", headers=_h(tok))
    assert g0.json()["draft"]["cgAuthored"] is None

    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={"cgAuthored": True},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["cgAuthored"] is True


def test_cg_authored_can_be_reset_via_patch(client: TestClient) -> None:
    """PATCH `cgAuthored: false` resets the flag without 422'ing."""
    tok = _login(client, "alice", "passa")
    rec_id = client.post(
        "/api/vehicles",
        json={"name": "CgAuthoredReset", "cgAuthored": True},
        headers=_h(tok),
    ).json()["id"]

    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={"cgAuthored": False},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json()["draft"]["cgAuthored"] is False


def test_cg_authored_accepts_snake_case_alias(client: TestClient) -> None:
    """Rule #14 contract: `populate_by_name` accepts snake_case input
    and emits camelCase on the wire."""
    tok = _login(client, "alice", "passa")
    r = client.post(
        "/api/vehicles",
        json={"name": "CgAuthoredSnake", "cg_authored": True},
        headers=_h(tok),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    # Wire format is always camelCase regardless of input shape.
    assert body["draft"]["cgAuthored"] is True
    assert "cg_authored" not in body["draft"]


def test_cg_authored_rejects_non_boolean(client: TestClient) -> None:
    """The field is `bool | None`; structurally broken values must 422 so
    future TS bugs do not slip semantically-broken values past the wire.

    Pydantic v2 lax-coerces JSON-friendly values (`'yes'`, `'true'`, `0`,
    `1`) into booleans for HTTP compatibility — this matches the TS
    truthy/falsy convention the wizard uses. We pin the rejection of
    genuinely-non-boolean inputs (random strings, non-0/1 integers,
    nested structures) instead.
    """
    tok = _login(client, "alice", "passa")
    for bad in ["random_garbage", 2.5, [True], {"flag": True}]:
        r = client.post(
            "/api/vehicles",
            json={"name": "CgAuthoredBad", "cgAuthored": bad},
            headers=_h(tok),
        )
        assert r.status_code == 422, f"non-bool {bad!r} silently accepted: {r.text}"


def test_cg_authored_post_with_mass_properties_round_trip(
    client: TestClient,
) -> None:
    """Realistic Page 1.6 payload: operator authored CG + flag together.

    Reproduces the founding scenario of the F10 regression — Page 1.6
    `patchAnchor` sets `massProperties` AND `cgAuthored: true` in the
    same `vehicle.update()` call. Pre-fix this entire envelope was 422'd
    at the boundary; post-fix it must round-trip cleanly.
    """
    tok = _login(client, "alice", "passa")
    draft = {
        "name": "Page16RealisticDraft",
        "family": "anti_tank_atgm",
        "missionClass": "single-stage",
        "frame": {
            "length_m": 1.094,
            "diameter_m": 0.13,
            "finenessRatio": 8.4,
            "wallThicknessMm": 2.0,
        },
        "massProperties": {
            "wet": {"mass_kg": 12.0, "cg_x_m": 0.450, "inertia_kgm2": [0.1, 1.0, 1.0]},
            "dry": {"mass_kg": 8.0, "cg_x_m": 0.400, "inertia_kgm2": [0.08, 0.85, 0.85]},
        },
        "cgAuthored": True,
    }
    r = client.post("/api/vehicles", json=draft, headers=_h(tok))
    assert r.status_code == 201, (
        f"Page 1.6 realistic save (F10 founding scenario) regressed: {r.text}"
    )
    body = r.json()["draft"]
    assert body["cgAuthored"] is True
    # Wire shape is camelCase per Rule #14 alias contract — `cg_x_m` →
    # `cgXM` via the shared `_AliasModel` generator in `_aliasing.py`.
    assert body["massProperties"]["wet"]["cgXM"] == 0.450
    assert body["massProperties"]["dry"]["cgXM"] == 0.400
