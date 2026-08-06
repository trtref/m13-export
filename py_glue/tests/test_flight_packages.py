"""Authority, determinism, and strict-schema tests for post-GNC packages."""
from __future__ import annotations

import base64
import hashlib
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from m13_py.server import flight_packages as packages
from m13_py.server import board_event_bindings
from m13_py.server._flight_package_wire import inspect_wire_header
from m13_py.server._package_crypto import (
    PackageSigningKeyError,
    sha256_hex,
    sign_hash,
)
from m13_py.server.gnc_config import GncConfig


def _seed(byte: int) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode("ascii")


def _envelope() -> packages.QualifiedEnvelope:
    return packages.QualifiedEnvelope(
        altitude_m_min=0,
        altitude_m_max=100_000,
        speed_m_s_min=0,
        speed_m_s_max=3_000,
        mach_min=0,
        mach_max=10,
        qbar_pa_min=0,
        qbar_pa_max=200_000,
        mass_kg_min=10,
        mass_kg_max=1_000,
        max_target_range_m=200_000,
        max_waypoints=8,
        allowed_launch_modes=["ground"],
    )


def _compilable_gnc(**guidance_overrides) -> GncConfig:
    guidance = {
        "program": [{"lawId": "pn", "guard": "immediate"}],
        "pnGain": 4.0,
        **guidance_overrides,
    }
    return GncConfig.model_validate(
        {
            "sensors": {
                "mode": "ideal",
                "perPhase": {
                    phase: {sensor: True for sensor in ("imu", "baro", "mag", "gps")}
                    for phase in ("boost", "coast", "terminal")
                },
                "noiseMultipliers": {
                    sensor: 1.0 for sensor in ("imu", "baro", "mag", "gps")
                },
            },
            "navigation": {"backend": "ekf15", "q": [0.1] * 15, "r": [0.1] * 6},
            "guidance": guidance,
            "control": {
                "backend": "pid-cascade",
                "gains": {"kp": 2.5, "ki": 0.1, "kd": 0.2},
            },
            "allocation": {"backend": "fins", "finQDynFloorPa": 50.0},
        }
    )


def _gnc_package() -> packages.FlightGncPackage:
    return packages.FlightGncPackage(
        package_id="gnc-package-1",
        created_at=datetime(2026, 8, 4, tzinfo=timezone.utc),
        compiler_version="test-1",
        navigation_id="ekf15",
        control_id="pid-cascade",
        allocation_id="fins",
        guidance_program=[
            packages.GuidanceSegment(
                law_id="pn",
                guard="immediate",
                guard_value=None,
                reference_epoch="law_default",
                preactivation_policy="law_default",
                reset_policy="law_default",
                guard_dwell_s=0,
                handoff_type="immediate",
                handoff_duration_s=0,
                handoff_slew_rate_mps3=0,
            )
        ],
        runtime_parameters=[],
        scheduler_rates=packages.SchedulerRates(
            nav_hz=100,
            guidance_hz=50,
            control_hz=200,
            allocation_hz=200,
            telemetry_hz=20,
            health_hz=10,
        ),
        sensor_acceptance_matrix=[],
        execution_topology="separated",
        derived_runtime_models=[],
        qualified_envelope=_envelope(),
        gnc_design_hash="4" * 64,
    )


def _signed_gnc(monkeypatch) -> packages.FlightGncPackageRecord:
    monkeypatch.setenv("JIHAD_GNC_RELEASE_SIGNING_KEY", _seed(1))
    package = _gnc_package()
    digest = sha256_hex(package)
    signature, public_key = sign_hash(
        digest, env_name="JIHAD_GNC_RELEASE_SIGNING_KEY"
    )
    return packages.FlightGncPackageRecord(
        package=package,
        payload_sha256=digest,
        status="signed",
        compiled_by="engineer-a",
        signed_at=datetime.now(timezone.utc),
        signed_by="approver-b",
        signer_role="gnc_release_authority",
        signature_b64=signature,
        public_key_b64=public_key,
    )


def _signed_board_event_binding(
    monkeypatch,
    *,
    gnc_record: packages.FlightGncPackageRecord,
    firmware_sha256: str = "c" * 64,
) -> board_event_bindings.BoardEventBindingPackageRecord:
    monkeypatch.setenv("JIHAD_BOARD_EVENT_BINDING_SIGNING_KEY", _seed(3))
    package = board_event_bindings.BoardEventBindingPackage(
        package_id="beb-events-v1",
        created_at=datetime(2026, 8, 6, tzinfo=timezone.utc),
        flight_event_plan_id="events-v1",
        flight_event_plan_hash="e" * 64,
        flight_gnc_package_id=gnc_record.package.package_id,
        flight_gnc_package_hash=gnc_record.payload_sha256,
        hardware_configuration_id="hw.pixhawk.1",
        hardware_configuration_hash="b" * 64,
        firmware_sha256=firmware_sha256,
        board_component_id="board/pixhawk-6x",
        board_profile="mcu",
        event_bindings=[
            board_event_bindings.BoundBoardEvent(
                event_id="ignite",
                event_type="ignite_stage",
                logical_capability_id="stage0.ignite",
                predicates=[
                    {
                        "kind": "operator_release",
                        "producer": "operations_gcs",
                        "release": "pre_t0_event_authorized",
                    }
                ],
                depends_on=[],
                board_endpoint_id="endpoint/pixhawk-6x/igniter0",
                component_instance_id="igniter0",
                component_role="propulsion-interface",
                transport="gpio",
                driver_id="driver/stm32/gpio",
                continuity="required",
                acknowledgement="required",
                timeout_s=2.0,
                max_attempts=1,
                refusal_policy="fail_closed",
            )
        ],
    )
    record = board_event_bindings.BoardEventBindingPackageRecord(
        package=package,
        payload_sha256=sha256_hex(package),
        compiled_by="engineer-a",
    )
    return board_event_bindings.sign_board_event_binding(
        record, actor="operator"
    )


def test_signed_gnc_wire_is_deterministic_and_trust_root_bound(monkeypatch) -> None:
    record = _signed_gnc(monkeypatch)
    assert packages.verify_flight_gnc_record(record)
    first = packages.package_canonical_bytes(record)
    second = packages.package_canonical_bytes(record)
    assert first == second
    header = inspect_wire_header(
        first, expected_public_key_b64=record.public_key_b64
    )
    assert header["magic"] == "JGNC"
    assert header["payload_sha256"] == record.payload_sha256

    monkeypatch.setenv("JIHAD_GNC_RELEASE_TRUSTED_PUBLIC_KEY", _seed(9))
    assert not packages.verify_flight_gnc_record(record)


def test_signed_board_event_binding_wire_uses_jbeb_magic(monkeypatch) -> None:
    gnc_record = _signed_gnc(monkeypatch)
    record = _signed_board_event_binding(monkeypatch, gnc_record=gnc_record)

    blob = packages.package_canonical_bytes(record)
    header = inspect_wire_header(blob, expected_public_key_b64=record.public_key_b64)

    assert header["magic"] == "JBEB"
    assert header["payload_sha256"] == record.payload_sha256


def test_release_candidate_requires_matching_signed_gnc_and_board_event_binding(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(packages, "_DB_PATH", tmp_path / "flight_packages.db")
    monkeypatch.setattr(packages, "_DB_READY", False)
    gnc_record = _signed_gnc(monkeypatch)
    board_record = _signed_board_event_binding(monkeypatch, gnc_record=gnc_record)

    release = packages.create_flight_release_candidate(
        build_id="build-1",
        firmware_artifact_hash=board_record.package.firmware_sha256,
        flight_gnc_record=gnc_record,
        board_event_binding_record=board_record,
        compatible_boards=["pixhawk-6x"],
        actor="operator",
    )

    assert release.status == "draft"
    assert release.flight_gnc_package_id == gnc_record.package.package_id
    assert release.board_event_binding_package_id == board_record.package.package_id
    assert release.manifest.flight_gnc_package_hash == gnc_record.payload_sha256
    assert release.manifest.board_event_binding_package_hash == board_record.payload_sha256
    assert not hasattr(release.manifest, "flight_execution_package_hash")


def test_release_candidate_rejects_board_event_firmware_mismatch(
    monkeypatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(packages, "_DB_PATH", tmp_path / "flight_packages.db")
    monkeypatch.setattr(packages, "_DB_READY", False)
    gnc_record = _signed_gnc(monkeypatch)
    board_record = _signed_board_event_binding(monkeypatch, gnc_record=gnc_record)

    with pytest.raises(ValueError, match="different firmware hash"):
        packages.create_flight_release_candidate(
            build_id="build-1",
            firmware_artifact_hash="d" * 64,
            flight_gnc_record=gnc_record,
            board_event_binding_record=board_record,
            compatible_boards=["pixhawk-6x"],
            actor="operator",
        )


def test_compiler_accepts_only_parameters_consumed_by_selected_backends() -> None:
    config = _compilable_gnc(accelCmdMax=80.0, losRateFilterCutoffHz=5.0)
    packages._validate_compilable_gnc(config, [])
    paths = {row.path for row in packages._runtime_parameters(config)}
    assert paths == {
        "control.gains.kp",
        "control.gains.ki",
        "control.gains.kd",
        "guidance.pn_gain",
        "guidance.accel_cmd_max",
        "guidance.los_rate_filter_cutoff_hz",
        "allocation.fin_q_dyn_floor_pa",
    }


def test_compiler_carries_only_fin_hard_stops_not_simulation_dynamics() -> None:
    draft = _compilable_gnc().model_dump(by_alias=True)
    draft["actuators"] = {
        "hasTVC": False,
        "hasRCS": False,
        "rcsConfig": None,
        "finServoModel": {
            "source": "custom",
            "catalogRef": None,
            "tauServoS": 0.031,
            "deltaMaxDeg": 20.0,
            "deltaMinDeg": -18.0,
            "rateMaxDps": 492.0,
        },
    }
    config = GncConfig.model_validate(draft)

    params = {row.path: row for row in packages._runtime_parameters(config)}

    assert "actuators.fin_servo.tau_servo_s" not in params
    assert params["actuators.fin_servo.delta_max_deg"].value == 20.0
    assert params["actuators.fin_servo.delta_min_deg"].value == -18.0
    assert params["actuators.fin_servo.rate_max_dps"].value == 492.0
    assert params["actuators.fin_servo.rate_max_dps"].unit == "deg/s"


def test_runtime_parameter_capacity_uses_package_schema_limit(monkeypatch) -> None:
    config = _compilable_gnc()

    def rows(count: int) -> list[packages.RuntimeParameter]:
        return [
            packages.RuntimeParameter(
                path=f"control.capacity_guard_{index}",
                value=1.0,
                unit="1",
            )
            for index in range(count)
        ]

    monkeypatch.setattr(
        packages,
        "_runtime_parameters",
        lambda _: rows(packages._MAX_FLIGHT_RUNTIME_PARAMETERS),
    )
    packages._validate_compilable_gnc(config, [])

    monkeypatch.setattr(
        packages,
        "_runtime_parameters",
        lambda _: rows(packages._MAX_FLIGHT_RUNTIME_PARAMETERS + 1),
    )
    with pytest.raises(HTTPException) as exc:
        packages._validate_compilable_gnc(config, [])
    assert exc.value.status_code == 409
    assert exc.value.detail["fields"] == ["runtime_parameters.capacity"]


def test_compiler_accepts_per_axis_pid_package_parameters() -> None:
    draft = _compilable_gnc().model_dump(by_alias=True)
    draft["control"]["perAxisGains"] = {
        "kpPitch": 2.2,
        "kiYaw": 0.3,
        "kdRoll": 0.4,
    }
    config = GncConfig.model_validate(draft)

    packages._validate_compilable_gnc(config, [])
    params = {row.path: row.value for row in packages._runtime_parameters(config)}

    assert params["control.per_axis_gains.kp_pitch"] == 2.2
    assert params["control.per_axis_gains.ki_yaw"] == 0.3
    assert params["control.per_axis_gains.kd_roll"] == 0.4


@pytest.mark.parametrize(
    ("backend", "authored", "expected"),
    [
        (
            "dynamic-inversion",
            {
                "indi_g_pinv_damping": 0.02,
                "indi_throw_on_singular_g": True,
                "indi_moment_max_pitch": 7.5,
            },
            {
                "control.indi.g_pinv_damping": (0.02, "1"),
                "control.indi.throw_on_singular_g": (1.0, "bool"),
                "control.indi.moment_max_pitch": (7.5, "N*m"),
            },
        ),
        (
            "sliding-mode-control",
            {
                "smc_k_pitch": 4.5,
                "smc_phi_pitch": 0.12,
                "smc_eta": 2.0,
            },
            {
                "control.smc.k_pitch": (4.5, "rad/s2"),
                "control.smc.phi_pitch": (0.12, "rad/s"),
                "control.smc.eta": (2.0, "1/s"),
            },
        ),
        (
            "linear-mpc",
            {
                "lmpc_attitude_integral_gain": 0.3,
                "lmpc_qp_max_iters": 42,
                "lmpc_qp_eps_pri": 0.0002,
                "lmpc_qp_rho": 1.5,
            },
            {
                "control.lmpc.attitude_integral_gain": (0.3, "1"),
                "control.lmpc.qp_max_iters": (42.0, "count"),
                "control.lmpc.qp_eps_pri": (0.0002, "1"),
                "control.lmpc.qp_rho": (1.5, "1"),
            },
        ),
        (
            "three-loop",
            {
                "three_loop_k_a": 0.7,
                "three_loop_t_a": 0.08,
                "three_loop_moment_max": [1.0, 8.0, 9.0],
            },
            {
                "control.three_loop.k_a": (0.7, "rad/(m/s2)"),
                "control.three_loop.t_a": (0.08, "s"),
                "control.three_loop.moment_max.0": (1.0, "N*m"),
                "control.three_loop.moment_max.2": (9.0, "N*m"),
            },
        ),
        (
            "h-infinity",
            {"h_infinity_moment_max": [0.8, 6.0, 7.0]},
            {
                "control.h_infinity.moment_max.0": (0.8, "N*m"),
                "control.h_infinity.moment_max.1": (6.0, "N*m"),
                "control.h_infinity.moment_max.2": (7.0, "N*m"),
            },
        ),
    ],
)
def test_compiler_projects_only_selected_controller_typed_parameters(
    backend: str,
    authored: dict,
    expected: dict,
) -> None:
    config = _compilable_gnc()
    assert config.control is not None
    config.control.backend = backend
    config.control.params = authored

    rows = packages._runtime_parameters(config)
    actual = {row.path: (row.value, row.unit) for row in rows}

    for path, value_and_unit in expected.items():
        assert actual[path] == value_and_unit
    assert not any(path.startswith("control.params.") for path in actual)


def test_compiler_preserves_authored_pid_expert_anti_windup_zeroes() -> None:
    config = _compilable_gnc()
    assert config.control is not None
    config.control.params = {
        "kaw_att_back_calc_roll": 0.0,
        "kaw_att_back_calc_pitch": 0.0,
        "kaw_att_back_calc_yaw": 0.0,
        "kaw_back_calc_roll": 0.0,
        "kaw_back_calc_pitch": 0.0,
        "kaw_back_calc_yaw": 0.0,
    }

    params = {row.path: row for row in packages._runtime_parameters(config)}

    for path in (
        "control.attitude_loop.kaw_att_back_calc_roll",
        "control.attitude_loop.kaw_att_back_calc_pitch",
        "control.attitude_loop.kaw_att_back_calc_yaw",
        "control.rate_loop.kaw_back_calc_roll",
        "control.rate_loop.kaw_back_calc_pitch",
        "control.rate_loop.kaw_back_calc_yaw",
    ):
        assert params[path].value == 0.0
        assert params[path].unit == "1/s"


def test_compiler_rejects_tuning_for_an_inactive_controller() -> None:
    config = _compilable_gnc()
    assert config.control is not None
    config.control.backend = "dynamic-inversion"
    config.control.params = {"smc_k_pitch": 3.0}

    with pytest.raises(HTTPException) as refusal:
        packages._validate_compilable_gnc(config, [])

    assert refusal.value.detail["fields"] == [
        "control.params.smc_k_pitch is inactive for dynamic-inversion"
    ]


@pytest.mark.parametrize(
    "authored_field",
    [
        "cm_alpha_per_rad",
        "three_loop_default_dt",
        "indi_default_dt",
    ],
)
def test_compiler_rejects_design_or_replay_values_without_board_authority(
    authored_field: str,
) -> None:
    config = _compilable_gnc()
    assert config.control is not None
    if authored_field.startswith("three_loop"):
        config.control.backend = "three-loop"
    elif authored_field.startswith("indi"):
        config.control.backend = "dynamic-inversion"
    config.control.params = {authored_field: 0.01}

    with pytest.raises(HTTPException) as refusal:
        packages._validate_compilable_gnc(config, [])

    assert authored_field in refusal.value.detail["fields"][0]


def test_lqr_weights_reach_board_only_through_signed_gain_artifact() -> None:
    config = _scheduled_lqr_config()
    assert config.control is not None
    config.control.params = {
        "lqr_q_diag": [2.0, 2.0, 2.0, 1.0, 1.0, 1.0],
        "lqr_r_diag": [0.1, 0.1, 0.1],
    }

    paths = {
        row.path
        for row in packages._runtime_parameters(config)
        if row.path.startswith("control.")
    }

    assert paths == {"control.gain_schedule_enabled"}


def test_flight_gnc_projection_reports_live_untyped_fields_without_500() -> None:
    draft = _compilable_gnc().model_dump(by_alias=True)
    draft["navigation"]["ekfQDiag"] = [0.05, 0.005, 0.0001, 0.000001]
    draft["navigation"]["ekfRDiag"] = [4.0, 0.04, 1.0]
    draft["control"]["gainScheduleEnabled"] = False
    draft["control"]["attitudeLoop"] = {"kAttPitch": 8.0}

    config = packages._project_gnc_config(draft)

    packages._validate_compilable_gnc(config, [])
    params = {row.path: row.value for row in packages._runtime_parameters(config)}
    assert params["navigation.ekf_q_diag.0"] == 0.05
    assert params["navigation.ekf_r_diag.0"] == 4.0
    assert params["control.gain_schedule_enabled"] == 0.0
    assert params["control.attitude_loop.k_att_pitch"] == 8.0


@pytest.mark.parametrize(
    ("backend", "block_name", "block", "expected_path", "expected_value"),
    [
        (
            "dynamic-inversion",
            "indi",
            {"gPinvDamping": 0.03, "omegaDotCutoffHz": 35.0},
            "control.indi.g_pinv_damping",
            0.03,
        ),
        (
            "linear-mpc",
            "lmpc",
            {"qpMaxIters": 36, "qpEpsDual": 0.0003},
            "control.lmpc.qp_max_iters",
            36.0,
        ),
    ],
)
def test_rich_control_blocks_project_into_selected_typed_runtime_contract(
    backend: str,
    block_name: str,
    block: dict,
    expected_path: str,
    expected_value: float,
) -> None:
    draft = _compilable_gnc().model_dump(by_alias=True)
    draft["control"]["backend"] = backend
    draft["control"][block_name] = block

    config = packages._project_gnc_config(draft)
    params = {row.path: row.value for row in packages._runtime_parameters(config)}

    assert params[expected_path] == expected_value


def test_duplicate_control_authorities_must_agree() -> None:
    config = _compilable_gnc()
    assert config.control is not None
    config.control.params = {"pid_kp": config.control.gains.kp + 1.0}

    with pytest.raises(HTTPException) as refusal:
        packages._validate_compilable_gnc(config, [])

    assert refusal.value.detail["fields"] == [
        "conflicting runtime authority: control.gains.kp"
    ]


@pytest.mark.parametrize(
    ("retired_field", "retired_value"),
    [
        ("compiler_version", "operator-supplied"),
        ("compatible_firmware_hashes", ["1" * 64]),
        ("board_profiles", ["pixhawk-6x"]),
        ("design_evidence_hash", "2" * 64),
        ("vehicle_design_hash", "3" * 64),
        (
            "scheduler_rates",
            {
                "nav_hz": 100,
                "guidance_hz": 50,
                "control_hz": 200,
                "allocation_hz": 200,
                "telemetry_hz": 20,
                "health_hz": 10,
            },
        ),
        ("qualified_envelope", _envelope().model_dump()),
        ("derived_runtime_models", []),
    ],
)
def test_gnc_compile_request_rejects_retired_manual_authority_fields(
    retired_field: str,
    retired_value,
) -> None:
    body = {
        "gnc_design_id": "signed-gnc-1",
        retired_field: retired_value,
    }
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        packages.CompileFlightGncRequest.model_validate(body)


def test_gnc_compile_request_contains_only_inherited_signed_design_id() -> None:
    request = packages.CompileFlightGncRequest.model_validate(
        {"gnc_design_id": "signed-gnc-1"}
    )
    assert request.model_dump() == {"gnc_design_id": "signed-gnc-1"}


def test_gnc_qualification_context_is_read_from_signed_record() -> None:
    snapshot = SimpleNamespace(
        draft={
            "flightPackageQualification": {
                "qualified_envelope": _envelope().model_dump(),
                "derived_runtime_models": [],
            }
        }
    )

    context = packages._qualification_context_from_signed_gnc(snapshot)

    assert context.qualified_envelope == _envelope()
    assert context.derived_runtime_models == []


def test_gnc_compile_fails_closed_without_signed_qualification_context() -> None:
    with pytest.raises(HTTPException) as refusal:
        packages._qualification_context_from_signed_gnc(SimpleNamespace(draft={}))
    assert refusal.value.detail["reason"] == "signed_gnc_qualification_missing"


def test_gnc_compiler_derives_scheduler_rates_from_parameter_authority(
    monkeypatch,
) -> None:
    values = {
        "scheduler.nav_rate_hz": 1000,
        "scheduler.guidance_rate_hz": 100,
        "scheduler.control_rate_hz": 250,
        "scheduler.telemetry_rate_hz": 50,
        "scheduler.health_rate_hz": 10,
    }
    monkeypatch.setattr(
        packages.parameters,
        "get_info",
        lambda: SimpleNamespace(store_version=7),
    )
    monkeypatch.setattr(
        packages.parameters,
        "list_parameters",
        lambda: [
            SimpleNamespace(
                id=parameter_id,
                kind="int",
                unit="Hz",
                value=value,
                range=[1, 5000],
            )
            for parameter_id, value in values.items()
        ],
    )

    rates = packages._scheduler_rates_from_parameter_store()

    assert rates.nav_hz == 1000
    assert rates.guidance_hz == 100
    assert rates.control_hz == 250
    assert rates.allocation_hz == 250
    assert rates.telemetry_hz == 50
    assert rates.health_hz == 10


def test_compiler_emits_advanced_guidance_only_for_active_laws() -> None:
    config = _compilable_gnc(
        program=[
            {"lawId": "pitch-program", "guard": "burnout"},
            {
                "lawId": "optimal-pn",
                "guard": "immediate",
            },
        ],
        optimalPnNPrime=5.0,
        pitchProgramMode="programmed",
    )
    packages._validate_compilable_gnc(config, [])
    params = {row.path: row.value for row in packages._runtime_parameters(config)}
    assert params["guidance.optimal_pn_n_prime"] == 5.0
    assert params["guidance.pitch_program_mode"] == 1.0


def test_compiler_rejects_inactive_guidance_tuning() -> None:
    config = _compilable_gnc(optimalPnNPrime=5.0)

    with pytest.raises(HTTPException) as refusal:
        packages._validate_compilable_gnc(config, [])

    assert refusal.value.detail["fields"] == [
        "guidance.optimal_pn_n_prime has no active guidance consumer"
    ]


def test_compiler_rejects_guidance_force_phase_override() -> None:
    config = _compilable_gnc()
    config.guidance.program[0].force_phase_override = True
    with pytest.raises(HTTPException) as refusal:
        packages._validate_compilable_gnc(config, [])
    assert refusal.value.detail["reason"] == "flight_gnc_fields_not_typed"
    assert "guidance.program[0].force_phase_override" in refusal.value.detail["fields"]


def test_compiler_rejects_runtime_models_without_firmware_consumer() -> None:
    config = _compilable_gnc()
    derived = packages.DerivedRuntimeModel(
        field_id="aero-center",
        value=1.0,
        unit="m",
        frame="body",
        derivation_id="derive-aero-center",
        source_hash="a" * 64,
    )
    with pytest.raises(HTTPException) as refusal:
        packages._validate_compilable_gnc(config, [derived])
    assert refusal.value.detail["reason"] == "flight_gnc_fields_not_typed"
    assert "derived_runtime_models" in refusal.value.detail["fields"]


def _scheduled_lqr_config() -> GncConfig:
    config = _compilable_gnc()
    assert config.control is not None
    config.control.backend = "lqr"
    config.control.gain_schedule_enabled = True
    return config


def _signed_lqr_snapshot(**artifact_overrides):
    artifact = {
        "format": "jgtb",
        "sha256": "a" * 64,
        "byte_length": 4096,
        "design_dt_s": 0.005,
        "vehicle_id": "rocket-a",
        **artifact_overrides,
    }
    return SimpleNamespace(
        sign_margin_gate={"status": "passed", "execution_artifact": artifact}
    )


def _sealed_gnc_design_record(
    *,
    sign_margin_gate: dict | None = None,
) -> packages.gnc.GncRecord:
    draft = _compilable_gnc().model_dump(by_alias=True)
    draft["flightPackageQualification"] = {
        "qualified_envelope": _envelope().model_dump(),
        "derived_runtime_models": [],
    }
    gate = sign_margin_gate or {"status": "passed"}
    signed_hash = hashlib.sha256(
        packages.gnc.canonical_gnc_signature_bytes(draft, gate)
    ).hexdigest()
    return packages.gnc.GncRecord(
        id="sealed-gnc-design",
        owner_actor="engineer",
        draft=draft,
        signed_at=datetime.now(timezone.utc),
        signed_by="operator",
        signed_hash=signed_hash,
        sign_margin_gate=gate,
    )


def test_compile_hydrates_signed_gnc_authority_after_process_restart(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """Compilation must not depend on a prior GET warming the GNC cache."""

    durable_record = _sealed_gnc_design_record()
    monkeypatch.setattr(packages.gnc, "_DB_PATH", tmp_path / "gnc.db")
    monkeypatch.setattr(packages.gnc, "_DB_INITIALIZED", False)
    monkeypatch.setattr(packages.gnc, "_GNC_STORE", {})
    packages.gnc._persist(durable_record)

    # Simulate a new server process: durable bytes remain, the cache does not.
    packages.gnc._GNC_STORE.clear()
    packages.gnc._DB_INITIALIZED = False
    persisted: list[packages.FlightGncPackageRecord] = []
    monkeypatch.setattr(
        packages,
        "_put",
        lambda _kind, _record_id, record, **_kwargs: persisted.append(record),
    )
    monkeypatch.setattr(packages.audit, "append_internal", lambda **_kwargs: None)

    compiled = packages.compile_flight_gnc(
        packages.CompileFlightGncRequest(gnc_design_id=durable_record.id),
        actor="engineer",
    )

    assert compiled.package.gnc_design_hash == durable_record.signed_hash
    assert persisted == [compiled]


@pytest.mark.parametrize(
    "tamper_target",
    ["draft", "qualification", "execution_artifact"],
)
def test_compile_recomputes_gnc_seal_before_trusting_persisted_inputs(
    monkeypatch,
    tamper_target: str,
) -> None:
    gate = {
        "status": "passed",
        "execution_artifact": {
            "format": "jgtb",
            "sha256": "a" * 64,
            "byte_length": 4096,
            "design_dt_s": 0.005,
        },
    }
    record = _sealed_gnc_design_record(
        sign_margin_gate=gate if tamper_target == "execution_artifact" else None
    )
    if tamper_target == "draft":
        record.draft["control"]["gains"]["kp"] = 9.0
    elif tamper_target == "qualification":
        record.draft["flightPackageQualification"]["qualified_envelope"][
            "mach_max"
        ] = 11.0
    else:
        assert record.sign_margin_gate is not None
        record.sign_margin_gate["execution_artifact"]["sha256"] = "b" * 64
    monkeypatch.setitem(packages.gnc._GNC_STORE, record.id, record)

    with pytest.raises(HTTPException) as refusal:
        packages.compile_flight_gnc(
            packages.CompileFlightGncRequest(gnc_design_id=record.id),
            actor="engineer",
        )

    assert refusal.value.status_code == 409
    assert refusal.value.detail["reason"] == "signed_gnc_integrity_failed"


def test_compiler_inherits_exact_signed_gain_schedule_binding() -> None:
    artifact = packages._gain_schedule_artifact_from_signed_gnc(
        _signed_lqr_snapshot(), _scheduled_lqr_config()
    )

    assert artifact == packages.GainScheduleArtifact(
        format="jgtb",
        sha256="a" * 64,
        byte_length=4096,
        design_dt_s=0.005,
    )


def test_compiler_rejects_scheduled_lqr_without_signed_artifact() -> None:
    snapshot = SimpleNamespace(sign_margin_gate={"status": "passed"})

    with pytest.raises(HTTPException) as refusal:
        packages._gain_schedule_artifact_from_signed_gnc(
            snapshot, _scheduled_lqr_config()
        )

    assert refusal.value.detail["reason"] == (
        "signed_gnc_gain_schedule_artifact_missing"
    )


@pytest.mark.parametrize(
    ("overrides", "reason"),
    [
        ({"format": "JGTB-v2"}, "signed_gnc_gain_schedule_artifact_invalid"),
        ({"sha256": "A" * 64}, "signed_gnc_gain_schedule_artifact_invalid"),
        ({"byte_length": 0}, "signed_gnc_gain_schedule_artifact_invalid"),
        ({"design_dt_s": 0.0}, "signed_gnc_gain_schedule_artifact_invalid"),
        ({"format": "jtls"}, "signed_gnc_gain_schedule_format_mismatch"),
    ],
)
def test_compiler_rejects_invalid_or_mismatched_signed_gain_binding(
    overrides: dict,
    reason: str,
) -> None:
    with pytest.raises(HTTPException) as refusal:
        packages._gain_schedule_artifact_from_signed_gnc(
            _signed_lqr_snapshot(**overrides), _scheduled_lqr_config()
        )
    assert refusal.value.detail["reason"] == reason


def test_gain_schedule_binding_is_covered_by_package_hash() -> None:
    package = _gnc_package()
    first = package.model_copy(
        update={
            "gain_schedule_artifact": packages.GainScheduleArtifact(
                format="jgtb",
                sha256="a" * 64,
                byte_length=4096,
                design_dt_s=0.005,
            )
        }
    )
    second = first.model_copy(deep=True)
    assert second.gain_schedule_artifact is not None
    second.gain_schedule_artifact.sha256 = "b" * 64

    assert sha256_hex(first) != sha256_hex(second)


def test_gnc_and_execution_authority_keys_are_not_interchangeable(monkeypatch) -> None:
    record = _signed_gnc(monkeypatch)
    monkeypatch.setenv("JIHAD_EXECUTION_RELEASE_SIGNING_KEY", _seed(2))
    monkeypatch.setenv(
        "JIHAD_GNC_RELEASE_TRUSTED_PUBLIC_KEY",
        sign_hash(
            "0" * 64, env_name="JIHAD_EXECUTION_RELEASE_SIGNING_KEY"
        )[1],
    )
    assert not packages.verify_flight_gnc_record(record)


def test_development_mode_derives_local_release_key_from_auth_secret(monkeypatch) -> None:
    monkeypatch.delenv("JIHAD_GNC_RELEASE_SIGNING_KEY", raising=False)
    monkeypatch.setenv("JIHAD_AUTH_MODE", "development")
    monkeypatch.setenv("JIHAD_AUTH_SECRET", "dev-auth-secret-0123456789abcdef012345")

    first = sign_hash("0" * 64, env_name="JIHAD_GNC_RELEASE_SIGNING_KEY")
    second = sign_hash("0" * 64, env_name="JIHAD_GNC_RELEASE_SIGNING_KEY")

    assert first == second


def test_production_mode_requires_explicit_release_key(monkeypatch) -> None:
    monkeypatch.delenv("JIHAD_GNC_RELEASE_SIGNING_KEY", raising=False)
    monkeypatch.setenv("JIHAD_AUTH_MODE", "production")
    monkeypatch.setenv("JIHAD_AUTH_SECRET", "prod-auth-secret-0123456789abcdef012345")

    with pytest.raises(PackageSigningKeyError, match="not configured"):
        sign_hash("0" * 64, env_name="JIHAD_GNC_RELEASE_SIGNING_KEY")


def test_qualified_envelope_rejects_inverted_range() -> None:
    body = _envelope().model_dump()
    body["mass_kg_min"] = 100
    body["mass_kg_max"] = 10
    with pytest.raises(ValidationError, match="mass_kg_min"):
        packages.QualifiedEnvelope.model_validate(body)


def test_unsigned_package_cannot_be_serialized() -> None:
    package = _gnc_package()
    record = packages.FlightGncPackageRecord(
        package=package,
        payload_sha256=sha256_hex(package),
        compiled_by="engineer-a",
    )
    with pytest.raises(ValueError, match="must be signed"):
        packages.package_canonical_bytes(record)


def test_operator_can_sign_package_they_compiled(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(packages, "_DB_PATH", tmp_path / "flight_packages.db")
    monkeypatch.setattr(packages, "_DB_READY", False)
    monkeypatch.setenv("JIHAD_GNC_RELEASE_SIGNING_KEY", _seed(2))
    package = _gnc_package()
    record = packages.FlightGncPackageRecord(
        package=package,
        payload_sha256=sha256_hex(package),
        compiled_by="operator",
    )
    packages._put("flight_gnc", package.package_id, record)

    signed = packages.sign_flight_gnc(package.package_id, actor="operator")

    assert signed.status == "signed"
    assert signed.signed_by == "operator"
    assert signed.signer_role == "gnc_release_authority"
    assert packages.verify_flight_gnc_record(signed)


@pytest.mark.parametrize(
    ("path", "expected_unit"),
    [
        ("navigation.ekf_q_diag.0", "mixed"),
        ("guidance.pitch_program_schedule_s.0", "s"),
        ("guidance.pitch_schedule.0.bearing_deg", "deg"),
        ("control.three_loop.k_a", "rad/(m/s2)"),
        ("control.attitude_loop.att_integrator_clamp_pitch", "rad"),
        ("control.attitude_loop.omega_cmd_max", "rad/s"),
        ("control.rate_loop.omega_lpf_cutoff_hz", "Hz"),
        ("control.alpha_auth.moment_max_qbar_coeff", "N*m/Pa"),
        ("control.alt_hold.direct_fin_output", "bool"),
        ("control.alt_hold.kp_per_qbar", "1/(m*Pa)"),
        ("control.attitude_loop.kaw_att_back_calc_pitch", "1/s"),
        ("control.rate_loop.kaw_back_calc_yaw", "1/s"),
        ("control.indi.g_pinv_damping", "1"),
        ("control.smc.k_pitch", "rad/s2"),
        ("control.lmpc.qp_max_iters", "count"),
        ("allocation.fin_delta_trim_deg.0", "deg"),
    ],
)
def test_runtime_unit_registry_preserves_dynamic_path_units(
    path: str,
    expected_unit: str,
) -> None:
    assert packages._unit_for_path(path) == expected_unit
