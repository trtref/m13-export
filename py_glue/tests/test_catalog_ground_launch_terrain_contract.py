"""Fleet guard for catalog ground-launch vertical authority.

Every catalog scenario that recommends ``launch.mode=ground`` must enter the
mission/run pipeline with an authoritative terrain-locked launch site.  Raw
catalog ``alt_m`` values are historical/approximate seeds; using them as
absolute MSL while the ECEF collision surface uses route DEM buried multiple
rockets before t=0.
"""

from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from m13_py.server import catalog_scenarios, elevation, rockets, scenarios
from m13_py.server.app import create_app
from m13_py.server.missions import LaunchSiteSpec


def _ground_catalog_rows():
    for rocket_id, entry in sorted(rockets._catalog().items()):
        raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
        recommended = raw.get("recommended_mission")
        if not isinstance(recommended, dict):
            continue
        launch = recommended.get("launch")
        if not isinstance(launch, dict) or launch.get("mode") != "ground":
            continue
        site = launch.get("site")
        if not catalog_scenarios._site_is_complete(site):
            continue
        yield rocket_id, raw


def test_every_ground_catalog_scenario_is_authoritative_terrain_locked() -> None:
    rows = list(_ground_catalog_rows())
    assert len(rows) >= 17, "fleet guard unexpectedly lost ground catalog sites"

    for rocket_id, raw in rows:
        mission = catalog_scenarios._mission_draft(
            raw,
            rocket_id,
            "reference",
            scenarios.CatalogCompleteness(ok=True, gaps=[]),
        )
        site = mission["launchSite"]
        assert site["altitudeMode"] == "ground", rocket_id
        assert site["elevationProvenance"]["authoritative"] is True, rocket_id
        typed = LaunchSiteSpec.model_validate(site)
        terrain = elevation.lookup_elevation(
            typed.lat_deg,
            typed.lon_deg,
            datum=elevation.VerticalDatum.EGM96_MSL,
        )
        assert typed.alt_m == pytest.approx(terrain.height_m, abs=1.0e-9), rocket_id


def test_raj_catalog_ground_seed_matches_authoritative_installed_terrain() -> None:
    """The authored Raj site must not resurrect the buried legacy 2200 m seed."""

    rocket_id = "rocket_canard_warhead_raj"
    entry = rockets._catalog()[rocket_id]
    raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
    launch = raw["recommended_mission"]["launch"]
    site = launch["site"]
    terrain = elevation.lookup_elevation(
        site["lat_deg"],
        site["lon_deg"],
        datum=elevation.VerticalDatum.EGM96_MSL,
    )

    assert launch["mode"] == "ground"
    assert site["alt_m"] == pytest.approx(terrain.height_m, abs=1.0e-9)

    mission = catalog_scenarios._mission_draft(
        raw,
        rocket_id,
        "reference",
        scenarios.CatalogCompleteness(ok=True, gaps=[]),
    )
    assert mission["launchSite"]["altitudeMode"] == "ground"


def test_raj_catalog_target_matches_authoritative_installed_terrain() -> None:
    rocket_id = "rocket_canard_warhead_raj"
    entry = rockets._catalog()[rocket_id]
    raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
    target = raw["recommended_mission"]["target"]
    terrain = elevation.lookup_elevation(
        target["lat_deg"],
        target["lon_deg"],
        datum=elevation.VerticalDatum.EGM96_MSL,
    )

    assert target["altitude_mode"] == "ground"
    assert target["alt_m"] == pytest.approx(terrain.height_m, abs=1.0e-9)
    mission = catalog_scenarios._mission_draft(
        raw,
        rocket_id,
        "reference",
        scenarios.CatalogCompleteness(ok=True, gaps=[]),
    )
    projected = mission["target"]
    assert projected["altitudeMode"] == "ground"
    assert projected["alt_m"] == pytest.approx(terrain.height_m, abs=1.0e-9)
    assert projected["elevationProvenance"]["authoritative"] is True


def test_stale_catalog_ground_target_altitude_fails_loud() -> None:
    rocket_id = "rocket_canard_warhead_raj"
    entry = rockets._catalog()[rocket_id]
    raw = copy.deepcopy(
        rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
    )
    raw["recommended_mission"]["target"]["alt_m"] += 1.0

    with pytest.raises(Exception, match="catalog_ground_target_altitude_mismatch"):
        catalog_scenarios._mission_draft(
            raw,
            rocket_id,
            "reference",
            scenarios.CatalogCompleteness(ok=True, gaps=[]),
        )


@pytest.mark.parametrize(
    "rocket_id",
    [
        "rocket_canard_warhead_raj",
        "m180_is_01_v2",
        "dart_lite",
    ],
)
def test_representative_ground_catalogs_pass_run_preflight(
    rocket_id: str,
) -> None:
    entry = rockets._catalog()[rocket_id]
    raw = rockets._load_meta_block(entry.rocket_dir / "rocket_properties.yaml")
    mission = catalog_scenarios._mission_draft(
        raw,
        rocket_id,
        "reference",
        scenarios.CatalogCompleteness(ok=True, gaps=[]),
    )
    site = mission["launchSite"]
    launch = raw["recommended_mission"]["launch"]
    response = TestClient(create_app()).post(
        "/api/runs",
        json={
            "preset": rocket_id,
            "duration": 0.1,
            "dt": 0.05,
            "history_min_dt": 0.05,
            "stop_on_ground_impact": True,
            "integration_frame": "ecef",
            "launch_latitude_deg": site["lat_deg"],
            "launch_longitude_deg": site["lon_deg"],
            "launch_altitude_m": site["alt_m"],
            "launch_pitch_deg": launch["elevation_deg"],
            "launch_heading_deg": launch["azimuth_deg"],
            "navigation_backend": "truth",
            "guidance_backend": "passthrough",
            "control_backend": "passthrough",
            "allocation_backend": "ballistic-passthrough",
        },
    )
    assert response.status_code == 200, (rocket_id, response.text)
    body = response.json()
    assert body["run_snapshot"]["ground_surface_kind"] == "route_dem_wgs84_hae"
    assert body["launch_geodetic_at_run"]["altitude_msl_m"] == pytest.approx(
        site["alt_m"],
        abs=1.0e-9,
    )
