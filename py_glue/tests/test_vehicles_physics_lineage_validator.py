"""J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22) — backend validator + POST cases.

Locks the 3-arm ``_lineage_invariant`` cross-validator on
``m13_py.server.vehicles.VehicleDraft`` and the four representative
POST/PATCH paths that flow through it. Replaces the pre-plan 2-arm
``source='clone' requires cloneSource`` check.

The 10 validator cases exercise the Pydantic model directly with no
HTTP plumbing (faster + isolates validator from auth + persistence
concerns); the 4 POST cases exercise the same invariant via the
FastAPI app so a future endpoint wrapper that strips/forwards fields
is also covered.

@req J-CLONESOURCE-SEMANTIC-SPLIT (Workstream B)
@req Rule #14 (cross-language schema parity) — physics_lineage SSOT
@req Rule #38 (honesty) — the 3-arm split prevents the §54
     ``cloneSource as physics-origin'' silent-data-leak.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

# Match the env-pinning convention from test_vehicles.py — must happen
# BEFORE importing audit / vehicles / app.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_VEHICLES = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_VEHICLES)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402
from m13_py.server.vehicles import PhysicsLineage, VehicleDraft  # noqa: E402


# ---------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset() -> None:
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


# ---------------------------------------------------------------------
# Validator unit cases (10) — exercise the Pydantic 3-arm directly
# ---------------------------------------------------------------------


# === Arm: library-clone ===


def test_library_clone_arm_accepts_consistent_triple() -> None:
    """Happy path: source='clone', clone_source='Qabthah1', lineage
    kind='library-clone' with matching representative_id."""
    draft = VehicleDraft.model_validate(
        {
            "source": "clone",
            "cloneSource": "Qabthah1",
            "physicsLineage": {
                "kind": "library-clone",
                "representativeId": "Qabthah1",
                "recordedAt": "2026-06-22T10:00:00Z",
            },
        }
    )
    assert draft.physics_lineage.kind == "library-clone"
    assert draft.clone_source == "Qabthah1"


def test_library_clone_arm_rejects_source_new() -> None:
    """kind='library-clone' but source='new' — physics says clone,
    operator-intent says scratch. Contradiction → 422."""
    with pytest.raises(ValidationError) as exc:
        VehicleDraft.model_validate(
            {
                "source": "new",
                "cloneSource": "Qabthah1",
                "physicsLineage": {
                    "kind": "library-clone",
                    "representativeId": "Qabthah1",
                    "recordedAt": "2026-06-22T10:00:00Z",
                },
            }
        )
    assert "library-clone" in str(exc.value)
    assert "source='clone'" in str(exc.value)


def test_library_clone_arm_rejects_missing_clone_source() -> None:
    """kind='library-clone' but clone_source=null — incomplete clone shape."""
    with pytest.raises(ValidationError) as exc:
        VehicleDraft.model_validate(
            {
                "source": "clone",
                "cloneSource": None,
                "physicsLineage": {
                    "kind": "library-clone",
                    "representativeId": "Qabthah1",
                    "recordedAt": "2026-06-22T10:00:00Z",
                },
            }
        )
    assert "library-clone" in str(exc.value)


def test_library_clone_arm_rejects_mismatched_rep_id() -> None:
    """kind='library-clone' with clone_source != representative_id —
    operator clicked Qabthah1 but lineage records Badr3. The split
    cannot survive this drift; the §54 leak would re-open."""
    with pytest.raises(ValidationError) as exc:
        VehicleDraft.model_validate(
            {
                "source": "clone",
                "cloneSource": "Qabthah1",
                "physicsLineage": {
                    "kind": "library-clone",
                    "representativeId": "Badr3",  # MISMATCH
                    "recordedAt": "2026-06-22T10:00:00Z",
                },
            }
        )
    assert "must equal" in str(exc.value)


# === Arm: family-default ===


def test_family_default_arm_accepts_reset_shape() -> None:
    """Happy path: source='new', clone_source=null, lineage records
    which family rep seeded the physics. This is the SHAPE the
    pre-plan ``Reset physics to family defaults`` action produced — now
    correctly tagged."""
    draft = VehicleDraft.model_validate(
        {
            "source": "new",
            "cloneSource": None,
            "physicsLineage": {
                "kind": "family-default",
                "representativeId": "Qabthah1",
                "recordedAt": "2026-06-22T10:00:00Z",
            },
        }
    )
    assert draft.source == "new"
    assert draft.clone_source is None
    assert draft.physics_lineage.kind == "family-default"
    assert draft.physics_lineage.representative_id == "Qabthah1"


def test_family_default_arm_rejects_source_clone() -> None:
    """The pre-plan poisoned shape: source='clone' + clone_source set +
    lineage=family-default. The whole point of the split is to make
    this combination impossible. → 422."""
    with pytest.raises(ValidationError) as exc:
        VehicleDraft.model_validate(
            {
                "source": "clone",
                "cloneSource": "Qabthah1",
                "physicsLineage": {
                    "kind": "family-default",
                    "representativeId": "Qabthah1",
                    "recordedAt": "2026-06-22T10:00:00Z",
                },
            }
        )
    assert "family-default" in str(exc.value)
    assert "source='new'" in str(exc.value)


def test_family_default_arm_rejects_missing_rep_id() -> None:
    """kind='family-default' requires representative_id — the audit
    chain (Workstream D) needs to record WHICH family was reset to."""
    with pytest.raises(ValidationError) as exc:
        PhysicsLineage.model_validate(
            {"kind": "family-default", "representativeId": None, "recordedAt": ""}
        )
    assert "representative_id" in str(exc.value)


# === Arm: scratch ===


def test_scratch_arm_accepts_blank_shape() -> None:
    """Happy path: source='new', clone_source=null, lineage=scratch
    with no rep. This is the freshVehicleDraft() shape."""
    draft = VehicleDraft.model_validate(
        {
            "source": "new",
            "cloneSource": None,
            "physicsLineage": {
                "kind": "scratch",
                "representativeId": None,
                "recordedAt": "",
            },
        }
    )
    assert draft.physics_lineage.kind == "scratch"
    assert draft.physics_lineage.representative_id is None


def test_scratch_arm_rejects_source_clone() -> None:
    """The hole the validator originally had: source='clone' with no
    cloneSource and an EXPLICIT scratch lineage. The legacy backfill
    only fires when lineage is absent AND cloneSource is set, so this
    payload reaches the after-validator unchanged and trips the
    scratch arm."""
    with pytest.raises(ValidationError) as exc:
        VehicleDraft.model_validate(
            {
                "source": "clone",
                "cloneSource": None,
                "physicsLineage": {
                    "kind": "scratch",
                    "representativeId": None,
                    "recordedAt": "",
                },
            }
        )
    assert "scratch" in str(exc.value)


def test_legacy_backfill_promotes_source_clone_plus_cloneSource() -> None:
    """The pre-plan write `{source:'clone', cloneSource:'Qabthah1'}`
    with NO physicsLineage must be rescued by the mode='before'
    backfill into a valid library-clone shape. Without this rescue,
    every legacy test + every persisted SQLite draft would 422 on
    next read."""
    draft = VehicleDraft.model_validate(
        {"source": "clone", "cloneSource": "Qabthah1"}
    )
    assert draft.source == "clone"
    assert draft.clone_source == "Qabthah1"
    assert draft.physics_lineage.kind == "library-clone"
    assert draft.physics_lineage.representative_id == "Qabthah1"


def test_scratch_arm_rejects_orphan_rep_id() -> None:
    """kind='scratch' + representative_id='Qabthah1' — would smuggle a
    catalog reference into a draft that claims to be untouched."""
    with pytest.raises(ValidationError) as exc:
        PhysicsLineage.model_validate(
            {
                "kind": "scratch",
                "representativeId": "Qabthah1",
                "recordedAt": "2026-06-22T10:00:00Z",
            }
        )
    assert "scratch" in str(exc.value)
    assert "representative_id" in str(exc.value)


# ---------------------------------------------------------------------
# POST/PATCH integration cases (4) — exercise via FastAPI
# ---------------------------------------------------------------------


def _create_blank(client: TestClient, tok: str) -> str:
    r = client.post("/api/vehicles", json={"name": "PhysLineageTest"}, headers=_h(tok))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_post_default_draft_has_scratch_lineage(client: TestClient) -> None:
    """Creating a blank vehicle yields physics_lineage.kind='scratch'
    — the default factory engages and the response carries the field."""
    tok = _login(client, "alice", "passa")
    rec_id = _create_blank(client, tok)
    r = client.get(f"/api/vehicles/{rec_id}", headers=_h(tok))
    assert r.status_code == 200, r.text
    draft = r.json()["draft"]
    assert draft["physicsLineage"]["kind"] == "scratch"
    assert draft["physicsLineage"]["representativeId"] is None
    assert draft["source"] == "new"
    assert draft["cloneSource"] is None


def test_patch_can_promote_scratch_to_library_clone(client: TestClient) -> None:
    """The TS frontend's specToDraft path co-writes source='clone',
    cloneSource=<id>, and lineage in one atomic PATCH. Validate the
    full triple round-trips."""
    tok = _login(client, "alice", "passa")
    rec_id = _create_blank(client, tok)
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={
            "source": "clone",
            "cloneSource": "Qabthah1",
            "physicsLineage": {
                "kind": "library-clone",
                "representativeId": "Qabthah1",
                "recordedAt": "2026-06-22T10:00:00Z",
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    draft = r.json()["draft"]
    assert draft["source"] == "clone"
    assert draft["cloneSource"] == "Qabthah1"
    assert draft["physicsLineage"]["kind"] == "library-clone"
    assert draft["physicsLineage"]["representativeId"] == "Qabthah1"


def test_patch_can_promote_scratch_to_family_default(client: TestClient) -> None:
    """Legacy family-default records keep source='new', cloneSource=null,
    and lineage→family-default with the representative id."""
    tok = _login(client, "alice", "passa")
    rec_id = _create_blank(client, tok)
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={
            "source": "new",
            "cloneSource": None,
            "physicsLineage": {
                "kind": "family-default",
                "representativeId": "Qabthah1",
                "recordedAt": "2026-06-22T10:00:00Z",
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    draft = r.json()["draft"]
    assert draft["source"] == "new"
    assert draft["cloneSource"] is None
    assert draft["physicsLineage"]["kind"] == "family-default"
    assert draft["physicsLineage"]["representativeId"] == "Qabthah1"


def test_patch_rejects_poisoned_shape_via_http(client: TestClient) -> None:
    """The §54 leak shape, attempted via HTTP: source='clone',
    cloneSource set, BUT lineage=family-default. Server must 422 — this
    is the exact write the pre-plan IdentityFamilyPicker emitted."""
    tok = _login(client, "alice", "passa")
    rec_id = _create_blank(client, tok)
    r = client.patch(
        f"/api/vehicles/{rec_id}/draft",
        json={
            "source": "clone",
            "cloneSource": "Qabthah1",
            "physicsLineage": {
                "kind": "family-default",
                "representativeId": "Qabthah1",
                "recordedAt": "2026-06-22T10:00:00Z",
            },
        },
        headers=_h(tok),
    )
    assert r.status_code == 422, r.text
    assert "family-default" in str(r.json()["detail"]).lower()
