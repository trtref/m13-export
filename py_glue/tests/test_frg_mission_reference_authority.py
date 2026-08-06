"""Fused GNC mission-table authority contract.

The rocket catalog owns vehicle/control policy.  The active mission owns the
tetac/psic/zm tables, and the runtime accepts them only when they are identical
to one sealed, accepted generation artifact.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import m13_py.jihad_py as m13_py
from m13_py.server import gnc_factories
from m13_py.server import reference_trajectory as reference_mod
from m13_py.server.app import create_app
from m13_py.server.gnc_config import GuidanceReferencePackageBinding
from m13_py.server.reference_trajectory import (
    build_mission_runtime_reference_patch,
    validate_fused_runtime_reference,
)
from m13_py.server.fused_reserve_loader import _load_props
from m13_py.server.schemas import FrgParams


ROCKET_ID = "rocket_canard_warhead_raj"
CASE_ID = "raj_v4_bl5t1"
GENERATION_HASH = "a" * 64
SOURCE_HASH = "b" * 64
MISSION_HASH = "c" * 64
SOFTWARE_SIL_ACCEPTANCE = {
    "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
    "runtimeStatus": "accepted",
    "verificationScope": "software_sil",
    "hardwareValidationStatus": "hil_deferred",
}


def _runtime_tables(pitch_deg: tuple[float, float] = (64.0, 34.0)) -> dict:
    return {
        "boost_pitch_schedule_s": [0.0, 80.0],
        "boost_pitch_schedule_deg": list(pitch_deg),
        "boost_bearing_schedule_deg": [67.2, 67.0],
        "boost_lateral_schedule_s": [0.0, 80.0],
        "boost_lateral_position_m": [0.0, -450.0],
        "boost_lateral_velocity_m_s": [0.0, -7.0],
        "boost_lateral_k_vz": 20.0,
        "boost_lateral_firing_azimuth_deg": 67.2,
        "boost_lateral_cross_track_sign": 1.0,
    }


def _binding(
    *,
    software_sil_accepted: bool = False,
    apply_burnout_reference: bool = False,
) -> dict:
    binding = {
        "rocket_id": ROCKET_ID,
        "case_id": CASE_ID,
        "artifact_sha256": GENERATION_HASH,
        "source_artifact_sha256": SOURCE_HASH,
        "mission_solve_request_sha256": MISSION_HASH,
        "ready_for_guidance_replay": True,
        "applied_components": ["attitude_schedule", "lateral_reference"],
    }
    if software_sil_accepted:
        binding["runtime_acceptance"] = SOFTWARE_SIL_ACCEPTANCE
    if apply_burnout_reference:
        binding["applied_components"].append("burnout_reference")
    return binding


def _generated_reference(
    tables: dict,
    *,
    software_sil_accepted: bool = False,
    source_compatibility: bool = False,
    burnout_speed_mps: float | None = None,
) -> SimpleNamespace:
    attitude = {
        "pitch_schedule": [
            {
                "time_s": time_s,
                "pitch_deg": pitch_deg,
                "bearing_deg": bearing_deg,
            }
            for time_s, pitch_deg, bearing_deg in zip(
                tables["boost_pitch_schedule_s"],
                tables["boost_pitch_schedule_deg"],
                tables["boost_bearing_schedule_deg"],
            )
        ]
    }
    lateral = {
        "samples_data": [
            {
                "time_s": time_s,
                "lateral_position_m": position_m,
                "lateral_velocity_m_s": velocity_m_s,
            }
            for time_s, position_m, velocity_m_s in zip(
                tables["boost_lateral_schedule_s"],
                tables["boost_lateral_position_m"],
                tables["boost_lateral_velocity_m_s"],
            )
        ],
        "k_vz": tables["boost_lateral_k_vz"],
        "firing_azimuth_deg": tables["boost_lateral_firing_azimuth_deg"],
        "cross_track_sign": tables["boost_lateral_cross_track_sign"],
    }
    component = lambda payload: SimpleNamespace(  # noqa: E731 - compact fixture
        **payload,
        model_dump=lambda **_kwargs: payload,
    )
    generation = {
        "generation_artifact_sha256": GENERATION_HASH,
        "source_artifact_sha256": SOURCE_HASH,
        "mission_solve_request_sha256": MISSION_HASH,
        "mode": "operational_mission_generation",
        "acceptance": {"overall_pass": True},
    }
    if software_sil_accepted:
        generation.update(
            {
                "mode": "independent_reference_authoring",
                "reference_input_mode": "catalog_case",
                "guidance_reference_runtime_acceptance": (
                    SOFTWARE_SIL_ACCEPTANCE
                ),
                "acceptance": {
                    "overall_pass": False,
                    "diagnostic_overall_pass": True,
                    "acceptance_eligible": False,
                    "formal_numerical_parity_status": "not_evaluable",
                    "qualification_status": "not_qualified",
                    "semantic_role": "frozen_diagnostic_limits",
                },
            }
        )
    if source_compatibility:
        generation.update(
            {
                "mode": "source_compatibility_replay",
                "reference_authority": (
                    "engineering_source_compatibility"
                ),
                "reference_input_mode": "catalog_case",
                "guidance_reference_runtime_acceptance": (
                    SOFTWARE_SIL_ACCEPTANCE
                ),
                "acceptance": {
                    "overall_pass": False,
                    "diagnostic_overall_pass": True,
                    "acceptance_eligible": False,
                    "formal_numerical_parity_status": "not_evaluable",
                    "qualification_status": "not_qualified",
                    "semantic_role": "source_compatibility_comparator",
                },
            }
        )
    return SimpleNamespace(
        rocket_id=ROCKET_ID,
        case_id=CASE_ID,
        generation=generation,
        reference_inputs=SimpleNamespace(
            engagement=SimpleNamespace(
                teta0_deg=tables.get(
                    "boost_pre_table_pitch_hold_deg", 65.225262
                ),
                firing_azimuth_deg=tables.get(
                    "boost_pre_table_bearing_hold_deg",
                    tables["boost_lateral_firing_azimuth_deg"],
                ),
            )
        ),
        reference_package=SimpleNamespace(
            completeness=SimpleNamespace(
                ready_for_guidance_replay=True,
                ready_for_control_tuning_reference=False,
                available=["attitude_schedule", "lateral_reference"],
                partial=[],
                missing=["reference_path", "guidance_correction"],
            ),
            attitude_schedule=component(
                {
                    **attitude,
                    **(
                        {
                            "pre_table_pitch_hold_deg": tables[
                                "boost_pre_table_pitch_hold_deg"
                            ],
                            "pre_table_bearing_hold_deg": tables[
                                "boost_pre_table_bearing_hold_deg"
                            ],
                        }
                        if float(
                            tables["boost_pitch_schedule_s"][0]
                        ) > 0.0
                        else {}
                    ),
                }
            ),
            lateral_reference=component(lateral),
            burnout_reference=component(
                {
                    "status": (
                        "available"
                        if burnout_speed_mps is not None
                        else "not_generated_yet"
                    ),
                    "samples_data": (
                        []
                        if burnout_speed_mps is None
                        else [
                            {
                                "time_s": 23.6,
                                "speed_m_s": burnout_speed_mps,
                                "body_pitch_rad": 0.814176,
                            }
                        ]
                    ),
                }
            ),
        ),
    )


def test_backend_projects_durable_mission_reference_without_client_tables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    generated = _generated_reference(tables)
    trajectory = {
        "activeGncReferenceHash": GENERATION_HASH,
        "referenceTrajectoryCandidateHash": GENERATION_HASH,
        "activeGncReferenceCaseId": CASE_ID,
        "activeGncReferenceMissionSha256": MISSION_HASH,
        "activeGncReferenceRuntimeAcceptance": SOFTWARE_SIL_ACCEPTANCE,
    }
    monkeypatch.setattr(
        "m13_py.server.missions.get_simulation_scenario",
        lambda mission_id: SimpleNamespace(
            id=mission_id,
            draft=SimpleNamespace(trajectory=trajectory),
        ),
    )
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda generation_hash: generated
        if generation_hash == GENERATION_HASH
        else pytest.fail("unexpected generated-reference identity"),
    )

    patch = build_mission_runtime_reference_patch(
        mission_id="mission-adopted-raj",
        preset=ROCKET_ID,
        existing_frg_params={
            "boost_pitch_schedule_deg": [1.0, 2.0],
            "control_profile": {"source": "catalog"},
        },
    )

    assert patch["guidanceReferencePackage"]["artifactSha256"] == GENERATION_HASH
    assert patch["guidanceReferencePackage"]["runtimeAcceptance"] == (
        SOFTWARE_SIL_ACCEPTANCE
    )
    assert patch["frgParams"]["boost_pitch_schedule_deg"] == (
        tables["boost_pitch_schedule_deg"]
    )
    assert patch["frgParams"]["boost_lateral_position_m"] == (
        tables["boost_lateral_position_m"]
    )
    assert patch["frgParams"]["control_profile"] == {"source": "catalog"}


def test_partial_mission_table_is_rejected_by_request_schema() -> None:
    with pytest.raises(ValueError, match="requires time, pitch, and bearing"):
        FrgParams(
            boost_pitch_schedule_s=[0.0, 1.0],
            boost_pitch_schedule_deg=[64.0, 63.0],
        )

    with pytest.raises(ValueError, match="requires pitch and bearing"):
        FrgParams(
            **_runtime_tables(),
            boost_pre_table_pitch_hold_deg=65.225262,
        )


def test_pre_table_hold_is_sealed_with_the_adopted_mission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    tables["boost_pitch_schedule_s"] = [1.09, 80.0]
    tables["boost_lateral_schedule_s"] = [1.09, 80.0]
    tables["boost_pre_table_pitch_hold_deg"] = 65.225262
    tables["boost_pre_table_bearing_hold_deg"] = 67.29016577
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(tables),
    )
    validate_fused_runtime_reference(
        preset=ROCKET_ID,
        binding=_binding(),
        frg_params=FrgParams.model_validate(tables),
    )
    drifted = dict(tables)
    drifted["boost_pre_table_pitch_hold_deg"] = 65.0
    with pytest.raises(
        ValueError, match="boost_pre_table_pitch_hold_deg"
    ):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=_binding(),
            frg_params=FrgParams.model_validate(drifted),
        )


def test_fused_runtime_rejects_absent_adopted_package() -> None:
    with pytest.raises(ValueError, match="requires an adopted mission-generated"):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=None,
            frg_params=None,
        )


def test_run_endpoint_fails_before_flight_when_package_is_absent() -> None:
    response = TestClient(create_app()).post(
        "/api/runs",
        json={
            "preset": ROCKET_ID,
            "duration": 1.0,
            "dt": 0.01,
            "integration_frame": "flat_ned",
            "gnc_mode": "fused_reserve",
            "navigation_backend": "truth",
        },
    )

    assert response.status_code == 422
    assert "requires an adopted mission-generated" in response.json()["detail"]


def test_run_endpoint_rejects_ambiguous_fused_and_separated_authority() -> None:
    response = TestClient(create_app()).post(
        "/api/runs",
        json={
            "preset": ROCKET_ID,
            "duration": 30.0,
            "gnc_mode": "fused_reserve",
            "guidance_backend": "pn",
            "control_backend": "three-loop",
            "allocation_backend": "fins",
        },
    )

    assert response.status_code == 422
    detail = str(response.json()["detail"])
    assert "fused_reserve" in detail
    assert "inactive separated-stack fields" in detail


def test_operator_causal_gain_edit_changes_full_run_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Rule #99: the active regime-gain page changes `/api/runs` output."""

    tables = _runtime_tables()
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(tables),
    )
    props = _load_props(ROCKET_ID)
    assert props is not None
    authored = copy.deepcopy(props["frg_control_profile"])
    neutral = copy.deepcopy(authored)
    channels = (
        "k_att", "k_rate", "k_int", "k_roll", "k_att_yaw",
        "k_rate_yaw", "k_int_yaw", "k_inner_pitch", "k_inner_yaw",
        "k_roll_att", "k_roll_int",
    )
    for regimes in neutral["regime_gains"].values():
        for bands in regimes.values():
            for page in bands:
                for channel in channels:
                    page[f"{channel}_num"] = []
                    page[f"{channel}_den"] = [1.0]
                for key in (
                    "gain_surfaces",
                    "regime_entry_latched_scale",
                    "regime_entry_latched_from",
                    "transition_from_explicit",
                    "transition_from_previous_edge_source",
                    "transition_blend_max_fraction",
                ):
                    page.pop(key, None)

    binding = {
        "schema": "jih-m13-guidance-reference-package-binding.v1",
        "rocketId": ROCKET_ID,
        "caseId": CASE_ID,
        "artifactSha256": GENERATION_HASH,
        "sourceArtifactSha256": SOURCE_HASH,
        "missionSolveRequestSha256": MISSION_HASH,
        "readyForGuidanceReplay": True,
        "readyForControlTuningReference": False,
        "appliedComponents": ["attitude_schedule", "lateral_reference"],
        "missingComponents": [],
    }

    def run(profile: dict):
        body = {
            "preset": ROCKET_ID,
            "duration": 8.0,
            "dt": 0.02,
            "history_min_dt": 0.1,
            "integration_frame": "flat_ned",
            "launch_pitch_deg": 70.0,
            "launch_heading_deg": 67.0,
            "gnc_mode": "fused_reserve",
            "navigation_backend": "truth",
            "guidance_reference_package": binding,
            "frg_params": {**tables, "control_profile": profile},
            "target_pose": {
                "position_ned": [50_000.0, 0.0, 0.0],
                "velocity_ned": [0.0, 0.0, 0.0],
            },
        }
        response = TestClient(
            create_app(), raise_server_exceptions=False
        ).post("/api/runs", json=body)
        assert response.status_code == 200, response.text
        return response.json()

    active_run = run(authored)
    neutral_run = run(neutral)
    assert active_run["run_snapshot"]["request_hash"] != (
        neutral_run["run_snapshot"]["request_hash"]
    )
    active_fins = [
        sample["fin_deflections"] for sample in active_run["history"]
    ]
    neutral_fins = [
        sample["fin_deflections"] for sample in neutral_run["history"]
    ]
    paired_fins = zip(active_fins, neutral_fins)
    max_fin_delta = max(
        abs(active - neutral)
        for active_sample, neutral_sample in paired_fins
        for active, neutral in zip(active_sample, neutral_sample)
    )
    active_peak = max(
        abs(value) for sample in active_fins for value in sample
    )
    relative_fin_delta = max_fin_delta / max(active_peak, 1.0e-12)
    assert relative_fin_delta > 0.01, relative_fin_delta


def test_fused_factory_never_constructs_the_separated_stack(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda generation_hash: (
            _generated_reference(tables)
            if generation_hash == GENERATION_HASH
            else None
        ),
    )

    _nav, guidance, autopilot, _allocator = gnc_factories.build_chain_for_request(
        "truth",
        "not-a-guidance-backend",
        "not-a-control-backend",
        "not-an-allocation-backend",
        dt=0.01,
        preset=ROCKET_ID,
        guidance_params={"pitch_program_mode": "invalid-and-inactive"},
        gnc_mode="fused_reserve",
        frg_params=FrgParams.model_validate(tables),
        guidance_reference_package=_binding(),
    )

    assert isinstance(guidance, m13_py.gnc.FusedGnc)
    assert isinstance(autopilot, m13_py.gnc.PassthroughAutopilot)


@pytest.mark.parametrize("binding_shape", ["typed", "wire"])
def test_exact_adopted_package_accepts_runtime_binding_shapes(
    monkeypatch: pytest.MonkeyPatch,
    binding_shape: str,
) -> None:
    """The verifier accepts the typed request model and its actual wire form."""
    tables = _runtime_tables()
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda generation_hash: (
            _generated_reference(tables)
            if generation_hash == GENERATION_HASH
            else None
        ),
    )
    binding = GuidanceReferencePackageBinding.model_validate(
        {
            "rocketId": ROCKET_ID,
            "caseId": CASE_ID,
            "artifactSha256": GENERATION_HASH,
            "sourceArtifactSha256": SOURCE_HASH,
            "missionSolveRequestSha256": MISSION_HASH,
            "readyForGuidanceReplay": True,
            "readyForControlTuningReference": True,
            "appliedComponents": [
                "attitude_schedule",
                "lateral_reference",
            ],
            "missingComponents": [],
        }
    )
    if binding_shape == "wire":
        binding = binding.model_dump(mode="json", by_alias=True)

    validate_fused_runtime_reference(
        preset=ROCKET_ID,
        binding=binding,
        frg_params=tables,
    )


def test_subnanosecond_decimal_round_trip_is_not_table_drift(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adopted = _runtime_tables()
    runtime = _runtime_tables()
    runtime["boost_pitch_schedule_s"][1] -= 5.0e-14
    runtime["boost_lateral_schedule_s"][1] -= 5.0e-14
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(adopted),
    )

    validate_fused_runtime_reference(
        preset=ROCKET_ID,
        binding=_binding(),
        frg_params=runtime,
    )


def test_subnanosecond_internal_package_time_axes_are_aligned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = _runtime_tables()
    generated = _generated_reference(runtime)
    pitch_schedule = (
        generated.reference_package.attitude_schedule.model_dump(mode="json")[
            "pitch_schedule"
        ]
    )
    pitch_schedule[1]["time_s"] -= 5.0e-14
    generated.reference_package.attitude_schedule = SimpleNamespace(
        model_dump=lambda **_kwargs: {"pitch_schedule": pitch_schedule}
    )
    runtime["boost_pitch_schedule_s"][1] -= 5.0e-14
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: generated,
    )

    validate_fused_runtime_reference(
        preset=ROCKET_ID,
        binding=_binding(),
        frg_params=runtime,
    )


def test_comparison_acceptance_cannot_reach_mission_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    generated = _generated_reference(
        tables, software_sil_accepted=True
    )
    assert generated.generation["acceptance"]["overall_pass"] is False
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: generated,
    )

    with pytest.raises(
        ValueError,
        match="does not match its sealed software evidence",
    ):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=_binding(software_sil_accepted=True),
            frg_params=tables,
        )


def test_source_compatibility_reference_is_design_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    generated = _generated_reference(
        tables,
        source_compatibility=True,
    )
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: generated,
    )
    binding = _binding(software_sil_accepted=True)

    with pytest.raises(
        ValueError,
        match="comparison-only.*run_purpose='gnc_design'",
    ):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=binding,
            frg_params=tables,
            run_purpose="mission_simulation",
        )

    validate_fused_runtime_reference(
        preset=ROCKET_ID,
        binding=binding,
        frg_params=tables,
        run_purpose="gnc_design",
    )


def test_applied_burnout_reference_must_reach_runtime_exactly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    tables["boost_burnout_reference_speed_mps"] = 2316.754036
    generated = _generated_reference(
        tables,
        source_compatibility=True,
        burnout_speed_mps=2316.754036,
    )
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: generated,
    )
    binding = _binding(
        software_sil_accepted=True,
        apply_burnout_reference=True,
    )

    validate_fused_runtime_reference(
        preset=ROCKET_ID,
        binding=binding,
        frg_params=tables,
        run_purpose="gnc_design",
    )
    drifted = dict(tables)
    drifted["boost_burnout_reference_speed_mps"] = 2316.022879
    with pytest.raises(
        ValueError,
        match="boost_burnout_reference_speed_mps",
    ):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=binding,
            frg_params=drifted,
            run_purpose="gnc_design",
        )


def test_source_compatibility_artifact_seals_exact_raj_tables(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(
        reference_mod,
        "_GENERATED_REFERENCE_DB_PATH",
        tmp_path / "reference_trajectories.db",
    )
    source = reference_mod.load_reference_trajectory(ROCKET_ID, CASE_ID)
    generated = (
        reference_mod.create_engineering_source_compatibility_reference(
            rocket_id=ROCKET_ID,
            case_id=CASE_ID,
            mission_solve_request={
                "rocket_model_id": ROCKET_ID,
                "reference_case_id": CASE_ID,
                "purpose": "source_compatibility_replay",
            },
            lateral_velocity_error_weight=20.0,
            lateral_cross_track_sign=1.0,
        )
    )
    generation = generated.generation or {}
    reloaded = reference_mod.load_generated_reference(
        generation["generation_artifact_sha256"]
    )
    assert generation["mode"] == "source_compatibility_replay"
    assert (
        generation["reference_authority"]
        == "engineering_source_compatibility"
    )
    assert generation["source_artifact_sha256"] == source.artifact_sha256
    assert reloaded.reference_package is not None
    assert source.reference_package is not None
    actual_attitude_package = (
        reloaded.reference_package.attitude_schedule.model_dump(mode="json")
    )
    actual_attitude = actual_attitude_package["pitch_schedule"]
    source_attitude = source.reference_package.attitude_schedule.model_dump(
        mode="json"
    )["pitch_schedule"]
    assert actual_attitude == source_attitude
    assert actual_attitude_package["pre_table_pitch_hold_deg"] == pytest.approx(
        source.reference_inputs.engagement.teta0_deg
    )
    assert actual_attitude_package[
        "pre_table_bearing_hold_deg"
    ] == pytest.approx(
        source.reference_inputs.engagement.firing_azimuth_deg
    )
    assert actual_attitude_package["pre_table_hold_source"] == (
        "reference_inputs.engagement.teta0_deg+firing_azimuth_deg"
    )
    lateral = reloaded.reference_package.lateral_reference.model_dump(
        mode="json"
    )
    assert lateral["samples_data"] == (
        source.reference_package.lateral_reference.model_dump(mode="json")[
            "samples_data"
        ]
    )
    assert lateral["k_vz"] == pytest.approx(20.0)
    assert lateral["firing_azimuth_deg"] == pytest.approx(67.29016577)
    assert lateral["cross_track_sign"] == pytest.approx(1.0)


def test_software_sil_reference_requires_exact_typed_acceptance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = _runtime_tables()
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(
            tables, software_sil_accepted=True
        ),
    )

    with pytest.raises(
        ValueError, match="does not match its sealed software evidence"
    ):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=_binding(),
            frg_params=tables,
        )
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(tables),
    )
    mismatched = _binding(software_sil_accepted=True)
    mismatched["runtime_acceptance"] = {
        "schema": "jih-m13-guidance-reference-runtime-acceptance.v1",
        "runtimeStatus": "accepted",
        "verificationScope": "software_sil",
        "hardwareValidationStatus": "hil_deferred",
    }
    mismatched["runtime_acceptance"]["verificationScope"] = "hardware_hil"
    with pytest.raises(
        ValueError, match="runtime acceptance is invalid"
    ):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=mismatched,
            frg_params=tables,
        )


def test_runtime_table_drift_from_adopted_artifact_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adopted = _runtime_tables()
    runtime = _runtime_tables(pitch_deg=(64.0, 33.0))
    monkeypatch.setattr(
        "m13_py.server.reference_trajectory.load_generated_reference",
        lambda _generation_hash: _generated_reference(adopted),
    )

    with pytest.raises(ValueError, match="differs from the adopted artifact"):
        validate_fused_runtime_reference(
            preset=ROCKET_ID,
            binding=_binding(),
            frg_params=runtime,
        )
