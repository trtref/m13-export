"""J-CAT-SCEN.5 - scenario replay fidelity.

The scenario run endpoint must dispatch through the real RunRequest surface,
not the old accepted_no_dispatch stub. These tests inject a fake dispatcher so
they can inspect the exact RunRequest without running a full simulation.

@req SR-DSN-SCENARIO-PERSIST-006 Rule #13 Rule #16
"""

from __future__ import annotations

import os
import sys
import importlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

os.environ.setdefault(
    "JIHAD_AUDIT_SIGNING_KEY",
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

from m13_py.server import scenarios  # noqa: E402
from m13_py.server.scenario_run_builder import _apply_gnc_draft  # noqa: E402

server_app = importlib.import_module("m13_py.server.app")


def test_sensor_noise_multipliers_expand_to_runtime_navigation_channels() -> None:
    payload: dict = {}
    _apply_gnc_draft(
        payload,
        {
            "navigation": {"backend": "ekf15"},
            "sensors": {
                "noiseMultipliers": {
                    "imu": 2.0,
                    "gps": 10.0,
                    "baro": 3.0,
                    "mag": 4.0,
                }
            },
        },
    )

    assert payload["navigation_params"]["sensor_noise_multipliers"] == {
        "imu_accel": 2.0,
        "imu_gyro": 2.0,
        "gps_pos": 10.0,
        "gps_vel": 10.0,
        "baro": 3.0,
        "mag": 4.0,
    }


def test_explicit_runtime_sensor_channels_override_card_projection() -> None:
    payload: dict = {}
    explicit = {"gps_pos": 7.0, "gps_vel": 8.0}
    _apply_gnc_draft(
        payload,
        {
            "navigation": {"backend": "ekf15"},
            "navigationParams": {"sensor_noise_multipliers": explicit},
            "sensors": {"noiseMultipliers": {"gps": 10.0}},
        },
    )

    assert payload["navigation_params"]["sensor_noise_multipliers"] == explicit


def test_discrete_commands_reach_scenario_run_wire_without_vehicle_timing() -> None:
    payload: dict = {}
    commands = {
        "schemaVersion": "m13.gnc-discrete-commands.v2",
        "transitions": [
            {
                "stageNumber": 1,
                "separationTrigger": "condition_set",
                "conditions": {
                    "operator": "any",
                    "minimumStageElapsedS": 5.0,
                    "dynamicPressureBelowPa": 3000.0,
                    "elapsedTimeAtLeastS": 80.0,
                    "verticalVelocityBelowMS": 0.0,
                    "burnoutEnabled": False,
                },
                "sequence": {
                    "stopControlToBeltS": 0.03,
                    "beltToPushS": 0.05,
                    "pushToSeparationS": 0.0,
                },
                "ignitionDelayS": 0.226,
            }
        ],
    }

    _apply_gnc_draft(payload, {"discreteCommands": commands})

    assert payload["gnc_discrete_commands"] == commands
    assert "stages_override" not in payload


def test_fused_scenario_forwards_atomic_mission_reference_package() -> None:
    payload: dict = {}
    tables = {
        "boost_pitch_schedule_s": [0.0, 1.0],
        "boost_pitch_schedule_deg": [64.0, 63.0],
        "boost_bearing_schedule_deg": [67.2, 67.1],
        "boost_lateral_schedule_s": [0.0, 1.0],
        "boost_lateral_position_m": [0.0, -0.5],
        "boost_lateral_velocity_m_s": [0.0, -1.0],
        "boost_lateral_k_vz": 20.0,
        "boost_lateral_firing_azimuth_deg": 67.2,
        "boost_lateral_cross_track_sign": 1.0,
    }
    binding = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": "rocket_canard_warhead_raj",
        "caseId": "raj_v4_bl5t1",
        "artifactSha256": "a" * 64,
        "sourceArtifactSha256": "b" * 64,
        "missionSolveRequestSha256": "c" * 64,
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": False,
        "appliedComponents": ["attitude_schedule", "lateral_reference"],
        "missingComponents": [
            "reference_path",
            "guidance_correction",
            "burnout_reference",
        ],
    }

    _apply_gnc_draft(
        payload,
        {
            "gncMode": "fused-reserve",
            # A saved draft may retain these pages after the mode switch. They
            # are not runtime inputs once the fused authority is selected.
            "guidance": {
                "backend": "pn",
                "program": [{"lawId": "pitch-program", "guard": "manual"}],
                "params": {"pitch_program_schedule_s": [0.0, 1.0]},
            },
            "control": {
                "backend": "three-loop",
                "params": {"three_loop_k_a": 99.0},
                "gainScheduleEnabled": True,
            },
            "allocation": {
                "backend": "fins",
                "params": {"blender_q_low_pa": 10.0},
            },
            "frgParams": tables,
            "guidanceReferencePackage": binding,
        },
    )

    assert payload["gnc_mode"] == "fused_reserve"
    assert payload["frg_params"] == tables
    assert payload["guidance_reference_package"] == binding
    for field in (
        "guidance_backend",
        "guidance_program",
        "guidance_params",
        "control_backend",
        "control_params",
        "gain_schedule_enabled",
        "allocation_backend",
        "allocation_params",
    ):
        assert field not in payload


def test_scenario_replay_forwards_signed_vehicle_identity(isolated_db) -> None:
    scenario = _customized_scenario().model_copy(
        update={"id": "signed-source-replay", "source_vehicle_id": "veh-signed"}
    )
    _store(scenario)
    captured = []
    scenarios.set_run_dispatcher(lambda req: captured.append(req) or _FakeRunResponse())

    scenarios.run_scenario(scenario.id)

    assert captured[0].vehicle_id == "veh-signed"


class _FakeRunResponse:
    run_id = "run-from-fake-dispatcher"


@pytest.fixture()
def isolated_db(tmp_path, monkeypatch) -> Iterator[Path]:
    db_path = tmp_path / "scenarios.db"
    monkeypatch.setattr(scenarios, "_DB_PATH", db_path)
    scenarios.set_run_dispatcher(None)
    scenarios._reset_for_tests()
    yield db_path
    scenarios.set_run_dispatcher(None)
    scenarios._reset_for_tests()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _store(scenario: scenarios.Scenario) -> scenarios.Scenario:
    return scenarios._store_server_scenario(scenario)


def _mass_anchor(mass_kg: float, cg_x_m: float) -> dict:
    return {
        "mass_kg": mass_kg,
        "cg_x_m": cg_x_m,
        "inertia_kgm2": [1.2, 2.3, 2.4],
    }


def _customized_scenario() -> scenarios.Scenario:
    now = _now()
    return scenarios.Scenario(
        id="customized-run-fidelity",
        name="Customized run fidelity",
        notes="non-default replay",
        kind="catalog-customized",
        source_rocket_id="agm88_lite",
        locked=False,
        created_at=now,
        updated_at=now,
        last_run_id=None,
        vehicle_draft={
            "cloneSource": "agm88_lite",
            "family": "cruise_missile",
            "missionClass": "two-stage",
            "payloadMassKg": 7.5,
            "frame": {
                "length_m": 4.2,
                "diameter_m": 0.32,
                "wallThicknessMm": 1.7,
            },
            "massProperties": {
                "wet": _mass_anchor(91.0, 1.6),
                "dry": _mass_anchor(42.0, 1.4),
            },
            "stagesOverride": [
                {
                    "name": "Booster",
                    "mass_dry_kg": 14.0,
                    "mass_propellant_kg": 24.0,
                    "burn_time_s": 3.5,
                    "nominal_thrust_n": 5000.0,
                    "isp_s": 235.0,
                    "length_m": 1.2,
                },
                {
                    "name": "Sustainer",
                    "mass_dry_kg": 10.0,
                    "mass_propellant_kg": 16.0,
                    "burn_time_s": 8.0,
                    "nominal_thrust_n": 1800.0,
                    "isp_s": 250.0,
                    "length_m": 2.0,
                },
            ],
        },
        mission_draft={
            "missionType": "intercept",
            "launchSite": {"alt_m": 1450.0, "lat_deg": 31.75},
            "launchSetup": {"elevation_deg": 78.0, "azimuth_deg": 87.0},
            "targetRelative": {
                "range_m": 1850.0,
                "cross_range_m": 120.0,
                "altitude_m": 250.0,
                "velocity_ned": [15.0, -2.0, 0.0],
            },
            "target": {
                "type": "stationary",
                "cep_m": 18.0,
                "radius_m": 4.0,
                "tot_s": 12.0,
            },
            "success": {
                "success": {
                    "miss_distance_m": 9.0,
                    "time_of_flight_s": 11.5,
                    "min_terminal_velocity_mps": 220.0,
                }
            },
        },
        gnc_draft={
            "navigation": {"backend": "ekf15", "params": {"ekf_q_diag": [0.1, 0.2, 0.3, 0.4]}},
            "guidance": {
                "backend": "pn",
                "program": [
                    {"lawId": "pitch-program", "guard": "burnout"},
                    {"lawId": "pn", "guard": "manual"},
                ],
                "params": {"pn_gain": 4.5},
            },
            "control": {"backend": "pid-cascade", "params": {"pid_kp": 3.0, "pid_kd": 0.2}},
            "allocation": {
                "backend": "fins",
                "params": {"blender_q_low_pa": 150.0, "blender_q_high_pa": 1200.0},
            },
        },
        sim_draft={
            "config": {"dt_s": 0.02, "end_time_s": 19.0, "integrator": "rk4"},
            "runOverrides": {"gLoadMax": 42.0, "strictPhysicsCheck": True},
        },
    )


def test_customized_scenario_dispatches_non_default_run_request(isolated_db) -> None:
    scenario = _store(_customized_scenario())
    captured = []

    def _dispatcher(req):
        captured.append(req)
        return _FakeRunResponse()

    scenarios.set_run_dispatcher(_dispatcher)

    response = scenarios.run_scenario(scenario.id)

    assert response.status == "dispatched"
    assert response.deferred_to is None
    assert response.run_id == "run-from-fake-dispatcher"
    assert scenarios.get_scenario(scenario.id).last_run_id == response.run_id
    assert len(captured) == 1
    req = captured[0]
    assert req.preset == "agm88_lite"
    assert req.dt == pytest.approx(0.02)
    assert req.duration == pytest.approx(19.0)
    assert req.g_load_max == pytest.approx(42.0)
    assert req.strict_physics_check is True
    assert req.launch_altitude_m == pytest.approx(1450.0)
    assert req.launch_latitude_deg == pytest.approx(31.75)
    assert req.launch_pitch_deg == pytest.approx(78.0)
    assert req.launch_heading_deg == pytest.approx(87.0)
    assert req.target_pose.position_ned == pytest.approx([1850.0, 120.0, -250.0])
    assert req.target_pose.velocity_ned == pytest.approx([15.0, -2.0, 0.0])
    assert req.target_pose.moving is True
    assert req.success_radius_m == pytest.approx(9.0)
    assert req.success_tof_s == pytest.approx(11.5)
    assert req.target_radius_m == pytest.approx(4.0)
    assert req.min_terminal_velocity_mps == pytest.approx(220.0)
    assert req.vehicle_family == "cruise_missile"
    assert req.vehicle_mission_class == "two-stage"
    assert not hasattr(req, "payload_mass_kg")
    assert req.geometry_override.length_m == pytest.approx(4.2)
    assert req.stages_override[0].name == "Booster"
    assert req.stages_override[1].mass_propellant_kg == pytest.approx(16.0)
    assert req.mass_override is None
    assert req.navigation_backend == "ekf15"
    assert req.guidance_backend == "pn"
    # guidance_program is the only sequencing path (legacy per_phase removed).
    assert req.guidance_program[0].law_id == "pitch-program"
    assert req.guidance_program[-1].law_id == "pn"
    assert req.control_backend == "pid-cascade"
    assert req.allocation_backend == "fins"
    assert req.guidance_params.pn_gain == pytest.approx(4.5)
    assert req.control_params.pid_kp == pytest.approx(3.0)
    assert req.navigation_params.ekf_q_diag == pytest.approx([0.1, 0.2, 0.3, 0.4])
    assert req.allocation_params.blender_q_high_pa == pytest.approx(1200.0)


def test_locked_catalog_reference_wires_catalog_runtime_params(isolated_db) -> None:
    # J-CAT-RUNTIME-WIRE — a locked catalog-reference hydrates its drafts LIVE
    # from the rocket data folder, so the reference must point at a rocket whose
    # catalog is actually complete. agm88_lite is `partial` (see
    # test_incomplete_locked_catalog_reference_fails_before_dispatch), so we
    # use Qabthah1 (the reference test article, complete catalog → ok=True).
    # The hand-set thin drafts below are ignored (the LIVE projection rebuilds
    # them). The preset supplies the AIRFRAME (so vehicle overrides stay None),
    # but the catalog's LAUNCH geometry, TARGET, GNC + SENSORS are wired into
    # the run — not preset-only (that was the pre-fix vertical-lob bug).
    now = _now()
    scenario = _store(
        scenarios.Scenario(
            id="locked-complete-reference",
            name="Locked complete reference",
            notes="",
            kind="catalog-reference",
            source_rocket_id="Qabthah1",
            locked=True,
            catalog_completeness=scenarios.CatalogCompleteness(ok=True, gaps=[]),
            created_at=now,
            updated_at=now,
            last_run_id=None,
            vehicle_draft={"cloneSource": "Qabthah1"},
            mission_draft={},
            gnc_draft={},
            sim_draft=None,
        )
    )
    captured = []
    scenarios.set_run_dispatcher(lambda req: captured.append(req) or _FakeRunResponse())

    response = scenarios.run_scenario(
        scenario.id,
        scenarios.ScenarioRunOptions(
            round_earth_gravity_model="wgs84_j2",
        ),
    )

    assert response.status == "dispatched"
    req = captured[0]
    assert req.preset == "Qabthah1"
    assert req.integration_frame == "ecef"
    assert req.round_earth_gravity_model == "wgs84_j2"
    # Preset is the airframe truth → no vehicle overrides from the locked ref.
    assert req.geometry_override is None
    assert req.mass_override is None
    assert req.stages_override is None
    # Catalog run-time params ARE wired: Qabthah1's verified M130-mirror loft
    # is 20° from HORIZONTAL (J-M130-SITE-ALT-FIX 2026-07-04) →
    # launch_pitch_deg 20 (J-LAUNCH-ELEVATION-UNIFY — the catalog
    # elevation_deg flows through unchanged), relative 3.5 km → target_pose,
    # ekf15 nav + library sensors.
    assert req.launch_pitch_deg == pytest.approx(20.0)
    assert req.target_pose is not None
    assert req.target_pose.position_ned[0] == pytest.approx(3500.0)
    assert req.navigation_backend == "ekf15"
    assert req.sensors is not None
    assert req.sensors.mode == "library"


def test_locked_catalog_reference_projects_mission_adoption_server_side(
    isolated_db,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = _now()
    scenario = _store(
        scenarios.Scenario(
            id="locked-mission-reference-overlay",
            name="Locked Mission reference overlay",
            notes="",
            kind="catalog-reference",
            source_rocket_id="rocket_canard_warhead_raj",
            locked=True,
            catalog_completeness=scenarios.CatalogCompleteness(ok=True, gaps=[]),
            created_at=now,
            updated_at=now,
            last_run_id=None,
            vehicle_draft={"cloneSource": "rocket_canard_warhead_raj"},
            mission_draft={},
            gnc_draft={},
            sim_draft=None,
        )
    )
    projected = {
        "guidanceReferencePackage": {
            "schema": "jih-m13-guidance-reference-package-binding.v1",
            "rocketId": "rocket_canard_warhead_raj",
            "caseId": "case-server-owned",
            "artifactSha256": "a" * 64,
            "sourceArtifactSha256": "b" * 64,
            "missionSolveRequestSha256": "c" * 64,
            "readyForGuidanceReplay": True,
            "readyForControlTuningReference": False,
            "appliedComponents": ["attitude_schedule", "lateral_reference"],
            "missingComponents": [],
        },
        "frgParams": {
            "boost_pitch_schedule_s": [0.0, 1.0],
            "boost_pitch_schedule_deg": [20.0, 19.0],
            "boost_bearing_schedule_deg": [0.0, 0.0],
            "boost_lateral_schedule_s": [0.0, 1.0],
            "boost_lateral_position_m": [0.0, 0.0],
            "boost_lateral_velocity_m_s": [0.0, 0.0],
            "boost_lateral_k_vz": 20.0,
            "boost_lateral_firing_azimuth_deg": 0.0,
            "boost_lateral_cross_track_sign": 1.0,
        },
    }
    calls = []

    def project(**kwargs):
        calls.append(kwargs)
        return {
            **projected,
            "frgParams": {
                **(kwargs["existing_frg_params"] or {}),
                **projected["frgParams"],
            },
        }

    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.build_mission_runtime_reference_patch",
        project,
    )
    captured = []
    scenarios.set_run_dispatcher(lambda req: captured.append(req) or _FakeRunResponse())

    scenarios.run_scenario(
        scenario.id,
        scenarios.ScenarioRunOptions(
            mission_id="mission-adopted-raj",
            round_earth_gravity_model="firing_frame_j2",
        ),
    )

    assert len(calls) == 1
    assert calls[0]["mission_id"] == "mission-adopted-raj"
    assert calls[0]["preset"] == "rocket_canard_warhead_raj"
    assert calls[0]["existing_frg_params"] is None
    assert captured[0].guidance_reference_package.artifact_sha256 == "a" * 64
    assert captured[0].frg_params.boost_pitch_schedule_deg == [20.0, 19.0]
    assert captured[0].target_geodetic is not None
    assert captured[0].target_pose is not None


def test_mission_reference_option_rejected_for_editable_scenario(isolated_db) -> None:
    scenario = _store(_customized_scenario())
    scenarios.set_run_dispatcher(lambda _req: pytest.fail("dispatcher must not run"))

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario(
            scenario.id,
            scenarios.ScenarioRunOptions(mission_id="mission-not-applicable"),
        )

    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "scenario_mission_reference_not_applicable"


def test_scenario_replay_rejects_round_earth_law_on_flat_frame(
    isolated_db,
) -> None:
    base = _customized_scenario()
    mission_draft = dict(base.mission_draft or {})
    mission_draft["integrationFrame"] = "flat_ned"
    scenario = _store(
        base.model_copy(
            update={
                "id": "flat-gravity-option-rejected",
                "mission_draft": mission_draft,
            }
        )
    )
    scenarios.set_run_dispatcher(
        lambda _req: pytest.fail("dispatcher must not run")
    )

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario(
            scenario.id,
            scenarios.ScenarioRunOptions(
                round_earth_gravity_model="wgs84_j2"
            ),
        )

    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "scenario_run_options_invalid"


def test_incomplete_locked_catalog_reference_fails_before_dispatch(isolated_db) -> None:
    now = _now()
    scenario = _store(
        scenarios.Scenario(
            id="locked-incomplete-reference",
            name="Locked incomplete reference",
            notes="",
            kind="catalog-reference",
            source_rocket_id="agm88_lite",
            locked=True,
            catalog_completeness=scenarios.CatalogCompleteness(
                ok=False,
                gaps=["missing-catalog-input: recommended_gnc"],
            ),
            created_at=now,
            updated_at=now,
            last_run_id=None,
            vehicle_draft={"cloneSource": "agm88_lite"},
            mission_draft={},
            gnc_draft={},
            sim_draft=None,
        )
    )
    scenarios.set_run_dispatcher(lambda _req: pytest.fail("dispatcher must not run"))

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario(scenario.id)

    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "catalog_reference_incomplete"
    assert scenarios.get_scenario(scenario.id).last_run_id is None


def test_dispatcher_failure_does_not_update_last_run_id(isolated_db) -> None:
    scenario = _store(_customized_scenario())

    def _broken_dispatcher(_req):
        raise RuntimeError("simulated downstream failure")

    scenarios.set_run_dispatcher(_broken_dispatcher)

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario(scenario.id)

    assert caught.value.status_code == 500
    assert caught.value.detail["reason"] == "scenario_run_dispatch_failed"
    assert caught.value.detail["exception"] == "RuntimeError"
    assert scenarios.get_scenario(scenario.id).last_run_id is None


def test_unknown_scenario_404_is_fail_loud(isolated_db) -> None:
    scenarios.set_run_dispatcher(lambda _req: _FakeRunResponse())

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario("does-not-exist")

    assert caught.value.status_code == 404
    assert caught.value.detail == {"reason": "scenario_not_found", "id": "does-not-exist"}


def test_unregistered_dispatcher_returns_503(isolated_db) -> None:
    scenario = _store(_customized_scenario())

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario(scenario.id)

    assert caught.value.status_code == 503
    assert caught.value.detail["reason"] == "scenario_run_dispatcher_unavailable"
    assert scenarios.get_scenario(scenario.id).last_run_id is None


def test_geodetic_target_with_launch_origin_converts_to_ned(isolated_db) -> None:
    # GEODETIC_TARGET_ECEF_MASTER_PLAN §9 Phase-1.2 / A3b — a geodetic target
    # WITH a complete launch origin now CONVERTS via the geodetic→NED transform
    # layer. The old blanket `scenario_target_geo_unimplemented` 422 is gone.
    from m13_py.server import geodesy

    scenario = _customized_scenario().model_copy(
        update={
            "id": "geo-target-converts",
            "mission_draft": {
                "missionType": "intercept",
                "launchSite": {"lat_deg": 31.0, "lon_deg": 35.0, "alt_m": 100.0},
                "target": {
                    "type": "stationary",
                    "lat_deg": 31.1,
                    "lon_deg": 35.2,
                    "alt_m": 200.0,
                    "radius_m": 10.0,
                    "cep_m": 5.0,
                },
            },
        }
    )
    _store(scenario)
    captured = []
    scenarios.set_run_dispatcher(lambda req: captured.append(req) or _FakeRunResponse())

    response = scenarios.run_scenario(scenario.id)

    assert response.status == "dispatched"
    assert len(captured) == 1
    expected = geodesy.geodetic_to_ned(31.1, 35.2, 200.0, 31.0, 35.0, 100.0)
    assert captured[0].target_pose.position_ned == pytest.approx(list(expected))
    # A target NE of and above the origin → +North, +East, negative Down (= up).
    assert expected[0] > 0.0 and expected[1] > 0.0 and expected[2] < 0.0


def test_geodetic_target_without_launch_site_raises_targeted_422(isolated_db) -> None:
    # A3b — a geodetic target with NO launch origin cannot be rotated into NED
    # (the ENU rotation needs lat0 AND lon0). It must raise the TARGETED 422,
    # never an HTTP 500 and never a fabricated (0,0,0) anchor.
    scenario = _customized_scenario().model_copy(
        update={
            "id": "geo-target-no-origin",
            "mission_draft": {
                "missionType": "intercept",
                "target": {
                    "type": "stationary",
                    "lat_deg": 31.1,
                    "lon_deg": 35.2,
                    "alt_m": 200.0,
                    "radius_m": 10.0,
                    "cep_m": 5.0,
                },
            },
        }
    )
    _store(scenario)
    scenarios.set_run_dispatcher(lambda _req: pytest.fail("dispatcher must not run"))

    with pytest.raises(HTTPException) as caught:
        scenarios.run_scenario(scenario.id)

    assert caught.value.status_code == 422
    assert caught.value.detail["reason"] == "scenario_target_geo_requires_launch_site"
    assert scenarios.get_scenario(scenario.id).last_run_id is None


def test_create_app_registers_real_run_dispatcher(isolated_db) -> None:
    scenarios.set_run_dispatcher(None)

    server_app.create_app()

    assert scenarios._RUN_DISPATCHER is not None
