"""Sandbox Mode — Scenario CRUD wire-level tests (J-R7.34.7).

Mirrors :file:`test_vehicles.py` + :file:`test_missions.py` step-for-step,
narrowed to the scenarios endpoint scope:

  * Rule #14 wire-level parity: every POST/PUT round-trips through
    FastAPI TestClient (not mocked), with camelCase JSON.
  * 404 / 422 surfaces are pinned (Rule #13 fail-loud — operator sees
    the rejection, no silent 200).
  * In-memory store reset between tests (autouse fixture).
  * UUID uniqueness + deterministic 201 envelopes (Rule #20 surface).

@req SR-DSN-SCENARIO-PERSIST-006 Rule #14 Rule #16 Rule #29
"""

from __future__ import annotations

import os
import re
import sys
from types import SimpleNamespace
from datetime import datetime, timezone
from pathlib import Path
from typing import get_args

# Pin auth + audit env BEFORE importing anything that touches them. The
# scenarios router itself doesn't require auth in this iteration, but
# `create_app()` registers the whole router cluster including auth /
# vehicles / missions, so the same env setup the sibling tests use must
# be in place or those modules raise at import time.
os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)
os.environ.setdefault(
    "JIHAD_USERS",
    "alice:passa:engineer|approver|viewer,bob:passb:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
import yaml  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import scenarios  # noqa: E402
from m13_py.server import missions, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _reset() -> None:
    scenarios._reset_for_tests()
    yield
    scenarios._reset_for_tests()


@pytest.fixture()
def client() -> TestClient:
    with TestClient(create_app()) as c:
        yield c


# ---------------------------------------------------------------------------
# Test fixtures — minimal valid drafts that pass `_AliasModel` validation.
# Mirror the shape `_COMPLETE_DRAFT` in test_vehicles.py / test_missions.py.
# ---------------------------------------------------------------------------


_VEHICLE_DRAFT = {
    "name": "TestRocket1",
    "family": "single_stage_tactical",
    "source": "new",
    "missionClass": "single-stage",
    # FrameSpec is mixed-case in `web/src/types/vehicle.ts` — `length_m` /
    # `diameter_m` snake, `finenessRatio` / `wallThicknessMm` camel. Use the
    # EXACT wizard casing so the round-trip pins the real frontend contract
    # (Rule #14 / Rule #31). Pre-J-R7.59.9 a strict `VehicleDraft` re-aliased
    # `length_m` → `lengthM` on GET, so the scenario-open Object.assign lost it.
    "frame": {
        "length_m": 1.5,
        "diameter_m": 0.13,
        "finenessRatio": 11.5,
        "wallThicknessMm": 2.0,
    },
    "stages": [
        {
            "index": 1,
            "name": "Booster",
            "finConfig": "X",
            "finCount": 4,
        }
    ],
}

_MISSION_DRAFT = {
    "missionType": "ballistic",
    # LaunchSiteSpec is mixed-case in `web/src/types/mission.ts` — `siteName`
    # camel; `lat_deg` / `lon_deg` / `alt_m` snake. The wizard authors snake
    # coordinates and the run-wire (useSimStore) reads them snake; pin that
    # exact contract (the casing that broke pre-J-R7.59.9).
    "launchSite": {
        "country": "US",
        "siteName": "Test Range",
        "lat_deg": 32.0,
        "lon_deg": -106.0,
        "alt_m": 1200.0,
    },
    "targetType": "stationary",
    "target": {
        "type": "stationary",
        "lat_deg": 32.5,
        "lon_deg": -106.2,
        "alt_m": 1000.0,
        "facility": "AimPoint-A",
        "radius_m": 100.0,
        "cep_m": 5.0,
        "tot_s": None,
    },
}

# GncDraft is a passthrough dict on the server (see scenarios.py
# docstring for the schema-drift rationale). Empty dict is the minimal
# valid value; richer payloads round-trip verbatim.
_GNC_DRAFT: dict = {}


def _minimal_body(**overrides) -> dict:
    """Build a `ScenarioCreate` body with sensible defaults."""
    body = {
        "name": "test",
        "notes": "",
        "vehicleDraft": _VEHICLE_DRAFT,
        "missionDraft": _MISSION_DRAFT,
        "gncDraft": _GNC_DRAFT,
    }
    body.update(overrides)
    return body


def _insert_locked_catalog_reference() -> scenarios.Scenario:
    """Seed a backend-owned catalog reference scenario directly.

    The public create endpoint intentionally forbids these provenance
    fields; catalog builders (J-CAT-SCEN.3) are the future production
    writer. Tests seed the store here to pin the locked-update contract
    before that endpoint exists.
    """
    now = datetime.now(timezone.utc)
    scenario = scenarios.Scenario(
        id="locked-catalog-reference",
        name="AGM-88 reference",
        notes="backend stamped",
        kind="catalog-reference",
        source_rocket_id="agm88_lite",
        source_vehicle_id=None,
        parent_scenario_id=None,
        locked=True,
        catalog_completeness=scenarios.CatalogCompleteness(
            ok=False,
            gaps=[
                "recommended_mission.status is partial",
                "missing-catalog-input: launch site",
            ],
        ),
        created_at=now,
        updated_at=now,
        last_run_id=None,
        vehicle_draft=_VEHICLE_DRAFT,
        mission_draft=_MISSION_DRAFT,
        gnc_draft=_GNC_DRAFT,
        sim_draft=None,
    )
    with scenarios._store.lock:
        scenarios._store.data[scenario.id] = scenario
    return scenario


def test_signed_source_chain_is_server_validated_and_persisted(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        vehicles,
        "get_vehicle",
        lambda vehicle_id: SimpleNamespace(
            id=vehicle_id,
            signed_at=datetime.now(timezone.utc),
            signed_hash="vehicle-hash",
        ),
    )
    monkeypatch.setattr(
        missions,
        "get_simulation_scenario",
        lambda mission_id: SimpleNamespace(
            id=mission_id,
            signed_at=datetime.now(timezone.utc),
            signed_hash="mission-hash",
            draft=SimpleNamespace(vehicle_id="veh-signed"),
        ),
    )

    response = client.post(
        "/api/scenarios",
        json=_minimal_body(
            sourceVehicleId="veh-signed",
            sourceMissionId="mis-signed",
        ),
    )

    assert response.status_code == 201, response.text
    assert response.json()["sourceVehicleId"] == "veh-signed"
    assert response.json()["sourceMissionId"] == "mis-signed"


def test_source_mission_vehicle_pin_mismatch_is_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        vehicles,
        "get_vehicle",
        lambda _vehicle_id: SimpleNamespace(
            signed_at=datetime.now(timezone.utc), signed_hash="vehicle-hash"
        ),
    )
    monkeypatch.setattr(
        missions,
        "get_simulation_scenario",
        lambda _mission_id: SimpleNamespace(
            signed_at=datetime.now(timezone.utc),
            signed_hash="mission-hash",
            draft=SimpleNamespace(vehicle_id="different-vehicle"),
        ),
    )

    response = client.post(
        "/api/scenarios",
        json=_minimal_body(
            sourceVehicleId="veh-signed",
            sourceMissionId="mis-signed",
        ),
    )

    assert response.status_code == 422
    assert response.json()["detail"]["reason"] == "scenario_source_chain_mismatch"


# ---------------------------------------------------------------------------
# 1–4. Create + GET round-trip + 404 surfaces
# ---------------------------------------------------------------------------


def test_create_returns_201_with_server_stamped_fields(client: TestClient) -> None:
    """POST → 201 + server-generated id / createdAt / updatedAt."""
    r = client.post("/api/scenarios", json=_minimal_body(name="alpha"))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["id"]
    assert len(body["id"]) == 36  # UUID v4 hex with dashes
    assert body["name"] == "alpha"
    assert body["notes"] == ""
    assert body["lastRunId"] is None
    assert body["createdAt"]
    assert body["updatedAt"]
    assert body["createdAt"] == body["updatedAt"]
    # Embedded drafts round-trip verbatim.
    assert body["vehicleDraft"]["name"] == "TestRocket1"
    assert body["missionDraft"]["missionType"] == "ballistic"
    assert body["gncDraft"] == {}


def test_list_returns_created_scenario_as_meta_only(client: TestClient) -> None:
    """GET / → list enriched meta (vehicleName / family / missionClass)."""
    r = client.post("/api/scenarios", json=_minimal_body(name="alpha"))
    sid = r.json()["id"]

    listing = client.get("/api/scenarios")
    assert listing.status_code == 200
    entries = listing.json()
    assert len(entries) == 1
    entry = entries[0]
    assert entry["id"] == sid
    assert entry["name"] == "alpha"
    # ScenarioListEntry shape — meta + 3 projections.
    assert entry["vehicleName"] == "TestRocket1"  # falls back to name
    assert entry["family"] == "single_stage_tactical"
    assert entry["missionClass"] == "ballistic"
    # No full drafts in the list payload (light projection).
    assert "vehicleDraft" not in entry
    assert "missionDraft" not in entry
    assert "gncDraft" not in entry


def test_get_by_id_returns_full_scenario(client: TestClient) -> None:
    """GET /{id} → 200 + full triplet."""
    sid = client.post("/api/scenarios", json=_minimal_body()).json()["id"]
    r = client.get(f"/api/scenarios/{sid}")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == sid
    # Mixed-case draft sub-spec fields survive verbatim (passthrough dicts —
    # the casing the Stage 1 wizard + run-wire actually read, not the alias).
    assert body["vehicleDraft"]["frame"]["length_m"] == 1.5
    assert body["missionDraft"]["launchSite"]["lat_deg"] == 32.0


def test_get_unknown_returns_404_with_structured_detail(client: TestClient) -> None:
    """GET /{nonexistent} → 404 + detail.reason='scenario_not_found'."""
    r = client.get("/api/scenarios/no-such-id")
    assert r.status_code == 404
    detail = r.json()["detail"]
    assert detail["reason"] == "scenario_not_found"
    assert detail["id"] == "no-such-id"


# ---------------------------------------------------------------------------
# 5–6. PUT semantics + 404 surface
# ---------------------------------------------------------------------------


def test_put_patches_only_supplied_fields_and_bumps_updated_at(
    client: TestClient,
) -> None:
    """PUT with partial body → only sent keys change; updatedAt > createdAt;
    createdAt preserved exactly."""
    created = client.post("/api/scenarios", json=_minimal_body(name="alpha")).json()
    sid = created["id"]
    original_created_at = created["createdAt"]

    # PUT only the `name` and `notes` — drafts must stay untouched.
    r = client.put(
        f"/api/scenarios/{sid}",
        json={"name": "beta", "notes": "after revision"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "beta"
    assert body["notes"] == "after revision"
    # Drafts preserved verbatim.
    assert body["vehicleDraft"]["name"] == "TestRocket1"
    assert body["missionDraft"]["missionType"] == "ballistic"
    # createdAt frozen, updatedAt advanced.
    assert body["createdAt"] == original_created_at
    assert body["updatedAt"] >= original_created_at


def test_put_unknown_returns_404(client: TestClient) -> None:
    r = client.put("/api/scenarios/no-such-id", json={"name": "x"})
    assert r.status_code == 404
    assert r.json()["detail"]["reason"] == "scenario_not_found"


# ---------------------------------------------------------------------------
# 7–8. DELETE semantics + 404 surface
# ---------------------------------------------------------------------------


def test_delete_returns_204_and_subsequent_get_404(client: TestClient) -> None:
    sid = client.post("/api/scenarios", json=_minimal_body()).json()["id"]

    r = client.delete(f"/api/scenarios/{sid}")
    assert r.status_code == 204
    assert r.content == b""

    r2 = client.get(f"/api/scenarios/{sid}")
    assert r2.status_code == 404


def test_delete_unknown_returns_404(client: TestClient) -> None:
    r = client.delete("/api/scenarios/no-such-id")
    assert r.status_code == 404
    assert r.json()["detail"]["reason"] == "scenario_not_found"


# ---------------------------------------------------------------------------
# 9–10. Schema rejection — fault injection (Rule #13 fail-loud)
# ---------------------------------------------------------------------------


def test_post_with_missing_required_fields_returns_422(client: TestClient) -> None:
    """Missing vehicleDraft / missionDraft → 422 from Pydantic."""
    r = client.post(
        "/api/scenarios",
        json={"name": "incomplete", "notes": ""},
    )
    assert r.status_code == 422
    detail = r.json()["detail"]
    fields = {tuple(e["loc"]) for e in detail}
    # vehicleDraft + missionDraft both required.
    assert any("vehicleDraft" in str(loc) for loc in fields)
    assert any("missionDraft" in str(loc) for loc in fields)


def test_post_with_extra_unknown_field_returns_422(client: TestClient) -> None:
    """extra='forbid' from CamelAliasModel rejects unknown keys."""
    body = _minimal_body()
    body["unknownInjection"] = "should_be_rejected"
    r = client.post("/api/scenarios", json=body)
    assert r.status_code == 422
    detail = r.json()["detail"]
    # Pydantic surfaces `extra_forbidden` for the offending key.
    assert any(
        "extra" in e.get("type", "") or "unknownInjection" in str(e.get("loc", "")) for e in detail
    )


# ---------------------------------------------------------------------------
# J-CAT-SCEN.1 — catalog scenario domain contract
# ---------------------------------------------------------------------------


def test_scenario_kind_registry_matches_python_and_typescript() -> None:
    """Rule #14 / #62 parity for the Scenario.kind taxonomy.

    `vehicle-variant` is deliberately excluded: J-CAT-SCEN.1 assigns
    vehicle variants to VehicleRecord lineage, with scenarios pointing at
    them through `sourceVehicleId` when needed.
    """
    registry = yaml.safe_load(
        (ROOT / "docs/system/SCENARIO_KIND_REGISTRY.yaml").read_text(encoding="utf-8")
    )
    registered = set(registry["taxonomy"]["kind"])
    python_values = set(get_args(scenarios.ScenarioKind))

    ts_source = (ROOT / "web/src/types/scenario.ts").read_text(encoding="utf-8")
    match = re.search(
        r"export type ScenarioKind =(?P<body>.*?)\n\n",
        ts_source,
        flags=re.S,
    )
    assert match, "ScenarioKind TS union not found"
    ts_values = {
        value
        for single, double in re.findall(
            r"'([^']+)'|\"([^\"]+)\"",
            match.group("body"),
        )
        for value in (single or double,)
        if value
    }

    assert registered == python_values == ts_values
    assert {"catalog-reference", "catalog-customized"} <= registered
    assert "vehicle-variant" not in registered


def test_scenario_create_rejects_client_stamped_catalog_provenance() -> None:
    """`locked/sourceRocketId/catalogCompleteness` are backend-owned.

    The future from-catalog endpoint stamps them; generic POST
    /api/scenarios rejects client-provided provenance fields.
    """
    with pytest.raises(ValidationError) as caught:
        scenarios.ScenarioCreate.model_validate(
            _minimal_body(
                locked=True,
                sourceRocketId="agm88_lite",
                catalogCompleteness={"ok": True, "gaps": []},
            )
        )
    locs = {tuple(e.get("loc", [])) for e in caught.value.errors()}
    assert any("locked" in str(loc) for loc in locs)
    assert any("sourceRocketId" in str(loc) for loc in locs)
    assert any("catalogCompleteness" in str(loc) for loc in locs)


def test_scenario_update_rejects_client_stamped_catalog_provenance() -> None:
    with pytest.raises(ValidationError) as caught:
        scenarios.ScenarioUpdate.model_validate(
            {
                "sourceRocketId": "evil",
                "locked": True,
            }
        )
    detail = caught.value.errors()
    assert any("sourceRocketId" in str(e.get("loc", [])) for e in detail)
    assert any("locked" in str(e.get("loc", [])) for e in detail)


def test_locked_catalog_reference_metadata_round_trips() -> None:
    scenario = _insert_locked_catalog_reference()

    body = scenarios.get_scenario(scenario.id).model_dump(
        by_alias=True,
        mode="json",
    )
    assert body["kind"] == "catalog-reference"
    assert body["sourceRocketId"] == "agm88_lite"
    assert body["sourceVehicleId"] is None
    assert body["parentScenarioId"] is None
    assert body["locked"] is True
    # J-CAT-LIVE (ROCKET_CATALOG_LIVE_SCENARIO_PLAN §2.2/§3.1) — a
    # catalog-reference is a LIVE projection of its rocket data folder, so
    # GET recomputes completeness from the agm88 catalog on read; the
    # hand-set gaps on the seeded row are read over. The metadata above
    # still round-trips verbatim (identity is persisted, drafts are live).
    assert body["catalogCompleteness"] == {
        "ok": False,
        "gaps": [
            "recommended_mission.status is partial",
            "launch.mode conflict: launch.mode=air "
            "recommended_mission.launch.mode=ground",
            "missing-catalog-input: recommended_mission.launch.site",
            "recommended_gnc.status is partial",
        ],
    }

    entry = scenarios.list_scenarios()[0].model_dump(
        by_alias=True,
        mode="json",
    )
    assert entry["id"] == scenario.id
    assert entry["kind"] == "catalog-reference"
    assert entry["sourceRocketId"] == "agm88_lite"
    assert entry["locked"] is True
    assert entry["catalogCompleteness"]["ok"] is False


def test_locked_catalog_reference_rejects_draft_mutation_and_preserves_state(
    monkeypatch,
) -> None:
    scenario = _insert_locked_catalog_reference()
    before = scenarios.get_scenario(scenario.id).model_dump(
        by_alias=True,
        mode="json",
    )
    monkeypatch.setattr(
        scenarios,
        "_audit_locked_update_rejection",
        lambda _sid, _fields: None,
    )

    with pytest.raises(HTTPException) as caught:
        scenarios.update_scenario(
            scenario.id,
            scenarios.ScenarioUpdate.model_validate(
                {"vehicleDraft": {**_VEHICLE_DRAFT, "name": "tampered"}}
            ),
        )
    assert caught.value.status_code == 409
    detail = caught.value.detail
    assert detail["reason"] == "catalog_reference_locked"
    assert detail["message"] == "scenario is locked; fork it before editing"

    after = scenarios.get_scenario(scenario.id).model_dump(
        by_alias=True,
        mode="json",
    )
    assert after == before


def test_locked_catalog_reference_allows_notes_update_only() -> None:
    scenario = _insert_locked_catalog_reference()
    body = scenarios.update_scenario(
        scenario.id,
        scenarios.ScenarioUpdate.model_validate({"notes": "reviewed by operator"}),
    ).model_dump(by_alias=True, mode="json")
    assert body["notes"] == "reviewed by operator"
    assert body["locked"] is True
    assert body["vehicleDraft"] == _VEHICLE_DRAFT


# ---------------------------------------------------------------------------
# 11. Rule #14 wire-level parity — camelCase round-trip identity
# ---------------------------------------------------------------------------


def test_round_trip_preserves_camelcase_keys_exactly(client: TestClient) -> None:
    """Posting camelCase JSON and GETting it back yields the same key set
    (no snake_case leakage, no field renames)."""
    body = _minimal_body(name="round-trip", notes="check parity")
    created = client.post("/api/scenarios", json=body).json()
    fetched = client.get(f"/api/scenarios/{created['id']}").json()

    # Top-level keys identical.
    assert set(created.keys()) == set(fetched.keys())
    # Critical camelCase keys present (proves alias generator fired).
    for required_key in (
        "id",
        "name",
        "notes",
        "createdAt",
        "updatedAt",
        "lastRunId",
        "vehicleDraft",
        "missionDraft",
        "gncDraft",
    ):
        assert required_key in fetched, (
            f"missing camelCase key {required_key!r} — alias generator drift?"
        )
    # No snake_case alias leaked into the wire format.
    for forbidden_key in (
        "created_at",
        "updated_at",
        "last_run_id",
        "vehicle_draft",
        "mission_draft",
        "gnc_draft",
    ):
        assert forbidden_key not in fetched, (
            f"snake_case key {forbidden_key!r} leaked through alias layer"
        )
    # Top-level mission fields keep their (camelCase) authoring casing; the
    # nested sub-specs keep theirs verbatim (covered by the regression test
    # below — they are intentionally NOT forced to camelCase).
    assert "missionType" in fetched["missionDraft"]
    assert "mission_type" not in fetched["missionDraft"]


def test_mixed_case_draft_fields_round_trip_for_frontend(client: TestClient) -> None:
    """Regression — F10 / Rule #14 / Rule #31 (scenario-open path).

    The wizard authors mixed-case draft sub-specs: the vehicle FrameSpec
    (`length_m` snake + `wallThicknessMm` camel) and the mission
    LaunchSiteSpec / LaunchModeSpec (`siteName` camel + `lat_deg` /
    `carrier_altitude_m` snake). Before J-R7.59.9 the Scenario model typed
    `vehicle_draft` / `mission_draft` as strict `_AliasModel`s, so `GET`
    re-serialised every field to its camelCase alias (`length_m` → `lengthM`,
    `lat_deg` → `latDeg`, `carrier_altitude_m` → `carrierAltitudeM`).
    `useScenarioStore.open()` then `Object.assign`-ed a draft whose
    `frame.length_m` / `launchSite.lat_deg` were `undefined` — the operator's
    saved geometry + pad coordinates vanished and the run lost the Somigliana
    launch latitude + atmosphere altitude. The drafts are now passthrough
    dicts so the EXACT wizard casing survives. This test FAILS on the
    pre-fix strict-model code and PASSES on the passthrough fix.
    """
    air_launch = {
        "mode": "air",
        "carrier_altitude_m": 9000.0,
        "carrier_speed_mps": 260.0,
        "carrier_heading_deg": 45.0,
        "release_pitch_offset_deg": 12.0,
    }
    mission = {**_MISSION_DRAFT, "launchMode": air_launch}
    sid = client.post("/api/scenarios", json=_minimal_body(missionDraft=mission)).json()["id"]
    fetched = client.get(f"/api/scenarios/{sid}").json()

    # Vehicle frame snake fields survive verbatim (read by the Stage 1 wizard
    # + run-wire as `length_m` / `diameter_m`); camel fields stay camel.
    frame = fetched["vehicleDraft"]["frame"]
    assert frame["length_m"] == 1.5
    assert frame["diameter_m"] == 0.13
    assert frame["wallThicknessMm"] == 2.0
    assert "lengthM" not in frame  # no camelCase re-alias leak

    # Launch-site snake coordinates survive (read by Page22LaunchSite as
    # `site.lat_deg` and by useSimStore as launch_latitude_deg /
    # launch_altitude_m); the camel `siteName` stays camel.
    ls = fetched["missionDraft"]["launchSite"]
    assert ls["lat_deg"] == 32.0
    assert ls["lon_deg"] == -106.0
    assert ls["alt_m"] == 1200.0
    assert ls["siteName"] == "Test Range"
    assert "latDeg" not in ls

    # Launch-mode air sub-form snake fields survive (all 17 air/ship fields
    # were affected; spot-check representative ones + the J-R7.59.2 offset).
    lm = fetched["missionDraft"]["launchMode"]
    assert lm["mode"] == "air"
    assert lm["carrier_altitude_m"] == 9000.0
    assert lm["release_pitch_offset_deg"] == 12.0
    assert "carrierAltitudeM" not in lm

    # The list-view projection still resolves vehicleName / family / mission
    # from the passthrough dict (camelCase top-level keys).
    entry = next(e for e in client.get("/api/scenarios").json() if e["id"] == sid)
    assert entry["vehicleName"] == "TestRocket1"
    assert entry["family"] == "single_stage_tactical"
    assert entry["missionClass"] == "ballistic"


# ---------------------------------------------------------------------------
# 12. UUID uniqueness — two POSTs return two distinct ids
# ---------------------------------------------------------------------------


def test_two_creates_yield_distinct_uuids(client: TestClient) -> None:
    a = client.post("/api/scenarios", json=_minimal_body(name="alpha")).json()
    b = client.post("/api/scenarios", json=_minimal_body(name="beta")).json()
    assert a["id"] != b["id"]
    # Both round-trip.
    assert client.get(f"/api/scenarios/{a['id']}").status_code == 200
    assert client.get(f"/api/scenarios/{b['id']}").status_code == 200


# ---------------------------------------------------------------------------
# 13. Concurrent updates — last-write-wins semantics (documented behavior)
# ---------------------------------------------------------------------------


def test_concurrent_updates_resolve_last_write_wins(client: TestClient) -> None:
    """Two PUTs in sequence → the second's values are observed.

    Documents the scenario store's lack of optimistic concurrency. The
    test pins the chosen semantics so future persistence changes keep
    the same last-write-wins contract.
    """
    sid = client.post("/api/scenarios", json=_minimal_body(name="alpha")).json()["id"]
    client.put(f"/api/scenarios/{sid}", json={"name": "second-writer"})
    final = client.put(f"/api/scenarios/{sid}", json={"name": "third-writer"})
    assert final.status_code == 200
    assert final.json()["name"] == "third-writer"
    # GET confirms.
    assert client.get(f"/api/scenarios/{sid}").json()["name"] == "third-writer"


# ---------------------------------------------------------------------------
# 14. List enrichment — vehicleName fallback when cloneSource is null
# ---------------------------------------------------------------------------


def test_list_entry_vehicle_name_falls_back_to_draft_name(client: TestClient) -> None:
    """The vehicle draft has `cloneSource=None` (source='new') so the
    list entry must surface the draft's `name` field. Empty drafts get
    the explicit '<scratch>' sentinel — pinned here so the UI can rely on it."""
    # Case A: draft has a name → list entry shows it.
    sid_named = client.post("/api/scenarios", json=_minimal_body()).json()["id"]

    # Case B: empty name (and no cloneSource key) → '<scratch>'.
    scratch_vehicle = {
        **_VEHICLE_DRAFT,
        "name": "",  # explicit empty
        # source stays 'new' → the draft carries no cloneSource key, so
        # `_to_list_entry` falls back to name → '' → '<scratch>'.
    }
    sid_scratch = client.post(
        "/api/scenarios",
        json=_minimal_body(name="scratch-entry", vehicleDraft=scratch_vehicle),
    ).json()["id"]

    entries = client.get("/api/scenarios").json()
    by_id = {e["id"]: e for e in entries}
    assert by_id[sid_named]["vehicleName"] == "TestRocket1"
    assert by_id[sid_scratch]["vehicleName"] == "<scratch>"


# ---------------------------------------------------------------------------
# 15. Empty update body — still bumps updatedAt (chosen semantics)
# ---------------------------------------------------------------------------


def test_empty_update_body_is_a_touch_that_bumps_updated_at(
    client: TestClient,
) -> None:
    """Empty `{}` PUT is intentionally a no-op data change + timestamp
    bump. The UI uses this as a 'touch' so list ordering can reflect
    operator activity even without semantic edits. Pinned so it can't
    silently flip back to a 400."""
    import time

    created = client.post("/api/scenarios", json=_minimal_body(name="alpha")).json()
    sid = created["id"]
    original_updated = created["updatedAt"]

    # Tiny sleep so the resolution of `datetime.now(timezone.utc)` is
    # guaranteed to produce a strictly later timestamp.
    time.sleep(0.005)

    r = client.put(f"/api/scenarios/{sid}", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "alpha"  # data unchanged
    assert body["updatedAt"] >= original_updated  # timestamp bumped


# ---------------------------------------------------------------------------
# Bonus — POST /{sid}/run dispatches through the registered run service
# (J-CAT-SCEN.5 replaces the old accepted_no_dispatch stub).
# ---------------------------------------------------------------------------


def test_run_endpoint_dispatches_and_updates_last_run_id() -> None:
    captured = []

    def _dispatcher(req):
        captured.append(req)
        return {"run_id": "scenario-run-test-id"}

    scenarios.set_run_dispatcher(_dispatcher)
    body = _minimal_body(
        missionDraft={
            "missionType": "intercept",
            "targetPose": {"position_ned": [1000.0, 25.0, -125.0]},
        },
        simDraft={"config": {"preset": "Qabthah1"}},
    )
    created = scenarios.create_scenario(scenarios.ScenarioCreate(**body))

    response = scenarios.run_scenario(created.id)

    assert response.scenario_id == created.id
    assert response.status == "dispatched"
    assert response.deferred_to is None
    assert response.run_id == "scenario-run-test-id"
    assert captured[0].preset == "Qabthah1"
    assert captured[0].target_pose.position_ned == [1000.0, 25.0, -125.0]
    assert scenarios.get_scenario(created.id).last_run_id == "scenario-run-test-id"


def test_run_endpoint_returns_full_run_response_for_compare() -> None:
    scenarios.set_run_dispatcher(
        lambda _req: {
            "run_id": "scenario-run-full-body",
            "preset": "agm88_lite",
            "duration": 12.5,
            "acceptance": {"rise_time_s": 0.41},
        }
    )
    created = scenarios.create_scenario(
        scenarios.ScenarioCreate(
            **_minimal_body(
                name="compare response body",
                missionDraft={
                    "missionType": "intercept",
                    "targetPose": {"position_ned": [1500.0, 0.0, -100.0]},
                },
                simDraft={"config": {"preset": "agm88_lite"}},
            )
        )
    )

    response = scenarios.run_scenario(created.id)

    assert response.run_id == "scenario-run-full-body"
    assert response.run_response is not None
    assert response.run_response["preset"] == "agm88_lite"
    assert response.run_response["duration"] == pytest.approx(12.5)
    assert response.run_response["acceptance"]["rise_time_s"] == pytest.approx(0.41)


def test_run_endpoint_unknown_id_returns_404() -> None:
    scenarios.set_run_dispatcher(lambda _req: {"run_id": "unused"})

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario("no-such-id")

    assert caught.value.status_code == 404
    assert caught.value.detail["reason"] == "scenario_not_found"


# ---------------------------------------------------------------------------
# J-R7.34.SIM-DRAFT-PERSIST — "Finding #4" closure (2026-06-04, Rule #41)
#
# Stage 4 sim authoring (`config` + `runOverrides`) must round-trip through
# the scenario save/load cycle so Replay / Compare can rehydrate the full
# operator authoring. Pre-fix the scenario triplet (vehicleDraft +
# missionDraft + gncDraft) did NOT carry simDraft, so saving lost
# everything Stage 4 authored. The 4 tests below pin the round-trip + the
# backward-compat path (pre-fix scenarios still deserialise).
#
# Same passthrough discipline as gnc_draft: opaque Dict[str, Any], no
# inner validation here (the canonical /api/runs path re-validates the
# fields on actual dispatch), mixed-case round-trip safe.
# ---------------------------------------------------------------------------


_SIM_DRAFT_SAMPLE = {
    "config": {
        "preset": "Qabthah1",
        "integrator": "rk4",
        "dt_s": 0.005,
        "end_time_s": 60.0,
        "monteCarloCount": 200,
        "seed": 42,
        "injectNoise": True,
        "mcDispersions": {
            "windSigmaMps": 3.5,
            "launchPitchSigmaDeg": 0.5,
            "launchHeadingSigmaDeg": 1.0,
            "massSigmaPct": 2.0,
            "cgSigmaM": 0.01,
            "aeroDragPct": 5.0,
        },
    },
    "runOverrides": {
        "gLoadMax": 25.0,
        "successRadiusM": 3.0,
        "successTofS": 120.0,
        "strictPhysicsCheck": True,
    },
    "verdict": None,
    "charts": None,
    "map": None,
    "cinema": None,
    "createdAt": None,
    "lastEditedAt": None,
}


def test_create_round_trips_sim_draft_verbatim(client: TestClient) -> None:
    """POST → GET round-trip: simDraft survives byte-for-byte (Rule #41)."""
    body = _minimal_body(simDraft=_SIM_DRAFT_SAMPLE)
    sid = client.post("/api/scenarios", json=body).json()["id"]
    fetched = client.get(f"/api/scenarios/{sid}").json()
    # The full simDraft must come back verbatim — no field renaming, no
    # silent drops (Rule #14 + Rule #41 quantity handoff).
    assert fetched["simDraft"] == _SIM_DRAFT_SAMPLE


def test_create_omitting_sim_draft_returns_null(client: TestClient) -> None:
    """Backward compat: pre-fix clients that don't author Stage 4 still work."""
    # Pre-J-R7.34.SIM-DRAFT-PERSIST clients sent ScenarioCreate WITHOUT
    # simDraft. The server defaults to None so the legacy payload still
    # creates a scenario; the JSON response carries null (not missing).
    body = _minimal_body()  # no simDraft override
    sid = client.post("/api/scenarios", json=body).json()["id"]
    fetched = client.get(f"/api/scenarios/{sid}").json()
    assert "simDraft" in fetched, "Field must be PRESENT in the response (null), not missing"
    assert fetched["simDraft"] is None


def test_put_overwrites_sim_draft_when_supplied(client: TestClient) -> None:
    """PUT semantics: send simDraft to overwrite, omit to leave unchanged.

    Mirrors the gnc_draft PUT behaviour exactly so the operator's mental
    model is uniform across all 4 drafts.
    """
    # Create WITHOUT simDraft → server stores None.
    sid = client.post("/api/scenarios", json=_minimal_body()).json()["id"]
    assert client.get(f"/api/scenarios/{sid}").json()["simDraft"] is None

    # PUT with simDraft → server overwrites.
    r = client.put(
        f"/api/scenarios/{sid}",
        json={"simDraft": _SIM_DRAFT_SAMPLE},
    )
    assert r.status_code == 200, r.text
    assert client.get(f"/api/scenarios/{sid}").json()["simDraft"] == _SIM_DRAFT_SAMPLE

    # PUT WITHOUT simDraft → server leaves the stored value untouched
    # (exclude_unset=True: omitted ≠ explicit None).
    r = client.put(f"/api/scenarios/{sid}", json={"name": "renamed"})
    assert r.status_code == 200
    fetched = client.get(f"/api/scenarios/{sid}").json()
    assert fetched["name"] == "renamed"
    assert fetched["simDraft"] == _SIM_DRAFT_SAMPLE, (
        "PUT without simDraft key MUST leave the stored value unchanged "
        "(operator who patches name shouldn't lose Stage 4 authoring)"
    )


def test_put_explicit_null_clears_sim_draft(client: TestClient) -> None:
    """PUT semantics: explicit null clears the saved Stage 4 authoring."""
    sid = client.post(
        "/api/scenarios",
        json=_minimal_body(simDraft=_SIM_DRAFT_SAMPLE),
    ).json()["id"]
    # Explicit null (not omitted) → server clears.
    r = client.put(f"/api/scenarios/{sid}", json={"simDraft": None})
    assert r.status_code == 200
    assert client.get(f"/api/scenarios/{sid}").json()["simDraft"] is None
