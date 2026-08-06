"""Mapped land-use hard-gate tests for launch-site selection."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

from m13_py.server import launch_site_exclusions as exclusions  # noqa: E402


def _square(
    *,
    osm_id: int,
    tags: dict[str, str],
    lat: float = 15.0,
    lon: float = 44.0,
    half_deg: float = 0.001,
) -> dict:
    geometry = [
        {"lat": lat - half_deg, "lon": lon - half_deg},
        {"lat": lat - half_deg, "lon": lon + half_deg},
        {"lat": lat + half_deg, "lon": lon + half_deg},
        {"lat": lat + half_deg, "lon": lon - half_deg},
        {"lat": lat - half_deg, "lon": lon - half_deg},
    ]
    return {"type": "way", "id": osm_id, "tags": tags, "geometry": geometry}


@pytest.mark.parametrize(
    ("tags", "category"),
    [
        ({"building": "yes"}, "building"),
        ({"landuse": "farmland"}, "agriculture"),
        ({"landuse": "residential"}, "settlement"),
        ({"natural": "water"}, "water"),
        ({"boundary": "protected_area"}, "protected"),
        ({"natural": "wood"}, "vegetation"),
        ({"landuse": "military"}, "restricted"),
        ({"highway": "primary"}, "road"),
    ],
)
def test_polygon_and_linear_exclusion_taxonomy(tags, category):
    index = exclusions.exclusion_index_from_payload(
        {"elements": [_square(osm_id=1, tags=tags)]}
    )
    verdict = index.classify(15.0, 44.0, footprint_radius_m=50.0)
    assert verdict.excluded is True
    assert category in verdict.categories
    assert f"way/1" in verdict.reasons[0]


def test_candidate_outside_building_footprint_remains_eligible():
    index = exclusions.exclusion_index_from_payload(
        {"elements": [_square(osm_id=2, tags={"building": "yes"}, half_deg=0.0001)]}
    )
    verdict = index.classify(15.003, 44.0, footprint_radius_m=30.0)
    assert verdict.excluded is False
    assert verdict.categories == ()
    assert verdict.nearest_distance_m is not None
    assert verdict.nearest_distance_m > 30.0


def test_only_motor_vehicle_roads_count_as_access():
    payload = {
        "elements": [
            _square(osm_id=31, tags={"highway": "footway"}),
            _square(osm_id=32, tags={"highway": "track"}, lon=44.003),
        ]
    }
    index = exclusions.exclusion_index_from_payload(payload)
    assert [feature.osm_ref for feature in index.features] == ["way/32"]
    distance = index.nearest_category_distance_m(15.0, 44.0, "road")
    assert distance is not None
    assert 200.0 < distance < 250.0


@pytest.mark.parametrize(
    "tags",
    [
        {"highway": "footway"},
        {"highway": "service", "motor_vehicle": "no"},
        {"highway": "track", "access": "no"},
    ],
)
def test_non_drivable_or_restricted_ways_do_not_satisfy_access(tags):
    index = exclusions.exclusion_index_from_payload(
        {"elements": [_square(osm_id=33, tags=tags)]}
    )
    assert index.features == ()
    assert index.nearest_category_distance_m(15.0, 44.0, "road") is None


def test_query_coverage_expands_to_the_road_access_radius(tmp_path, monkeypatch):
    monkeypatch.setattr(
        exclusions,
        "_fetch_overpass",
        lambda _query, *, timeout_s: json.dumps({"elements": []}).encode(),
    )
    index = exclusions.load_exclusion_index(
        15.0,
        44.0,
        1500.0,
        footprint_radius_m=50.0,
        road_access_radius_m=500.0,
        cache_root=tmp_path,
    )
    assert index.query_radius_m == 2000.0


def test_footprint_intersection_rejects_point_just_outside_polygon():
    index = exclusions.exclusion_index_from_payload(
        {"elements": [_square(osm_id=3, tags={"landuse": "farmland"}, half_deg=0.001)]}
    )
    # About 22 m north of the polygon boundary, inside the 50 m footprint.
    verdict = index.classify(15.0012, 44.0, footprint_radius_m=50.0)
    assert verdict.excluded is True
    assert verdict.categories == ("agriculture",)


def test_directed_coastline_rejects_water_side_but_not_land_side():
    # OSM coastline direction contract: land is left.  South->north means
    # west is land, east is water.
    payload = {
        "elements": [
            {
                "type": "way",
                "id": 10,
                "tags": {"natural": "coastline"},
                "geometry": [
                    {"lat": 14.99, "lon": 44.0},
                    {"lat": 15.01, "lon": 44.0},
                ],
            }
        ]
    }
    index = exclusions.exclusion_index_from_payload(payload)
    water = index.classify(15.0, 44.002, footprint_radius_m=30.0)
    land = index.classify(15.0, 43.998, footprint_radius_m=30.0)
    shore = index.classify(15.0, 44.0001, footprint_radius_m=30.0)
    assert water.excluded is True
    assert "water" in water.categories
    assert land.excluded is False
    assert shore.excluded is True
    assert "coastline" in shore.categories


def test_relation_outer_ring_and_inner_hole_are_respected():
    outer = _square(osm_id=20, tags={"natural": "water"}, half_deg=0.002)["geometry"]
    inner = _square(osm_id=21, tags={"natural": "water"}, half_deg=0.0005)["geometry"]
    payload = {
        "elements": [
            {
                "type": "relation",
                "id": 22,
                "tags": {"natural": "water", "type": "multipolygon"},
                "members": [
                    {"type": "way", "role": "outer", "geometry": outer},
                    {"type": "way", "role": "inner", "geometry": inner},
                ],
            }
        ]
    }
    index = exclusions.exclusion_index_from_payload(payload)
    in_water = index.classify(15.001, 44.0, footprint_radius_m=5.0)
    on_island = index.classify(15.0, 44.0, footprint_radius_m=5.0)
    assert in_water.excluded is True
    assert on_island.excluded is False


def test_query_contains_every_hard_exclusion_family():
    query = exclusions.build_overpass_query(15.0, 44.0, 1550.0)
    assert "out body geom;" in query
    assert "(around:" not in query
    for token in (
        '"building"',
        "farmland",
        "residential",
        "natural",
        "coastline",
        "protected_area",
        "highway",
        "railway",
        "aeroway",
        "power",
    ):
        assert token in query


def test_missing_elements_is_corrupt_not_empty_coverage():
    with pytest.raises(exclusions.ExclusionDataCorruptError):
        exclusions.exclusion_index_from_payload({})


def test_corrupt_cache_fails_loud(tmp_path, monkeypatch):
    query = exclusions.build_overpass_query(15.0, 44.0, 1550.0)
    query_sha = __import__("hashlib").sha256(query.encode()).hexdigest()
    cache_path = tmp_path / query_sha[:2] / f"{query_sha}.json"
    cache_path.parent.mkdir(parents=True)
    cache_path.write_text(json.dumps({"query_sha256": query_sha, "payload": {}}))

    def _must_not_fetch(_query: str, *, timeout_s: float) -> bytes:
        raise AssertionError(f"corrupt cache must fail before fetch: {timeout_s}")

    monkeypatch.setattr(exclusions, "_fetch_overpass", _must_not_fetch)
    with pytest.raises(exclusions.ExclusionDataCorruptError, match="cache"):
        exclusions.load_exclusion_index(
            15.0,
            44.0,
            1500.0,
            footprint_radius_m=50.0,
            cache_root=tmp_path,
        )


def test_no_network_and_no_cache_fails_loud(tmp_path, monkeypatch):
    def _offline(_query: str, *, timeout_s: float) -> bytes:
        raise exclusions.ExclusionDataUnavailableError(f"offline after {timeout_s}s")

    monkeypatch.setattr(exclusions, "_fetch_overpass", _offline)
    with pytest.raises(exclusions.ExclusionDataUnavailableError, match="no validated cache"):
        exclusions.load_exclusion_index(
            15.0,
            44.0,
            1500.0,
            footprint_radius_m=50.0,
            cache_root=tmp_path,
        )


def test_live_snapshot_is_cached_and_reused_without_second_network_call(
    tmp_path, monkeypatch
):
    payload_bytes = json.dumps(
        {"elements": [_square(osm_id=99, tags={"building": "yes"})]},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    calls = 0

    def _fetch(_query: str, *, timeout_s: float) -> bytes:
        nonlocal calls
        calls += 1
        assert timeout_s > 0
        return payload_bytes

    monkeypatch.setattr(exclusions, "_fetch_overpass", _fetch)
    live = exclusions.load_exclusion_index(
        15.0,
        44.0,
        1500.0,
        footprint_radius_m=50.0,
        cache_root=tmp_path,
    )
    cached = exclusions.load_exclusion_index(
        15.0,
        44.0,
        1500.0,
        footprint_radius_m=50.0,
        cache_root=tmp_path,
    )
    assert calls == 1
    assert live.source_mode == "live"
    assert cached.source_mode == "cache_fresh"
    assert len(cached.features) == 1
    assert cached.classify(15.0, 44.0, footprint_radius_m=50.0).excluded is True


def test_stale_cache_recovery_is_explicit_in_provenance(tmp_path, monkeypatch):
    payload_bytes = json.dumps({"elements": []}).encode()
    monkeypatch.setattr(
        exclusions,
        "_fetch_overpass",
        lambda _query, *, timeout_s: payload_bytes,
    )
    exclusions.load_exclusion_index(
        15.0,
        44.0,
        1500.0,
        footprint_radius_m=50.0,
        cache_root=tmp_path,
    )

    def _offline(_query: str, *, timeout_s: float) -> bytes:
        raise exclusions.ExclusionDataUnavailableError("offline")

    monkeypatch.setattr(exclusions, "_fetch_overpass", _offline)
    recovered = exclusions.load_exclusion_index(
        15.0,
        44.0,
        1500.0,
        footprint_radius_m=50.0,
        cache_max_age_s=-1.0,
        cache_root=tmp_path,
    )
    assert recovered.source_mode == "cache_stale"


def test_combined_timeout_falls_back_to_bounded_shards(tmp_path, monkeypatch):
    payload_bytes = json.dumps({"elements": []}).encode()
    calls = 0

    def _fetch(_query: str, *, timeout_s: float) -> bytes:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise exclusions.ExclusionDataUnavailableError("combined timeout")
        return payload_bytes

    monkeypatch.setattr(exclusions, "_fetch_overpass", _fetch)
    index = exclusions.load_exclusion_index(
        15.0,
        44.0,
        1500.0,
        footprint_radius_m=50.0,
        cache_root=tmp_path,
    )
    assert calls == 4
    assert index.source_mode == "live_sharded"
