"""Raj v4 reference trajectory generation catalog contract.

This pins the first modern reference-trajectory slice: the BL5T1 legacy
trajectory is imported as a catalog artifact, and the rocket's
``recommended_gnc.guidance_tuning`` tabulated pitch program is sourced from
that same artifact.
"""
from __future__ import annotations

import inspect
import json
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import yaml
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from m13_py import jihad_py
from m13_py.server.app import create_app, _launcher_config_from_request
from m13_py.server import reference_trajectory as reference_trajectory_module
from m13_py.server import missions as missions_module
from m13_py.server._run_request_resolution import (
    derive_resolved_run_request,
    resolve_run_request,
)
from m13_py.server.presets import get_preset
from m13_py.server.missions_inner_types import TrajectoryDict
from m13_py.server.reference_trajectory import (
    ExternalReferenceTrajectoryComparisonRequest,
    FixedChoice3GeneratorSettings,
    ReferenceCaseInputs,
    ReferenceDesignRunRequest,
    ReferenceTrajectoryGenerateRequest,
    ReferenceTrajectoryInvalid,
    ReferenceTrajectoryResponse,
    _artifact_hash_payload,
    _authoring_run_authority_and_events,
    _burnout_sample,
    _design_run_request,
    _design_target_context,
    _evaluate_parity_acceptance,
    _generate_attitude_tables,
    _operational_generation_acceptance,
    _require_converged_launch_geometry,
    _seal_generated_reference_response,
    _solve_generated_reference,
    _solve_launch_geometry,
    _target_altitude_crossing,
    load_reference_trajectory,
)
from m13_py.server.schemas import (
    GeometryOverride,
    GuidanceParams,
    RunRequest,
    StageOverrideSpec,
)


ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
QABTHA_ROCKET_ID = "Qabthah1"
QABTHA_CASE_ID = "mission_generated_min_energy_e76db64cafdc"
CATALOG_YAML = (
    Path(__file__).resolve().parents[2]
    / "web"
    / "public"
    / "data"
    / "rocket_models"
    / ROCKET_ID
    / "rocket_properties.yaml"
)
REFERENCE_ARTIFACT = (
    CATALOG_YAML.parent
    / "reference_trajectories"
    / f"{CASE_ID}.json"
)


def _raj_mission_owned_launch_mode() -> dict:
    """Physical Page-2.3 rail inputs used by operational generation tests."""

    return {
        "mode": "ground",
        "launcher_type": "rail",
        "launcher_config": {
            "rail_length_m": 5.0,
            "rail_effective_length_m": 5.0,
            "rail_friction_coefficient": 0.1,
            "tip_off_time_constant_s": 0.0,
            "support_station_from_nose_m": 3.419,
            "support_transition_length_m": 0.8,
            "support_normal_force_bias": 0.05,
            "support_friction_scale": 0.5,
            "integration_mode": "legacy_gill_output_phase",
            "support_gravity_projection": "local_vertical_magnitude",
            "support_axial_aero_semantics":
                "recovered_positive_coefficient_grid",
            "support_pitch_attitude_semantics":
                "recovered_previous_boundary",
            "support_pitch_reference_frame": "launch_inertial",
            "support_translation_constraint": "longitudinal_plane",
            "support_accelerometer_semantics": "free_body_force_over_mass",
            "trigger": {
                "kind": "time",
                "threshold": 60.0,
                "fallback_time_s": 0.0,
            },
        },
    }


def test_raj_operational_support_station_excludes_authoring_only_xbc_shift() -> None:
    """Choice-5 m_flag=2 cancels xcg2 and never applies xbc_er."""

    config = _raj_mission_owned_launch_mode()["launcher_config"]
    legacy_body_length_m = 4.219
    legacy_rear_support_offset_m = 0.8
    authoring_only_xbc_shift_m = 0.04219121790
    operational_station_m = (
        legacy_body_length_m - legacy_rear_support_offset_m
    )

    assert config["support_station_from_nose_m"] == pytest.approx(
        operational_station_m
    )
    assert config["support_station_from_nose_m"] != pytest.approx(
        operational_station_m + authoring_only_xbc_shift_m
    )


@pytest.mark.parametrize(
    "producer",
    [_solve_launch_geometry, _generate_attitude_tables, _solve_generated_reference],
)
def test_generation_producers_cannot_read_legacy_oracle(producer) -> None:
    """Candidate generation receives inputs only; old outputs stay comparator-only."""

    parameters = inspect.signature(producer).parameters
    source = inspect.getsource(producer)

    assert "inputs" in parameters
    assert "ref" not in parameters
    assert ".legacy_reference" not in source
    assert "_attitude_table_parity" not in source


@pytest.fixture(name="client")
def _client() -> TestClient:
    return TestClient(create_app())


def _synthetic_generated_reference() -> ReferenceTrajectoryResponse:
    source = load_reference_trajectory(ROCKET_ID, CASE_ID)
    data = source.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["generation"] = {
        "mode": "test_generation",
        "mission_solve_request_sha256": "1" * 64,
        "source_artifact_sha256": source.artifact_sha256,
        "acceptance": {"overall_pass": True},
    }
    data["artifact_sha256"] = _artifact_hash_payload(data)
    data["generation"]["generation_artifact_sha256"] = (
        reference_trajectory_module._generation_payload_sha256(data)
    )
    return ReferenceTrajectoryResponse.model_validate(data)


def test_generation_request_identity_is_deterministic_and_input_sensitive() -> None:
    request = ReferenceTrajectoryGenerateRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        mission_solve_request={"target": {"range_m": 565_000.014}},
    )
    identical = ReferenceTrajectoryGenerateRequest.model_validate(
        request.model_dump(mode="json")
    )
    changed = request.model_copy(
        update={
            "mission_solve_request": {
                "target": {"range_m": 565_001.014},
            }
        }
    )

    request_hash = reference_trajectory_module._generation_request_sha256(
        request
    )
    assert request_hash == (
        reference_trajectory_module._generation_request_sha256(identical)
    )
    assert request_hash != (
        reference_trajectory_module._generation_request_sha256(changed)
    )


def test_generator_settings_defaults_are_request_owned_and_hash_sensitive() -> None:
    request = ReferenceTrajectoryGenerateRequest(
        rocket_id=ROCKET_ID,
        mission_solve_request={"target": {"range_m": 565_000.014}},
    )
    assert request.generator_settings is None

    settings = FixedChoice3GeneratorSettings()
    assert settings.algorithm_id == "fixed_choice3_v1"
    assert settings.launcher_initial_elevation_deg == pytest.approx(65.0)
    assert settings.launcher_initial_aiming_deg == pytest.approx(0.0)
    assert settings.launcher_far_pitch_gain == pytest.approx(15.0)
    assert settings.launcher_far_aiming_gain == pytest.approx(20.0)
    assert settings.table_authoring_teta0_deg == pytest.approx(65.225262)
    assert settings.base_pitch_initial_deg == pytest.approx(55.0)
    assert settings.base_pitch_stage1_gain == pytest.approx(7.0)

    edited = request.model_copy(
        update={
            "generator_settings": settings.model_copy(
                update={"launcher_far_pitch_gain": 17.25}
            )
        }
    )
    assert reference_trajectory_module._generation_request_sha256(
        edited
    ) != reference_trajectory_module._generation_request_sha256(request)


def test_fixed_choice3_policy_keeps_distinct_source_iteration_bounds() -> None:
    settings = FixedChoice3GeneratorSettings()

    full_policy = settings.as_generation_policy(
        acceptance_radius_m=100.0,
        max_iterations=50,
    )
    assert full_policy.launcher_max_iterations == 50
    assert full_policy.base_pitch_max_iterations == 150

    diagnostic_policy = settings.as_generation_policy(
        acceptance_radius_m=100.0,
        max_iterations=2,
    )
    assert diagnostic_policy.launcher_max_iterations == 2
    assert diagnostic_policy.base_pitch_max_iterations == 6


def test_generator_settings_reject_incoherent_operator_values() -> None:
    with pytest.raises(ValidationError, match="below its ceiling"):
        FixedChoice3GeneratorSettings(
            launcher_initial_elevation_deg=89.0,
            launcher_elevation_ceiling_deg=80.0,
        )
    with pytest.raises(ValidationError, match="strictly increasing"):
        FixedChoice3GeneratorSettings(
            base_pitch_range_breaks_m=[
                1_500_001.0,
                1_400_001.0,
                1_900_001.0,
                2_200_001.0,
            ]
        )


def test_generation_implementation_never_loads_or_compares_an_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expected = _synthetic_generated_reference()

    def forbidden_comparison(*_args, **_kwargs):
        raise AssertionError("mission generation touched an archive comparator")

    monkeypatch.setattr(
        reference_trajectory_module,
        "load_reference_trajectory",
        forbidden_comparison,
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "_independent_reference_parity",
        forbidden_comparison,
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "_generate_operational_mission_reference",
        lambda _request: expected,
    )

    actual = reference_trajectory_module._generate_reference_trajectory_impl(
        ReferenceTrajectoryGenerateRequest(
            rocket_id=ROCKET_ID,
            mission_solve_request={"mission_type": "ballistic"},
        )
    )

    assert actual is expected


def test_generation_status_is_durable_and_explicit_rerun_recomputes(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generation-request-status.db",
    )
    generated = _synthetic_generated_reference()
    calls = 0

    def fake_generate(
        _req: ReferenceTrajectoryGenerateRequest,
    ) -> ReferenceTrajectoryResponse:
        nonlocal calls
        calls += 1
        reference_trajectory_module._store_generated_reference(generated)
        return generated

    monkeypatch.setattr(
        reference_trajectory_module,
        "_generate_reference_trajectory_impl",
        fake_generate,
    )
    request_json = {
        "rocket_id": ROCKET_ID,
        "case_id": CASE_ID,
        "mission_solve_request": {
            "target": {"range_m": 565_000.014},
        },
    }

    first = client.post(
        "/api/reference-trajectories/generate",
        json=request_json,
    )
    assert first.status_code == 200, first.text
    status = client.post(
        "/api/reference-trajectories/generation-status",
        json=request_json,
    )
    assert status.status_code == 200, status.text
    assert status.json() == {
        "schema": "jih-m13-reference-trajectory-generation-status.v1",
        "request_sha256": (
            reference_trajectory_module._generation_request_sha256(
                ReferenceTrajectoryGenerateRequest.model_validate(request_json)
            )
        ),
        "status": "completed",
        "generation_sha256": generated.generation[
            "generation_artifact_sha256"
        ],
        "error_detail": None,
    }

    second = client.post(
        "/api/reference-trajectories/generate",
        json=request_json,
    )
    assert second.status_code == 200, second.text
    assert second.json()["generation"]["generation_artifact_sha256"] == (
        generated.generation["generation_artifact_sha256"]
    )
    assert calls == 2


def test_generation_failure_is_persisted_for_timeout_recovery(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generation-request-failure.db",
    )

    def fail_generation(
        _req: ReferenceTrajectoryGenerateRequest,
    ) -> ReferenceTrajectoryResponse:
        raise HTTPException(status_code=422, detail="solver did not converge")

    monkeypatch.setattr(
        reference_trajectory_module,
        "_generate_reference_trajectory_impl",
        fail_generation,
    )
    request_json = {
        "rocket_id": ROCKET_ID,
        "case_id": CASE_ID,
        "mission_solve_request": {"target": {"range_m": 565_000.014}},
    }

    failed = client.post(
        "/api/reference-trajectories/generate",
        json=request_json,
    )
    assert failed.status_code == 422
    status = client.post(
        "/api/reference-trajectories/generation-status",
        json=request_json,
    )
    assert status.status_code == 200, status.text
    assert status.json()["status"] == "failed"
    assert status.json()["generation_sha256"] is None
    assert status.json()["error_detail"] == "solver did not converge"


def test_duplicate_active_generation_returns_recoverable_conflict(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generation-request-active.db",
    )
    request_json = {
        "rocket_id": ROCKET_ID,
        "case_id": CASE_ID,
        "mission_solve_request": {"target": {"range_m": 565_000.014}},
    }
    request = ReferenceTrajectoryGenerateRequest.model_validate(request_json)
    request_sha256 = reference_trajectory_module._generation_request_sha256(
        request
    )
    reference_trajectory_module._store_generation_request_status(
        request,
        status="running",
    )
    with reference_trajectory_module._ACTIVE_GENERATION_REQUESTS_LOCK:
        reference_trajectory_module._ACTIVE_GENERATION_REQUESTS.add(
            request_sha256
        )
    try:
        duplicate = client.post(
            "/api/reference-trajectories/generate",
            json=request_json,
        )
    finally:
        with reference_trajectory_module._ACTIVE_GENERATION_REQUESTS_LOCK:
            reference_trajectory_module._ACTIVE_GENERATION_REQUESTS.discard(
                request_sha256
            )

    assert duplicate.status_code == 409
    assert duplicate.json()["detail"]["request_sha256"] == request_sha256
    status = client.post(
        "/api/reference-trajectories/generation-status",
        json=request_json,
    )
    assert status.status_code == 200
    assert status.json()["status"] == "running"


def _force_launch_geometry_converged_for_pipeline_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep non-solver endpoint tests focused past the mandatory solve gate."""

    original = reference_trajectory_module._solve_launch_geometry

    def wrapped(**kwargs):
        solution = original(**kwargs)
        solution["status"] = "converged"
        return solution

    monkeypatch.setattr(reference_trajectory_module, "_solve_launch_geometry", wrapped)


def test_raj_bl5t1_reference_artifact_loads_and_validates() -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)

    assert ref.schema_id == "jih-m13-reference-trajectory.v1"
    assert ref.legacy_case == "BL5T1"
    assert ref.source.pitch_conversion == (
        "modern_pitch_deg_above_horizon = "
        "reference_inputs.engagement.teta0_deg + tetac_deg"
    )
    assert ref.source.source_files["tetac.dat"].rows == 132
    assert ref.source.source_files["psic.dat"].rows == 132
    assert ref.source.source_files["position.dat"].rows == 438
    assert ref.source.source_files["laun.dat"].rows == 35
    assert ref.source.source_files["target3.dat"].rows > 0
    assert ref.reference_inputs is not None
    assert ref.reference_inputs.integrator == "rk4"
    assert ref.reference_inputs.launch.altitude_m == pytest.approx(2200.0)
    assert ref.reference_inputs.engagement.range_m == pytest.approx(
        565000.015901636,
        abs=1.0e-9,
    )
    assert ref.reference_inputs.engagement.firing_azimuth_deg == pytest.approx(
        67.29016577,
        abs=1.0e-10,
    )
    assert ref.reference_inputs.engagement.target_position_ned_m == pytest.approx(
        [217842.136293439, 520517.378889911, 27184.709072055],
        abs=1.0e-9,
    )
    # Current Raj generation consumes staging and the separated aero contract
    # from the catalog.  The internal compatibility type remains readable for
    # historical artifacts, but this artifact must not duplicate catalog
    # physical truth.
    assert (
        ref.reference_inputs.reference_stage_separation_compatibility is None
    )
    preset = get_preset(ROCKET_ID)
    assert preset.stages[1].reference_diameter_m == pytest.approx(0.1)
    assert preset.stages[1].body_diameter_m == pytest.approx(0.397)
    assert preset.stages[1].reference_area_m2 == pytest.approx(0.1)
    device = preset.stages[0].separation_device
    assert device is not None
    assert "start_time_s" not in device
    assert device["duration_s"] == pytest.approx(0.04)
    assert device["thruster_count"] == 4
    assert device["force_per_thruster_n"] == pytest.approx(2500.0)
    # Generator settings are request/UI-owned. The historical catalog remains
    # only a comparison oracle and carries no active generator policy.
    assert ref.reference_inputs.generation_policy is None
    defaults = FixedChoice3GeneratorSettings()
    assert defaults.launcher_initial_elevation_deg == pytest.approx(65.0)
    assert defaults.launcher_initial_aiming_deg == pytest.approx(0.0)
    assert defaults.stage1_max_range_m == pytest.approx(1_050_000.0)
    assert defaults.base_pitch_initial_deg == pytest.approx(55.0)
    assert defaults.base_pitch_stage1_gain == pytest.approx(7.0)

    gp = ref.guidance_params
    assert gp.pitch_program_mode == "tabulated"
    assert len(gp.pitch_program_schedule_s or []) == 132
    assert len(gp.pitch_program_schedule_deg or []) == 132
    assert len(gp.pitch_program_bearing_schedule_deg or []) == 132
    assert (gp.pitch_program_schedule_s or [])[0] == pytest.approx(1.09)
    assert (gp.pitch_program_schedule_deg or [])[0] == pytest.approx(64.769262)
    assert (gp.pitch_program_schedule_deg or [])[-1] == pytest.approx(35.556262)
    assert ref.legacy_reference.attitude_schedule[0].legacy_y19_deg == pytest.approx(-0.456)
    assert ref.legacy_reference.attitude_schedule[0].modern_pitch_command_deg == pytest.approx(
        64.769262
    )
    assert ref.reference_package is not None
    assert ref.reference_package.schema_id == "jih-m13-reference-package.v1"
    assert ref.reference_package.attitude_schedule.status == "available"
    assert ref.reference_package.attitude_schedule.samples == 132
    assert ref.reference_package.lateral_reference.status == "available"
    assert ref.reference_package.lateral_reference.samples == 132
    assert ref.reference_package.reference_path.status == "available"
    assert ref.reference_package.reference_path.samples == 438
    assert ref.reference_package.guidance_correction.status == "available"
    assert ref.reference_package.guidance_correction.samples == 1
    assert ref.reference_package.burnout_reference.status == "available"
    assert ref.reference_package.burnout_reference.samples == 1
    assert ref.reference_package.completeness.ready_for_guidance_replay is False
    assert ref.reference_package.completeness.ready_for_control_tuning_reference is False

    # Re-validate through the run-wire schema: this is not just a file viewer;
    # it is directly consumable by the pitch-program GNC factory.
    GuidanceParams.model_validate(gp.model_dump(exclude_none=True))


def test_reference_artifact_hash_preserves_explicit_policy_identity() -> None:
    raw = json.loads(REFERENCE_ARTIFACT.read_text(encoding="utf-8"))

    assert raw["reference_inputs"]["integrator"] == "rk4"
    assert raw["reference_inputs"]["round_earth_gravity_model"] == (
        "firing_frame_j2"
    )
    assert _artifact_hash_payload(raw) == raw["artifact_sha256"]

    without_explicit_policies = json.loads(json.dumps(raw))
    without_explicit_policies["reference_inputs"].pop("integrator")
    without_explicit_policies["reference_inputs"].pop(
        "round_earth_gravity_model"
    )
    assert _artifact_hash_payload(without_explicit_policies) != raw[
        "artifact_sha256"
    ]


def test_reference_artifact_hash_rejects_tampered_explicit_policy() -> None:
    tampered = json.loads(REFERENCE_ARTIFACT.read_text(encoding="utf-8"))
    tampered["reference_inputs"]["round_earth_gravity_model"] = "wgs84_j2"

    with pytest.raises(
        ValidationError,
        match="artifact_sha256 does not match the canonical reference payload",
    ):
        ReferenceTrajectoryResponse.model_validate(tampered)


def test_generated_reference_seal_survives_exact_wire_round_trip() -> None:
    source = load_reference_trajectory(ROCKET_ID, CASE_ID)
    sparse = source.model_dump(mode="json", by_alias=True, exclude_none=True)
    sparse["generation"] = {
        "mode": "test_generation",
        "mission_solve_request_sha256": "1" * 64,
        "source_artifact_sha256": source.artifact_sha256,
        "acceptance": {"overall_pass": True},
    }

    sealed = _seal_generated_reference_response(sparse)
    wire = sealed.model_dump(mode="json", by_alias=True)
    restored = ReferenceTrajectoryResponse.model_validate(
        json.loads(json.dumps(wire, allow_nan=False))
    )

    assert restored.artifact_sha256 == sealed.artifact_sha256
    assert _artifact_hash_payload(wire) == sealed.artifact_sha256
    assert restored.generation["generation_artifact_sha256"] == (
        sealed.generation["generation_artifact_sha256"]
    )


def test_y19_derivative_uses_active_plant_gravity_not_second_formula() -> None:
    gravity_ned_m_s2 = [0.125, -0.25, 9.7]
    snapshot = SimpleNamespace(
        t=10.0,
        gravity_ned_m_s2=gravity_ned_m_s2,
        vel_ned=[100.0, 0.0, 0.0],
        quat=[1.0, 0.0, 0.0, 0.0],
    )

    rate_rad_s = reference_trajectory_module._legacy_y19_derivative_rad_s(
        snapshot,
        launch_latitude_deg=15.333333,
        firing_azimuth_deg=67.29016577,
    )
    expected_gravity_m_s2 = float(np.linalg.norm(gravity_ned_m_s2))
    _, inertial_pitch_rad, _ = (
        reference_trajectory_module._legacy_inertial_attitude_rad(
            snapshot,
            launch_latitude_deg=15.333333,
            firing_azimuth_deg=67.29016577,
        )
    )

    assert rate_rad_s == pytest.approx(
        -expected_gravity_m_s2 * math.cos(inertial_pitch_rad) / 100.0
    )
    assert rate_rad_s != pytest.approx(-9.80665 / 100.0, abs=1.0e-6)


def test_y19_derivative_fails_loud_without_active_plant_gravity() -> None:
    snapshot = SimpleNamespace(
        t=10.0,
        gravity_ned_m_s2=None,
        vel_ned=[100.0, 0.0, 0.0],
        quat=[1.0, 0.0, 0.0, 0.0],
    )

    with pytest.raises(ReferenceTrajectoryInvalid, match="requires.*plant gravity"):
        reference_trajectory_module._legacy_y19_derivative_rad_s(
            snapshot,
            launch_latitude_deg=15.333333,
            firing_azimuth_deg=67.29016577,
        )


def test_legacy_attitude_projection_includes_inertial_earth_rotation() -> None:
    """The old table writer reads mi2b, not launch-local NED Euler angles."""

    pitch_deg = 66.789558
    heading_deg = 67.29016577 - 0.212743199
    pitch_rad = math.radians(pitch_deg)
    heading_rad = math.radians(heading_deg)
    quaternion = [
        math.cos(pitch_rad / 2.0) * math.cos(heading_rad / 2.0),
        -math.sin(pitch_rad / 2.0) * math.sin(heading_rad / 2.0),
        math.sin(pitch_rad / 2.0) * math.cos(heading_rad / 2.0),
        math.cos(pitch_rad / 2.0) * math.sin(heading_rad / 2.0),
    ]
    snapshot = SimpleNamespace(t=80.0, quat=quaternion)

    _, inertial_pitch_rad, inertial_yaw_rad = (
        reference_trajectory_module._legacy_inertial_attitude_rad(
            snapshot,
            launch_latitude_deg=15.333333,
            firing_azimuth_deg=67.29016577,
        )
    )

    assert math.degrees(inertial_pitch_rad) == pytest.approx(
        66.49244421947027, abs=1.0e-9
    )
    assert math.degrees(inertial_yaw_rad) == pytest.approx(
        0.011635026930867069, abs=1.0e-9
    )


def test_firing_frame_earth_binding_carries_constructor_profile() -> None:
    origin_lla = np.asarray(
        [math.radians(15.333333), math.radians(44.183333), 2200.0],
        dtype=float,
    )
    earth = jihad_py.eom.EarthModel(
        origin_lla,
        jihad_py.eom.GravityModel.FiringFrameJ2,
    )

    assert earth.recovered_firing_frame_geodetic_altitude_m(
        np.zeros(3, dtype=float),
        math.radians(67.29016577),
    ) == pytest.approx(2200.0, abs=0.01)


def test_y19_rk4_preserves_time_gate() -> None:
    """The authored pitch state uses the same RK4 policy as the plant."""

    history = [
        SimpleNamespace(
            t=time_s,
            gravity_ned_m_s2=[0.0, 0.0, 10.0],
            vel_ned=[100.0, 0.0, 0.0],
            quat=[1.0, 0.0, 0.0, 0.0],
        )
        for time_s in (0.99, 1.0, 1.01)
    ]

    rows = reference_trajectory_module._rk4_y19_rows(
        history,
        launch_latitude_deg=0.0,
        firing_azimuth_deg=0.0,
    )
    held_rate_rad_s = (
        reference_trajectory_module._legacy_y19_raw_derivative_rad_s(
            history[0],
            launch_latitude_deg=0.0,
            firing_azimuth_deg=0.0,
        )
    )

    # 0.99→1.00 activates only at the final RK4 evaluation.
    assert math.radians(rows[1]["state_deg"]) == pytest.approx(
        held_rate_rad_s * 0.01 / 6.0,
        abs=1.0e-18,
    )
    assert math.radians(rows[2]["state_deg"]) == pytest.approx(
        held_rate_rad_s * 0.01 / 6.0 + held_rate_rad_s * 0.01,
        abs=1.0e-18,
    )


def test_legacy_table_serialization_is_three_decimal_runtime_truth() -> None:
    assert reference_trajectory_module._legacy_serialized_three_decimals(
        1.2346
    ) == 1.235
    assert reference_trajectory_module._legacy_serialized_three_decimals(
        -0.4684
    ) == -0.468


def test_raj_catalog_contains_no_generator_policy_or_mission_guidance_tables() -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    catalog = yaml.safe_load(CATALOG_YAML.read_text(encoding="utf-8"))
    raw_reference = json.loads(REFERENCE_ARTIFACT.read_text(encoding="utf-8"))
    # If a rocket-level control block exists, it may contain control policy,
    # but never the active mission's generated tetac/psic/zm tables.
    boost = catalog.get("frg_guidance", {}).get("boost", {})
    assert "time_s" not in boost
    assert "pitch_deg" not in boost
    assert "bearing_deg" not in boost
    assert "lateral_deviation" not in boost
    assert "generation_policy" not in raw_reference["reference_inputs"]
    # The frozen reference artifact stays available strictly as a historical
    # comparison oracle; removing runtime catalog tables must not erase it.
    assert ref.guidance_params.pitch_program_schedule_deg is not None
    assert ref.guidance_params.pitch_program_bearing_schedule_deg is not None


def test_catalog_artifact_rejects_generator_policy_even_with_valid_hash() -> None:
    raw_reference = json.loads(REFERENCE_ARTIFACT.read_text(encoding="utf-8"))
    raw_reference["reference_inputs"]["generation_policy"] = (
        FixedChoice3GeneratorSettings()
        .as_generation_policy(
            acceptance_radius_m=100.0,
            max_iterations=100,
        )
        .model_dump(mode="json")
    )
    raw_reference["artifact_sha256"] = _artifact_hash_payload(raw_reference)

    with pytest.raises(
        ValidationError,
        match="generation_policy is forbidden in catalog artifacts",
    ):
        ReferenceTrajectoryResponse.model_validate(raw_reference)


def test_reference_trajectory_endpoint_serves_catalog_artifact(client: TestClient) -> None:
    response = client.get(f"/api/reference-trajectories/{ROCKET_ID}/{CASE_ID}")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rocket_id"] == ROCKET_ID
    assert body["case_id"] == CASE_ID
    assert body["guidance_params"]["pitch_program_mode"] == "tabulated"
    assert body["guidance_params"]["pitch_program_schedule_deg"][0] == pytest.approx(64.769262)
    assert len(body["legacy_reference"]["position_samples"]) == 438
    assert body["reference_package"]["reference_path"]["samples"] == 438
    assert body["reference_package"]["guidance_correction"]["status"] == "available"
    assert body["reference_package"]["completeness"]["ready_for_control_tuning_reference"] is False


def test_reference_trajectory_cases_endpoint_lists_catalog_cases(client: TestClient) -> None:
    response = client.get(f"/api/reference-trajectories/{ROCKET_ID}/cases")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["rocket_id"] == ROCKET_ID
    assert body["cases"][0]["case_id"] == CASE_ID
    assert body["cases"][0]["legacy_case"] == "BL5T1"
    assert len(body["cases"][0]["artifact_sha256"]) == 64


def test_reference_trajectory_cases_endpoint_returns_empty_for_uncataloged_rocket(
    client: TestClient,
) -> None:
    response = client.get("/api/reference-trajectories/__test_no_reference_cases__/cases")

    assert response.status_code == 200, response.text
    assert response.json() == {"rocket_id": "__test_no_reference_cases__", "cases": []}


def test_mission_trajectory_schema_separates_candidate_from_active_reference() -> None:
    candidate = "c" * 64
    active = "a" * 64
    mission_sha = "b" * 64

    parsed = TrajectoryDict.model_validate(
        {
            "referenceTrajectoryCaseId": CASE_ID,
            "referenceTrajectoryHash": "d" * 64,
            "referenceTrajectoryLegacyCase": "BL5T1",
            "referenceTrajectoryCandidateHash": candidate,
            "referenceAuthoringCpShiftM": 0.0421912179,
            "referenceAuthoringRocketId": ROCKET_ID,
            "activeGncReferenceHash": active,
            "activeGncReferenceCaseId": CASE_ID,
            "activeGncReferenceMissionSha256": mission_sha,
            "activeGncReferenceRuntimeAcceptance": {
                "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
                "runtimeStatus": "accepted",
                "verificationScope": "software_sil",
                "hardwareValidationStatus": "hil_deferred",
            },
        }
    )

    assert parsed.reference_trajectory_candidate_hash == candidate
    assert parsed.reference_authoring_cp_shift_m == pytest.approx(0.0421912179)
    assert parsed.reference_authoring_rocket_id == ROCKET_ID
    assert parsed.active_gnc_reference_hash == active
    assert (
        parsed.active_gnc_reference_runtime_acceptance.runtime_status
        == "accepted"
    )
    # The migration spelling is candidate-only and can never silently become
    # the active GNC reference.
    migrated = TrajectoryDict.model_validate(
        {"referenceTrajectoryGenerationHash": candidate}
    )
    assert migrated.reference_trajectory_candidate_hash == candidate
    assert migrated.active_gnc_reference_hash is None

    with pytest.raises(ValueError, match="requires hash, case id, and mission"):
        TrajectoryDict.model_validate({"activeGncReferenceHash": active})
    with pytest.raises(ValueError, match="both CP shift and rocket id"):
        TrajectoryDict.model_validate({"referenceAuthoringCpShiftM": 0.1})
    with pytest.raises(ValueError):
        TrajectoryDict.model_validate(
            {
                "referenceAuthoringCpShiftM": 0.500001,
                "referenceAuthoringRocketId": ROCKET_ID,
            }
        )
    with pytest.raises(
        ValueError, match="runtime acceptance requires the complete"
    ):
        TrajectoryDict.model_validate(
            {
                "activeGncReferenceRuntimeAcceptance": {
                    "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
                    "runtimeStatus": "accepted",
                    "verificationScope": "software_sil",
                    "hardwareValidationStatus": "hil_deferred",
                }
            }
        )
    with pytest.raises(ValueError, match="Input should be 'hil_deferred'"):
        TrajectoryDict.model_validate(
            {
                "activeGncReferenceHash": active,
                "activeGncReferenceCaseId": CASE_ID,
                "activeGncReferenceMissionSha256": mission_sha,
                "activeGncReferenceRuntimeAcceptance": {
                    "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
                    "runtimeStatus": "accepted",
                    "verificationScope": "software_sil",
                    "hardwareValidationStatus": "hil_validated",
                },
            }
        )


@pytest.mark.parametrize(
    "trajectory",
    [
        None,
        {},
        {"referenceTrajectoryCandidateHash": "c" * 64},
        {
            "referenceTrajectoryCandidateHash": "c" * 64,
            "activeGncReferenceHash": None,
            "activeGncReferenceCaseId": None,
            "activeGncReferenceMissionSha256": None,
            "activeGncReferenceRuntimeAcceptance": None,
        },
    ],
)
def test_mission_reference_binding_accepts_optional_opt_out(
    trajectory: object,
) -> None:
    """Generating a candidate never opts the mission into GNC replay."""
    assert (
        reference_trajectory_module.mission_reference_binding_issue(trajectory)
        is None
    )


def test_mission_reference_binding_rejects_partial_active_opt_in() -> None:
    for trajectory in (
        {"activeGncReferenceCaseId": CASE_ID},
        {"active_gnc_reference_case_id": CASE_ID},
    ):
        issue = reference_trajectory_module.mission_reference_binding_issue(
            trajectory
        )
        assert issue is not None
        assert issue["code"] == "MISSION_REFERENCE_NOT_ADOPTED"
        assert "incomplete" in issue["message"].lower()


def test_trajectory_tolerates_both_candidate_and_migration_hash_spellings() -> None:
    """J-REF-GENHASH-COALESCE — a draft carrying BOTH the canonical
    ``referenceTrajectoryCandidateHash`` and the deprecated
    ``referenceTrajectoryGenerationHash`` spelling must NOT trip the Rule #79
    drift wall.

    Regression: once reference generation succeeds for a short-range vehicle,
    Page 2.6 writes the canonical candidate hash while a stale (``null``-cleared)
    generation spelling still rides along in the persisted draft. Pydantic
    ``AliasChoices`` consumes only the first alias, so the co-present second one
    used to surface as ``extra_forbidden`` ("trajectory drift detected"). The
    ``mode="before"`` coalescer folds the migration spelling in and drops it.
    """
    candidate = "c" * 64
    other = "e" * 64

    # The exact failing shape: canonical hash + the cleared legacy key.
    both_cleared = TrajectoryDict.model_validate(
        {
            "referenceTrajectoryCandidateHash": candidate,
            "referenceTrajectoryGenerationHash": None,
        }
    )
    assert both_cleared.reference_trajectory_candidate_hash == candidate

    # An explicit candidate is never overridden by a co-present migration hash.
    both_nonnull = TrajectoryDict.model_validate(
        {
            "referenceTrajectoryCandidateHash": candidate,
            "referenceTrajectoryGenerationHash": other,
        }
    )
    assert both_nonnull.reference_trajectory_candidate_hash == candidate

    # The Rule #79 drift wall still rejects a genuinely unknown key.
    with pytest.raises(ValueError, match="drift detected|extra_forbidden|not permitted"):
        TrajectoryDict.model_validate({"bogusUnknownTrajectoryKey": 1})


def test_adopt_endpoint_validates_accepted_generation_and_mission_identity(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mission_request = {
        "rocket_model_id": ROCKET_ID,
        "mission_type": "ballistic",
        "launch_site": {"lat_rad": 0.1, "lon_rad": 0.2, "alt_m": 0.0},
        "target": {
            "kind": "stationary",
            "lat_rad": 0.3,
            "lon_rad": 0.4,
            "alt_m": 0.0,
            "cep_required_m": 50.0,
            "facility": "",
        },
    }
    generation_sha256 = "e" * 64
    source = load_reference_trajectory(ROCKET_ID, CASE_ID)
    package = source.reference_package.model_copy(deep=True)
    package.completeness = package.completeness.model_copy(
        update={
            "ready_for_guidance_replay": True,
            "ready_for_control_tuning_reference": True,
        }
    )
    generated = source.model_copy(
        update={
            "reference_package": package,
            "generation": {
                "generation_artifact_sha256": generation_sha256,
                "source_artifact_sha256": source.artifact_sha256,
                "mission_solve_request_sha256": (
                    reference_trajectory_module._stable_sha256(mission_request)
                ),
                "mode": "operational_mission_generation",
                "acceptance": {
                    "overall_pass": True,
                    "diagnostic_overall_pass": False,
                    "checks": [
                        {
                            "metric": "terminal_miss_m",
                            "value": 550.5287099462502,
                            "limit": 100.0,
                            "evaluation_status": "evaluated",
                            "passed": False,
                            "gate_role": "diagnostic",
                        }
                    ],
                },
            },
        }
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "load_generated_reference",
        lambda generation_hash: generated
        if generation_hash == generation_sha256
        else pytest.fail("unexpected generation hash"),
    )
    monkeypatch.setattr(
        missions_module,
        "get_simulation_scenario",
        lambda mission_id: SimpleNamespace(
            version=7,
            signed_at=None,
            id=mission_id,
        ),
    )

    response = client.post(
        "/api/reference-trajectories/adopt",
        json={
            "mission_id": "mission-raj",
            "expected_mission_version": 7,
            "rocket_id": ROCKET_ID,
            "generation_sha256": generation_sha256,
            "mission_solve_request": mission_request,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["schema"] == "jih-m13-reference-trajectory-adoption.v1"
    assert body["mission_id"] == "mission-raj"
    assert body["mission_version"] == 7
    assert body["generation_sha256"] == generation_sha256
    assert body["mission_solve_request_sha256"] == (
        reference_trajectory_module._stable_sha256(mission_request)
    )
    assert body["ready_for_guidance_replay"] is True
    assert body["runtime_acceptance"] == {
        "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
        "runtimeStatus": "accepted",
        "verificationScope": "software_sil",
        "hardwareValidationStatus": "hil_deferred",
    }
    adopted_trajectory = {
        "referenceTrajectoryCandidateHash": generation_sha256,
        "activeGncReferenceHash": generation_sha256,
        "activeGncReferenceCaseId": CASE_ID,
        "activeGncReferenceMissionSha256": body[
            "mission_solve_request_sha256"
        ],
        "activeGncReferenceRuntimeAcceptance": body["runtime_acceptance"],
    }
    assert (
        reference_trajectory_module.mission_reference_binding_issue(
            adopted_trajectory,
            expected_rocket_id=ROCKET_ID,
        )
        is None
    )

    stale = client.post(
        "/api/reference-trajectories/adopt",
        json={
            "mission_id": "mission-raj",
            "expected_mission_version": 7,
            "rocket_id": ROCKET_ID,
            "generation_sha256": generation_sha256,
            "mission_solve_request": {
                **mission_request,
                "mission_type": "cruise",
            },
        },
    )
    assert stale.status_code == 409
    assert "inputs changed" in stale.json()["detail"]

    generated.generation["acceptance"]["overall_pass"] = False
    rejected = client.post(
        "/api/reference-trajectories/adopt",
        json={
            "mission_id": "mission-raj",
            "expected_mission_version": 7,
            "rocket_id": ROCKET_ID,
            "generation_sha256": generation_sha256,
            "mission_solve_request": mission_request,
        },
    )
    assert rejected.status_code == 409
    assert "not accepted for software/SIL GNC use" in rejected.json()["detail"]


def test_adopt_endpoint_rejects_external_comparison_acceptance(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mission_request = {
        "rocket_model_id": ROCKET_ID,
        "evidence_scope": "phase_2_6c_software_sil_acceptance",
    }
    generation_sha256 = "7" * 64
    source = load_reference_trajectory(ROCKET_ID, CASE_ID)
    package = source.reference_package.model_copy(deep=True)
    package.completeness = package.completeness.model_copy(
        update={
            "ready_for_guidance_replay": True,
            "ready_for_control_tuning_reference": False,
        }
    )
    acceptance = {
        "status": "failed",
        "overall_pass": False,
        "diagnostic_overall_pass": True,
        "acceptance_eligible": False,
        "formal_numerical_parity_status": "not_evaluable",
        "qualification_status": "not_qualified",
        "semantic_role": "frozen_diagnostic_limits",
    }
    generated = source.model_copy(
        update={
            "reference_package": package,
            "generation": {
                "generation_artifact_sha256": generation_sha256,
                "source_artifact_sha256": source.artifact_sha256,
                "mission_solve_request_sha256": (
                    reference_trajectory_module._stable_sha256(
                        mission_request
                    )
                ),
                "mode": "independent_reference_authoring",
                "reference_input_mode": "catalog_case",
                "guidance_reference_runtime_acceptance": {
                    "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
                    "runtimeStatus": "accepted",
                    "verificationScope": "software_sil",
                    "hardwareValidationStatus": "hil_deferred",
                },
                "acceptance": acceptance,
            },
        }
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "load_generated_reference",
        lambda _generation_hash: generated,
    )
    monkeypatch.setattr(
        missions_module,
        "get_simulation_scenario",
        lambda mission_id: SimpleNamespace(
            version=3,
            signed_at=None,
            id=mission_id,
        ),
    )

    response = client.post(
        "/api/reference-trajectories/adopt",
        json={
            "mission_id": "mission-raj-engineering",
            "expected_mission_version": 3,
            "rocket_id": ROCKET_ID,
            "generation_sha256": generation_sha256,
            "mission_solve_request": mission_request,
        },
    )

    assert response.status_code == 409, response.text
    assert generated.generation["acceptance"]["overall_pass"] is False
    assert "does not match its sealed software evidence" in (
        response.json()["detail"]
    )


def test_reference_trajectory_endpoint_fails_loud_for_unknown_case(
    client: TestClient,
) -> None:
    response = client.get(f"/api/reference-trajectories/{ROCKET_ID}/missing_case")

    assert response.status_code == 404
    assert "missing_case" in response.json()["detail"]


def test_reference_trajectory_generate_endpoint_stamps_mission_request(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generated-reference.db",
    )
    _force_launch_geometry_converged_for_pipeline_test(monkeypatch)
    original_refinement = reference_trajectory_module._solve_generated_reference
    refinement_called = False

    def force_refinement_converged(**kwargs):
        nonlocal refinement_called
        refinement_called = True
        solution, run, guidance = original_refinement(**kwargs)
        solution["status"] = "converged"
        return solution, run, guidance

    monkeypatch.setattr(
        reference_trajectory_module,
        "_solve_generated_reference",
        force_refinement_converged,
    )
    source = load_reference_trajectory(ROCKET_ID, CASE_ID)
    surface = reference_trajectory_module._catalog_surface_target(source)
    launch = surface["launch"]
    target = surface["target"]
    response = client.post(
        "/api/reference-trajectories/generate",
        json={
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "mission_solve_request": {
                "rocket_model_id": ROCKET_ID,
                "mission_type": "ballistic",
                "launch_site": {
                    "lat_rad": math.radians(float(launch["latitude_deg"])),
                    "lon_rad": math.radians(float(launch["longitude_deg"])),
                    "alt_m": float(launch["altitude_m"]),
                },
                "target": {
                    "kind": "stationary",
                    "lat_rad": math.radians(float(target["latitude_deg"])),
                    "lon_rad": math.radians(float(target["longitude_deg"])),
                    "alt_m": float(target["altitude_m"]),
                    "cep_required_m": 50.0,
                    "facility": "",
                },
                "launch_mode": _raj_mission_owned_launch_mode(),
            },
            "refinement_tolerance_m": 100.0,
            "refinement_max_iterations": 1,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["case_id"] == CASE_ID
    assert body["artifact_sha256"] != source.artifact_sha256
    generation = body["generation"]
    assert generation["mode"] == "operational_mission_generation"
    assert generation["status"] in {
        "mission_reference_ready",
        "mission_reference_ready_with_diagnostics",
        "mission_reference_invalid",
    }
    assert refinement_called is True
    assert "reference_input_mode" not in generation
    assert len(generation["generation_artifact_sha256"]) == 64
    assert len(generation["mission_solve_request_sha256"]) == 64
    assert len(generation["generation_request_sha256"]) == 64
    assert body["reference_package"]["attitude_schedule"]["status"] == "available"
    assert body["reference_package"]["reference_path"]["status"] == "available"
    assert body["reference_package"]["reference_path"]["samples"] >= 2
    attitude_package = body["reference_package"]["attitude_schedule"]
    first_reference_state = generation["generated_reference"][
        "position_samples"
    ][0]
    assert attitude_package["pre_table_pitch_hold_deg"] == pytest.approx(
        first_reference_state["body_pitch_deg"]
    )
    assert attitude_package["pre_table_bearing_hold_deg"] == pytest.approx(
        first_reference_state["body_heading_deg"]
    )
    assert attitude_package["pre_table_hold_source"] == (
        "generation.generated_reference.position_samples[0]"
    )
    stored = client.get(
        "/api/reference-trajectories/generated/"
        + generation["generation_artifact_sha256"]
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["generation"]["generation_artifact_sha256"] == (
        generation["generation_artifact_sha256"]
    )

    launch_geometry = generation["launch_geometry_solution"]
    assert launch_geometry["tolerance_m"] == 100.0
    assert launch_geometry["max_iterations"] == 1
    assert launch_geometry["algorithm"] == (
        "fixed_choice3_v1_launcher_elevation_and_aiming"
    )
    assert launch_geometry["iterations"][0]["launcher_elevation_deg"] == pytest.approx(65.0)
    assert launch_geometry["iterations"][0]["aiming_angle_deg"] == pytest.approx(0.0)

    generated = generation["generated_reference"]
    assert generated["coordinate_frame"] == "wgs84_ecef_with_launch_ned_telemetry"
    assert len(generated["authored_attitude_state_table"]) == 132
    assert len(generated["lateral_samples"]) == 132
    assert len(generated["position_samples"]) >= 2
    assert generated["burnout"]
    assert generated["guidance_event"]
    assert [p["id"] for p in generation["stages"]] == [
        "launcher_geometry_solution",
        "guidance_table_generation",
        "teta0_replay_refinement",
        "physical_path_projection",
    ]
    schedule = generation["ascent_attitude_schedule"]
    assert schedule["status"] == "generated_from_modern_physical_run"
    assert len(schedule["pitch_schedule"]) == 132
    assert len(schedule["lateral_reference"]) == 132
    assert schedule["serialization"]["format"] == "%.3f"
    assert generation["stages"][1]["modern_status"] == (
        "generated_from_modern_physical_run"
    )
    assert generation["stages"][2]["modern_status"] == "converged"
    assert generation["stages"][3]["modern_status"] == "generated"
    assert generation["base_angle_refinement"]["best_terminal_event"][
        "evaluation_frame"
    ] == "legacy_launch_firing_frame_ned"
    acceptance = generation["acceptance"]
    assert acceptance["status"] in {"passed", "failed"}
    assert acceptance["semantic_role"] == "guidance_reference_handoff_validity"
    assert acceptance["qualification_status"] == "operational_self_validation"
    assert acceptance["acceptance_eligible"] is True
    assert "formal_numerical_parity_status" not in acceptance
    assert "parity" not in generation
    assert "legacy_equivalence" not in generation["stages"][1]
    assert schedule["serialization"]["status"] == (
        "applied_before_reference_consumption"
    )

    # The internal authoring lane owns this exact 80 s numerical horizon.
    # The public mission-run catalog floor for Raj is 500 s and must not
    # inflate this pass into 50,000 irrelevant history + zero-command rows.
    table_authority = generation["actuator_authority_and_events"][
        "table_authoring_run"
    ]
    assert table_authority["events"]["impact_event"]["t_s"] == pytest.approx(
        80.0, abs=1.0e-6
    )
    assert table_authority["observations"]["history_samples"] == 8_000
    assert table_authority["observations"]["gnc_trace_samples"] == 0
    assert table_authority["command_path"]["execution_mode"] == (
        "direct_open_physics"
    )
    assert table_authority["command_path"]["control_backend"] is None
    path_authority = generation["actuator_authority_and_events"][
        "path_authoring_run"
    ]
    assert path_authority["command_path"]["execution_mode"] == (
        "ideal_guidance_reference_replay"
    )
    assert path_authority["command_path"]["navigation_backend"] == "truth"
    assert path_authority["command_path"]["guidance_backend"] == "pitch-program"
    assert path_authority["command_path"]["control_backend"] == (
        "bypassed_by_ideal_guidance_tracking"
    )
    assert path_authority["command_path"]["allocation_backend"] == (
        "bypassed_by_ideal_guidance_tracking"
    )
    assert path_authority["observations"]["gnc_trace_samples"] > 0
    assert path_authority["observations"]["max_commanded_fin_abs_rad"] == 0.0
    assert path_authority["observations"]["max_trace_actual_fin_abs_rad"] == 0.0


def test_generate_endpoint_fails_loud_without_ideal_replay_dispatcher(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        reference_trajectory_module,
        "_design_run_dispatcher",
        None,
    )

    response = client.post(
        "/api/reference-trajectories/generate",
        json={
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "mission_solve_request": {
                "rocket_model_id": ROCKET_ID,
                "mission_type": "ballistic",
                "launch_site": {
                    "lat_rad": 0.0,
                    "lon_rad": 0.0,
                    "alt_m": 0.0,
                },
                "target": {
                    "kind": "stationary",
                    "lat_rad": 0.1,
                    "lon_rad": 0.1,
                    "alt_m": 0.0,
                    "cep_required_m": 50.0,
                    "facility": "",
                },
                "launch_mode": _raj_mission_owned_launch_mode(),
            },
        },
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "mission reference generator requires the isolated "
        "ideal-guidance replay dispatcher"
    )


def test_generate_endpoint_rejects_internal_catalog_comparison_mode(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def forbidden_comparison(*_args, **_kwargs):
        raise AssertionError("generation endpoint must not load or compare an archive")

    monkeypatch.setattr(
        reference_trajectory_module,
        "load_reference_trajectory",
        forbidden_comparison,
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "_independent_reference_parity",
        forbidden_comparison,
    )
    response = client.post(
        "/api/reference-trajectories/generate",
        json={
            "rocket_id": ROCKET_ID,
            "case_id": CASE_ID,
            "reference_input_mode": "catalog_case",
        },
    )

    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"][-1] == "reference_input_mode"
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_generation_inputs_ignore_all_catalog_solver_answers_and_settings() -> None:
    """Choice-3 settings come from the request, never the comparison oracle."""

    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        generator_settings=FixedChoice3GeneratorSettings(),
    )
    context = _design_target_context(req, ref)
    original = reference_trajectory_module._independent_generation_inputs(
        ref.reference_inputs,
        context,
        generator_settings=req.generator_settings,
    )
    changed_engagement = ref.reference_inputs.engagement.model_copy(
        update={
            "launcher_elevation_deg": 12.0,
            "aiming_azimuth_deg": -17.0,
            "teta0_deg": 23.0,
        }
    )
    changed_source = ref.reference_inputs.model_copy(
        update={
            "engagement": changed_engagement,
        }
    )
    changed = reference_trajectory_module._independent_generation_inputs(
        changed_source,
        context,
        generator_settings=req.generator_settings,
    )

    assert ref.reference_inputs.generation_policy is None
    assert original.generation_policy is not None
    assert changed.generation_policy == original.generation_policy
    assert original.generation_policy.source == (
        "operator_request.generator_settings"
    )
    assert original.engagement.launcher_elevation_deg == pytest.approx(65.0)
    assert original.engagement.aiming_azimuth_deg == pytest.approx(0.0)
    assert original.engagement.teta0_deg == pytest.approx(65.225262)
    assert changed.engagement.launcher_elevation_deg == pytest.approx(65.0)
    assert changed.engagement.aiming_azimuth_deg == pytest.approx(0.0)
    assert changed.engagement.teta0_deg == pytest.approx(65.225262)


def test_bl5t1_target_geodetic_matches_the_ned_execution_authority() -> None:
    """The stored target pair must be the point the legacy program aims at.

    ``engagement.target_position_ned_m`` is the execution authority; the
    geodetic pair beside it is human-facing provenance. Only the altitude was
    ever cross-checked, and the artifact consequently shipped the pre-``vreckon``
    ``//t4`` literal (22.003601, 40.872898) -- 1020 km from the aimpoint --
    under a source label claiming it was the executed override. M273N.CPP:411
    reckons the target from range/azimuth, M273N.CPP:486-487 assign it, and
    M273N.CPP:401 keeps the //t4 altitude, which is why the altitude looked fine.
    """

    from m13_py.server import geodesy

    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    inputs = ref.reference_inputs
    assert inputs is not None
    derived_lat_deg, derived_lon_deg, _hae_m = geodesy.ned_to_geodetic(
        tuple(float(v) for v in inputs.engagement.target_position_ned_m),
        float(inputs.launch.latitude_deg),
        float(inputs.launch.longitude_deg),
        float(inputs.launch.altitude_m),
    )
    separation_m, _azimuth_deg = geodesy.inverse_geodesic(
        derived_lat_deg,
        derived_lon_deg,
        float(inputs.target.latitude_deg),
        float(inputs.target.longitude_deg),
    )
    assert separation_m < 1.0

    # Instrumenting the legacy binary at its nav2local site prints
    # Latt=17.248992546 Longt=49.083922050 Ht=40.0.
    probe_separation_m, _ = geodesy.inverse_geodesic(
        17.248992546, 49.083922050,
        float(inputs.target.latitude_deg),
        float(inputs.target.longitude_deg),
    )
    assert probe_separation_m < 0.1
    assert float(inputs.target.altitude_m) == pytest.approx(40.0)
    assert "vreckon aimpoint" in (inputs.target.source or "")


def test_target_geodetic_disagreeing_with_ned_is_rejected() -> None:
    """The invariant must fail loud, not merely be present (Rule #59).

    Perturbing only the stored geodetic pair -- the exact shape of the defect
    that survived for a whole campaign -- has to be rejected.
    """

    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    # Sanity: the unmodified artifact resolves.
    reference_trajectory_module._catalog_surface_target(ref)

    tampered = ref.model_copy(deep=True)
    assert tampered.reference_inputs is not None
    tampered.reference_inputs.target.latitude_deg = 22.003601
    tampered.reference_inputs.target.longitude_deg = 40.872898
    with pytest.raises(ReferenceTrajectoryInvalid, match="disagrees with the authoritative"):
        reference_trajectory_module._catalog_surface_target(tampered)


def _mission_mode_request_from_reference(
    ref,
    *,
    refinement_max_iterations: int = 2,
) -> ReferenceTrajectoryGenerateRequest:
    """Build a generic mission-mode request from the catalog geodetic sites.

    The solver tests below exercise the reusable old proportional methodology;
    catalog-case tests prove that saved-case inputs still start the same live
    solvers instead of replaying the saved solution.
    """

    context = reference_trajectory_module._catalog_surface_target(ref)
    launch = context["launch"]
    target = context["target"]
    return ReferenceTrajectoryGenerateRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_max_iterations=refinement_max_iterations,
        generator_settings=FixedChoice3GeneratorSettings(),
        mission_solve_request={
            "launch_site": {
                "lat_rad": math.radians(float(launch["latitude_deg"])),
                "lon_rad": math.radians(float(launch["longitude_deg"])),
                "alt_m": float(launch["altitude_m"]),
            },
            "target": {
                "kind": "stationary",
                "lat_rad": math.radians(float(target["latitude_deg"])),
                "lon_rad": math.radians(float(target["longitude_deg"])),
                "alt_m": float(target["altitude_m"]),
            },
            "launch_mode": _raj_mission_owned_launch_mode(),
        },
    )


def test_operational_generation_consumes_only_mission_owned_launcher_config() -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    req = _mission_mode_request_from_reference(ref)
    context = _design_target_context(req, ref)

    inputs = reference_trajectory_module._operational_generation_inputs(
        req, context
    )
    assert inputs.authoring_cp_shift_m == pytest.approx(0.04219121790)
    config = inputs.launch_mode.launcher_config
    assert config is not None
    assert config["rail_friction_coefficient"] == pytest.approx(0.1)

    changed_payload = req.model_dump(mode="json")
    changed_payload["mission_solve_request"]["launch_mode"]["launcher_config"][
        "rail_friction_coefficient"
    ] = 0.9
    changed_req = ReferenceTrajectoryGenerateRequest.model_validate(
        changed_payload
    )
    changed_inputs = reference_trajectory_module._operational_generation_inputs(
        changed_req, context
    )
    assert changed_inputs.launch_mode.launcher_config is not None
    assert changed_inputs.launch_mode.launcher_config[
        "rail_friction_coefficient"
    ] == pytest.approx(0.9)

    missing_payload = req.model_dump(mode="json")
    del missing_payload["mission_solve_request"]["launch_mode"]
    missing_req = ReferenceTrajectoryGenerateRequest.model_validate(
        missing_payload
    )
    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="mission-owned launch_mode",
    ):
        reference_trajectory_module._operational_generation_inputs(
            missing_req, context
        )


def test_operational_generation_preserves_typed_rail_support_contract() -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    req = _mission_mode_request_from_reference(ref)
    context = _design_target_context(req, ref)
    inputs = reference_trajectory_module._operational_generation_inputs(
        req, context
    )
    assert inputs.launch_mode is not None
    config = inputs.launch_mode.launcher_config
    assert config is not None
    assert config["integration_mode"] == "legacy_gill_output_phase"
    assert (
        config["support_gravity_projection"]
        == "local_vertical_magnitude"
    )
    assert (
        config["support_axial_aero_semantics"]
        == "recovered_positive_coefficient_grid"
    )
    assert (
        config["support_pitch_attitude_semantics"]
        == "recovered_previous_boundary"
    )
    assert config["support_pitch_reference_frame"] == "launch_inertial"
    assert config["support_translation_constraint"] == "longitudinal_plane"
    assert (
        config["support_accelerometer_semantics"]
        == "free_body_force_over_mass"
    )

    run_request = _design_run_request(
        req=req,
        context=context,
        guidance_params=GuidanceParams(),
        launch_pitch_deg=70.0,
        launch_heading_deg=67.0,
        duration_s=30.0,
        reference_design_phase="choice3_open_plant_authoring",
        direct_open_physics=True,
        launch_mode=inputs.launch_mode,
    )
    assert run_request.launch_mode is not None
    assert run_request.cp_shift_m == pytest.approx(0.04219121790)
    assert run_request.navigation_backend is None
    assert run_request.guidance_program is None
    assert run_request.control_backend is None
    assert run_request.allocation_backend is None
    assert run_request.launch_mode.model_dump(
        mode="json", exclude_none=True
    ) == inputs.launch_mode.model_dump(mode="json", exclude_none=True)


def test_reference_authoring_cp_shift_is_explicit_input_not_normal_run_policy() -> None:
    """Rule #9/#16/#99: the non-default mission value reaches open physics.

    The same rocket's ordinary RunRequest retains the system zero default, so
    reference authoring cannot silently alter normal simulation physics.
    """

    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    req = _mission_mode_request_from_reference(ref)
    payload = req.model_dump(mode="json")
    payload["mission_solve_request"]["reference_authoring"] = {
        "cp_shift_m": -0.125
    }
    explicit = ReferenceTrajectoryGenerateRequest.model_validate(payload)
    context = _design_target_context(explicit, ref)
    inputs = reference_trajectory_module._operational_generation_inputs(
        explicit, context
    )
    run_request = _design_run_request(
        req=explicit,
        context=context,
        guidance_params=GuidanceParams(),
        launch_pitch_deg=70.0,
        launch_heading_deg=67.0,
        duration_s=30.0,
        reference_design_phase="choice3_open_plant_authoring",
        direct_open_physics=True,
        launch_mode=inputs.launch_mode,
    )

    assert inputs.authoring_cp_shift_m == pytest.approx(-0.125)
    assert run_request.cp_shift_m == pytest.approx(-0.125)
    assert RunRequest.model_fields["cp_shift_m"].default == pytest.approx(0.0)

    replay_request = _design_run_request(
        req=explicit,
        context=context,
        guidance_params=GuidanceParams(),
        launch_pitch_deg=70.0,
        launch_heading_deg=67.0,
        duration_s=30.0,
        reference_design_phase="generated_table_replay",
        direct_open_physics=False,
        launch_mode=inputs.launch_mode,
    )
    assert replay_request.cp_shift_m == pytest.approx(0.0)


@pytest.mark.parametrize(
    "bad_value",
    [float("nan"), float("inf"), -0.500001, 0.500001, True, "0.1"],
)
def test_reference_authoring_cp_shift_rejects_invalid_input(
    bad_value,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    req = _mission_mode_request_from_reference(ref)
    payload = req.model_dump(mode="json")
    payload["mission_solve_request"]["reference_authoring"] = {
        "cp_shift_m": bad_value
    }
    invalid = ReferenceTrajectoryGenerateRequest.model_validate(payload)

    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="cp_shift_m must be finite and within",
    ):
        _design_target_context(invalid, ref)


def test_operational_generation_rejects_obsolete_embedded_caa_grids() -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    req = _mission_mode_request_from_reference(ref)
    context = _design_target_context(req, ref)
    payload = req.model_dump(mode="json")
    payload["mission_solve_request"]["launch_mode"]["launcher_config"][
        "support_axial_coefficient_grid"
    ] = [0.436]
    invalid = ReferenceTrajectoryGenerateRequest.model_validate(payload)

    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="rejects obsolete embedded launcher-support aero grids",
    ):
        reference_trajectory_module._operational_generation_inputs(
            invalid, context
        )


def test_mission_generation_prefers_explicit_target_pose_and_env_profile() -> None:
    req = ReferenceTrajectoryGenerateRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        enable_high_mach_corrections=False,
        mission_solve_request={
            "launch_site": {
                "lat_rad": math.radians(15.333333),
                "lon_rad": math.radians(44.183333),
                "alt_m": 2200.0,
            },
            "target": {
                "kind": "stationary",
                "lat_rad": math.radians(10.0),
                "lon_rad": math.radians(10.0),
                "alt_m": 999.0,
            },
            "target_pose": {
                "position_ned": [3500.0, 25.0, 40.0],
                "velocity_ned": [0.0, 0.0, 0.0],
                "moving": False,
            },
            "env": {"atmosphere_profile_id": "raj_v4_bl5t1_legacy"},
        },
    )
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)

    context = reference_trajectory_module._design_target_context(req, ref)

    assert context["target_position_ned_m"] == pytest.approx(
        [3500.0, 25.0, 40.0]
    )
    assert context["atmosphere_profile_id"] == "raj_v4_bl5t1_legacy"
    assert context["enable_high_mach_corrections"] is False
    assert context["provenance"].startswith(
        "mission target_pose.position_ned is execution authority"
    )


def test_launch_geometry_uses_recovered_choice3_update_law(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = _mission_mode_request_from_reference(ref)
    context = reference_trajectory_module._design_target_context(req, ref)
    inputs = reference_trajectory_module._independent_generation_inputs(
        ref.reference_inputs,
        context,
        generator_settings=req.generator_settings,
        refinement_tolerance_m=req.refinement_tolerance_m,
        refinement_max_iterations=req.refinement_max_iterations,
    )
    terminals = iter(
        [
            {"miss_m": 2_000.0, "downrange_error_m": 1_000.0, "crossrange_error_m": 500.0},
            {"miss_m": 1_000.0, "downrange_error_m": 500.0, "crossrange_error_m": 250.0},
        ]
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda _run, _context: next(terminals),
    )
    requests = []

    result = _solve_launch_geometry(
        req=req,
        inputs=inputs,
        context=context,
        dispatcher=lambda run_req: requests.append(run_req) or SimpleNamespace(),
    )

    assert requests[0].launch_pitch_deg == pytest.approx(65.0)
    assert requests[0].dt == pytest.approx(0.01)
    assert requests[0].history_min_dt == pytest.approx(1.0)
    assert requests[0].duration == pytest.approx(1000.0)
    assert requests[0].design_case.terminal_altitude_shell_hae_m == pytest.approx(
        context["target"]["altitude_hae_m"]
    )
    assert requests[0].design_case.terminal_altitude_shell_min_time_s == pytest.approx(
        100.0
    )
    assert requests[0].launch_heading_deg == pytest.approx(
        context["target"]["azimuth_deg"]
    )
    solve_range_m = float(context["target"]["surface_range_m"])
    assert requests[1].launch_pitch_deg == pytest.approx(
        65.0 - 15.0 * 1_000.0 / solve_range_m
    )
    assert requests[1].launch_heading_deg == pytest.approx(
        context["target"]["azimuth_deg"]
        - 20.0 * 500.0 / solve_range_m
    )
    assert result["algorithm"] == (
        "fixed_choice3_v1_launcher_elevation_and_aiming"
    )
    assert result["iterations"][0]["choice3_update"]["gain_band"] == "far"
    assert result["iterations"][0]["choice3_update"]["pitch_gain"] == pytest.approx(
        15.0
    )
    assert result["iterations"][0]["choice3_update"]["aiming_gain"] == pytest.approx(
        20.0
    )
    assert result["seed_source"] == (
        "explicit operator fixed Choice-3 override (not catalog)"
    )
    assert result["max_iterations"] == 2
    assert result["status"] == "not_converged"
    assert result["termination_reason"] == "max_iterations_reached"
    assert result["aim2_authoring_eligible"] is True
    _require_converged_launch_geometry(result)


def test_operator_edited_far_pitch_gain_changes_choice3_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rule #99: the UI/request gain must affect the physical candidate."""

    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    base_req = _mission_mode_request_from_reference(ref)
    context = reference_trajectory_module._design_target_context(base_req, ref)

    def second_pitch_for(request: ReferenceTrajectoryGenerateRequest) -> float:
        inputs = reference_trajectory_module._independent_generation_inputs(
            ref.reference_inputs,
            context,
            generator_settings=request.generator_settings,
            refinement_tolerance_m=request.refinement_tolerance_m,
            refinement_max_iterations=request.refinement_max_iterations,
        )
        terminals = iter(
            [
                {
                    "miss_m": 2_000.0,
                    "downrange_error_m": 1_000.0,
                    "crossrange_error_m": 500.0,
                },
                {
                    "miss_m": 1_000.0,
                    "downrange_error_m": 500.0,
                    "crossrange_error_m": 250.0,
                },
            ]
        )
        monkeypatch.setattr(
            reference_trajectory_module,
            "_target_altitude_crossing",
            lambda _run, _context: next(terminals),
        )
        requests = []
        _solve_launch_geometry(
            req=request,
            inputs=inputs,
            context=context,
            dispatcher=lambda run_req: (
                requests.append(run_req) or SimpleNamespace()
            ),
        )
        return float(requests[1].launch_pitch_deg)

    baseline_pitch_deg = second_pitch_for(base_req)
    edited_req = base_req.model_copy(
        update={
            "generator_settings": base_req.generator_settings.model_copy(
                update={"launcher_far_pitch_gain": 30.0}
            )
        }
    )
    edited_pitch_deg = second_pitch_for(edited_req)

    assert edited_pitch_deg != pytest.approx(baseline_pitch_deg)
    assert abs(edited_pitch_deg - 65.0) == pytest.approx(
        2.0 * abs(baseline_pitch_deg - 65.0)
    )


def test_launch_geometry_failure_is_rejected_before_aim2_authoring(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generation-fail-closed.db",
    )
    solution = {
        "status": "not_converged",
        "tolerance_m": 100.0,
        "final_acceptance_error_m": 1_922.674,
        "final_legacy_acceptance_error_m": 1_922.674,
        "iterations": [{"index": 0}, {"index": 1}],
    }
    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="refusing to author Aim=2 reference tables",
    ):
        _require_converged_launch_geometry(solution)

    monkeypatch.setattr(
        reference_trajectory_module,
        "_solve_launch_geometry",
        lambda **_kwargs: solution,
    )

    def forbidden_aim2(*_args, **_kwargs):
        raise AssertionError("Aim=2 must not execute after a failed launch solve")

    monkeypatch.setattr(
        reference_trajectory_module,
        "_generate_attitude_tables",
        forbidden_aim2,
    )
    request = ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        mission_solve_request={"ui_context": "fail-closed-test"},
    )
    with pytest.raises(HTTPException) as exc_info:
        reference_trajectory_module.generate_external_reference_comparison(
            request
        )

    assert exc_info.value.status_code == 422
    detail = str(exc_info.value.detail)
    assert "algorithm acceptance error=1922.674 m" in detail
    assert "iterations=2" in detail


def test_fixed_choice3_max_iteration_handoff_continues_to_aim2() -> None:
    """Recovered Choice 3 authors its table after the bounded loop expires."""

    solution = {
        "status": "not_converged",
        "algorithm": (
            "fixed_choice3_v1_launcher_elevation_and_aiming"
        ),
        "termination_reason": "max_iterations_reached",
        "aim2_authoring_eligible": True,
        "max_iterations": 2,
        "tolerance_m": 100.0,
        "final_acceptance_error_m": 138.9,
        "final_legacy_acceptance_error_m": 138.9,
        "iterations": [{"index": 0}, {"index": 1}],
    }

    _require_converged_launch_geometry(solution)


def test_adaptive_bounded_launch_seed_requires_connected_replay_contract() -> None:
    solution = {
        "status": "not_converged",
        "algorithm": "bounded_2x2_trust_region_launcher_elevation_and_aiming",
        "termination_reason": "max_iterations_reached",
        "aim2_authoring_eligible": False,
        "connected_authoring_eligible": True,
        "max_iterations": 2,
        "tolerance_m": 100.0,
        "final_acceptance_error_m": 1_550.0,
        "final_legacy_acceptance_error_m": 1_550.0,
        "iterations": [{"index": 0}, {"index": 1}],
    }

    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="refusing to author Aim=2 reference tables",
    ):
        _require_converged_launch_geometry(solution)

    _require_converged_launch_geometry(
        solution,
        allow_bounded_seed_for_connected_solve=True,
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("algorithm", "bounded_2x2_trust_region_launcher_elevation_and_aiming"),
        ("termination_reason", "elevation_ceiling_reached"),
        ("aim2_authoring_eligible", False),
        ("max_iterations", 3),
    ],
)
def test_fixed_choice3_handoff_rejects_non_exhaustion_contract(
    field: str,
    value: object,
) -> None:
    solution = {
        "status": "not_converged",
        "algorithm": (
            "fixed_choice3_v1_launcher_elevation_and_aiming"
        ),
        "termination_reason": "max_iterations_reached",
        "aim2_authoring_eligible": True,
        "max_iterations": 2,
        "tolerance_m": 100.0,
        "final_acceptance_error_m": 138.9,
        "final_legacy_acceptance_error_m": 138.9,
        "iterations": [{"index": 0}, {"index": 1}],
    }
    solution[field] = value

    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="refusing to author Aim=2 reference tables",
    ):
        _require_converged_launch_geometry(solution)


def test_base_pitch_uses_exact_legacy_range_gain_without_secant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = _mission_mode_request_from_reference(ref)
    context = reference_trajectory_module._design_target_context(req, ref)
    inputs = reference_trajectory_module._independent_generation_inputs(
        ref.reference_inputs,
        context,
        generator_settings=req.generator_settings,
        refinement_tolerance_m=req.refinement_tolerance_m,
        refinement_max_iterations=req.refinement_max_iterations,
    )
    terminals = iter(
        [
            {"miss_m": 2_000.0, "downrange_error_m": 1_000.0, "crossrange_error_m": 0.0},
            {"miss_m": 1_000.0, "downrange_error_m": 500.0, "crossrange_error_m": 0.0},
            {"miss_m": 1_000.0, "downrange_error_m": 500.0, "crossrange_error_m": 0.0},
        ]
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda _run, _context: next(terminals),
    )
    requests = []
    launch_geometry = {
        "final_launcher_elevation_deg": ref.reference_inputs.engagement.launcher_elevation_deg,
        "final_launch_heading_deg": (
            context["target"]["azimuth_deg"]
            - ref.reference_inputs.engagement.aiming_azimuth_deg
        ),
    }

    result, _run, _guidance = _solve_generated_reference(
        req=req,
        inputs=inputs,
        context=context,
        generated_guidance=ref.guidance_params,
        launch_geometry=launch_geometry,
        dispatcher=lambda run_req: requests.append(run_req) or SimpleNamespace(),
    )

    assert result["iterations"][0]["base_pitch_deg"] == pytest.approx(55.0)
    assert requests[0].dt == pytest.approx(0.01)
    assert requests[0].history_min_dt == pytest.approx(1.0)
    assert requests[-1].history_min_dt == pytest.approx(0.08)
    assert requests[0].duration == pytest.approx(1000.0)
    assert requests[0].guidance_program is not None
    assert requests[0].guidance_program[0].law_id == "pitch-program"
    assert requests[0].navigation_backend == "truth"
    assert requests[0].control_backend == "sliding-mode-control"
    assert requests[0].allocation_backend == "fins"
    assert requests[0].design_case.terminal_altitude_shell_hae_m == pytest.approx(
        context["target"]["altitude_hae_m"]
    )
    assert requests[0].design_case.terminal_altitude_shell_min_time_s == pytest.approx(
        100.0
    )
    assert result["iterations"][1]["base_pitch_deg"] == pytest.approx(
        55.0 - 7.0 * 1_000.0 / context["target"]["surface_range_m"]
    )
    assert result["algorithm"] == "legacy_teta0_base_angle_replay_solve"
    assert result["final_candidate_source"] == (
        "post_iteration_limit_update"
    )
    assert result["final_base_pitch_deg"] == pytest.approx(
        55.0
        - 7.0 * 1_000.0 / context["target"]["surface_range_m"]
        - 7.0 * 500.0 / context["target"]["surface_range_m"]
    )


def test_operational_replay_closes_pitch_and_bearing_on_generated_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The explicitly selected modernized study can close both axes."""

    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = _mission_mode_request_from_reference(
        ref,
        refinement_max_iterations=6,
    )
    context = reference_trajectory_module._design_target_context(req, ref)
    inputs = reference_trajectory_module._independent_generation_inputs(
        ref.reference_inputs,
        context,
        generator_settings=req.generator_settings,
        refinement_tolerance_m=req.refinement_tolerance_m,
        refinement_max_iterations=req.refinement_max_iterations,
    )
    generated = ref.guidance_params
    generated_pitch0 = float(generated.pitch_program_schedule_deg[0])
    generated_bearing0 = float(
        generated.pitch_program_bearing_schedule_deg[0]
    )
    authored_base_pitch = float(inputs.engagement.teta0_deg)
    desired_base_pitch = 60.0
    desired_heading_offset = 0.2
    target_range_m = float(context["target"]["surface_range_m"])
    pitch_sensitivity_m_per_deg = (
        target_range_m / float(inputs.generation_policy.base_pitch_stage1_gain)
    )
    aiming_sensitivity_m_per_deg = (
        target_range_m
        / float(inputs.generation_policy.launcher_far_aiming_gain)
    )

    def dispatch(run_req):
        assert run_req.guidance_program is not None
        current_pitch0 = float(
            run_req.guidance_params.pitch_program_schedule_deg[0]
        )
        current_bearing0 = float(
            run_req.guidance_params.pitch_program_bearing_schedule_deg[0]
        )
        base_pitch = (
            authored_base_pitch + current_pitch0 - generated_pitch0
        )
        heading_offset = current_bearing0 - generated_bearing0
        return SimpleNamespace(
            terminal={
                "miss_m": math.hypot(
                    pitch_sensitivity_m_per_deg
                    * (base_pitch - desired_base_pitch),
                    aiming_sensitivity_m_per_deg
                    * (heading_offset - desired_heading_offset),
                ),
                "downrange_error_m": (
                    pitch_sensitivity_m_per_deg
                    * (base_pitch - desired_base_pitch)
                ),
                "crossrange_error_m": (
                    aiming_sensitivity_m_per_deg
                    * (heading_offset - desired_heading_offset)
                ),
            }
        )

    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda run, _context: run.terminal,
    )
    launch_geometry = {
        "final_launcher_elevation_deg": (
            ref.reference_inputs.engagement.launcher_elevation_deg
        ),
        "final_launch_heading_deg": (
            context["target"]["azimuth_deg"]
            - ref.reference_inputs.engagement.aiming_azimuth_deg
        ),
    }

    result, _run, final_guidance = _solve_generated_reference(
        req=req,
        inputs=inputs,
        context=context,
        generated_guidance=generated,
        launch_geometry=launch_geometry,
        dispatcher=dispatch,
        coupled_terminal_solve=True,
    )

    assert result["status"] == "converged"
    assert result["acceptance_metric"] == (
        "max_abs_downrange_crossrange_error_m"
    )
    assert result["final_base_pitch_deg"] == pytest.approx(
        desired_base_pitch
    )
    assert result["final_heading_offset_deg"] == pytest.approx(
        desired_heading_offset
    )
    assert final_guidance.pitch_program_schedule_deg != (
        generated.pitch_program_schedule_deg
    )
    assert final_guidance.pitch_program_bearing_schedule_deg != (
        generated.pitch_program_bearing_schedule_deg
    )


def test_system_default_connected_replay_closes_radial_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    inputs = ref.reference_inputs.model_copy(
        update={"generation_policy": None}
    )
    req = _mission_mode_request_from_reference(
        ref,
        refinement_max_iterations=10,
    ).model_copy(update={"generator_settings": None})
    context = reference_trajectory_module._design_target_context(req, ref)
    generated = ref.guidance_params
    authored_base_pitch = float(inputs.engagement.teta0_deg)
    generated_pitch0 = float(generated.pitch_program_schedule_deg[0])
    generated_bearing0 = float(
        generated.pitch_program_bearing_schedule_deg[0]
    )
    desired_base_pitch = authored_base_pitch + 1.25
    desired_heading_offset = 0.3

    def dispatch(run_req):
        current_pitch0 = float(
            run_req.guidance_params.pitch_program_schedule_deg[0]
        )
        current_bearing0 = float(
            run_req.guidance_params.pitch_program_bearing_schedule_deg[0]
        )
        pitch_error = (
            authored_base_pitch
            + current_pitch0
            - generated_pitch0
            - desired_base_pitch
        )
        heading_error = (
            current_bearing0
            - generated_bearing0
            - desired_heading_offset
        )
        downrange_error_m = 5_000.0 * pitch_error + 800.0 * heading_error
        crossrange_error_m = -600.0 * pitch_error + 4_000.0 * heading_error
        return SimpleNamespace(
            terminal={
                "miss_m": math.hypot(
                    downrange_error_m, crossrange_error_m
                ),
                "downrange_error_m": downrange_error_m,
                "crossrange_error_m": crossrange_error_m,
            }
        )

    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda run, _context: run.terminal,
    )
    result, _run, _guidance = _solve_generated_reference(
        req=req,
        inputs=inputs,
        context=context,
        generated_guidance=generated,
        launch_geometry={
            "final_launcher_elevation_deg": 65.0,
            "final_launch_heading_deg": float(
                context["target"]["azimuth_deg"]
            ),
        },
        dispatcher=dispatch,
        coupled_terminal_solve=True,
    )

    assert result["status"] == "converged"
    assert result["algorithm"] == "adaptive_connected_table_replay_solve"
    assert result["acceptance_metric"] == "euclidean_terminal_miss_m"
    assert result["final_miss_m"] == pytest.approx(0.0, abs=1.0e-6)
    assert result["final_base_pitch_deg"] == pytest.approx(
        desired_base_pitch
    )
    assert result["final_heading_offset_deg"] == pytest.approx(
        desired_heading_offset
    )


def test_operational_generation_selects_system_adaptive_connected_replay(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """No fixed override selects the system-wide coupled replay solver."""

    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generated-reference.db",
    )
    _force_launch_geometry_converged_for_pipeline_test(monkeypatch)
    original_refinement = reference_trajectory_module._solve_generated_reference
    selections: list[bool] = []

    def capture_selection(**kwargs):
        selections.append(bool(kwargs.get("coupled_terminal_solve")))
        solution, run, guidance = original_refinement(**kwargs)
        solution["status"] = "converged"
        return solution, run, guidance

    monkeypatch.setattr(
        reference_trajectory_module,
        "_solve_generated_reference",
        capture_selection,
    )
    source = load_reference_trajectory(ROCKET_ID, CASE_ID)
    surface = reference_trajectory_module._catalog_surface_target(source)
    launch = surface["launch"]
    target = surface["target"]
    request = ReferenceTrajectoryGenerateRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        mission_solve_request={
            "rocket_model_id": ROCKET_ID,
            "mission_type": "ballistic",
            "launch_site": {
                "lat_rad": math.radians(float(launch["latitude_deg"])),
                "lon_rad": math.radians(float(launch["longitude_deg"])),
                "alt_m": float(launch["altitude_m"]),
            },
            "target": {
                "kind": "stationary",
                "lat_rad": math.radians(float(target["latitude_deg"])),
                "lon_rad": math.radians(float(target["longitude_deg"])),
                "alt_m": float(target["altitude_m"]),
                "cep_required_m": 50.0,
                "facility": "",
            },
            "launch_mode": _raj_mission_owned_launch_mode(),
        },
        refinement_tolerance_m=100.0,
        refinement_max_iterations=1,
    )

    generated = reference_trajectory_module._generate_operational_mission_reference(
        request
    )

    assert selections == [True]
    assert generated.generation["base_angle_refinement"]["algorithm"] == (
        "adaptive_connected_table_replay_solve"
    )


def test_nonconverged_teta0_refinement_is_rejected_before_publish() -> None:
    solution = {
        "status": "not_converged",
        "acceptance_radius_m": 100.0,
        "final_legacy_acceptance_error_m": 812.5,
        "iterations": [{"index": 0}, {"index": 1}],
    }

    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="Teta0 replay solve did not converge",
    ):
        reference_trajectory_module._require_converged_base_angle_refinement(
            solution
        )


def test_raj_teta0_max_iteration_handoff_authors_invalid_path() -> None:
    """Recovered Guidance_parameter preserves its finite bound handoff."""

    solution = {
        "status": "not_converged",
        "algorithm": "legacy_teta0_base_angle_replay_solve",
        "termination_reason": "max_iterations_reached",
        "path_authoring_eligible": True,
        "max_iterations": 2,
        "acceptance_radius_m": 100.0,
        "final_legacy_acceptance_error_m": 812.5,
        "iterations": [{"index": 0}, {"index": 1}],
    }

    reference_trajectory_module._require_converged_base_angle_refinement(
        solution
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("algorithm", "adaptive_secant_base_angle_solve"),
        ("termination_reason", "base_pitch_ceiling_reached"),
        ("path_authoring_eligible", False),
        ("max_iterations", 3),
    ],
)
def test_raj_teta0_handoff_rejects_non_exhaustion_contract(
    field: str,
    value: object,
) -> None:
    solution = {
        "status": "not_converged",
        "algorithm": "legacy_teta0_base_angle_replay_solve",
        "termination_reason": "max_iterations_reached",
        "path_authoring_eligible": True,
        "max_iterations": 2,
        "acceptance_radius_m": 100.0,
        "final_legacy_acceptance_error_m": 812.5,
        "iterations": [{"index": 0}, {"index": 1}],
    }
    solution[field] = value

    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="Teta0 replay solve did not converge",
    ):
        reference_trajectory_module._require_converged_base_angle_refinement(
            solution
        )


def _reference_without_policy(ref):
    """Return a copy of ``ref`` whose ``generation_policy`` is ``None``.

    Models a vehicle that publishes no legacy authoring policy (e.g. Qabthah1)
    so the solvers must fall back to the per-vehicle-free adaptive secant.
    """
    inputs = ref.reference_inputs.model_copy(update={"generation_policy": None})
    return ref.model_copy(update={"reference_inputs": inputs})


def test_bounded_2x2_solver_handles_coupled_terminal_map_deterministically(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No generation_policy → measure the full coupled terminal Jacobian.
    # Independent scalar secants are invalid here because both residuals
    # depend materially on both launch coordinates.
    ref = _reference_without_policy(load_reference_trajectory(ROCKET_ID, CASE_ID))
    assert ref.reference_inputs.generation_policy is None
    req = _mission_mode_request_from_reference(ref, refinement_max_iterations=25)
    context = reference_trajectory_module._design_target_context(req, ref)

    elev_true, aim_true = 40.0, 2.0
    last: dict = {}

    def _dispatch(run_req):
        last["run_req"] = run_req
        return SimpleNamespace()

    def _terminal(_run, ctx):
        run_req = last["run_req"]
        elev = run_req.launch_pitch_deg
        aiming = ctx["target"]["azimuth_deg"] - run_req.launch_heading_deg
        elevation_error_deg = elev - elev_true
        aiming_error_deg = aiming - aim_true
        down = (
            6_000.0 * elevation_error_deg
            + 1_500.0 * aiming_error_deg
        )
        cross = (
            -1_200.0 * elevation_error_deg
            + 4_000.0 * aiming_error_deg
        )
        return {
            "miss_m": math.hypot(down, cross),
            "downrange_error_m": down,
            "crossrange_error_m": cross,
            "time_s": 50.0,
        }

    monkeypatch.setattr(
        reference_trajectory_module, "_target_altitude_crossing", _terminal
    )

    results = [
        _solve_launch_geometry(
            req=req,
            inputs=ref.reference_inputs,
            context=context,
            dispatcher=_dispatch,
        )
        for _ in range(2)
    ]
    result = results[0]

    assert (
        result["algorithm"]
        == "bounded_2x2_trust_region_launcher_elevation_and_aiming"
    )
    assert result["generator_settings"] is None
    assert result["status"] == "converged"
    assert result["final_launcher_elevation_deg"] == pytest.approx(elev_true, abs=0.1)
    assert result["final_aiming_angle_deg"] == pytest.approx(aim_true, abs=0.1)
    assert results[1] == result


def test_adaptive_secant_solves_base_pitch_when_no_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No generation_policy → the Teta0 solve must use the adaptive 1-D secant,
    # measuring d(downrange)/d(base_pitch) from the vehicle's own runs.
    ref = _reference_without_policy(load_reference_trajectory(ROCKET_ID, CASE_ID))
    assert ref.reference_inputs is not None
    req = _mission_mode_request_from_reference(ref, refinement_max_iterations=25)
    context = reference_trajectory_module._design_target_context(req, ref)
    generated = ref.guidance_params
    generated_pitch0 = float(generated.pitch_program_schedule_deg[0])
    authored_base_pitch = float(ref.reference_inputs.engagement.teta0_deg)

    base_true, k_down = generated_pitch0 - 5.0, 7_000.0
    last: dict = {}

    def _dispatch(run_req):
        last["run_req"] = run_req
        return SimpleNamespace()

    def _terminal(_run, _ctx):
        run_req = last["run_req"]
        current_pitch0 = float(run_req.guidance_params.pitch_program_schedule_deg[0])
        base_pitch = authored_base_pitch + (current_pitch0 - generated_pitch0)
        down = k_down * (base_pitch - base_true)
        return {
            "miss_m": abs(down),
            "downrange_error_m": down,
            "crossrange_error_m": 0.0,
            "time_s": 50.0,
        }

    monkeypatch.setattr(
        reference_trajectory_module, "_target_altitude_crossing", _terminal
    )
    launch_geometry = {
        "final_launcher_elevation_deg": ref.reference_inputs.engagement.launcher_elevation_deg,
        "final_launch_heading_deg": (
            context["target"]["azimuth_deg"]
            - ref.reference_inputs.engagement.aiming_azimuth_deg
        ),
    }

    result, _run, _guidance = _solve_generated_reference(
        req=req,
        inputs=ref.reference_inputs,
        context=context,
        generated_guidance=generated,
        launch_geometry=launch_geometry,
        dispatcher=_dispatch,
    )

    assert result["algorithm"] == "adaptive_secant_base_angle_solve"
    assert result["generator_settings"] is None
    assert result["status"] == "converged"
    assert result["final_base_pitch_deg"] == pytest.approx(base_true, abs=0.2)


def test_launch_geometry_rejects_legacy_box_when_radial_miss_exceeds_tolerance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = _mission_mode_request_from_reference(ref)
    context = reference_trajectory_module._design_target_context(req, ref)
    terminal = {
        "miss_m": math.hypot(90.0, 90.0),
        "downrange_error_m": 90.0,
        "crossrange_error_m": -90.0,
    }
    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda _run, _context: terminal,
    )
    requests = []

    result = _solve_launch_geometry(
        req=req,
        inputs=ref.reference_inputs,
        context=context,
        dispatcher=lambda run_req: requests.append(run_req) or SimpleNamespace(),
    )

    # M273N.CPP accepted each axis independently. The modern author must not
    # call this a hit because the physical radial miss is ~127.3 m.
    assert len(requests) == 2
    assert result["status"] == "not_converged"
    assert result["final_miss_m"] > 100.0
    assert result["final_legacy_acceptance_error_m"] == pytest.approx(90.0)


def test_teta0_acceptance_ignores_crossrange_like_guidance_parameter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = _mission_mode_request_from_reference(ref)
    context = reference_trajectory_module._design_target_context(req, ref)
    terminal = {
        "miss_m": math.hypot(90.0, 500.0),
        "downrange_error_m": 90.0,
        "crossrange_error_m": 500.0,
    }
    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda _run, _context: terminal,
    )
    requests = []
    launch_geometry = {
        "final_launcher_elevation_deg": 65.0,
        "final_launch_heading_deg": float(context["target"]["azimuth_deg"]),
    }

    result, _run, _guidance = _solve_generated_reference(
        req=req,
        inputs=ref.reference_inputs,
        context=context,
        generated_guidance=ref.guidance_params,
        launch_geometry=launch_geometry,
        dispatcher=lambda run_req: requests.append(run_req) or SimpleNamespace(),
    )

    # Guidance_parameter() compares only rmf[0]-rtf[0].
    assert len(requests) == 2
    assert requests[0].history_min_dt == pytest.approx(1.0)
    assert requests[1].history_min_dt == pytest.approx(0.08)
    assert result["status"] == "converged"
    assert result["final_miss_m"] > 100.0
    assert result["final_legacy_acceptance_error_m"] == pytest.approx(90.0)


def test_request_owned_raj_settings_solve_teta0_with_newly_generated_guidance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    assert ref.reference_inputs is not None
    req = ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        refinement_max_iterations=100,
        generator_settings=FixedChoice3GeneratorSettings(),
    )
    context = _design_target_context(req, ref)
    generation_inputs = reference_trajectory_module._independent_generation_inputs(
        ref.reference_inputs,
        context,
        generator_settings=req.generator_settings,
        refinement_tolerance_m=req.refinement_tolerance_m,
        refinement_max_iterations=req.refinement_max_iterations,
    )
    monkeypatch.setattr(
        reference_trajectory_module,
        "_target_altitude_crossing",
        lambda _run, _context: {
            "miss_m": 500.0,
            "downrange_error_m": 400.0,
            "crossrange_error_m": 0.0,
        },
    )
    requests = []
    launch_geometry = {
        "final_launcher_elevation_deg": (
            generation_inputs.engagement.launcher_elevation_deg
        ),
        "final_launch_heading_deg": (
            context["target"]["azimuth_deg"]
            - generation_inputs.engagement.aiming_azimuth_deg
        ),
    }

    result, _run, final_guidance = _solve_generated_reference(
        req=req,
        inputs=generation_inputs,
        context=context,
        generated_guidance=GuidanceParams(
            pitch_program_mode="tabulated",
            pitch_program_schedule_s=[0.0, 1.0],
            pitch_program_schedule_deg=[1.0, 1.0],
            pitch_program_bearing_schedule_deg=[2.0, 2.0],
        ),
        launch_geometry=launch_geometry,
        dispatcher=lambda run_req: requests.append(run_req) or SimpleNamespace(),
    )

    assert len(requests) == 151
    assert result["status"] == "not_converged"
    assert result["algorithm"] == "legacy_teta0_base_angle_replay_solve"
    assert result["iterations"][0]["base_pitch_deg"] == pytest.approx(55.0)
    assert result["iterations"][1]["base_pitch_deg"] == pytest.approx(
        55.0 - 7.0 * 400.0 / context["target"]["surface_range_m"]
    )
    assert result["final_base_pitch_deg"] == pytest.approx(
        55.0
        - 150.0 * 7.0 * 400.0 / context["target"]["surface_range_m"]
    )
    assert result["final_candidate_source"] == (
        "post_iteration_limit_update"
    )
    assert result["guidance_input_source"] == (
        "modern_authored_guidance_with_refined_teta0"
    )
    assert final_guidance.model_dump(mode="json") != ref.guidance_params.model_dump(
        mode="json"
    )
    assert (final_guidance.pitch_program_schedule_deg or [])[0] < 1.0


def test_burnout_confirmation_uses_physical_time_not_decimated_row_count() -> None:
    def snapshot(t_s: float, motor_on: bool, speed_m_s: float) -> SimpleNamespace:
        return SimpleNamespace(
            t=t_s,
            motor_on=motor_on,
            vel_ned=[speed_m_s, 0.0, 0.0],
            quat=[1.0, 0.0, 0.0, 0.0],
        )

    # The plant integrates at 0.01 s, but design histories retain rows every
    # 0.08 s. The old implementation counted four retained rows and moved the
    # burnout record by 0.32 s. A single coarse step already spans the 0.04 s
    # physical confirmation window.
    run = SimpleNamespace(
        history=[
            snapshot(23.53, True, 2_300.0),
            snapshot(23.61, False, 2_301.0),
            snapshot(23.69, False, 2_302.0),
        ]
    )

    burnout = _burnout_sample(run)

    assert burnout["time_s"] == pytest.approx(23.61)
    assert burnout["speed_m_s"] == pytest.approx(2_301.0)
    assert burnout["confirmation_delay_s"] == pytest.approx(0.04)
    assert burnout["history_step_s"] == pytest.approx(0.08)


def test_parity_gate_fails_at_100_m_boundary_violation() -> None:
    metrics = {
        "impact_m": 100.001,
        "pitch_rmse_deg": 0.0,
        "bearing_rmse_deg": 0.0,
        "lateral_position_rmse_m": 0.0,
        "path_range_rmse_m": 0.0,
        "path_altitude_rmse_m": 0.0,
        "path_speed_rmse_m_s": 0.0,
        "burnout_time_abs_s": 0.0,
        "burnout_speed_abs_m_s": 0.0,
        "burnout_body_pitch_abs_rad": 0.0,
        "guidance_time_abs_s": 0.0,
        "guidance_position_x_abs": 0.0,
        "guidance_position_y_abs": 0.0,
        "guidance_speed_sensitivity_abs_s": 0.0,
        "guidance_flight_path_sensitivity_abs_m": 0.0,
    }

    result = _evaluate_parity_acceptance(metrics)

    assert result["overall_pass"] is False
    assert result["display_tone"] == "amber"


def test_parity_gate_blocks_wrong_guidance_linearization() -> None:
    metrics = {name: 0.0 for name in reference_trajectory_module._PARITY_LIMITS}
    metrics["guidance_position_x_abs"] = 1.001e-3

    result = _evaluate_parity_acceptance(metrics)

    assert result["overall_pass"] is False
    failed = [check for check in result["checks"] if not check["passed"]]
    assert [check["metric"] for check in failed] == ["guidance_position_x_abs"]


def _operational_acceptance_inputs() -> dict:
    return {
        "table_generation": {
            "pitch_schedule": [
                {
                    "time_s": 1.0,
                    "pitch_command_deg": 60.0,
                    "bearing_command_deg": 67.0,
                },
                {
                    "time_s": 2.0,
                    "pitch_command_deg": 59.0,
                    "bearing_command_deg": 67.0,
                },
            ],
            "lateral_reference": [
                {
                    "time_s": 1.0,
                    "lateral_position_m": 0.0,
                    "lateral_velocity_m_s": 0.0,
                },
                {
                    "time_s": 2.0,
                    "lateral_position_m": 0.0,
                    "lateral_velocity_m_s": 0.0,
                },
            ],
        },
        "position_samples": [
            {"time_s": 0.0, "range_m": 0.0, "altitude_m": 2200.0},
            {
                "time_s": 408.95,
                "range_m": 563_740.0,
                "altitude_m": 113.7,
            },
        ],
        "table_authority": {
            "observations": {
                "max_commanded_fin_abs_rad": 0.0,
                "max_history_actual_fin_abs_rad": 0.0,
                "max_trace_actual_fin_abs_rad": 0.0,
            }
        },
        "path_authority": {
            "observations": {
                "max_commanded_fin_abs_rad": 0.0,
                "max_history_actual_fin_abs_rad": 0.0,
                "max_trace_actual_fin_abs_rad": 0.0,
            }
        },
    }


def test_fixed_choice3_terminal_miss_is_diagnostic_for_gnc_handoff() -> None:
    common = _operational_acceptance_inputs()
    terminal = {
        "time_s": 408.95,
        "miss_m": 550.5287099462502,
        "downrange_error_m": -523.5,
        "crossrange_error_m": 170.4,
    }

    diagnostic = _operational_generation_acceptance(
        tolerance_m=100.0,
        terminal=terminal,
        terminal_miss_is_diagnostic=True,
        **common,
    )

    assert diagnostic["overall_pass"] is True
    assert diagnostic["diagnostic_overall_pass"] is False
    assert diagnostic["display_tone"] == "amber"
    terminal_check = next(
        check
        for check in diagnostic["checks"]
        if check["metric"] == "terminal_miss_m"
    )
    assert terminal_check["value"] == pytest.approx(550.5287099462502)
    assert terminal_check["limit"] == pytest.approx(100.0)
    assert terminal_check["evaluation_status"] == "evaluated"
    assert terminal_check["passed"] is False
    assert terminal_check["gate_role"] == "diagnostic"

    blocking = _operational_generation_acceptance(
        tolerance_m=100.0,
        terminal=terminal,
        terminal_miss_is_diagnostic=False,
        **common,
    )
    assert blocking["overall_pass"] is False


def test_fixed_choice3_nonfinite_terminal_state_still_blocks_handoff() -> None:
    acceptance = _operational_generation_acceptance(
        tolerance_m=100.0,
        terminal={
            "time_s": 408.95,
            "miss_m": math.nan,
            "downrange_error_m": 0.0,
            "crossrange_error_m": 0.0,
        },
        terminal_miss_is_diagnostic=True,
        **_operational_acceptance_inputs(),
    )

    assert acceptance["overall_pass"] is False
    terminal_integrity = next(
        check
        for check in acceptance["checks"]
        if check["metric"] == "terminal_nonfinite_values"
    )
    assert terminal_integrity["gate_role"] == "blocking"
    assert terminal_integrity["passed"] is False


def _design_run_request_for(
    geometry_override,
    *,
    stage_mass_semantics="component_stack",
    stages_override=None,
):
    """Build a reference design RunRequest for the Raj case with an optional
    wizard geometry override (shared by the two J-REF-VEHICLE-UI-READ tests)."""
    ref = load_reference_trajectory(ROCKET_ID, CASE_ID)
    eng = ref.reference_inputs.engagement
    req = ExternalReferenceTrajectoryComparisonRequest(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        geometry_override=geometry_override,
        stage_mass_semantics=stage_mass_semantics,
        stages_override=stages_override,
    )
    context = _design_target_context(req, ref)
    run_req = _design_run_request(
        req=req,
        context=context,
        guidance_params=ref.guidance_params,
        launch_pitch_deg=float(eng.launcher_elevation_deg),
        launch_heading_deg=float(eng.firing_azimuth_deg),
        duration_s=30.0,
        reference_design_phase="generated_table_replay",
        launch_mode=ref.reference_inputs.launch_mode,
        integrator=ref.reference_inputs.integrator,
    )
    return ref, run_req


def test_reference_integrator_is_input_driven_with_rk4_system_default() -> None:
    """A catalog identity never selects numerical physics implicitly.

    Existing/general cases that omit the field use the system RK4 default,
    while an artifact may still pin the same method explicitly for
    reproducibility and that value reaches the design RunRequest.
    """
    ref, run_req = _design_run_request_for(None)
    assert ref.reference_inputs is not None
    authored = ref.reference_inputs.model_dump(mode="json")
    authored.pop("integrator")
    authored.pop("aero_interpolation_arithmetic")
    authored.pop("enable_high_mach_corrections")
    authored.pop("reference_stage_separation_compatibility")

    generic_inputs = ReferenceCaseInputs.model_validate(authored)
    assert generic_inputs.integrator == "rk4"
    assert (
        generic_inputs.aero_interpolation_arithmetic
        == "legacy_float32_mach_first"
    )
    assert generic_inputs.enable_high_mach_corrections is True
    assert generic_inputs.reference_stage_separation_compatibility is None
    assert ref.reference_inputs.integrator == "rk4"
    assert run_req.integrator == "rk4"


def test_rk4_continuous_refinement_is_internal_bounded_and_not_serialized() -> None:
    request = ReferenceDesignRunRequest(
        preset=ROCKET_ID,
        integration_frame="ecef",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.183333,
        reference_rk4_continuous_substeps=4,
    )
    assert request.reference_rk4_continuous_substeps == 4
    assert (
        "reference_rk4_continuous_substeps"
        not in request.model_dump(mode="json", exclude_none=False)
    )
    with pytest.raises(ValidationError):
        ReferenceDesignRunRequest(
            preset=ROCKET_ID,
            integration_frame="ecef",
            launch_latitude_deg=15.333333,
            launch_longitude_deg=44.183333,
            reference_rk4_continuous_substeps=0,
        )
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RunRequest.model_validate(
            {
                "preset": ROCKET_ID,
                "reference_rk4_continuous_substeps": 4,
            }
        )


def test_run_resolver_preserves_reference_request_subtype_and_internal_fields() -> None:
    """Regression: common run resolution must not erase the sealed subtype."""

    request = ReferenceDesignRunRequest(
        preset=ROCKET_ID,
        integration_frame="ecef",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.183333,
        launch_altitude_m=2200.0,
        reference_gravity_model="firing_frame_j2",
        reference_firing_azimuth_deg=67.29016577,
        reference_launch_altitude_hae_m=2200.0,
        reference_stage_separation_compatibility={
            "pulse_start_s": 45.71,
            "pulse_duration_s": 0.04,
            "pulse_force_body_n": [10_000.0, 0.0, 0.0],
            "post_separation_stage_index": 1,
            "post_separation_reference_area_m2": 0.1,
        },
        reference_rk4_continuous_substeps=4,
    )

    resolved = resolve_run_request(request)
    actual = resolved.request

    assert isinstance(actual, ReferenceDesignRunRequest)
    assert actual.reference_gravity_model == "firing_frame_j2"
    assert actual.reference_firing_azimuth_deg == pytest.approx(67.29016577)
    assert actual.reference_launch_altitude_hae_m == pytest.approx(2200.0)
    assert actual.reference_stage_separation_compatibility is not None
    assert (
        actual.reference_stage_separation_compatibility
        .post_separation_reference_area_m2
        == pytest.approx(0.1)
    )
    # This field is excluded from serialization by design, so a dump/reload
    # implementation would silently reset it even if it kept the subtype.
    assert actual.reference_rk4_continuous_substeps == 4

    # The recovered deck intentionally uses its raw altitude as HAE. The
    # public RunRequest still rejects this MSL/geoid mismatch; this sealed
    # subtype alone declares the typed override and must survive the resolver's
    # final validation after the runtime projection applies it.
    raw_hae_runtime = actual.model_copy(
        update={"launch_altitude_hae_m": actual.reference_launch_altitude_hae_m}
    )
    raw_hae_resolved = resolve_run_request(raw_hae_runtime).request
    assert isinstance(raw_hae_resolved, ReferenceDesignRunRequest)
    assert raw_hae_resolved.launch_altitude_hae_m == pytest.approx(2200.0)
    with pytest.raises(
        ValidationError,
        match="launch_altitude_hae_m disagrees",
    ):
        RunRequest(
            preset=ROCKET_ID,
            integration_frame="ecef",
            launch_latitude_deg=15.333333,
            launch_longitude_deg=44.183333,
            launch_altitude_m=2200.0,
            launch_altitude_hae_m=2200.0,
        )

    trial = derive_resolved_run_request(
        resolved,
        actual.model_copy(update={"duration": actual.duration + 1.0}),
    ).request
    assert isinstance(trial, ReferenceDesignRunRequest)
    assert trial.reference_rk4_continuous_substeps == 4
    assert trial.reference_firing_azimuth_deg == pytest.approx(67.29016577)


def test_reference_only_compatibility_fields_stay_internal() -> None:
    """Gravity is public; only staging compatibility stays sealed."""

    assert "round_earth_gravity_model" in RunRequest.model_fields
    assert (
        RunRequest(
            integration_frame="ecef",
            launch_latitude_deg=15.333333,
            launch_longitude_deg=44.183333,
        ).round_earth_gravity_model
        == "firing_frame_j2"
    )
    assert "reference_gravity_model" not in RunRequest.model_fields
    assert "reference_firing_azimuth_deg" not in RunRequest.model_fields
    assert "reference_aero_interpolation_arithmetic" not in RunRequest.model_fields
    assert (
        "reference_aero_interpolation_arithmetic"
        not in ReferenceDesignRunRequest.model_fields
    )
    assert "reference_stage_separation_compatibility" not in RunRequest.model_fields
    with pytest.raises(ValidationError, match="extra_forbidden"):
        RunRequest.model_validate(
            {
                "preset": ROCKET_ID,
                "integration_frame": "ecef",
                "round_earth_gravity_model": "firing_frame_j2",
                "reference_aero_interpolation_arithmetic": (
                    "legacy_float32_mach_first"
                ),
                "reference_stage_separation_compatibility": {
                    "pulse_start_s": 45.71,
                    "pulse_duration_s": 0.04,
                    "pulse_force_body_n": [10000.0, 0.0, 0.0],
                    "post_separation_stage_index": 1,
                    "post_separation_reference_area_m2": 0.1,
                },
            }
        )


def test_reference_compatibility_bundle_uses_system_gravity_default() -> None:
    """The sealed compatibility subtype shares the public gravity default."""

    system_request = ReferenceDesignRunRequest(
        preset=ROCKET_ID,
        integration_frame="ecef",
        launch_latitude_deg=15.333333,
        launch_longitude_deg=44.183333,
    )
    assert system_request.reference_gravity_model == "firing_frame_j2"
    assert system_request.round_earth_gravity_model == "firing_frame_j2"
    with pytest.raises(ValidationError, match="requires integration_frame='ecef'"):
        ReferenceDesignRunRequest(
            preset=ROCKET_ID,
            integration_frame="flat_ned",
            reference_gravity_model="firing_frame_j2",
        )


def test_catalog_reference_uses_catalog_staging_without_compatibility_override() -> None:
    """Raj reference keeps gravity provenance but staging comes from catalog."""

    ref, run_req = _design_run_request_for(None)
    assert isinstance(run_req, ReferenceDesignRunRequest)
    assert run_req.reference_gravity_model == "firing_frame_j2"
    assert run_req.round_earth_gravity_model == "firing_frame_j2"
    assert (
        ref.reference_inputs.aero_interpolation_arithmetic
        == "legacy_float32_mach_first"
    )
    assert ref.reference_inputs.enable_high_mach_corrections is False
    assert run_req.enable_high_mach_corrections is False
    assert run_req.reference_stage_separation_compatibility is None
    preset = get_preset(ROCKET_ID)
    assert preset.stages[1].reference_diameter_m == pytest.approx(0.1)
    assert preset.stages[1].body_diameter_m == pytest.approx(0.397)
    assert preset.stages[1].reference_area_m2 == pytest.approx(0.1)
    assert preset.stages[0].separation_device is not None
    assert run_req.reference_firing_azimuth_deg == pytest.approx(
        67.29016577,
        abs=1.0e-10,
    )
    # Public RunRequest derives 2200 MSL through EGM96 (~2195.29 HAE), while
    # the recovered program used the deck's 2200 directly as raw ellipsoidal
    # height. The sealed reference field must carry that distinct initial
    # condition without weakening the public MSL/HAE validator.
    assert run_req.launch_altitude_hae_m != pytest.approx(2200.0)
    assert run_req.reference_launch_altitude_hae_m == pytest.approx(2200.0)
    launcher_config = _launcher_config_from_request(run_req)
    assert launcher_config is not None
    assert launcher_config["rail_length_m"] == pytest.approx(5.0)
    assert launcher_config["support_transition_length_m"] == pytest.approx(0.8)
    assert launcher_config["support_station_from_nose_m"] == pytest.approx(3.419)
    assert "_reference_launch_inertial_plane_heading_deg" not in launcher_config


def test_catalog_reference_dispatch_applies_recovered_raw_hae_origin() -> None:
    create_app()
    _ref, run_req = _design_run_request_for(None)
    short = run_req.model_copy(
        deep=True,
        update={"duration": 0.02, "history_min_dt": 0.01},
    )

    run = reference_trajectory_module._run_dispatcher(short)

    assert run.history
    assert run.history[0].geodetic_altitude_m == pytest.approx(2200.0, abs=0.1)


def test_reference_generation_forwards_ui_vehicle_overrides() -> None:
    """J-REF-VEHICLE-UI-READ (Rule #16): the reference generator reads the
    operator-authored vehicle from the UI, not the catalog preset alone. A
    wizard geometry edit reaches the RunRequest; its absence keeps the catalog
    preset (bit-exact / catalog_case parity intact)."""
    create_app()  # wire the design-run dispatcher

    _ref, rr_catalog = _design_run_request_for(None)
    assert rr_catalog.preset == ROCKET_ID  # catalog is still the base
    assert rr_catalog.geometry_override is None
    assert rr_catalog.stages_override is None

    edit = GeometryOverride.model_validate({"length_m": 4.219, "diameter_m": 0.60})
    _ref2, rr_edited = _design_run_request_for(edit)
    assert rr_edited.preset == ROCKET_ID
    assert rr_edited.geometry_override is not None
    assert rr_edited.geometry_override.diameter_m == pytest.approx(0.60)


def test_reference_generation_forwards_stage_mass_semantics() -> None:
    """Snapshot semantics must survive Page 2.9 -> design RunRequest.

    Losing this field makes the simulator sum successive vehicle
    configurations as independent stack components and changes the plant.
    """
    _ref, run_request = _design_run_request_for(
        None,
        stage_mass_semantics="configuration_snapshots",
        stages_override=[
            StageOverrideSpec(
                name="Launch configuration",
                mass_dry_kg=100.0,
                mass_propellant_kg=20.0,
                burn_time_s=10.0,
            ),
            StageOverrideSpec(
                name="Post-separation configuration",
                mass_dry_kg=40.0,
                mass_propellant_kg=10.0,
                burn_time_s=5.0,
            ),
        ],
    )

    assert run_request.stage_mass_semantics == "configuration_snapshots"
    assert run_request.stages_override is not None
    assert len(run_request.stages_override) == 2


def test_reference_generation_vehicle_override_changes_physics() -> None:
    """Rule #99 input influence: a wizard geometry edit CHANGES the generated
    reference. Larger diameter -> larger reference area -> more drag -> slower
    burnout, proving the UI vehicle read is physical, not cosmetic."""
    create_app()

    def burnout_speed(geometry_override) -> float:
        _ref, run_req = _design_run_request_for(geometry_override)
        run = reference_trajectory_module._design_run_dispatcher(run_req)
        return max(
            math.hypot(*(float(v) for v in snap.vel_ned))
            for snap in (run.history or [])
        )

    v_catalog = burnout_speed(None)
    v_bigger = burnout_speed(
        GeometryOverride.model_validate({"length_m": 4.219, "diameter_m": 0.60})
    )
    # Measured ~ -420 m/s; require a clear physical influence (not cosmetic).
    assert v_catalog - v_bigger > 100.0


def test_guidance_tables_consolidate_kinematic_commands() -> None:
    """Reference-generation option (ج) / §9: the artifact exposes a single
    ``guidance_tables`` structure holding the kinematic pitch/bearing/cross-range
    commands (legacy tetac/psic/zm) the operator tunes their controller against.
    ``pitch_command = teta0_base + tetac`` (offset), so ``command - offset`` is a
    constant base angle, and the provenance records that controller routines may
    execute while actuator authority remains forced zero (free-body gravity turn)."""
    from m13_py.server.reference_trajectory import _build_guidance_tables

    final_schedule = [
        {
            "time_s": 1.09,
            "legacy_pitch_state_deg": 0.0,
            "pitch_command_deg": 64.08,
            "bearing_command_deg": 67.08,
        },
        {
            "time_s": 1.69,
            "legacy_pitch_state_deg": -2.46,
            "pitch_command_deg": 61.62,
            "bearing_command_deg": 67.08,
        },
    ]
    lateral = [
        {"time_s": 1.09, "lateral_position_m": 0.0, "lateral_velocity_m_s": 0.0},
        {"time_s": 1.69, "lateral_position_m": 0.1, "lateral_velocity_m_s": 0.2},
    ]

    gt = _build_guidance_tables(final_schedule, lateral)

    assert set(gt) >= {
        "pitch_offset_deg",
        "pitch_command_deg",
        "bearing_command_deg",
        "crossrange_position_m",
        "crossrange_velocity_m_s",
        "time_s",
        "provenance",
    }
    assert gt["sample_count"] == 2
    assert gt["pitch_offset_deg"] == [0.0, -2.46]  # tetac (gravity-turn offset)
    assert gt["pitch_command_deg"] == [64.08, 61.62]  # teta0_base + tetac
    assert gt["bearing_command_deg"] == [67.08, 67.08]  # psic
    assert gt["crossrange_position_m"] == [0.0, 0.1]  # zm position
    assert gt["crossrange_velocity_m_s"] == [0.0, 0.2]  # zm velocity
    # teta0 base is a constant offset the operator's controller need not know.
    base = [c - o for c, o in zip(gt["pitch_command_deg"], gt["pitch_offset_deg"])]
    assert base[0] == pytest.approx(base[1])
    assert "controller routines execute but actuator authority is forced zero" in gt[
        "provenance"
    ]


# ── Vehicle-agnostic terminal-shell gate (any range, not just raj) ───────────
_SHORT_RANGE_TERMINAL_CONTEXT = {
    "target": {
        "altitude_hae_m": 2251.0,
        "surface_range_m": 3500.0,
        "azimuth_deg": 0.0,
    },
    "launch": {"latitude_deg": 0.0, "longitude_deg": 0.0},
}


def _ballistic_history(
    *,
    apogee_t_s: float,
    apogee_alt_m: float,
    dt_s: float = 0.5,
    end_t_s: float = 100.0,
) -> list:
    """Synthetic symmetric parabola peaking at ``apogee_t_s`` then continuing far
    below the surface — the design run's non-physical sub-surface tail (the real
    Qabtha run reaches ~-12 km at 100 s).  Downrange grows ~linearly so geodesy
    can resolve a surface range for the miss projection."""

    samples = []
    t = 0.0
    while t <= end_t_s + 1e-9:
        alt = apogee_alt_m * (1.0 - ((t - apogee_t_s) / apogee_t_s) ** 2)
        lat_deg = 0.03 * (t / 27.0)
        samples.append(
            SimpleNamespace(
                t=t,
                geodetic_altitude_m=alt,
                geodetic_lla=(lat_deg, 0.0, alt),
            )
        )
        t += dt_s
    return samples


def test_target_altitude_crossing_gates_on_apogee_not_raj_100s_floor() -> None:
    """A short-range flight (whole time-of-flight < the raj 100 s floor) must
    still resolve its terminal crossing.  The gate is now apogee-relative: the
    legacy absolute ``_LEGACY_TARGET_SHELL_MIN_TIME_S`` = 100 s exceeded the
    entire ~27 s flight of a 3.5 km shot, so the real descending crossing was
    rejected and generation failed for every non-raj range (J-REFGEN-APOGEE)."""

    run = SimpleNamespace(
        history=_ballistic_history(apogee_t_s=14.0, apogee_alt_m=3040.0)
    )
    event = _target_altitude_crossing(run, _SHORT_RANGE_TERMINAL_CONTEXT)
    assert event["event"] == "descending_target_altitude_shell_crossing"
    assert event["termination_dependency"] == "descending_crossing_after_apogee"
    assert event["apogee_time_s"] == pytest.approx(14.0, abs=0.6)
    # The crossing is after apogee and well under the old raj 100 s floor.
    assert 14.0 < float(event["time_s"]) < 30.0


def test_target_altitude_crossing_requires_a_post_apogee_descent() -> None:
    """When the design run never descends back through the target shell (still
    above it at cutoff), the reporter fails loud rather than inventing a hit."""

    run = SimpleNamespace(
        # Peaks at t=14 s (3040 m) then descends only to ~2792 m by the 18 s
        # cutoff — never reaching the 2251 m target shell.
        history=_ballistic_history(
            apogee_t_s=14.0, apogee_alt_m=3040.0, end_t_s=18.0
        )
    )
    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="did not cross the target-altitude shell",
    ):
        _target_altitude_crossing(run, _SHORT_RANGE_TERMINAL_CONTEXT)


def test_firing_frame_target_crossing_builds_earth_origin_from_hae() -> None:
    """The firing-frame terminal observable is ellipsoidal, not MSL.

    A non-zero geoid offset makes an MSL-seeded EarthModel miss the entire
    target shell even though the physical history crosses it.  This guards
    the same MSL/HAE split used by the public ECEF plant.
    """

    launch_lat_deg = 15.333333
    launch_lon_deg = 44.183333
    history = [
        SimpleNamespace(
            t=t_s,
            pos_ned=(0.0, 0.0, down_m),
            geodetic_altitude_m=geodetic_hae_m,
            geodetic_lla=(
                launch_lat_deg,
                launch_lon_deg,
                geodetic_hae_m,
            ),
        )
        for t_s, down_m, geodetic_hae_m in (
            (0.0, 0.0, 2240.0),
            (1.0, -20.0, 2260.0),
            (2.0, 0.0, 2240.0),
        )
    ]
    context = {
        "round_earth_gravity_model": "firing_frame_j2",
        "launch": {
            "latitude_deg": launch_lat_deg,
            "longitude_deg": launch_lon_deg,
            "altitude_m": 2200.0,
            "altitude_hae_m": 2240.0,
        },
        "target": {
            "altitude_hae_m": 2250.0,
            "surface_range_m": 0.0,
            "azimuth_deg": 0.0,
        },
    }

    event = _target_altitude_crossing(
        SimpleNamespace(history=history),
        context,
    )

    assert event["event"] == "descending_target_altitude_shell_crossing"
    assert event["time_s"] == pytest.approx(1.5, abs=1.0e-3)
    assert event["miss_m"] == pytest.approx(0.0, abs=1.0e-9)


def test_short_range_mission_generated_reference_generates_end_to_end(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An oracle-free vehicle still authors the independent tables honestly.

    Exact old-system parity is not evaluable without old ``tetac/psic/zm``
    files, and the endpoint must not silently substitute a closed-loop
    target-miss gate.
    """

    monkeypatch.setattr(
        reference_trajectory_module,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "generated-reference.db",
    )
    response = reference_trajectory_module.generate_external_reference_comparison(
        ExternalReferenceTrajectoryComparisonRequest(
            rocket_id=QABTHA_ROCKET_ID,
            case_id=QABTHA_CASE_ID,
            mission_solve_request={"ui_context": "durable-test"},
            refinement_tolerance_m=100.0,
            refinement_max_iterations=25,
        )
    )

    generation = response.generation
    parity = generation["parity"]
    assert parity["mode"] == (
        "independent_target_to_launch_and_aim2_tables_only"
    )
    assert parity["engineering_acceptance"]["status"] == "not_evaluable"
    assert parity["exact_acceptance"]["status"] == "not_evaluable"
    assert parity["exact_acceptance"]["overall_pass"] is False
    assert generation["status"] == (
        "independent_reference_diagnostic_limits_failed"
    )
    assert generation["closed_loop_replay"]["status"] == "deferred_by_operator"
    authored_count = len(
        generation["generated_reference"]["authored_attitude_state_table"]
    )
    assert authored_count > 0
    assert len(generation["generated_reference"]["lateral_samples"]) == (
        authored_count
    )
    assert "position_samples" not in generation["generated_reference"]


def _authority_test_run(
    *,
    actual_fin_rad: float = 0.0,
    with_gnc_trace: bool = False,
):
    history = [
        SimpleNamespace(
            t=0.0,
            fin_deflections=[actual_fin_rad, 0.0, 0.0, 0.0],
            flight_phase=0,
            current_stage=0,
            stage_separation_event=False,
        ),
        SimpleNamespace(
            t=1.0,
            fin_deflections=[0.0, 0.0, 0.0, 0.0],
            flight_phase=1,
            current_stage=1,
            stage_separation_event=True,
        ),
    ]
    trace = (
        [
            SimpleNamespace(
                actuator=SimpleNamespace(fin_cmd=[0.0, 0.0, 0.0, 0.0]),
                actual=SimpleNamespace(
                    fin_deflections=[0.0, 0.0, 0.0, 0.0]
                ),
            )
        ]
        if with_gnc_trace
        else None
    )
    return SimpleNamespace(
        history=history,
        gnc_trace=trace,
        impact_event=SimpleNamespace(
            model_dump=lambda **_kwargs: {"kind": "horizon"}
        ),
    )


def test_aim2_authority_proof_records_zero_commands_states_and_events() -> None:
    proof = _authoring_run_authority_and_events(_authority_test_run())

    assert proof["overall_pass"] is True
    assert proof["legacy_m_flag_equivalent"] == 0
    assert proof["observations"]["max_commanded_fin_abs_rad"] == 0.0
    assert proof["observations"]["max_history_actual_fin_abs_rad"] == 0.0
    assert proof["observations"]["max_trace_actual_fin_abs_rad"] == 0.0
    assert proof["observations"]["gnc_trace_samples"] == 0
    assert proof["command_path"]["control_backend"] is None
    assert proof["events"]["history_time_monotonic"] is True
    assert [row["to"] for row in proof["events"]["phase_transitions"]] == [0, 1]
    assert proof["events"]["timing_acceptance"]["evaluation_status"] == (
        "not_evaluable"
    )


def test_aim2_authority_proof_fails_loud_on_nonzero_actual_fin() -> None:
    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="non-zero actual servo/fin state",
    ):
        _authoring_run_authority_and_events(
            _authority_test_run(actual_fin_rad=1.0e-9)
        )


def test_aim2_authority_proof_rejects_any_constructed_gnc_path() -> None:
    with pytest.raises(
        ReferenceTrajectoryInvalid,
        match="unexpectedly constructed a GNC/controller path",
    ):
        _authoring_run_authority_and_events(
            _authority_test_run(with_gnc_trace=True)
        )
