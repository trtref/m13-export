"""J-CAT-SCEN.3/11 — catalog scenario builder + journey tests.

The builder is backend-owned: it reads catalog YAML, stamps provenance,
persists a Scenario, and reports missing catalog inputs instead of
inventing launch sites, target geodesy, controllers, or gains.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #1 Rule #13 Rule #16 Rule #62
"""
from __future__ import annotations

import copy
import hashlib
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
    "alice:passa:engineer|approver|viewer,"
    "bob:passb:engineer|approver|viewer",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from m13_py.server import audit, catalog_scenarios, scenarios, vehicles  # noqa: E402
from m13_py.server.app import create_app  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "scenarios.db"
    monkeypatch.setattr(scenarios, "_DB_PATH", db_path)
    scenarios._reset_for_tests()
    # J-R7.RULE76 test-isolation — run journeys append audit entries; point
    # the audit chain at a tmp DB so the suite never replays (or appends to)
    # the developer's on-disk chain.
    monkeypatch.setattr(audit, "_DB_PATH", tmp_path / "audit_chain.db")
    audit._reset_for_tests()
    yield db_path
    scenarios._reset_for_tests()
    audit._reset_for_tests()


def _create(mode: catalog_scenarios.CatalogScenarioMode, name: str | None = None):
    return _create_for("agm88_lite", mode, name)


def _create_for(
    rocket_id: str,
    mode: catalog_scenarios.CatalogScenarioMode,
    name: str | None = None,
):
    return catalog_scenarios.create_from_catalog(
        rocket_id,
        catalog_scenarios.CatalogScenarioCreate(mode=mode, name=name),
    )


def _contains_key(value: object, key: str) -> bool:
    if isinstance(value, dict):
        return key in value or any(_contains_key(v, key) for v in value.values())
    if isinstance(value, list):
        return any(_contains_key(v, key) for v in value)
    return False


def _catalog_tree_hash(rocket_id: str) -> str:
    """Stable hash of a catalog rocket folder; detects forbidden writes."""
    root = ROOT / "web" / "public" / "data" / "rocket_models" / rocket_id
    assert root.is_dir(), f"catalog rocket folder missing: {root}"
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        digest.update(str(path.relative_to(root)).encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def test_reference_from_agm88_is_locked_and_catalog_complete() -> None:
    scenario = _create("reference")

    assert scenario.kind == "catalog-reference"
    assert scenario.locked is True
    assert scenario.source_rocket_id == "agm88_lite"
    assert scenario.catalog_completeness is not None
    assert scenario.catalog_completeness.ok is True
    assert scenario.catalog_completeness.gaps == []

    assert scenario.vehicle_draft["source"] == "clone"
    assert scenario.vehicle_draft["cloneSource"] == "agm88_lite"
    assert scenario.mission_draft["launchSite"]["lat_deg"] == pytest.approx(15.3694)
    assert scenario.mission_draft["launchSite"]["lon_deg"] == pytest.approx(44.191)
    # J-GNC session 6 — a `partial` recommended_gnc still projects the verified
    # stack (nav/control/allocation + the ordered guidance program) so the
    # operator can clone it. Previously the projection bailed on partial,
    # silently dropping the verified stack. The honest verdict rides in
    # `catalogCompleteness.gaps`, not as extra metadata inside the strict
    # GncDraft payload posted to Page 3.7 Review.
    assert "recommendedGncStatus" not in scenario.gnc_draft
    assert "sourceRocketId" not in scenario.gnc_draft
    assert "controlGainTable" not in scenario.gnc_draft
    nav = scenario.gnc_draft["navigation"]
    assert nav["backend"] == "ekf15"
    assert len(nav["q"]) == 15
    assert len(nav["r"]) == 6
    # The sensor-in-the-loop wind campaign verified the catalog's SMC stack.
    # Its authored tuning projects onto control.params while the generic scalar
    # gains remain the persist-schema fallback required by Review/sign.
    ctrl = scenario.gnc_draft["control"]
    assert ctrl["backend"] == "sliding-mode-control"
    assert ctrl["gains"] == {"kp": 1.5, "ki": 0.05, "kd": 0.4}
    assert ctrl["params"]["smc_k_roll"] == 3
    assert ctrl["params"]["smc_k_pitch"] == 10
    assert ctrl["params"]["smc_k_yaw"] == 30
    assert ctrl["params"]["smc_moment_max_yaw"] == pytest.approx(292.43377348)
    assert scenario.gnc_draft["allocation"] == {"backend": "fins"}
    # The ordered program is the exact one certified by the campaign.
    assert scenario.gnc_draft["guidance"]["program"] == [
        {"lawId": "ballistic", "guard": "burnout", "guardValue": None},
        {"lawId": "glide", "guard": "range_to_go_below", "guardValue": 4000},
        {"lawId": "clos", "guard": "manual", "guardValue": None},
    ]
    # Installed seeker hardware does not imply that the verified GNC campaign
    # exercised it. AGM-88's reference uses CLOS and explicitly disables the
    # seeker instead of manufacturing enabled=true + config=null.
    assert scenario.gnc_draft["seeker"] == {"enabled": False, "config": None}
    # The scalar fallback gains are the persist-schema defaults required by
    # Review/sign. The catalog gain table remains provenance metadata, not a
    # stray top-level field in GncDraft.
    assert not _contains_key(scenario.gnc_draft, "controlGainTable")


def test_reference_from_qabthah_projects_catalog_frame_stages_and_mass() -> None:
    scenario = _create_for("Qabthah1", "reference")

    draft = scenario.vehicle_draft
    assert draft["cloneSource"] == "Qabthah1"
    assert draft["physicsLineage"] == {
        "kind": "library-clone",
        "representativeId": "Qabthah1",
        "recordedAt": "",
    }
    assert draft["family"] == "anti_tank_atgm"
    assert draft["missionClass"] == "single-stage"

    # Catalog acceptance is an accuracy gate, not physical target geometry.
    # The old projection copied success_radius_m=100 into radius_m, causing
    # Live Lab to stop at exactly 100 m and grade the tautology 100 <= 100.
    target = scenario.mission_draft["target"]
    assert target["radius_m"] == 0.0
    assert target["cep_m"] == 100.0
    assert scenario.mission_draft["recommendedMissionAcceptance"]["miss_m"] == 24.75

    frame = draft["frame"]
    assert frame["length_m"] == pytest.approx(1.094)
    assert frame["diameter_m"] == pytest.approx(0.13)
    assert frame["finenessRatio"] == pytest.approx(1.094 / 0.13)
    assert frame["wallThicknessMm"] == pytest.approx(2.0)
    assert frame["wingSet"] == {
        "count": 4,
        "root_chord_m": pytest.approx(0.151),
        "tip_chord_m": pytest.approx(0.14),
        "span_m": pytest.approx(0.231),
        "sweep_deg": pytest.approx(0.0),
        "position_from_nose_m": pytest.approx(0.5),
        "incidence_deg": pytest.approx(0.0),
        # J-QABTHAH1-WING-SHAPE-ONLY (2026-07-09) — the wing is SHAPE-ONLY: its
        # lift/drag/moment are already baked into the CFD aero_coeffs.csv, so
        # aero_active=False stops the analytical wing model from re-injecting
        # (double-counting) them at runtime (Rule #34). The geometry still
        # renders + feeds the design-time stack.
        "aero_active": False,
    }

    aero = draft["aerodynamics"]
    assert aero["preset"] == "tactical-tail"
    assert aero["csvGrid"] is None
    assert aero["aeroTableOverrides"] is None
    assert aero["enableHighMachCorrections"] is True
    assert aero["spinBodyDiameterM"] == pytest.approx(0.13)

    # Rule #117 — the geographic target is a display seed. The canonical
    # launch-frame pose survives a no-edit fork byte-for-byte.
    assert scenario.mission_draft["targetPose"] == {
        "position_ned": [3500.0, 0.0, -0.0],
        "velocity_ned": [0.0, 0.0, 0.0],
        "acceleration_ned": [0.0, 0.0, 0.0],
        "moving": False,
    }

    thermal = draft["thermal"]
    assert thermal == {
        "enableAblation": False,
        "ablationMaterial": "carbon-carbon",
        "tpsThicknessMm": pytest.approx(5.0),
        "noseRadiusM": pytest.approx(0.05),
    }

    stages = draft["stages"]
    assert len(stages) == 1
    assert stages[0]["name"] == "main"
    assert stages[0]["role"] == "boost"
    assert stages[0]["separationMode"] == "cold"

    mass = draft["massProperties"]
    assert mass["dry"]["mass_kg"] == pytest.approx(11.11)
    assert mass["wet"]["mass_kg"] == pytest.approx(12.74)
    assert mass["dry"]["cg_x_m"] == pytest.approx(0.5684)
    assert mass["wet"]["cg_x_m"] == pytest.approx(
        (11.11 * 0.5684 + 1.63 * 0.5972) / 12.74
    )


def test_reference_from_lite_model_seeds_frame_without_catalog_wall_thickness() -> None:
    """Regression — a catalog reference must still populate Page 1.2 Frame from
    the catalog length+diameter even when the YAML omits
    ``geometry.wall_thickness_m`` (true for every ``_lite`` model). Pre-fix
    ``_catalog_frame`` dropped the ENTIRE frame in this case, so the operator
    landed on "No frame dimensions yet" despite the data existing in the
    manifest. The wall thickness now falls back to the same structural default
    the Fork path uses (clamped below the body radius)."""
    scenario = _create_for("aim120_amraam_lite", "reference")

    draft = scenario.vehicle_draft
    assert "frame" in draft, "frame must be seeded from catalog length+diameter"

    frame = draft["frame"]
    assert frame["length_m"] == pytest.approx(3.66)
    assert frame["diameter_m"] == pytest.approx(0.178)
    assert frame["finenessRatio"] == pytest.approx(3.66 / 0.178)
    # No geometry.wall_thickness_m in the lite YAML → default 2.0 mm, which is
    # well below the body radius (89 mm) so wall_under_radius cannot trip.
    assert frame["wallThicknessMm"] == pytest.approx(2.0)


def test_customize_from_agm88_is_editable_with_same_provenance() -> None:
    scenario = _create("customize", name="AGM-88 operator fill-in")

    assert scenario.kind == "catalog-customized"
    assert scenario.locked is False
    assert scenario.name == "AGM-88 operator fill-in"
    assert scenario.source_rocket_id == "agm88_lite"
    assert scenario.vehicle_draft["catalogScenarioMode"] == "customize"
    assert scenario.mission_draft["catalogScenarioMode"] == "customize"
    assert scenario.catalog_completeness is not None
    assert scenario.catalog_completeness.ok is True
    assert scenario.catalog_completeness.gaps == []


def test_customize_from_qabthah_seeds_editable_aero_and_wing_data() -> None:
    scenario = _create_for("Qabthah1", "customize", name="Qabthah1 variant")

    assert scenario.kind == "catalog-customized"
    assert scenario.locked is False
    draft = scenario.vehicle_draft
    assert draft["catalogScenarioMode"] == "customize"
    assert draft["frame"]["wingSet"]["root_chord_m"] == pytest.approx(0.151)
    assert draft["aerodynamics"]["preset"] == "tactical-tail"
    assert draft["aerodynamics"]["enableHighMachCorrections"] is True
    assert draft["aerodynamics"]["spinBodyDiameterM"] == pytest.approx(0.13)
    assert draft["thermal"]["enableAblation"] is False
    assert scenario.mission_draft["targetPose"]["position_ned"] == [
        3500.0,
        0.0,
        -0.0,
    ]


def test_qabthah_no_edit_catalog_fork_compiles_identical_effective_run_request() -> None:
    """Rule #117: reference→fork is copy-on-write, not a physics transform."""
    from m13_py.server import scenario_run_builder

    reference = catalog_scenarios.create_from_catalog(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    customized = catalog_scenarios.create_from_catalog(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )

    reference_request = scenario_run_builder.build_run_request(
        catalog_scenarios.hydrate_catalog_reference(reference)
    )
    customized_request = scenario_run_builder.build_run_request(customized)

    assert reference_request.model_dump(mode="json") == customized_request.model_dump(
        mode="json"
    )
    assert reference_request.enable_high_mach_corrections is True
    assert reference_request.atmosphere_profile_id == "raj_v4_bl5t1_legacy"
    assert reference_request.wind_profile == []
    assert reference_request.target_pose is not None
    assert reference_request.target_pose.position_ned == [3500.0, 0.0, -0.0]


def test_catalog_environment_projects_complete_runtime_atmosphere() -> None:
    """Catalog atmosphere, surface air, and wind cannot vanish at compilation."""
    from m13_py.server import scenario_run_builder

    payload: dict[str, object] = {}
    scenario_run_builder._apply_environment_draft(
        payload,
        {
            "atmosphere": "custom",
            "atmosphereProfileId": "tropical_avg_solaravg",
            "surface_temp_c": 31.0,
            "surface_pressure_hpa": 998.0,
            "humidityPct": 73.0,
            "windLayers": [
                {"altitude_m": 250.0, "speed_mps": 12.0, "heading_deg": 90.0}
            ],
        },
    )

    assert payload["atmosphere_profile_id"] == "tropical_avg_solaravg"
    assert payload["surface_temperature_c"] == pytest.approx(31.0)
    assert payload["surface_pressure_hpa"] == pytest.approx(998.0)
    assert payload["humidity_pct"] == pytest.approx(73.0)
    wind_profile = payload["wind_profile"]
    assert isinstance(wind_profile, list) and len(wind_profile) == 1
    assert wind_profile[0] == pytest.approx(
        {
            "altitude_m": 250.0,
            "north_m_s": 0.0,
            "east_m_s": -12.0,
            "down_m_s": 0.0,
        },
        abs=1.0e-12,
    )


def test_legacy_raj_atmosphere_rejects_surface_overlay_by_construction() -> None:
    """The exact old evaluator owns its surface state; no hybrid may be built."""
    from m13_py.server import scenario_run_builder

    payload: dict[str, object] = {}
    scenario_run_builder._apply_environment_draft(
        payload,
        {
            "atmosphere": "custom",
            "atmosphereProfileId": "raj_v4_bl5t1_legacy",
            "surface_temp_c": 31.0,
            "surface_pressure_hpa": 998.0,
            "humidityPct": 73.0,
            "windLayers": [],
        },
    )

    assert payload == {
        "atmosphere_profile_id": "raj_v4_bl5t1_legacy",
        "wind_profile": [],
    }


def test_qabthah_first_fork_edit_transfers_only_edited_run_authority() -> None:
    """Rule #117: editing high-Mach policy must not materialize other fields."""
    from m13_py.server import scenario_run_builder

    reference = catalog_scenarios.build_catalog_scenario(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    forked = catalog_scenarios.build_catalog_scenario(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    vehicle = copy.deepcopy(forked.vehicle_draft)
    vehicle["aerodynamics"]["enableHighMachCorrections"] = False
    edited = forked.model_copy(update={"vehicle_draft": vehicle})

    reference_dump = scenario_run_builder.build_run_request(reference).model_dump(
        mode="json"
    )
    edited_dump = scenario_run_builder.build_run_request(edited).model_dump(
        mode="json"
    )
    differing_fields = [
        key
        for key in sorted(set(reference_dump) | set(edited_dump))
        if reference_dump.get(key) != edited_dump.get(key)
    ]
    assert differing_fields == ["enable_high_mach_corrections"]
    assert edited_dump["enable_high_mach_corrections"] is False


def test_raj_catalog_stage_snapshots_reach_customized_draft_exactly() -> None:
    """Raj v4 stages are configuration snapshots, not equal-length pieces."""
    scenario = _create_for("rocket_canard_warhead_raj", "customize")

    stages = scenario.vehicle_draft["stages"]
    assert len(stages) == 2
    assert stages[0]["length_m"] == pytest.approx(4.219)
    assert stages[1]["length_m"] == pytest.approx(1.567)
    assert "separationTimeS" not in stages[0]
    device = stages[0]["separationDevice"]
    assert device == {
        "enabled": True,
        "thruster_count": 4,
        "force_per_thruster_n": 2500.0,
        "duration_s": 0.04,
        "axial_cant_deg": 0.0,
        "ring_station_from_nose_m": 4.219,
        "ring_radius_m": 0.1985,
        "clocking_offset_deg": 45.0,
    }
    assert stages[1]["separationDevice"] is None
    assert "separationTimeS" not in stages[0]
    assert "separationTimeS" not in stages[1]
    assert stages[0]["finLocation"] == "canard"
    assert stages[1]["finLocation"] == "tail"
    assert stages[0]["finSetId"] == "warhead_control_fins"
    assert stages[1]["finSetId"] == "warhead_control_fins"
    assert stages[0]["massProperties"]["wet"]["mass_kg"] == pytest.approx(
        621.39045
    )
    assert stages[1]["massProperties"]["dry"]["mass_kg"] == pytest.approx(
        107.745184
    )


def test_m397_missing_separation_device_projects_as_absent_typed_payload() -> None:
    """An unauthored optional device is ``None``, never an invalid empty map."""
    scenario = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )

    stages = scenario.vehicle_draft["stages"]
    assert len(stages) == 2
    assert stages[0]["separationDevice"] is None
    assert stages[1]["separationDevice"] is None


def test_m397_reference_preserves_hl2t16_absolute_launch_altitude() -> None:
    """The legacy raw-HAE 1500 m anchor must not be replaced by route DEM."""
    scenario = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )

    launch_site = scenario.mission_draft["launchSite"]
    assert launch_site == {
        "siteName": "L2",
        "lat_deg": pytest.approx(18.09999967),
        "lon_deg": pytest.approx(45.04999967),
        "alt_m": pytest.approx(1500.0),
        "altitudeMode": "absolute",
        "elevationProvenance": None,
    }

    target = scenario.mission_draft["target"]
    assert target["lat_deg"] == pytest.approx(18.95959467907327)
    assert target["lon_deg"] == pytest.approx(47.240160774896964)
    assert target["alt_m"] == pytest.approx(330.0)
    assert target["altitudeMode"] == "absolute"

    # The scenario-mode discriminator belongs to the scenario workspace, not
    # VehicleDraft.  The frontend removes it before POST /api/vehicles; prove
    # that the remaining backend projection is accepted by that exact schema.
    vehicle_draft = copy.deepcopy(scenario.vehicle_draft)
    vehicle_draft.pop("catalogScenarioMode", None)
    vehicles.VehicleDraft.model_validate(vehicle_draft)


def test_m397_effective_request_uses_sealed_hl2t16_frame_authority() -> None:
    """The run consumes artifact NED/raw HAE, not the display MSL projection."""
    from m13_py.server import reference_trajectory, scenario_run_builder
    from m13_py.server._run_request_resolution import resolve_run_request

    scenario = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    request = scenario_run_builder.build_run_request(scenario)

    assert isinstance(request, reference_trajectory.CatalogReferenceRunRequest)
    assert request.launch_mode is not None
    launcher_config = request.launch_mode.launcher_config
    assert launcher_config is not None
    # These are different legacy AERO.CPP quantities: 2.3 m is the final
    # mono-rail transition length; 0.8 m is the tail-to-rear-support offset,
    # which places that support at body station 4.029 - 0.8 = 3.229 m.
    assert launcher_config["support_transition_length_m"] == pytest.approx(2.3)
    assert launcher_config["support_station_from_nose_m"] == pytest.approx(3.229)
    assert request.launch_altitude_m == pytest.approx(1500.0)
    assert request.launch_altitude_hae_m == pytest.approx(1500.0)
    assert request.target_geodetic is None
    assert request.target_pose is not None
    assert request.target_pose.position_ned == [
        96516.5159663041,
        230617.82415057832,
        6073.897585031184,
    ]
    authority = request.catalog_reference_authority
    artifact = reference_trajectory.load_reference_trajectory(
        "rocket_canard_warhead_mex397",
        "m397_hl2t16",
    )
    assert authority.case_id == "m397_hl2t16"
    assert authority.artifact_sha256 == artifact.artifact_sha256
    request_dump = request.model_dump(mode="json")
    assert "catalog_reference_authority" not in request_dump
    assert "catalog_reference_target_bound" not in request_dump

    resolved = resolve_run_request(request).request
    assert isinstance(
        resolved,
        reference_trajectory.CatalogReferenceRunRequest,
    )
    assert resolved.catalog_reference_authority == authority
    assert resolved.launch_altitude_hae_m == pytest.approx(1500.0)
    assert resolved.target_pose == request.target_pose


def test_m397_raw_hae_authority_is_not_a_public_run_request_escape() -> None:
    """Only the internal hash-bound subtype may disagree with EGM96 MSL."""
    from m13_py.server import scenario_run_builder
    from m13_py.server.schemas import RunRequest

    scenario = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    effective = scenario_run_builder.build_run_request(scenario)
    public_payload = effective.model_dump(mode="python")

    with pytest.raises(ValidationError, match="configured geoid model"):
        RunRequest.model_validate(public_payload)

    public_payload["launch_altitude_hae_m"] = None
    public_payload["catalog_reference_authority"] = (
        effective.catalog_reference_authority.model_dump(mode="python")
    )
    with pytest.raises(ValidationError) as exc_info:
        RunRequest.model_validate(public_payload)
    assert any(
        error["type"] == "extra_forbidden"
        and error["loc"] == ("catalog_reference_authority",)
        for error in exc_info.value.errors()
    )


def test_m397_no_edit_fork_preserves_full_effective_run_request() -> None:
    """Rule #117 covers the sealed launch datum and exact target as one unit."""
    from m13_py.server import scenario_run_builder

    reference = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    forked = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )

    reference_request = scenario_run_builder.build_run_request(reference)
    fork_request = scenario_run_builder.build_run_request(forked)
    assert reference_request.model_dump(mode="json") == fork_request.model_dump(
        mode="json"
    )


def test_m397_launch_edit_releases_sealed_origin_and_reprojects_target() -> None:
    """An edited origin cannot retain either raw HAE or old-frame target NED."""
    from m13_py.server import reference_trajectory, scenario_run_builder

    forked = catalog_scenarios.build_catalog_scenario(
        "rocket_canard_warhead_mex397",
        catalog_scenarios.CatalogScenarioCreate(mode="customize"),
    )
    mission = copy.deepcopy(forked.mission_draft)
    mission["launchSite"]["alt_m"] = 1499.0
    edited = forked.model_copy(update={"mission_draft": mission})

    request = scenario_run_builder.build_run_request(edited)
    assert not isinstance(
        request,
        reference_trajectory.CatalogReferenceRunRequest,
    )
    assert request.launch_altitude_hae_m != pytest.approx(1500.0)
    assert request.target_pose is not None
    assert request.target_pose.position_ned != [
        96516.5159663041,
        230617.82415057832,
        6073.897585031184,
    ]


def test_catalog_scenario_is_durable_after_restart() -> None:
    scenario = _create("reference")

    scenarios._simulate_restart_for_tests()

    fetched = scenarios.get_scenario(scenario.id)
    assert fetched.id == scenario.id
    assert fetched.kind == "catalog-reference"
    assert fetched.source_rocket_id == "agm88_lite"


def test_unknown_rocket_returns_structured_404() -> None:
    with pytest.raises(HTTPException) as caught:
        catalog_scenarios.create_from_catalog(
            "not_a_catalog_rocket",
            catalog_scenarios.CatalogScenarioCreate(mode="reference"),
        )

    assert caught.value.status_code == 404
    assert caught.value.detail == {
        "reason": "rocket_not_found",
        "id": "not_a_catalog_rocket",
    }


def test_catalog_create_body_rejects_client_authored_drafts() -> None:
    with pytest.raises(ValidationError) as caught:
        catalog_scenarios.CatalogScenarioCreate.model_validate(
            {
                "mode": "reference",
                "vehicleDraft": {"cloneSource": "agm88_lite"},
            }
        )

    assert any(e.get("type") == "extra_forbidden" for e in caught.value.errors())


def test_from_catalog_route_mounts_before_dynamic_scenario_id_route() -> None:
    app = create_app()
    route_paths = [
        getattr(route, "path", "")
        for route in app.routes
        if getattr(route, "path", "").startswith("/api/scenarios")
    ]

    assert "/api/scenarios/from-catalog/{rocket_id}" in route_paths
    assert "/api/scenarios/{sid}" in route_paths
    assert route_paths.index("/api/scenarios/from-catalog/{rocket_id}") < route_paths.index(
        "/api/scenarios/{sid}"
    )


def test_catalog_library_to_saved_scenario_run_journey_preserves_catalog_files() -> None:
    """J-CAT-SCEN.11 backend journey: Library → Scenario → Run.

    This mirrors the operator path without a browser:

      1. Library starts a locked catalog reference.
      2. Backend exposes catalog gaps and rejects draft edits.
      3. Operator starts a customized copy.
      4. Operator saves non-default launch-site / mass / GNC choices as a
         regular scenario.
      5. Scenario Library opens the saved scenario and dispatches `/run`.
      6. The RunRequest / runResponse echo the non-default choices.
      7. The AGM-88 catalog folder is byte-for-byte unchanged.

    The dispatcher is injected only to capture the RunRequest and keep the
    test focused on the catalog/scenario/replay wire; C++ run fidelity is
    covered by the existing `/api/runs` journey suites.
    """

    catalog_before = _catalog_tree_hash("agm88_lite")
    client = TestClient(create_app())

    # 1–3. Library action: Simulate catalog data.
    ref_response = client.post(
        "/api/scenarios/from-catalog/agm88_lite",
        json={"mode": "reference"},
    )
    assert ref_response.status_code == 201, ref_response.text
    ref = ref_response.json()
    assert ref["kind"] == "catalog-reference"
    assert ref["locked"] is True
    assert ref["sourceRocketId"] == "agm88_lite"
    assert ref["catalogCompleteness"]["ok"] is True
    assert ref["catalogCompleteness"]["gaps"] == []

    locked_edit = client.put(
        f"/api/scenarios/{ref['id']}",
        json={"vehicleDraft": {"cloneSource": "forbidden-client-write"}},
    )
    assert locked_edit.status_code == 409, locked_edit.text
    assert locked_edit.json()["detail"]["reason"] == "catalog_reference_locked"

    # 4. Library action: Customize.
    custom_response = client.post(
        "/api/scenarios/from-catalog/agm88_lite",
        json={"mode": "customize", "name": "AGM-88 operator customize seed"},
    )
    assert custom_response.status_code == 201, custom_response.text
    custom = custom_response.json()
    assert custom["kind"] == "catalog-customized"
    assert custom["locked"] is False

    # 5–6. Operator authors non-default choices and saves a scenario.
    vehicle = dict(custom["vehicleDraft"])
    vehicle.update(
        {
            "family": "cruise_missile",
            "missionClass": "two-stage",
            "payloadMassKg": 7.5,
            "massProperties": {
                "wet": {
                    "mass_kg": 91.0,
                    "cg_x_m": 1.6,
                    "inertia_kgm2": [1.2, 2.3, 2.4],
                },
                "dry": {
                    "mass_kg": 42.0,
                    "cg_x_m": 1.4,
                    "inertia_kgm2": [1.0, 1.8, 1.9],
                },
            },
        }
    )
    mission = dict(custom["missionDraft"])
    # This direct backend fixture emulates the UI's first target edit. The
    # catalog's explicit targetPose remains authoritative until that edit, so
    # remove it before authoring targetRelative just as the target composer
    # does.
    mission.pop("targetPose", None)
    mission.update(
        {
            "missionType": "intercept",
            "launchSite": {
                "siteName": "White Sands non-default pad",
                "lat_deg": 31.75,
                "lon_deg": -106.48,
                "alt_m": 1450.0,
            },
            "launchSetup": {"elevation_deg": 12.0, "azimuth_deg": 87.0},
            "targetRelative": {
                "range_m": 1850.0,
                "cross_range_m": 120.0,
                "altitude_m": 250.0,
                "velocity_ned": [15.0, -2.0, 0.0],
            },
            "target": {"type": "stationary", "cep_m": 18.0, "radius_m": 4.0},
            "success": {
                "success": {"miss_distance_m": 9.0, "time_of_flight_s": 11.5}
            },
        }
    )
    gnc = dict(custom["gncDraft"])
    gnc.update(
        {
            "navigation": {"backend": "ekf15", "params": {"ekf_q_diag": [0.1, 0.2, 0.3, 0.4]}},
            "guidance": {
                "backend": "pn",
                # J-GNC session 6 — guidance is authored as an explicit program
                # (the removed perPhase map would 422 on the run wire): boost
                # pitch-program until burnout, then apn to end-of-flight.
                "program": [
                    {"lawId": "pitch-program", "guard": "burnout", "guardValue": None},
                    {"lawId": "apn", "guard": "manual", "guardValue": None},
                ],
                "params": {"pn_gain": 4.5},
            },
            "control": {"backend": "pid-cascade", "params": {"pid_kp": 3.0}},
            "allocation": {"backend": "fins"},
        }
    )
    saved_response = client.post(
        "/api/scenarios",
        json={
            "name": "AGM-88 J-CAT-SCEN.11 saved journey",
            "notes": "backend e2e closure; catalog must remain immutable",
            "vehicleDraft": vehicle,
            "missionDraft": mission,
            "gncDraft": gnc,
            "simDraft": {
                "config": {"dt_s": 0.02, "end_time_s": 19.0, "integrator": "rk4"},
                "runOverrides": {"gLoadMax": 42.0, "strictPhysicsCheck": True},
            },
        },
    )
    assert saved_response.status_code == 201, saved_response.text
    saved = saved_response.json()
    assert saved["kind"] == "user-saved"

    # 7. Scenario Library open/read path.
    library_response = client.get("/api/scenarios")
    assert library_response.status_code == 200, library_response.text
    assert any(row["id"] == saved["id"] for row in library_response.json())
    opened_response = client.get(f"/api/scenarios/{saved['id']}")
    assert opened_response.status_code == 200, opened_response.text
    opened = opened_response.json()
    assert opened["missionDraft"]["launchSite"]["lat_deg"] == pytest.approx(31.75)
    # The authored program round-trips; its terminal segment is apn.
    assert opened["gncDraft"]["guidance"]["program"][-1]["lawId"] == "apn"

    # 8–9. Replay through the scenario endpoint; capture the exact
    # backend-built RunRequest and echo it into runResponse.
    captured = []
    captured_transport = []

    def _dispatcher(req, **transport):
        captured.append(req)
        captured_transport.append(transport)
        return {
            "run_id": "catalog-scenario-e2e-run",
            "preset": req.preset,
            "duration": req.duration,
            "request_echo": {
                "launch_latitude_deg": req.launch_latitude_deg,
                "guidance_backend": req.guidance_backend,
                # J-GNC session 6 — the run wire carries guidance_program (an
                # ordered list of GuidancePhaseSpec); the terminal law is the
                # last segment. guidance_per_phase was removed (server 422s it).
                "terminal_guidance": req.guidance_program[-1].law_id,
                "target_position_ned": req.target_pose.position_ned,
                "strict_physics_check": req.strict_physics_check,
            },
        }

    scenarios.set_run_dispatcher(_dispatcher)
    run_response = client.post(
        f"/api/scenarios/{saved['id']}/run",
        headers={
            "X-Jihad-Run-Id": "run-scenario-e2e",
            "X-Jihad-Run-Group": "gnc-live-lab-e2e",
            "X-Jihad-Response-Profile": "full",
        },
    )
    assert run_response.status_code == 200, run_response.text
    run_body = run_response.json()
    assert run_body["scenarioId"] == saved["id"]
    assert run_body["runId"] == "catalog-scenario-e2e-run"
    echo = run_body["runResponse"]["request_echo"]
    assert echo["launch_latitude_deg"] == pytest.approx(31.75)
    assert "payload_mass_kg" not in echo
    assert not hasattr(captured[0], "payload_mass_kg")
    assert echo["guidance_backend"] == "pn"
    assert echo["terminal_guidance"] == "apn"
    assert echo["target_position_ned"] == pytest.approx([1850.0, 120.0, -250.0])
    assert echo["strict_physics_check"] is True
    assert len(captured) == 1
    assert captured_transport == [
        {
            "operation_id": "run-scenario-e2e",
            "operation_group": "gnc-live-lab-e2e",
            "response_profile": "full",
        }
    ]

    reopened_response = client.get(f"/api/scenarios/{saved['id']}")
    assert reopened_response.status_code == 200, reopened_response.text
    assert reopened_response.json()["lastRunId"] == "catalog-scenario-e2e-run"

    # 10. Catalog source remains immutable.
    assert _catalog_tree_hash("agm88_lite") == catalog_before


# ---------------------------------------------------------------------------
# J-QABTHAH1-BOOSTPID-WIRE (2026-07-09) — the boost-alt-hold PID gains that the
# Qabthah1 acceptance record credits for the HIT (kp=0.20, cmd_limit=5°,
# direct_fin=True) must reach the run wire through the PRODUCTION catalog
# projection. Before this fix, `catalog_scenarios._gnc_draft` never projected
# them and `scenario_run_builder._apply_gnc_draft` never forwarded them, so the
# locked catalog reference silently flew the C++ BoostAltHoldGuidance defaults
# and the catalog's own verified 2.7 m intercept was unreachable (min_range
# jumped to ~400 m). This guards the closed wire (Rule #55 + Rule #99 + Rule
# #15 recurrence-prevention). If any of the three params is dropped again this
# test goes RED.
# ---------------------------------------------------------------------------
def _qabthah1_reference_run_request():
    """Build the Qabthah1 locked catalog reference RunRequest through the same
    production path the ``POST /api/scenarios/{id}/run`` endpoint uses (hydrate
    the live catalog projection, then build the run request)."""
    from m13_py.server import scenario_run_builder

    record = catalog_scenarios.create_from_catalog(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    hydrated = catalog_scenarios.hydrate_catalog_reference(record)
    return scenario_run_builder.build_run_request(hydrated)


def test_qabthah1_catalog_boost_pid_reaches_run_wire() -> None:
    # J-QABTHAH1-RADIAL-P90 — the boost/terminal attitude route and its
    # catalog-authored authority mapping must survive the complete projection.
    req = _qabthah1_reference_run_request()
    assert req.success_radius_m == pytest.approx(100.0)
    assert req.target_radius_m is None, (
        "catalog accuracy threshold leaked into physical target radius; "
        "the run would terminate at exactly 100 m before resolving CPA"
    )
    gp = req.guidance_params
    assert gp is not None, "catalog guidance tuning dropped entirely"
    assert gp.boost_alt_hold_altitude_m == pytest.approx(200.0), (
        "boost-alt-hold setpoint lost on the catalog→run wire"
    )
    assert gp.boost_alt_hold_direct_fin_output is False, (
        "accepted guidance route must preserve the attitude/bearing command"
    )
    assert gp.pn_biased_k_att_rad_per_mps2 == pytest.approx(0.04)
    assert gp.pn_biased_att_bias_limit_rad == pytest.approx(0.52)
    assert gp.boost_alt_hold_kp == pytest.approx(0.15075)
    assert gp.boost_alt_hold_cmd_limit_rad == pytest.approx(0.174533)
    cp = req.control_params
    assert cp is not None, "catalog control tuning dropped entirely"
    assert cp.kp_pitch == pytest.approx(8.0)
    assert cp.kp_yaw == pytest.approx(8.0)
    assert cp.k_att_pitch == pytest.approx(8.0)
    assert cp.k_att_yaw == pytest.approx(8.0)
    assert cp.moment_max_pitch == pytest.approx(20.0)
    assert cp.moment_max_yaw == pytest.approx(20.0)
    assert cp.alt_hold_kp_per_qbar == pytest.approx(0.0)
    assert cp.alt_hold_direct_fin_output is False


def test_qabthah1_catalog_boost_pid_projected_onto_draft() -> None:
    """The projection surfaces the accepted boost/PN attitude recipe."""
    record = catalog_scenarios.create_from_catalog(
        "Qabthah1",
        catalog_scenarios.CatalogScenarioCreate(mode="reference"),
    )
    hydrated = catalog_scenarios.hydrate_catalog_reference(record)
    guidance = hydrated.gnc_draft["guidance"]
    assert guidance["boostAltHoldAltitudeM"] == pytest.approx(200.0)
    assert guidance["boostAltHoldDirectFinOutput"] is False
    assert guidance["pnBiasedKAttRadPerMps2"] == pytest.approx(0.04)
    assert guidance["pnBiasedAttBiasLimitRad"] == pytest.approx(0.52)
    control = hydrated.gnc_draft["control"]
    params = control["params"]
    assert params["kp_pitch"] == pytest.approx(8.0)
    assert params["k_att_pitch"] == pytest.approx(8.0)
    assert params["moment_max_pitch"] == pytest.approx(20.0)
    assert params["alt_hold_kp_per_qbar"] == pytest.approx(0.0)
    assert params["alt_hold_direct_fin_output"] is False
    fin_servo = hydrated.gnc_draft["actuators"]["finServoModel"]
    assert fin_servo["source"] == "catalog"
    assert fin_servo["catalogRef"] == "recommended_gnc.actuator_model"
    assert fin_servo["tauServoS"] == pytest.approx(0.025)
