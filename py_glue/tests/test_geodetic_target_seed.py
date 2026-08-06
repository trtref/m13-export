"""GEODETIC_TARGET_ECEF_MASTER_PLAN §9 Phase-1.3 / 1.5 — derived geodetic seed.

The catalog projection seeds a DISPLAY-ONLY geodetic target from the relative
capability range so Stage 2.5 renders real coordinates (fixing the §1.4 "missing
catalog input" symptom). These pins assert:

  * seed latitude/longitude are the `ned_to_geodetic` projection of the FULL
    relative triple, while its typed altitude is absolute MSL derived from the
    catalog's launch-relative altitude (never tangent-plane curvature height);
  * acceptance A1 — the run path keeps consuming `targetRelative` byte-for-byte;
    the seed is NEVER fed into `position_ned`;
  * the derived seed's grading fields (radius_m/cep_m) never enter the run
    payload (step 5 — "the seed must not alter the run payload");
  * acceptance A3 — no seed (no synthetic coordinate) without a complete site.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #14 Rule #16
"""
from __future__ import annotations

import copy
import math
import os
import sys
from pathlib import Path
from typing import Iterator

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

from m13_py.server import (  # noqa: E402
    audit,
    catalog_scenarios,
    geodesy,
    missions,
    rockets,
    scenario_run_builder,
    scenarios,
    schemas,
)

# Qabthah1 catalog truth (web/public/data/rocket_models/Qabthah1/...):
#   target  = range 3500 m, cross 0, altitude 0 (relative capability)
#   launch  = Sanaa  lat 15.3694, lon 44.191, alt 2255 m
#   accept  = success_radius_m 100 (display CEP requirement)
SITE_LAT, SITE_LON, SITE_ALT = 15.333333, 44.183333, 2275.0
REL_RANGE, REL_CROSS, REL_ALT = 3500.0, 0.0, 0.0


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "scenarios.db"
    monkeypatch.setattr(scenarios, "_DB_PATH", db_path)
    scenarios._reset_for_tests()
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    audit._reset_for_tests()
    yield db_path
    scenarios._reset_for_tests()
    audit._reset_for_tests()


def _qabthah_mission_draft() -> dict:
    created = catalog_scenarios.create_from_catalog(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="reference", name=None),
    )
    return scenarios.get_scenario(created.id).mission_draft


def test_catalog_projects_derived_geodetic_seed() -> None:
    mission = _qabthah_mission_draft()
    effective_site_alt_m = mission["launchSite"]["alt_m"]
    assert mission["launchSite"]["altitudeMode"] == "ground"
    assert mission["launchSite"]["elevationProvenance"]["authoritative"] is True

    # The relative capability target is still projected unchanged.
    assert mission["targetRelative"]["range_m"] == pytest.approx(REL_RANGE)
    assert mission["targetType"] == "stationary"

    # A derived geodetic target is seeded for Stage 2.5. It is a CLEAN
    # StationaryTargetSpec (no provenance markers) so the wizard's extra="forbid"
    # validation accepts it; its derived nature is inferred structurally by the
    # run-builder (geodetic target coexisting with targetRelative).
    target = mission["target"]
    assert target["type"] == "stationary"
    assert "derived" not in target
    assert "derivedFrom" not in target
    assert set(target) == {
        "type", "lat_deg", "lon_deg", "alt_m", "facility", "radius_m", "cep_m", "tot_s"
    }

    # Latitude/longitude are exactly the full local projection. Altitude is the
    # operator MSL datum: launch MSL + catalog relative-up altitude. The raw
    # tangent-plane conversion altitude is deliberately not persisted.
    exp_lat, exp_lon, tangent_plane_alt = geodesy.ned_to_geodetic(
        (REL_RANGE, REL_CROSS, -REL_ALT),
        SITE_LAT,
        SITE_LON,
        effective_site_alt_m,
    )
    assert target["lat_deg"] == pytest.approx(exp_lat, abs=1e-9)
    assert target["lon_deg"] == pytest.approx(exp_lon, abs=1e-9)
    assert target["alt_m"] == pytest.approx(
        effective_site_alt_m + REL_ALT,
        abs=1e-9,
    )
    assert target["alt_m"] != pytest.approx(tangent_plane_alt, abs=1e-6)
    # 3 km due north of Sanaa → latitude increases, longitude unchanged.
    assert target["lat_deg"] > SITE_LAT
    assert target["lon_deg"] == pytest.approx(SITE_LON, abs=1e-9)
    # The physical footprint is not fabricated from a grading threshold. The
    # catalog success radius is exposed only as the display CEP requirement.
    assert target["radius_m"] == pytest.approx(0.0)
    assert target["cep_m"] == pytest.approx(100.0)


def test_a1_run_path_stays_relative_not_seeded() -> None:
    # A1 — the engine input is the raw relative NED triple, NOT the geodetic
    # seed round-tripped back through NED (which would differ by the ellipsoidal
    # chord vs geodesic and break parity).
    mission = _qabthah_mission_draft()
    pose = scenario_run_builder._target_pose_from_mission(mission)
    assert pose is not None
    assert pose["position_ned"] == pytest.approx([REL_RANGE, REL_CROSS, -REL_ALT])


def test_raj_ground_target_is_reprojected_from_stable_geodetic_authority() -> None:
    """Launcher and target resolve independent authoritative ground samples."""
    created = catalog_scenarios.create_from_catalog(
        "rocket_canard_warhead_raj",
        catalog_scenarios.CatalogScenarioCreate(mode="reference", name=None),
    )
    mission = scenarios.get_scenario(created.id).mission_draft

    # Both endpoints are terrain-locked at their own coordinates. No relative
    # or NED pose authority may coexist with the target's geodetic authority.
    assert mission["launchSite"]["altitudeMode"] == "ground"
    assert mission["launchSite"]["alt_m"] == pytest.approx(2274.004798560012)
    assert "targetRelative" not in mission
    assert "targetPose" not in mission
    assert mission["target"]["lat_deg"] == pytest.approx(17.248992538712596)
    assert mission["target"]["lon_deg"] == pytest.approx(49.0839220505577)
    assert mission["target"]["alt_m"] == pytest.approx(788.6572225657952)
    assert mission["target"]["radius_m"] == pytest.approx(0.0)
    assert mission["target"]["cep_m"] == pytest.approx(100.0)
    assert mission["target"]["type"] == "stationary"
    assert mission["target"]["altitudeMode"] == "ground"
    assert mission["target"]["elevationProvenance"]["authoritative"] is True
    assert mission["target"]["elevationProvenance"]["sourceTile"] == "N17E049"
    assert mission["target"]["elevationProvenance"]["sampledHeightM"] == pytest.approx(
        788.6572225657952
    )
    assert mission["target"]["facility"] == ""
    assert mission["target"]["tot_s"] is None
    typed_target = missions.StationaryTargetSpec.model_validate(mission["target"])
    assert typed_target.alt_m == pytest.approx(788.6572225657952)
    assert typed_target.altitude_mode == "ground"

    # The run compiler now sends geodetic authority through the backend datum
    # conversion. RunRequest resolves it into the current launch-origin frame.
    payload: dict = {}
    scenario_run_builder._apply_mission_draft(payload, mission)
    target_geodetic = payload["target_geodetic"]
    assert target_geodetic["lat_deg"] == pytest.approx(17.248992538712596)
    assert target_geodetic["lon_deg"] == pytest.approx(49.0839220505577)
    assert target_geodetic["altitude_m"] == pytest.approx(788.6572225657952)
    assert target_geodetic["altitude_reference"] == "msl"
    assert target_geodetic["velocity_ned"] == [0.0, 0.0, 0.0]
    assert target_geodetic["acceleration_ned"] == [0.0, 0.0, 0.0]
    assert target_geodetic["moving"] is False
    assert target_geodetic["is_ground_surface"] is True
    assert target_geodetic["maneuver_kind"] == "constant"
    assert target_geodetic["maneuver_freq_rad_s"] == pytest.approx(0.0)
    request = schemas.RunRequest.model_validate({
        "preset": "rocket_canard_warhead_raj",
        "dt": 0.01,
        "duration": 1.0,
        **payload,
    })
    assert request.target_pose is not None
    assert all(math.isfinite(value) for value in request.target_pose.position_ned)
    assert request.target_pose.position_ned[0] > 200_000.0
    assert request.target_pose.position_ned[1] > 500_000.0
    assert request.target_pose.position_ned[2] < 27_000.0

    moved = dict(mission)
    moved["launchSite"] = {**mission["launchSite"], "alt_m": 2300.0}
    moved_payload: dict = {}
    scenario_run_builder._apply_mission_draft(moved_payload, moved)
    assert moved_payload["target_geodetic"] == payload["target_geodetic"]
    moved_request = schemas.RunRequest.model_validate({
        "preset": "rocket_canard_warhead_raj",
        "dt": 0.01,
        "duration": 1.0,
        **moved_payload,
    })
    assert moved_request.target_pose is not None
    assert moved_request.target_pose.position_ned[2] != pytest.approx(
        request.target_pose.position_ned[2]
    )


def test_raj_target_altitude_mode_changes_runtime_surface_role() -> None:
    entry = rockets._catalog()["rocket_canard_warhead_raj"]
    ground_raw = rockets._load_meta_block(
        entry.rocket_dir / "rocket_properties.yaml"
    )
    absolute_raw = copy.deepcopy(ground_raw)
    absolute_raw["recommended_mission"]["target"]["altitude_mode"] = "absolute"

    ground = catalog_scenarios._mission_draft(
        ground_raw,
        "rocket_canard_warhead_raj",
        "reference",
        scenarios.CatalogCompleteness(ok=True, gaps=[]),
    )
    absolute = catalog_scenarios._mission_draft(
        absolute_raw,
        "rocket_canard_warhead_raj",
        "reference",
        scenarios.CatalogCompleteness(ok=True, gaps=[]),
    )
    ground_payload: dict = {}
    absolute_payload: dict = {}
    scenario_run_builder._apply_mission_draft(ground_payload, ground)
    scenario_run_builder._apply_mission_draft(absolute_payload, absolute)

    assert ground_payload["target_geodetic"]["is_ground_surface"] is True
    assert absolute_payload["target_geodetic"]["is_ground_surface"] is False
    assert ground["target"]["elevationProvenance"]["authoritative"] is True
    assert absolute["target"]["elevationProvenance"] is None


def test_partial_catalog_geodetic_target_fails_loud() -> None:
    raw = {
        "recommended_mission": {
            "target": {"lat_deg": 17.0, "range_m": 565000.0},
            "launch": {},
        }
    }
    with pytest.raises(Exception) as exc_info:
        catalog_scenarios._mission_draft(
            raw, "test-rocket", "reference",
            scenarios.CatalogCompleteness(ok=True, gaps=[]),
        )
    assert "catalog_geodetic_target_incomplete" in str(exc_info.value)


def test_relative_target_is_rotated_by_launch_azimuth() -> None:
    raw = {
        "recommended_mission": {
            "regime": "ballistic",
            "target": {
                "range_m": 3000.0,
                "cross_m": 250.0,
                "altitude_m": 100.0,
            },
            "launch": {
                "mode": "ground",
                "elevation_deg": 33.0,
                "azimuth_deg": 90.0,
                "site": {
                    "siteName": "test",
                    "country": "YE",
                    "lat_deg": SITE_LAT,
                    "lon_deg": SITE_LON,
                    "alt_m": SITE_ALT,
                },
            },
        }
    }
    mission = catalog_scenarios._mission_draft(
        raw,
        "test-rocket",
        "reference",
        scenarios.CatalogCompleteness(ok=True, gaps=[]),
    )
    # A 90° firing azimuth maps downrange onto east; positive cross-range is
    # left/right-frame data and rotates onto negative north.
    assert mission["targetPose"]["position_ned"] == pytest.approx(
        [-250.0, 3000.0, -100.0],
        abs=1e-9,
    )


def test_derived_seed_does_not_alter_run_payload_grading() -> None:
    # Step 5 — the derived seed carries radius_m=100 (from acceptance), but the
    # run-builder must NOT fold it into target_radius_m (that would change the
    # run). Only authored/relative evidence may set grading fields.
    mission = _qabthah_mission_draft()
    payload: dict = {}
    scenario_run_builder._apply_mission_draft(payload, mission)
    assert "target_radius_m" not in payload


def test_no_seed_without_complete_launch_site() -> None:
    # A3 — a relative target with no complete launch origin gets NO seed (no
    # synthetic coordinate). _mission_draft is exercised via a hand-built raw
    # catalog row missing the launch site.
    raw = {
        "recommended_mission": {
            "regime": "ballistic",
            "target": {"range_m": 3000.0, "cross_m": 0.0, "altitude_m": 0.0},
            # launch.site deliberately absent.
            "launch": {"mode": "ground", "elevation_deg": 33.0, "azimuth_deg": 0.0},
        }
    }
    completeness = scenarios.CatalogCompleteness(ok=True, gaps=[])
    mission = catalog_scenarios._mission_draft(
        raw, "test-rocket", "reference", completeness
    )
    assert mission["targetRelative"]["range_m"] == pytest.approx(3000.0)
    # No launch site → no geodetic seed (honest, no fabricated point).
    assert "target" not in mission
    assert "launchSite" not in mission
