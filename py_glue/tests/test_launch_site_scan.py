"""J-MIS.LAUNCH-SITE-SCAN — tests for POST /api/design/launch-site-scan.

Two layers (Rule #29 essentials for a decision-support endpoint):

  * Pure scoring (``scan_launch_sites`` with an injected synthetic sampler) —
    deterministic + offline; proves the siting intelligence (flat beats
    sloped, hard-limit compliance, azimuth crest clearance, ranking order,
    Rule #20 reproducibility).
  * Wire-level (``fastapi.TestClient``) — proves the Pydantic request/response
    contract (Rule #14) + adversarial input rejection (Rule #12/#13) with the
    authoritative terrain lookup monkeypatched to a synthetic surface so the
    test needs no SRTM tiles on disk.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from m13_py.server import create_app  # noqa: E402
from m13_py.server import launch_site_scan as lss  # noqa: E402


# ── Synthetic terrain samplers (metres MSL) ─────────────────────────────────

_CENTER_LAT = 24.5
_CENTER_LON = 46.5


def _flat_sampler(lat: float, lon: float) -> float:
    """Perfectly level 500 m plateau everywhere."""
    return 500.0


def _tilted_sampler(lat: float, lon: float) -> float:
    """Uniform steep slope: ~30 m rise per 0.001° north (~11°)."""
    return 500.0 + (lat - _CENTER_LAT) * 30_000.0


def _half_and_half_sampler(lat: float, lon: float) -> float:
    """Flat to the south of the centre, steeply sloped to the north."""
    if lat <= _CENTER_LAT:
        return 500.0
    return 500.0 + (lat - _CENTER_LAT) * 30_000.0


def _req(**overrides) -> lss.LaunchSiteScanRequest:
    base = dict(
        center_lat_deg=_CENTER_LAT,
        center_lon_deg=_CENTER_LON,
        radius_m=1200.0,
        samples_per_axis=11,
        max_candidates=12,
    )
    base.update(overrides)
    return lss.LaunchSiteScanRequest(**base)


def _empty_exclusions():
    elements = []
    radius_m = 1200.0
    step_m = 240.0
    for index in range(11):
        east_m = -radius_m + index * step_m + 100.0
        south = lss._offset_latlon(_CENTER_LAT, _CENTER_LON, -2500.0, east_m)
        north = lss._offset_latlon(_CENTER_LAT, _CENTER_LON, 2500.0, east_m)
        elements.append(
            {
                "type": "way",
                "id": 9_000 + index,
                "tags": {"highway": "track"},
                "geometry": [
                    {"lat": south[0], "lon": south[1]},
                    {"lat": north[0], "lon": north[1]},
                ],
            }
        )
    return lss._exclusions.exclusion_index_from_payload({"elements": elements})


def _scan(request, *, sampler, exclusion_index=None):
    return lss.scan_launch_sites(
        request,
        sampler=sampler,
        exclusion_index=exclusion_index or _empty_exclusions(),
    )


# ── Pure scoring ────────────────────────────────────────────────────────────


def test_flat_terrain_is_fully_compliant_and_top_scored():
    resp = _scan(_req(), sampler=_flat_sampler)
    assert resp.evaluated_count > 0
    assert resp.compliant_count > 0
    best = resp.candidates[0]
    assert best.compliant is True
    assert best.slope_deg == pytest.approx(0.0, abs=1e-6)
    assert best.relief_m == pytest.approx(0.0, abs=1e-6)
    assert best.suitability > 90.0
    assert best.road_accessible is True
    assert best.nearest_road_distance_m == pytest.approx(100.0, abs=2.0)
    assert best.reasons == []


def test_uniformly_steep_terrain_is_non_compliant():
    resp = _scan(_req(), sampler=_tilted_sampler)
    assert resp.compliant_count == 0
    for c in resp.candidates:
        assert c.compliant is False
        assert any("slope" in r for r in c.reasons)
        assert c.slope_deg > resp.criteria.max_slope_deg


def test_flat_region_ranked_above_sloped_region():
    resp = _scan(_req(), sampler=_half_and_half_sampler)
    # Best candidate lies on the flat (southern) half.
    best = resp.candidates[0]
    assert best.compliant is True
    assert best.lat_deg <= _CENTER_LAT + 1e-6
    # Compliant candidates rank ahead of every non-compliant one.
    first_noncompliant = next(
        (i for i, c in enumerate(resp.candidates) if not c.compliant),
        len(resp.candidates),
    )
    assert all(c.compliant for c in resp.candidates[:first_noncompliant])
    assert all(not c.compliant for c in resp.candidates[first_noncompliant:])


def test_azimuth_enables_crest_clearance_criterion():
    # Ridge to the north; firing north should evaluate + penalise crest.
    resp_masked = _scan(_req(azimuth_deg=0.0), sampler=_half_and_half_sampler)
    assert any(c.azimuth_mask_deg is not None for c in resp_masked.candidates)
    # Without azimuth the mask criterion is skipped (None).
    resp_plain = _scan(_req(), sampler=_half_and_half_sampler)
    assert all(c.azimuth_mask_deg is None for c in resp_plain.candidates)


def test_ranking_is_deterministic_rule20():
    a = _scan(_req(azimuth_deg=90.0), sampler=_half_and_half_sampler)
    b = _scan(_req(azimuth_deg=90.0), sampler=_half_and_half_sampler)
    assert [(c.lat_deg, c.lon_deg, c.suitability) for c in a.candidates] == [
        (c.lat_deg, c.lon_deg, c.suitability) for c in b.candidates
    ]


def test_candidates_confined_to_scan_circle():
    resp = _scan(_req(), sampler=_flat_sampler)
    for c in resp.candidates:
        d_north = math.radians(c.lat_deg - _CENTER_LAT) * lss._EARTH_RADIUS_M
        assert abs(d_north) <= 1200.0 + 1.0


def test_terrain_unavailable_is_reported_honestly():
    def _raising(lat: float, lon: float) -> float:
        raise lss._elevation.ElevationError("no authoritative tile")

    resp = _scan(_req(), sampler=_raising)
    assert resp.compliant_count == 0
    assert all(not c.terrain_available for c in resp.candidates)
    assert all(c.suitability is None for c in resp.candidates)


def test_scan_refuses_terrain_only_ranking():
    with pytest.raises(
        lss._exclusions.ExclusionDataUnavailableError,
        match="terrain-only ranking is forbidden",
    ):
        lss.scan_launch_sites(_req(), sampler=_flat_sampler)


def test_mapped_agriculture_is_rejected_before_terrain_sampling():
    half = 0.05
    payload = {
        "elements": [
            {
                "type": "way",
                "id": 800,
                "tags": {"landuse": "farmland"},
                "geometry": [
                    {"lat": _CENTER_LAT - half, "lon": _CENTER_LON - half},
                    {"lat": _CENTER_LAT - half, "lon": _CENTER_LON + half},
                    {"lat": _CENTER_LAT + half, "lon": _CENTER_LON + half},
                    {"lat": _CENTER_LAT + half, "lon": _CENTER_LON - half},
                    {"lat": _CENTER_LAT - half, "lon": _CENTER_LON - half},
                ],
            }
        ]
    }
    road_features = list(_empty_exclusions().features)
    building_index = lss._exclusions.exclusion_index_from_payload(payload)
    index = lss._exclusions.ExclusionIndex(
        features=tuple((*road_features, *building_index.features)),
        source=building_index.source,
        source_mode=building_index.source_mode,
        fetched_at=building_index.fetched_at,
        source_sha256=building_index.source_sha256,
        query_radius_m=building_index.query_radius_m,
    )

    def _terrain_must_not_run(_lat: float, _lon: float) -> float:
        raise AssertionError("hard-excluded candidate reached terrain scoring")

    resp = _scan(_req(), sampler=_terrain_must_not_run, exclusion_index=index)
    assert resp.excluded_count == resp.evaluated_count
    assert resp.eligible_count == 0
    assert resp.compliant_count == 0
    assert all(c.excluded for c in resp.candidates)
    assert all(c.exclusion_categories == ["agriculture"] for c in resp.candidates)
    assert all(c.suitability is None for c in resp.candidates)


def test_building_footprint_removes_center_candidate_from_eligible_set():
    half = 0.0005
    payload = {
        "elements": [
            {
                "type": "way",
                "id": 801,
                "tags": {"building": "yes"},
                "geometry": [
                    {"lat": _CENTER_LAT - half, "lon": _CENTER_LON - half},
                    {"lat": _CENTER_LAT - half, "lon": _CENTER_LON + half},
                    {"lat": _CENTER_LAT + half, "lon": _CENTER_LON + half},
                    {"lat": _CENTER_LAT + half, "lon": _CENTER_LON - half},
                    {"lat": _CENTER_LAT - half, "lon": _CENTER_LON - half},
                ],
            }
        ]
    }
    building_index = lss._exclusions.exclusion_index_from_payload(payload)
    road_features = _empty_exclusions().features
    index = lss._exclusions.ExclusionIndex(
        features=tuple((*road_features, *building_index.features)),
        source=building_index.source,
        source_mode=building_index.source_mode,
        fetched_at=building_index.fetched_at,
        source_sha256=building_index.source_sha256,
        query_radius_m=building_index.query_radius_m,
    )
    resp = _scan(_req(), sampler=_flat_sampler, exclusion_index=index)
    assert resp.excluded_count >= 1
    assert resp.eligible_count + resp.excluded_count == resp.evaluated_count
    assert resp.compliant_count == resp.eligible_count


def test_missing_mapped_vehicle_road_fails_access_criterion():
    resp = _scan(
        _req(max_candidates=50),
        sampler=_flat_sampler,
        exclusion_index=lss._exclusions.empty_exclusion_index(),
    )
    assert resp.compliant_count == 0
    assert all(c.road_accessible is False for c in resp.candidates)
    assert all(c.nearest_road_distance_m is None for c in resp.candidates)
    assert all(any("no mapped motor-vehicle access road" in reason
                   for reason in c.reasons) for c in resp.candidates)


def test_road_inside_footprint_is_excluded_not_rewarded_as_access():
    payload = {
        "elements": [
            {
                "type": "way",
                "id": 802,
                "tags": {"highway": "service"},
                "geometry": [
                    {"lat": _CENTER_LAT - 0.01, "lon": _CENTER_LON},
                    {"lat": _CENTER_LAT + 0.01, "lon": _CENTER_LON},
                ],
            }
        ]
    }
    resp = _scan(
        _req(samples_per_axis=3, max_candidates=10),
        sampler=_flat_sampler,
        exclusion_index=lss._exclusions.exclusion_index_from_payload(payload),
    )
    center = min(resp.candidates, key=lambda c: abs(c.lat_deg - _CENTER_LAT)
                 + abs(c.lon_deg - _CENTER_LON))
    assert center.excluded is True
    assert center.road_accessible is False
    assert center.exclusion_categories == ["road"]


def test_closer_access_road_improves_ranking_on_equal_terrain():
    road_lon = lss._offset_latlon(_CENTER_LAT, _CENTER_LON, 0.0, 300.0)[1]
    payload = {
        "elements": [
            {
                "type": "way",
                "id": 803,
                "tags": {"highway": "track"},
                "geometry": [
                    {"lat": _CENTER_LAT - 0.02, "lon": road_lon},
                    {"lat": _CENTER_LAT + 0.02, "lon": road_lon},
                ],
            }
        ]
    }
    resp = _scan(
        _req(
            radius_m=400.0,
            samples_per_axis=5,
            max_candidates=50,
            footprint_radius_m=20.0,
            max_road_distance_m=700.0,
        ),
        sampler=_flat_sampler,
        exclusion_index=lss._exclusions.exclusion_index_from_payload(payload),
    )
    scored = [c for c in resp.candidates if not c.excluded]
    closest = min(scored, key=lambda c: c.nearest_road_distance_m or math.inf)
    farthest = max(scored, key=lambda c: c.nearest_road_distance_m or -math.inf)
    assert closest.nearest_road_distance_m < farthest.nearest_road_distance_m
    assert closest.suitability > farthest.suitability


# ── Wire-level (Rule #14 schema parity + Rule #12/#13 adversarial) ──────────


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


@pytest.fixture
def _patch_terrain(monkeypatch):
    class _Result:
        def __init__(self, h: float) -> None:
            self.height_m = h

    def _lookup(lat: float, lon: float, **_kw):
        return _Result(_half_and_half_sampler(lat, lon))

    monkeypatch.setattr(lss._elevation, "lookup_elevation", _lookup)
    monkeypatch.setattr(
        lss._exclusions,
        "load_exclusion_index",
        lambda *_args, **_kwargs: _empty_exclusions(),
    )


def test_wire_returns_ranked_compliant_candidates(client, _patch_terrain):
    r = client.post(
        "/api/design/launch-site-scan",
        json={
            "center_lat_deg": _CENTER_LAT,
            "center_lon_deg": _CENTER_LON,
            "radius_m": 1000.0,
            "samples_per_axis": 9,
            "azimuth_deg": 90.0,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    # Response schema parity with LaunchSiteScanResponse / the TS contract.
    assert set(body) >= {
        "criteria",
        "candidates",
        "evaluated_count",
        "compliant_count",
        "excluded_count",
        "eligible_count",
        "terrain_unavailable_count",
        "terrain_source",
        "exclusion_source",
        "exclusion_source_mode",
        "exclusion_source_sha256",
        "exclusion_fetched_at",
        "exclusion_feature_count",
        "advisory",
    }
    assert body["advisory"] is True
    assert body["criteria"]["max_road_distance_m"] == 500.0
    assert body["compliant_count"] >= 1
    cand = body["candidates"][0]
    assert set(cand) >= {
        "lat_deg",
        "lon_deg",
        "elevation_m",
        "slope_deg",
        "relief_m",
        "azimuth_mask_deg",
        "suitability",
        "compliant",
        "terrain_available",
        "terrain_evaluated",
        "excluded",
        "exclusion_categories",
        "nearest_exclusion_distance_m",
        "nearest_road_distance_m",
        "road_accessible",
        "reasons",
    }
    assert cand["compliant"] is True
    assert cand["road_accessible"] is True
    assert cand["nearest_road_distance_m"] is not None


def test_wire_rejects_out_of_range_radius(client):
    r = client.post(
        "/api/design/launch-site-scan",
        json={
            "center_lat_deg": _CENTER_LAT,
            "center_lon_deg": _CENTER_LON,
            "radius_m": 5.0,  # below the 50 m floor
        },
    )
    assert r.status_code == 422


def test_wire_rejects_out_of_range_center(client):
    r = client.post(
        "/api/design/launch-site-scan",
        json={"center_lat_deg": 91.0, "center_lon_deg": _CENTER_LON},
    )
    assert r.status_code == 422


def test_wire_rejects_unbounded_candidate_footprint(client):
    r = client.post(
        "/api/design/launch-site-scan",
        json={
            "center_lat_deg": _CENTER_LAT,
            "center_lon_deg": _CENTER_LON,
            "footprint_radius_m": 10_000.0,
        },
    )
    assert r.status_code == 422


def test_wire_rejects_unbounded_road_access_distance(client):
    r = client.post(
        "/api/design/launch-site-scan",
        json={
            "center_lat_deg": _CENTER_LAT,
            "center_lon_deg": _CENTER_LON,
            "max_road_distance_m": 10_000.0,
        },
    )
    assert r.status_code == 422


def test_wire_rejects_road_limit_inside_launcher_footprint(client):
    r = client.post(
        "/api/design/launch-site-scan",
        json={
            "center_lat_deg": _CENTER_LAT,
            "center_lon_deg": _CENTER_LON,
            "footprint_radius_m": 300.0,
            "max_road_distance_m": 200.0,
        },
    )
    assert r.status_code == 422
    assert "must exceed footprint_radius_m" in r.text


def test_wire_fails_closed_when_mapped_exclusions_are_unavailable(client, monkeypatch):
    def _unavailable(*_args, **_kwargs):
        raise lss._exclusions.ExclusionDataUnavailableError("offline and no cache")

    def _terrain_must_not_run(*_args, **_kwargs):
        raise AssertionError("terrain lookup ran before semantic exclusion gate")

    monkeypatch.setattr(lss._exclusions, "load_exclusion_index", _unavailable)
    monkeypatch.setattr(lss._elevation, "lookup_elevation", _terrain_must_not_run)
    r = client.post(
        "/api/design/launch-site-scan",
        json={"center_lat_deg": _CENTER_LAT, "center_lon_deg": _CENTER_LON},
    )
    assert r.status_code == 503
    detail = r.json()["detail"]
    assert detail["reason"] == "mapped_exclusion_data_unavailable"
    assert "ExclusionDataUnavailableError" in detail["message"]
