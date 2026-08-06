from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import compare_frg_generated_reference as comparison
from m13_py.server import reference_trajectory as rt


def _exact_generation_response() -> rt.ReferenceTrajectoryResponse:
    response = rt.load_reference_trajectory(comparison.ROCKET_ID, comparison.CASE_ID)
    legacy = response.legacy_reference.model_dump(mode="json")
    assert response.reference_inputs is not None
    firing_azimuth_deg = (
        response.reference_inputs.engagement.firing_azimuth_deg
    )
    generation = {
        "status": "independent_reference_exact_match",
        "acceptance": {"overall_pass": True},
        "target_site": {"azimuth_deg": firing_azimuth_deg},
        "generated_reference": {
            "authored_attitude_state_table": [
                {
                    "time_s": row["time_s"],
                    "legacy_pitch_state_deg": row["legacy_y19_deg"],
                    "legacy_relative_heading_deg": (
                        rt._legacy_serialized_three_decimals(
                            comparison._angle_delta_deg(
                                firing_azimuth_deg,
                                row["bearing_deg"],
                            )
                        )
                    ),
                }
                for row in legacy["attitude_schedule"]
            ],
            "lateral_samples": [
                {
                    "time_s": row["time_s"],
                    "lateral_position_m": row["zm_col2"],
                    "lateral_velocity_m_s": row["zm_col3"],
                }
                for row in legacy["zm_samples"]
            ],
        },
        "actuator_authority_and_events": {"overall_pass": True},
        "closed_loop_replay": {"status": "deferred_by_operator"},
    }
    return response.model_copy(update={"generation": generation})


def test_dependency_boundary_excludes_saved_output_oracle() -> None:
    proof = comparison.generation_dependency_boundary()

    assert proof["status"] == "pass"
    assert all(
        row["receives_case_inputs_only"] and not row["forbidden_oracle_accesses"]
        for row in proof["producers"]
    )


def test_fast_native_boundary_binds_profile_and_module_hash(tmp_path) -> None:
    module = tmp_path / "jihad_py.so"
    module.write_bytes(b"optimized-native-module")
    module_sha = hashlib.sha256(module.read_bytes()).hexdigest()
    evidence = tmp_path / "build.json"
    evidence.write_text(
        json.dumps(
            {
                "status": "pass",
                "profile": comparison.FAST_RUNNER_PROFILE,
                "module": {"sha256": module_sha},
            }
        ),
        encoding="utf-8",
    )

    report = comparison.fast_native_runner_boundary(
        build_evidence_path=evidence,
        native_module=SimpleNamespace(
            __file__=str(module),
            __reference_runner_profile__=comparison.FAST_RUNNER_PROFILE,
        ),
    )

    assert report["status"] == "pass"
    assert report["errors"] == []


def test_fast_native_boundary_rejects_standard_or_unsealed_module(tmp_path) -> None:
    module = tmp_path / "jihad_py.so"
    module.write_bytes(b"standard-native-module")
    evidence = tmp_path / "build.json"
    evidence.write_text(
        json.dumps(
            {
                "status": "pass",
                "profile": comparison.FAST_RUNNER_PROFILE,
                "module": {"sha256": "0" * 64},
            }
        ),
        encoding="utf-8",
    )

    report = comparison.fast_native_runner_boundary(
        build_evidence_path=evidence,
        native_module=SimpleNamespace(
            __file__=str(module),
            __reference_runner_profile__="standard",
        ),
    )

    assert report["status"] == "fail"
    assert any("profile" in error for error in report["errors"])
    assert any("hash" in error for error in report["errors"])


def test_exact_generated_components_pass_and_report_no_difference() -> None:
    report = comparison.compare_generated_response(_exact_generation_response())

    assert report["status"] == "pass"
    pitch = report["component_first_differences"]["attitude_schedule"]["fields"][
        "tetac_deg"
    ]
    assert pitch["first_difference"] is None
    assert pitch["first_limit_exceedance"] is None
    assert report["all_row_evaluations"]["evaluated_rows"] == 132
    assert report["all_row_evaluations"]["complete_132_row_contract"] is True
    assert len(report["all_row_evaluations"]["rows"]) == 132


def test_first_difference_identifies_component_index_and_value() -> None:
    response = _exact_generation_response()
    generation = copy.deepcopy(response.generation)
    generation["acceptance"] = {"overall_pass": False}
    generation["generated_reference"]["authored_attitude_state_table"][3][
        "legacy_pitch_state_deg"
    ] += 0.5
    response = response.model_copy(update={"generation": generation})

    report = comparison.compare_generated_response(response)
    pitch = report["component_first_differences"]["attitude_schedule"]["fields"][
        "tetac_deg"
    ]

    assert report["status"] == "fail"
    assert pitch["first_difference"]["index"] == 3
    assert pitch["first_difference"]["delta"] == 0.5
    assert pitch["first_limit_exceedance"]["index"] == 3


def test_phase_2_6a_limits_are_frozen_but_not_acceptance_qualified() -> None:
    evidence = comparison.phase_2_6a_limits_evidence()

    assert evidence["qualification"]["status"] == "not_qualified"
    assert evidence["qualification"]["acceptance_eligible"] is False
    assert evidence["qualification"]["formal_evaluation_status"] == "not_evaluable"
    assert evidence["resolved_values"] == {
        key: float(value)
        for key, value in rt._INDEPENDENT_REFERENCE_LIMITS.items()
    }


def test_locked_catalog_and_untouched_fork_build_identical_generation_inputs() -> None:
    reference, forked, proof = comparison._catalog_ui_generation_inputs(
        max_iterations=100
    )

    assert proof["status"] == "input_match"
    assert proof["run_request_differences"] == []
    assert proof["reference_generation_inputs_exact"] is True
    assert reference.model_dump(mode="json") == forked.model_dump(mode="json")
    launch_mode = reference.mission_solve_request["launch_mode"]
    assert launch_mode["launcher_type"] == "rail"
    assert launch_mode["launcher_config"] == {
        "rail_length_m": 5.0,
        "rail_effective_length_m": 5.0,
        "rail_friction_coefficient": 0.1,
        "tip_off_time_constant_s": 0.0,
        "support_station_from_nose_m": 3.419,
        "support_transition_length_m": 0.8,
        "support_normal_force_bias": 0.05,
        "support_friction_scale": 0.5,
        "integration_mode": "semi_implicit_euler",
        "support_gravity_projection": "local_vertical_magnitude",
        "support_axial_aero_semantics":
            "recovered_positive_coefficient_grid",
        "support_pitch_attitude_semantics": "recovered_previous_boundary",
        "support_pitch_reference_frame": "launch_inertial",
        "support_translation_constraint": "longitudinal_plane",
        "support_accelerometer_semantics": "free_body_force_over_mass",
        "trigger": {
            "kind": "time",
            "threshold": 60.0,
            "fallback_time_s": 0.0,
        },
    }
