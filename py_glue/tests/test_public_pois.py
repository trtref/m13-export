"""Sourced landmark catalogue — durable taxonomy, CRUD, and spatial wire tests."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from m13_py.server import auth, public_pois
from m13_py.server.app import create_app


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    public_pois._reset_for_tests(tmp_path / "public_pois.db")
    return TestClient(create_app())


@pytest.fixture()
def auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {auth.issue_token('operator')}"}


def _payload(**overrides):
    data = {
        "category": "museum",
        "nameAr": "متحف عُمان عبر الزمان",
        "nameEn": "Oman Across Ages Museum",
        "alternateNames": ["Oman Museum"],
        "description": "Public cultural landmark",
        "countryCode": "OM",
        "admin1Code": "AD-DAKHILIYAH",
        "locality": "Manah",
        "geometry": {"type": "Point", "coordinates": [57.665, 22.778]},
        "locationAccuracyM": 12.0,
        "confidence": 0.8,
        "verificationState": "human_reviewed",
        "visibility": "public",
        "publicationState": "draft",
        "publicAccess": True,
        "status": "active",
        "tags": ["culture", "museum"],
        "source": {
            "sourceId": "user",
            "sourceUrl": "https://example.test/public-museum",
            "attributes": {"note": "public listing"},
        },
        "changeNote": "initial reviewed entry",
    }
    data.update(overrides)
    return data


def _create(client: TestClient, auth_headers: dict[str, str], **overrides):
    response = client.post("/api/public-pois", json=_payload(**overrides), headers=auth_headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_meta_exposes_closed_regional_taxonomy_and_real_sources(client: TestClient):
    response = client.get("/api/public-pois/meta")
    assert response.status_code == 200
    body = response.json()
    assert set(body["countries"]) == {"YE", "OM", "SA", "AE", "BH"}
    assert body["countries"]["YE"] == {"nameAr": "اليمن", "nameEn": "Yemen"}
    assert "government_service_office" in body["categories"]
    assert body["domains"] == ["civilian_public", "infrastructure", "security_public"]
    assert body["categoryDomains"]["museum"] == "civilian_public"
    assert body["categoryDomains"]["transport_station"] == "infrastructure"
    infrastructure_additions = {
        "port",
        "airport",
        "petroleum_company",
        "petroleum_facility",
        "oil_refinery",
        "petroleum_terminal",
        "petroleum_storage_facility",
        "petroleum_well",
        "offshore_petroleum_platform",
        "petroleum_pumping_station",
        "petroleum_pipeline",
        "power_plant",
        "power_substation",
    }
    assert infrastructure_additions <= set(body["categories"])
    assert {
        body["categoryDomains"][category] for category in infrastructure_additions
    } == {"infrastructure"}
    assert body["categoryDomains"]["military_camp"] == "security_public"
    assert set(body["categoryDomains"]) == set(body["categories"])
    assert set(body["categoryDomains"].values()) == set(body["domains"])
    source_ids = {item["id"] for item in body["sources"]}
    assert {
        "osm",
        "wikidata",
        "sa_geosa",
        "ae_open_data",
        "om_open_data",
        "bh_open_data",
        "ye_yrsgisc",
    } <= source_ids


def test_python_typescript_taxonomy_literals_are_exactly_equal():
    source = (
        Path(__file__).resolve().parents[2] / "web/src/types/publicLandmark.ts"
    ).read_text(encoding="utf-8")

    def values(constant: str) -> tuple[str, ...]:
        match = re.search(
            rf"export const {constant} = \[(.*?)\] as const;",
            source,
            flags=re.DOTALL,
        )
        assert match is not None, f"missing TypeScript constant {constant}"
        return tuple(re.findall(r'"([a-z_]+)"', match.group(1)))

    assert values("PUBLIC_LANDMARK_DOMAINS") == public_pois.POI_DOMAINS
    assert values("PUBLIC_LANDMARK_CATEGORIES") == public_pois.POI_CATEGORIES


def test_catalogue_module_has_no_mission_import_or_mutation_endpoint():
    module_path = Path(public_pois.__file__)
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    imported_modules = {
        node.module or ""
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    imported_modules.update(
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )
    assert not any("mission" in module for module in imported_modules)
    assert all("mission" not in route.path for route in public_pois.router.routes)


def test_create_requires_engineer_auth(client: TestClient):
    response = client.post("/api/public-pois", json=_payload())
    assert response.status_code == 401


def test_create_round_trip_preserves_geometry_provenance_and_revision(
    client: TestClient, auth_headers: dict[str, str]
):
    created = _create(client, auth_headers)
    assert created["countryCode"] == "OM"
    assert created["geometry"] == {"type": "Point", "coordinates": [57.665, 22.778]}
    assert created["centroidLat"] == pytest.approx(22.778)
    assert created["version"] == 1
    assert created["domain"] == "civilian_public"
    assert created["referenceOnly"] is True
    assert created["sources"][0]["sourceId"] == "user"
    assert len(created["sources"][0]["rawPayloadHash"]) == 64

    detail = client.get(f"/api/public-pois/{created['id']}")
    assert detail.status_code == 200
    assert detail.json() == created

    revisions = client.get(f"/api/public-pois/{created['id']}/revisions").json()
    assert [(r["version"], r["changeNote"]) for r in revisions] == [(1, "initial reviewed entry")]


def test_country_category_text_and_bbox_filters(client: TestClient, auth_headers: dict[str, str]):
    oman = _create(client, auth_headers)
    _create(
        client,
        auth_headers,
        category="public_library",
        nameAr="مكتبة عامة",
        nameEn="Public Library",
        countryCode="AE",
        geometry={"type": "Point", "coordinates": [54.37, 24.46]},
        source={"sourceId": "user", "sourceUrl": "https://example.test/library"},
    )
    by_country = client.get("/api/public-pois", params={"country_code": "OM"}).json()
    assert [item["id"] for item in by_country["items"]] == [oman["id"]]
    by_text = client.get("/api/public-pois", params={"q": "Across Ages"}).json()
    assert by_text["total"] == 1
    by_bbox = client.get(
        "/api/public-pois",
        params={"min_lon": 57.0, "min_lat": 22.0, "max_lon": 58.0, "max_lat": 23.0},
    ).json()
    assert [item["id"] for item in by_bbox["items"]] == [oman["id"]]
    paged = client.get("/api/public-pois", params={"limit": 1}).json()
    assert paged["total"] == 2
    assert len(paged["items"]) == 1


def test_duplicate_check_uses_distance_name_and_category(
    client: TestClient, auth_headers: dict[str, str]
):
    created = _create(client, auth_headers)
    response = client.post(
        "/api/public-pois/duplicates",
        json={
            "name": "متحف عُمان عبر الزمان",
            "category": "museum",
            "lat": 22.7781,
            "lon": 57.6651,
            "radiusM": 100,
        },
    )
    assert response.status_code == 200
    items = response.json()
    assert items[0]["poi"]["id"] == created["id"]
    assert items[0]["nameMatch"] is True
    assert items[0]["categoryMatch"] is True
    assert items[0]["distanceM"] < 20


def test_patch_is_optimistically_concurrent_and_appends_revision(
    client: TestClient, auth_headers: dict[str, str]
):
    created = _create(client, auth_headers)
    response = client.patch(
        f"/api/public-pois/{created['id']}",
        json={
            "expectedVersion": 1,
            "nameEn": "Updated public museum",
            "confidence": 0.91,
            "changeNote": "cross-checked public listing",
        },
        headers=auth_headers,
    )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["version"] == 2
    assert updated["nameEn"] == "Updated public museum"

    stale = client.patch(
        f"/api/public-pois/{created['id']}",
        json={"expectedVersion": 1, "nameEn": "stale", "changeNote": "stale edit"},
        headers=auth_headers,
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["reason"] == "version_conflict"
    revisions = client.get(f"/api/public-pois/{created['id']}/revisions").json()
    assert [item["version"] for item in revisions] == [2, 1]


def test_publish_archive_and_archived_visibility(client: TestClient, auth_headers: dict[str, str]):
    created = _create(client, auth_headers)
    published = client.post(
        f"/api/public-pois/{created['id']}/publish",
        params={"expected_version": 1},
        headers=auth_headers,
    )
    assert published.status_code == 200
    assert published.json()["publicationState"] == "published"
    archived = client.post(
        f"/api/public-pois/{created['id']}/archive",
        params={"expected_version": 2},
        headers=auth_headers,
    )
    assert archived.status_code == 200
    assert archived.json()["publicationState"] == "archived"
    assert client.get("/api/public-pois").json()["total"] == 0
    visible = client.get("/api/public-pois", params={"include_archived": True}).json()
    assert visible["total"] == 1


def test_geojson_import_is_idempotent_by_source_external_id(
    client: TestClient, auth_headers: dict[str, str]
):
    request = {
        "sourceId": "om_open_data",
        "countryCode": "OM",
        "publicationState": "reviewed",
        "visibility": "public",
        "featureCollection": {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "id": "official-001",
                    "geometry": {"type": "Point", "coordinates": [58.41, 23.59]},
                    "properties": {
                        "name_ar": "مركز خدمات حكومية",
                        "name_en": "Government Service Centre",
                        "category": "government_service_office",
                        "source_url": "https://opendata.gov.om/example/official-001",
                        "location_accuracy_m": 5,
                    },
                }
            ],
        },
    }
    first = client.post("/api/public-pois/import/geojson", json=request, headers=auth_headers)
    assert first.status_code == 200, first.text
    first_body = first.json()
    assert first_body["created"] == 1
    assert first_body["updated"] == 0
    assert first_body["skipped"] == 0
    assert first_body["errors"] == []
    assert len(first_body["jobId"]) == 32
    second = client.post("/api/public-pois/import/geojson", json=request, headers=auth_headers)
    assert second.status_code == 200, second.text
    assert second.json()["created"] == 0
    assert second.json()["updated"] == 1
    item = client.get("/api/public-pois").json()["items"][0]
    assert item["verificationState"] == "official_source"
    assert item["sources"][0]["sourceId"] == "om_open_data"
    jobs = client.get("/api/public-pois/import/jobs").json()
    assert [job["status"] for job in jobs] == ["succeeded", "succeeded"]
    assert jobs[0]["sourceId"] == "om_open_data"


def test_invalid_geometry_and_sensitive_free_form_category_are_rejected(
    client: TestClient, auth_headers: dict[str, str]
):
    bad_geom = client.post(
        "/api/public-pois",
        json=_payload(geometry={"type": "Point", "coordinates": [181, 95]}),
        headers=auth_headers,
    )
    assert bad_geom.status_code == 422
    assert bad_geom.headers["content-type"].startswith("application/json")
    bad_geom_body = bad_geom.json()
    assert isinstance(bad_geom_body["detail"], list)
    # The shared validation handler preserves FastAPI's ordinary finite-input
    # error contract; it only sanitizes values JSON cannot represent.
    json.dumps(bad_geom_body, allow_nan=False)
    sensitive = client.post(
        "/api/public-pois",
        json=_payload(category="military"),
        headers=auth_headers,
    )
    assert sensitive.status_code == 422
    accepted = client.post(
        "/api/public-pois",
        json=_payload(category="military_camp", nameAr="معسكر موثق علناً"),
        headers=auth_headers,
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["domain"] == "security_public"
    assert accepted.json()["referenceOnly"] is True


@pytest.mark.parametrize(
    "geometry",
    [
        {"type": "LineString", "coordinates": [[44.0, 15.0]]},
        {"type": "MultiLineString", "coordinates": [[[44.0, 15.0]]]},
        {"type": "LineString", "coordinates": [[44.0, 15.0], [181.0, 15.1]]},
        {"type": "LineString", "coordinates": [[44.0, 15.0], [[44.1], 15.1]]},
        {"type": "MultiPoint", "coordinates": [[44.0, 15.0], [44.1, 15.1]]},
        {"type": "GeometryCollection", "geometries": []},
    ],
)
def test_line_geometry_rejects_short_out_of_range_bad_nesting_and_collections(
    client: TestClient, auth_headers: dict[str, str], geometry
):
    response = client.post(
        "/api/public-pois",
        json=_payload(category="petroleum_pipeline", geometry=geometry),
        headers=auth_headers,
    )
    assert response.status_code == 422
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert isinstance(body["detail"], list)
    # Root-cause proof: the error body itself is strict JSON and no rejected
    # NaN/Inf value leaks back through Pydantic's ``input`` field.
    json.dumps(body, allow_nan=False)


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
def test_line_geometry_rejects_non_finite_coordinates(
    client: TestClient, auth_headers: dict[str, str], bad_value: float
):
    payload = _payload(
        category="petroleum_pipeline",
        geometry={
            "type": "LineString",
            "coordinates": [[44.0, 15.0], [bad_value, 15.1]],
        },
    )
    response = client.post(
        "/api/public-pois",
        content=json.dumps(payload, allow_nan=True),
        headers={**auth_headers, "Content-Type": "application/json"},
    )
    assert response.status_code == 422


def test_multiline_round_trip_has_deterministic_centroid_and_bbox(
    client: TestClient, auth_headers: dict[str, str]
):
    created = _create(
        client,
        auth_headers,
        category="petroleum_pipeline",
        geometry={
            "type": "MultiLineString",
            "coordinates": [
                [[44.0, 15.0], [44.2, 15.2]],
                [[44.4, 15.4], [44.6, 15.6]],
            ],
        },
    )
    assert created["domain"] == "infrastructure"
    assert created["referenceOnly"] is True
    assert created["centroidLon"] == pytest.approx(44.3)
    assert created["centroidLat"] == pytest.approx(15.3)
    inside = client.get(
        "/api/public-pois",
        params={"min_lon": 43.9, "min_lat": 14.9, "max_lon": 44.7, "max_lat": 15.7},
    ).json()
    assert [item["id"] for item in inside["items"]] == [created["id"]]


def test_osm_adapter_maps_public_reference_domains():
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 42,
            "lat": 24.5,
            "lon": 54.4,
            "tags": {"office": "government", "name": "Public Service Office"},
        }
    )
    assert feature is not None
    assert feature["properties"]["category"] == "government_service_office"
    assert feature["id"] == "node/42"
    security_cases = {
        "barracks": "military_camp",
        "base": "military_base",
        "training_area": "military_training_area",
        "airfield": "military_airfield",
        "naval_base": "military_naval_base",
        "checkpoint": "security_checkpoint",
        "guard_post": "security_checkpoint",
        "depot": "military_logistics_facility",
        "logistics": "military_logistics_facility",
        "range": "military_danger_area",
        "danger_area": "military_danger_area",
        "radar": "military_installation",
    }
    for index, (military_tag, category) in enumerate(security_cases.items(), start=100):
        mapped = public_pois._osm_to_feature(
            {
                "type": "node",
                "id": index,
                "lat": 24.5,
                "lon": 54.4,
                "tags": {"military": military_tag, "name": f"Public record {index}"},
            }
        )
        assert mapped is not None
        assert mapped["properties"]["category"] == category
        assert mapped["properties"]["public_access"] is False
    generic = public_pois._osm_to_feature(
        {
            "type": "way",
            "id": 300,
            "center": {"lat": 24.5, "lon": 54.4},
            "tags": {"landuse": "military", "name": "Named public area"},
        }
    )
    assert generic is not None
    assert generic["properties"]["category"] == "military_installation"


@pytest.mark.parametrize(
    ("tags", "category"),
    [
        ({"industrial": "refinery"}, "oil_refinery"),
        ({"industrial": "petroleum_terminal"}, "petroleum_terminal"),
        ({"industrial": "oil"}, "petroleum_facility"),
        (
            {"office": "company", "industry": "oil_and_gas"},
            "petroleum_company",
        ),
        (
            {"office": "energy_supplier", "product": "petroleum_products"},
            "petroleum_company",
        ),
        ({"man_made": "petroleum_well"}, "petroleum_well"),
        (
            {"man_made": "offshore_platform", "product": "natural_gas"},
            "offshore_petroleum_platform",
        ),
        (
            {"man_made": "pumping_station", "substance": "oil"},
            "petroleum_pumping_station",
        ),
        (
            {"man_made": "storage_tank", "content": "LNG"},
            "petroleum_storage_facility",
        ),
        (
            {"man_made": "pipeline", "substance": "natural_gas"},
            "petroleum_pipeline",
        ),
        ({"power": "plant", "plant:source": "solar"}, "power_plant"),
        ({"power": "substation"}, "power_substation"),
    ],
)
def test_osm_adapter_maps_named_petroleum_and_power_features(tags, category):
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 501,
            "lat": 23.5,
            "lon": 58.4,
            "tags": {**tags, "name": "Documented infrastructure"},
        }
    )
    assert feature is not None
    assert feature["properties"]["category"] == category
    if category == "power_plant":
        assert feature["properties"]["subtype"] == "solar"
        assert "osm:plant:source=solar" in feature["properties"]["tags"]


@pytest.mark.parametrize(
    ("tags", "subtype"),
    [
        ({"industrial": "port", "port": "cargo"}, "cargo"),
        ({"commercial": "port"}, "port"),
        ({"harbour": "yes", "port:type": "seaport"}, "seaport"),
        ({"seamark:type": "harbour"}, "harbour"),
        ({"port": "fishing"}, "fishing"),
        ({"amenity": "ferry_terminal"}, "ferry_terminal"),
    ],
)
def test_osm_adapter_maps_named_port_features(tags, subtype):
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 506,
            "lat": 24.087,
            "lon": 38.064,
            "tags": {**tags, "name": "Documented port"},
        }
    )
    assert feature is not None
    assert feature["properties"]["category"] == "port"
    assert feature["properties"]["subtype"] == subtype


def test_marina_is_not_reclassified_as_public_infrastructure_port():
    assert public_pois._osm_category({"leisure": "marina"}) is None
    assert public_pois._osm_category({"port": "no"}) is None
    assert (
        public_pois._osm_category(
            {"leisure": "marina", "seamark:type": "harbour"}
        )
        is None
    )
    assert public_pois._osm_category({"leisure": "marina", "port": "yacht"}) is None


def test_port_round_trips_through_live_catalogue(
    client: TestClient, auth_headers: dict[str, str]
):
    feature = public_pois._osm_to_feature(
        {
            "type": "way",
            "id": 507,
            "center": {"lat": 24.087, "lon": 38.064},
            "timestamp": "2026-08-05T00:00:00Z",
            "tags": {
                "industrial": "port",
                "port": "cargo",
                "name": "Published commercial port",
            },
        }
    )
    assert feature is not None
    response = client.post(
        "/api/public-pois/import/geojson",
        headers=auth_headers,
        json={
            "sourceId": "osm",
            "countryCode": "SA",
            "publicationState": "reviewed",
            "visibility": "public",
            "featureCollection": {"type": "FeatureCollection", "features": [feature]},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 1
    saved = client.get(
        "/api/public-pois", params={"domain": "infrastructure", "category": "port"}
    ).json()["items"]
    assert len(saved) == 1
    assert saved[0]["category"] == "port"
    assert saved[0]["domain"] == "infrastructure"
    assert saved[0]["subtype"] == "cargo"
    assert saved[0]["sources"][0]["attributes"]["osm_tags"]["industrial"] == "port"


@pytest.mark.parametrize(
    ("tags", "category", "subtype"),
    [
        (
            {"aeroway": "aerodrome", "aerodrome:type": "international"},
            "airport",
            "international",
        ),
        (
            {"aeroway": "aerodrome", "military": "airfield"},
            "military_airfield",
            "airfield",
        ),
        (
            {"aeroway": "aerodrome", "aerodrome:type": "military"},
            "military_airfield",
            "military",
        ),
        (
            {"aeroway": "aerodrome", "name": "King Faisal Naval Base"},
            "military_airfield",
            "aerodrome",
        ),
        (
            {"aeroway": "aerodrome", "name:ar": "قاعدة الملك خالد الجوية"},
            "military_airfield",
            "aerodrome",
        ),
    ],
)
def test_osm_adapter_maps_airports_without_erasing_military_identity(
    tags, category, subtype
):
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 509,
            "lat": 24.14,
            "lon": 38.06,
            "tags": {"name": "Documented aerodrome", **tags},
        }
    )
    assert feature is not None
    assert feature["properties"]["category"] == category
    assert feature["properties"]["subtype"] == subtype


def test_airport_round_trips_through_live_catalogue(
    client: TestClient, auth_headers: dict[str, str]
):
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 510,
            "lat": 24.14,
            "lon": 38.06,
            "timestamp": "2026-08-05T00:00:00Z",
            "tags": {
                "aeroway": "aerodrome",
                "aerodrome:type": "regional",
                "iata": "TST",
                "icao": "OETT",
                "name": "Published regional airport",
            },
        }
    )
    assert feature is not None
    response = client.post(
        "/api/public-pois/import/geojson",
        headers=auth_headers,
        json={
            "sourceId": "osm",
            "countryCode": "SA",
            "publicationState": "reviewed",
            "visibility": "public",
            "featureCollection": {"type": "FeatureCollection", "features": [feature]},
        },
    )
    assert response.status_code == 200, response.text
    saved = client.get("/api/public-pois", params={"category": "airport"}).json()[
        "items"
    ]
    assert len(saved) == 1
    assert saved[0]["domain"] == "infrastructure"
    assert saved[0]["subtype"] == "regional"
    assert "osm:iata=TST" in saved[0]["tags"]
    assert "osm:icao=OETT" in saved[0]["tags"]


def test_petroleum_company_round_trips_through_live_catalogue(
    client: TestClient, auth_headers: dict[str, str]
):
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 508,
            "lat": 24.09,
            "lon": 38.06,
            "timestamp": "2026-08-05T00:00:00Z",
            "tags": {
                "office": "company",
                "industry": "oil_and_gas",
                "name": "Published petroleum company",
            },
        }
    )
    assert feature is not None
    response = client.post(
        "/api/public-pois/import/geojson",
        headers=auth_headers,
        json={
            "sourceId": "osm",
            "countryCode": "SA",
            "publicationState": "reviewed",
            "visibility": "public",
            "featureCollection": {"type": "FeatureCollection", "features": [feature]},
        },
    )
    assert response.status_code == 200, response.text
    saved = client.get(
        "/api/public-pois", params={"category": "petroleum_company"}
    ).json()["items"]
    assert len(saved) == 1
    assert saved[0]["domain"] == "infrastructure"
    assert saved[0]["subtype"] == "company"
    assert saved[0]["sources"][0]["attributes"]["osm_tags"]["industry"] == "oil_and_gas"


@pytest.mark.parametrize(
    "tags",
    [
        {"man_made": "offshore_platform"},
        {"man_made": "pumping_station", "substance": "water"},
        {"man_made": "storage_tank", "content": "water"},
        {"man_made": "pipeline", "substance": "water"},
    ],
)
def test_ambiguous_man_made_features_require_petroleum_evidence(tags):
    assert public_pois._osm_category(tags) is None
    assert (
        public_pois._osm_to_feature(
            {
                "type": "node",
                "id": 502,
                "lat": 23.5,
                "lon": 58.4,
                "tags": {**tags, "name": "Ambiguous feature"},
            }
        )
        is None
    )


@pytest.mark.parametrize(
    "tags",
    [
        {"office": "company"},
        {"office": "company", "industry": "software"},
        {"office": "energy_supplier", "energy_source": "solar"},
    ],
)
def test_company_offices_require_explicit_petroleum_evidence(tags):
    assert public_pois._osm_category(tags) is None


def test_anonymous_high_volume_infrastructure_is_not_imported():
    assert (
        public_pois._osm_to_feature(
            {
                "type": "node",
                "id": 503,
                "lat": 23.5,
                "lon": 58.4,
                "tags": {"power": "substation"},
            }
        )
        is None
    )


def test_open_osm_pipeline_way_round_trips_as_linestring(
    client: TestClient, auth_headers: dict[str, str]
):
    feature = public_pois._osm_to_feature(
        {
            "type": "way",
            "id": 504,
            "geometry": [
                {"lon": 44.0, "lat": 15.0},
                {"lon": 44.2, "lat": 15.1},
                {"lon": 44.4, "lat": 15.2},
            ],
            "tags": {
                "man_made": "pipeline",
                "substance": "oil",
                "name": "Published pipeline",
            },
        }
    )
    assert feature is not None
    assert feature["geometry"] == {
        "type": "LineString",
        "coordinates": [[44.0, 15.0], [44.2, 15.1], [44.4, 15.2]],
    }
    response = client.post(
        "/api/public-pois/import/geojson",
        headers=auth_headers,
        json={
            "sourceId": "osm",
            "countryCode": "YE",
            "publicationState": "reviewed",
            "visibility": "public",
            "featureCollection": {"type": "FeatureCollection", "features": [feature]},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 1
    saved = client.get(
        "/api/public-pois", params={"category": "petroleum_pipeline"}
    ).json()["items"][0]
    assert saved["geometry"] == feature["geometry"]
    assert saved["sources"][0]["attributes"]["osm_tags"]["substance"] == "oil"


def test_closed_osm_pipeline_loop_remains_linestring():
    feature = public_pois._osm_to_feature(
        {
            "type": "way",
            "id": 505,
            "geometry": [
                {"lon": 44.0, "lat": 15.0},
                {"lon": 44.2, "lat": 15.0},
                {"lon": 44.2, "lat": 15.2},
                {"lon": 44.0, "lat": 15.0},
            ],
            "tags": {
                "man_made": "pipeline",
                "substance": "natural_gas",
                "name": "Published pipeline loop",
            },
        }
    )
    assert feature is not None
    assert feature["geometry"]["type"] == "LineString"
    assert feature["geometry"]["coordinates"][0] == feature["geometry"]["coordinates"][-1]


def test_domain_filter_composes_with_country(client: TestClient, auth_headers: dict[str, str]):
    security = _create(
        client,
        auth_headers,
        category="military_camp",
        nameAr="معسكر موثق",
        countryCode="OM",
    )
    _create(client, auth_headers, category="museum", countryCode="OM")
    _create(client, auth_headers, category="military_base", countryCode="AE")
    response = client.get(
        "/api/public-pois",
        params={"domain": "security_public", "country_code": "OM"},
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [security["id"]]


def test_infrastructure_domain_filter_composes_with_closed_category(
    client: TestClient, auth_headers: dict[str, str]
):
    refinery = _create(
        client,
        auth_headers,
        category="oil_refinery",
        nameAr="مصفاة موثقة",
        countryCode="OM",
    )
    _create(client, auth_headers, category="power_plant", countryCode="OM")
    response = client.get(
        "/api/public-pois",
        params={"domain": "infrastructure", "category": "oil_refinery"},
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [refinery["id"]]
    assert response.json()["items"][0]["referenceOnly"] is True


def test_osm_query_requests_security_selectors():
    query = public_pois._build_osm_query(
        public_pois.OsmImportRequest(
            country_code="YE",
            min_lon=44.0,
            min_lat=15.0,
            max_lon=44.5,
            max_lat=15.5,
        )
    )
    assert 'nwr["military"]' in query
    assert 'nwr["landuse"="military"]' in query
    assert 'nwr["industrial"="port"]' in query
    assert 'nwr["commercial"="port"]' in query
    assert 'nwr["harbour"="yes"]' in query
    assert 'nwr["seamark:type"="harbour"]' in query
    assert 'nwr["port"]' in query
    assert 'nwr["amenity"="ferry_terminal"]' in query
    assert 'nwr["aeroway"="aerodrome"]' in query
    assert query.count('nwr["office"~"^(company|energy_supplier)$"]') == 1
    assert '[~"^(company|industry|industrial|product|substance|energy_source)$"~' in query
    assert "oil_and_gas" in query
    assert 'nwr["industrial"~"^(refinery|petroleum_terminal|oil)$"]["name"]' in query
    assert (
        'nwr["man_made"~"^(petroleum_well|offshore_platform|pumping_station|storage_tank)$"]["name"]'
        in query
    )
    assert 'nwr["power"~"^(plant|substation)$"]["name"]' in query
    assert 'nwr["man_made"="pipeline"]' in query
    assert '["substance"~' in query
    assert "15.0,44.0,15.5,44.5" in query


def test_imported_security_record_keeps_public_provenance_after_restart(
    client: TestClient, auth_headers: dict[str, str]
):
    feature = public_pois._osm_to_feature(
        {
            "type": "node",
            "id": 444,
            "lat": 15.3,
            "lon": 44.2,
            "timestamp": "2026-07-01T00:00:00Z",
            "tags": {"military": "barracks", "name": "Published OSM camp"},
        }
    )
    response = client.post(
        "/api/public-pois/import/geojson",
        headers=auth_headers,
        json={
            "sourceId": "osm",
            "countryCode": "YE",
            "publicationState": "reviewed",
            "visibility": "public",
            "featureCollection": {"type": "FeatureCollection", "features": [feature]},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["created"] == 1
    item = client.get("/api/public-pois", params={"domain": "security_public"}).json()["items"][0]
    assert item["category"] == "military_camp"
    assert item["domain"] == "security_public"
    assert item["referenceOnly"] is True
    assert item["publicAccess"] is False
    assert item["verificationState"] == "community_sourced"
    assert item["publicationState"] == "reviewed"
    assert item["sources"][0]["sourceUrl"].endswith("/node/444")
    assert len(item["sources"][0]["rawPayloadHash"]) == 64
    public_pois._reset_for_tests(public_pois._DB_PATH)
    restarted = TestClient(create_app())
    assert restarted.get(f"/api/public-pois/{item['id']}").json() == item


def test_records_survive_module_restart(client: TestClient, auth_headers: dict[str, str]):
    created = _create(client, auth_headers)
    db_path = public_pois._DB_PATH
    public_pois._reset_for_tests(db_path)
    restarted = TestClient(create_app())
    response = restarted.get(f"/api/public-pois/{created['id']}")
    assert response.status_code == 200
    assert response.json()["nameAr"] == created["nameAr"]
