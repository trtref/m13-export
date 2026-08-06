# SPDX-License-Identifier: Apache-2.0
"""J-R7.RULE82.WIDER-SWEEP — Rule #82 (Completion-Ratio Transparency) for
the Stage-1 Vehicle wizard sign flow.

Mirrors ``test_missions_completion_ratio.py`` (Rule #23 — shared contract)
for the vehicle surface. The Rule #82 contract pinned here:

  * ``VehicleDraft.visited_pages`` validates against ``VEHICLE_AUTHORING_PAGES``
    (rejects unknown slugs — Rule #14) and returns a sorted-uniq projection
    (Rule #20 determinism).
  * ``_build_completion_ratio`` projects visited / total / skipped + a 0..1
    ratio over the live ``VEHICLE_AUTHORING_PAGES`` constant.
  * ``_build_sign_manifest`` folds the projection in + bumps
    ``manifest_version`` 1 → 2 when present.
  * ``sign_vehicle`` refuses (422 + Rule #82 envelope) a partial sign unless
    the caller passes ``acknowledgePartial=true``.
  * the signed manifest hash binds ``completion_ratio`` (tamper ⇒ hash moves).

@req SR-DSN-COMPLETION-RATIO-TRANSPARENCY-001 Rule #82 Rule #14 Rule #20
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

os.environ.setdefault(
    "JIHAD_SIGNING_KEY_B64",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
_JIHAD_USERS_FOR_VEHICLES = (
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer"
)
os.environ.setdefault("JIHAD_USERS", _JIHAD_USERS_FOR_VEHICLES)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import audit, auth, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures (mirrors test_vehicles.py::_reset)
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _reset() -> None:
    os.environ["JIHAD_USERS"] = _JIHAD_USERS_FOR_VEHICLES
    audit._reset_for_tests()
    audit._load_signing_key(force=True)
    vehicles._reset_for_tests()
    auth._USERS, auth._ROLES = auth._seed_users()
    yield
    vehicles._reset_for_tests()


@pytest.fixture()
def client() -> TestClient:
    return TestClient(create_app())


def _login(client: TestClient, user: str = "alice", password: str = "passa") -> str:
    r = client.post("/api/auth/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _complete_scratch_draft(name: str = "CompletionDraft") -> dict:
    """Minimal valid (5-item completeness) scratch draft — signs without a
    catalog (scratch lineage ⇒ snapshot=None)."""
    return {
        "name": name,
        "family": "single_stage_tactical",
        "source": "new",
        "cloneSource": None,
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
            },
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
        "aerodynamics": {"preset": "tactical-tail"},
        "thermal": {},
    }


ALL_PAGES = sorted(vehicles.VEHICLE_AUTHORING_PAGES)


# ---------------------------------------------------------------------------
# 1. The canonical authoring-page set (Rule #14 parity anchor)
# ---------------------------------------------------------------------------
def test_authoring_pages_is_the_expected_seven_slugs() -> None:
    # Must equal web/src/types/vehicle.ts::VEHICLE_AUTHORING_PAGE_SLUGS.
    assert vehicles.VEHICLE_AUTHORING_PAGES == frozenset(
        {"entry", "mission-class", "frame", "stages", "mass", "aerodynamics", "thermal"}
    )


# ---------------------------------------------------------------------------
# 2. visited_pages validator — slug taxonomy + sorted-uniq projection
# ---------------------------------------------------------------------------
def test_visited_pages_rejects_unknown_slug() -> None:
    payload = _complete_scratch_draft()
    payload["visitedPages"] = ["frame", "not-a-real-page"]
    with pytest.raises(Exception) as exc:
        vehicles.VehicleDraft.model_validate(payload)
    assert "VEHICLE_AUTHORING_PAGES" in str(exc.value)


def test_visited_pages_normalised_sorted_uniq() -> None:
    payload = _complete_scratch_draft()
    payload["visitedPages"] = ["thermal", "frame", "frame", "entry"]
    draft = vehicles.VehicleDraft.model_validate(payload)
    assert draft.visited_pages == ["entry", "frame", "thermal"]


# ---------------------------------------------------------------------------
# 3. _build_completion_ratio projection
# ---------------------------------------------------------------------------
def test_completion_ratio_full() -> None:
    payload = _complete_scratch_draft()
    payload["visitedPages"] = list(ALL_PAGES)
    draft = vehicles.VehicleDraft.model_validate(payload)
    cr = vehicles._build_completion_ratio(draft)
    assert cr.visited_pages == ALL_PAGES
    assert cr.skipped_pages == []
    assert cr.total_pages == len(ALL_PAGES)
    assert cr.ratio == 1.0


def test_completion_ratio_partial() -> None:
    payload = _complete_scratch_draft()
    payload["visitedPages"] = ["entry", "frame", "stages"]
    draft = vehicles.VehicleDraft.model_validate(payload)
    cr = vehicles._build_completion_ratio(draft)
    assert cr.visited_pages == ["entry", "frame", "stages"]
    assert cr.skipped_pages == ["aerodynamics", "mass", "mission-class", "thermal"]
    assert cr.total_pages == 7
    assert cr.ratio == pytest.approx(3 / 7)


# ---------------------------------------------------------------------------
# 4. _build_sign_manifest folds the projection + bumps manifest_version
# ---------------------------------------------------------------------------
def test_manifest_version_bumps_to_two_with_completion_ratio() -> None:
    draft = vehicles.VehicleDraft.model_validate(_complete_scratch_draft())
    cr = vehicles._build_completion_ratio(draft)
    manifest = vehicles._build_sign_manifest(draft, completion_ratio=cr)
    assert manifest.manifest_version == 2
    assert manifest.completion_ratio is not None
    assert manifest.completion_ratio.total_pages == 7


def test_manifest_legacy_path_stays_version_one() -> None:
    draft = vehicles.VehicleDraft.model_validate(_complete_scratch_draft())
    manifest = vehicles._build_sign_manifest(draft)  # no completion_ratio
    assert manifest.manifest_version == 1
    assert manifest.completion_ratio is None


# ---------------------------------------------------------------------------
# 5. The signed-hash binds completion_ratio (tamper ⇒ hash moves)
# ---------------------------------------------------------------------------
def test_manifest_hash_binds_completion_ratio() -> None:
    draft = vehicles.VehicleDraft.model_validate(_complete_scratch_draft())
    full = vehicles._build_completion_ratio(
        vehicles.VehicleDraft.model_validate(
            {**_complete_scratch_draft(), "visitedPages": list(ALL_PAGES)}
        )
    )
    partial = vehicles._build_completion_ratio(
        vehicles.VehicleDraft.model_validate(
            {**_complete_scratch_draft(), "visitedPages": ["entry"]}
        )
    )
    h_full = vehicles._manifest_hash(
        vehicles._build_sign_manifest(draft, completion_ratio=full)
    )
    h_partial = vehicles._manifest_hash(
        vehicles._build_sign_manifest(draft, completion_ratio=partial)
    )
    assert h_full != h_partial


# ---------------------------------------------------------------------------
# 6. Endpoint — partial sign refused, then accepted with acknowledgePartial
# ---------------------------------------------------------------------------
def _create(client: TestClient, tok: str, visited: list[str] | None = None) -> str:
    payload = _complete_scratch_draft()
    if visited is not None:
        payload["visitedPages"] = visited
    r = client.post("/api/vehicles", json=payload, headers=_h(tok))
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    # The browser list is never authority. Record each actual route-open via
    # the dedicated durable evidence endpoint.
    for page in visited or []:
        visit = client.post(
            f"/api/vehicles/{vid}/visits/{page}", headers=_h(tok)
        )
        assert visit.status_code == 200, visit.text
    return vid


def test_sign_blocks_partial_without_acknowledgement(client: TestClient) -> None:
    tok = _login(client)
    vid = _create(client, tok, visited=["entry", "frame"])
    r = client.post(f"/api/vehicles/{vid}/sign", json={"summary": "x"}, headers=_h(tok))
    assert r.status_code == 422, r.text
    detail = r.json()["detail"]
    assert detail["rule"] == "Rule #82 — Completion-Ratio Transparency"
    assert detail["ratio"] < 1.0
    assert "mass" in detail["skipped_pages"]


def test_sign_allows_partial_with_acknowledgement(client: TestClient) -> None:
    tok = _login(client)
    vid = _create(client, tok, visited=["entry", "frame"])
    r = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "partial ok", "acknowledgePartial": True},
        headers=_h(tok),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["signedAt"] is not None
    manifest = body["signedManifest"]
    assert manifest["manifestVersion"] == 2
    assert manifest["completionRatio"]["ratio"] < 1.0


def test_sign_full_coverage_succeeds(client: TestClient) -> None:
    tok = _login(client)
    vid = _create(client, tok, visited=list(ALL_PAGES))
    r = client.post(
        f"/api/vehicles/{vid}/sign", json={"summary": "complete"}, headers=_h(tok)
    )
    assert r.status_code == 200, r.text
    manifest = r.json()["signedManifest"]
    assert manifest["manifestVersion"] == 2
    cr = manifest["completionRatio"]
    assert cr["ratio"] == 1.0
    assert cr["skippedPages"] == []
    assert sorted(cr["visitedPages"]) == ALL_PAGES


# ---------------------------------------------------------------------------
# 7. Browser-authored visitedPages is rejected; only the dedicated server
#    evidence endpoint can change completion coverage.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("field", ["visitedPages", "visited_pages"])
def test_visited_pages_rejected_on_generic_patch(
    client: TestClient, field: str
) -> None:
    tok = _login(client)
    vid = _create(client, tok)
    r = client.patch(
        f"/api/vehicles/{vid}/draft",
        json={field: ["entry", "mission-class"]},
        headers=_h(tok),
    )
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["rule"] == "Rule #82 — Completion-Ratio Transparency"


def test_visit_endpoint_is_idempotent_and_server_owned(client: TestClient) -> None:
    tok = _login(client)
    payload = {**_complete_scratch_draft(), "visitedPages": list(ALL_PAGES)}
    created = client.post("/api/vehicles", json=payload, headers=_h(tok))
    assert created.status_code == 201, created.text
    vid = created.json()["id"]
    # A create payload cannot fabricate prior visits.
    assert created.json()["draft"]["visitedPages"] == []

    first = client.post(f"/api/vehicles/{vid}/visits/frame", headers=_h(tok))
    second = client.post(f"/api/vehicles/{vid}/visits/frame", headers=_h(tok))
    assert first.status_code == second.status_code == 200
    assert first.json()["vehicleId"] == vid
    assert first.json()["visitedPages"] == ["frame"]
    assert second.json()["visitedPages"] == ["frame"]
    assert second.json()["visitedAt"] == first.json()["visitedAt"]


def test_visit_evidence_survives_restart_and_drives_sign_manifest(
    client: TestClient,
) -> None:
    tok = _login(client)
    vid = _create(client, tok, visited=["entry", "frame"])
    vehicles._simulate_restart_for_tests()

    loaded = client.get(f"/api/vehicles/{vid}", headers=_h(tok))
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["draft"]["visitedPages"] == ["entry", "frame"]
    signed = client.post(
        f"/api/vehicles/{vid}/sign",
        json={"summary": "partial", "acknowledgePartial": True},
        headers=_h(tok),
    )
    assert signed.status_code == 200, signed.text
    assert signed.json()["signedManifest"]["completionRatio"]["visitedPages"] == [
        "entry",
        "frame",
    ]


def test_signed_vehicle_rejects_new_visit_evidence(client: TestClient) -> None:
    tok = _login(client)
    vid = _create(client, tok, visited=list(ALL_PAGES))
    signed = client.post(
        f"/api/vehicles/{vid}/sign", json={"summary": "done"}, headers=_h(tok)
    )
    assert signed.status_code == 200, signed.text
    r = client.post(f"/api/vehicles/{vid}/visits/frame", headers=_h(tok))
    assert r.status_code == 409
    assert r.json()["detail"]["rule"] == "Rule #82 — Completion-Ratio Transparency"
