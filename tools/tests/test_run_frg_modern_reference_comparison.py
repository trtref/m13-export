from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


TOOLS = Path(__file__).resolve().parents[1]
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import run_frg_modern_reference_comparison as subject


def _reference() -> dict:
    return json.loads(subject.comparator.DEFAULT_REFERENCE.read_text(encoding="utf-8"))


def test_terminal_mapping_preserves_signed_miss_geometry() -> None:
    reference = _reference()
    terminal = {"downrange_error_m": -30.0, "crossrange_error_m": 40.0}
    position = subject.terminal_position_in_reference_axes(terminal, reference)
    target = reference["reference_result"]["target_position_m"]
    miss = math.sqrt(sum((a - b) ** 2 for a, b in zip(position, target, strict=True)))
    assert miss == pytest.approx(50.0)


def test_terminal_mapping_rejects_nonfinite_error() -> None:
    with pytest.raises(subject.ModernComparisonError, match="must be finite"):
        subject.terminal_position_in_reference_axes(
            {"downrange_error_m": float("nan"), "crossrange_error_m": 0.0},
            _reference(),
        )


def test_build_candidate_records_public_path_and_request_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = _reference()
    terminal = {
        "event": "descending_target_altitude_shell_crossing",
        "time_s": 400.0,
        "downrange_error_m": 3.0,
        "crossrange_error_m": 4.0,
        "miss_m": 5.0,
    }
    run = SimpleNamespace(
        steps=123,
        run_snapshot=SimpleNamespace(
            request_hash="a" * 64,
            run_purpose="gnc_design",
            flight_workflow_eligible=False,
            design_case=SimpleNamespace(
                terminal_altitude_shell_hae_m=40.0,
                terminal_altitude_shell_min_time_s=100.0,
            ),
        ),
    )
    monkeypatch.setattr(subject, "legacy_same_state_gain_diagnostics", lambda _request: {})
    candidate = subject.build_candidate(
        request=SimpleNamespace(launch_latitude_deg=0.0),
        run=run,
        terminal=terminal,
        reference=reference,
        pitch_offset_deg=1.0,
        bearing_offset_deg=-2.0,
        dt_s=0.01,
        wall_time_s=7.5,
    )
    assert candidate["execution"]["public_run_path"] == "POST /api/runs"
    assert candidate["execution"]["run_request_sha256"] == "a" * 64
    assert candidate["execution"]["run_purpose"] == "gnc_design"
    assert candidate["execution"]["flight_workflow_eligible"] is False
    assert candidate["execution"]["termination_contract"] == {
        "semantic_role": "replacement_reference_evaluation_surface",
        "means": (
            "first complete post-apogee tick below the historical "
            "target-altitude shell"
        ),
        "does_not_mean": (
            "operational terrain-impact policy"
        ),
        "ground_impact_enabled": False,
        "target_altitude_shell_hae_m": 40.0,
        "minimum_time_s": 100.0,
    }
    assert candidate["result"]["terminal_error_3d_m"] == 5.0
    assert candidate["flight_diagnostics"] == {}


def test_flight_diagnostics_records_burnout_and_control_health() -> None:
    rows = [
        SimpleNamespace(
            t=0.0,
            vel_ned=[3.0, 4.0, 0.0],
            omega_body=[1.0, 0.0, 0.0],
            fin_deflections=[0.1, -0.2, 0.0, 0.0],
            any_saturated=False,
            altitude=0.0,
            current_stage=0,
        ),
        SimpleNamespace(
            t=23.6,
            vel_ned=[0.0, 0.0, -10.0],
            omega_body=[-2.0, 3.0, 0.0],
            fin_deflections=[0.3, 0.0, 0.0, 0.0],
            any_saturated=True,
            altitude=100.0,
            current_stage=0,
        ),
    ]
    diagnostics = subject.flight_diagnostics(SimpleNamespace(history=rows))
    assert diagnostics["legacy_burnout_probe"]["speed_mps"] == 10.0
    assert diagnostics["max_abs_roll_rate_rad_s"] == 2.0
    assert diagnostics["max_body_rate_rad_s"] == pytest.approx(math.sqrt(13.0))
    assert diagnostics["max_abs_fin_deflection_rad"] == 0.3
    assert diagnostics["saturated_history_rows"] == 1


def test_phase_diagnostics_use_causal_gnc_clock_not_plant_endpoint() -> None:
    history = [
        SimpleNamespace(
            t=23.61,
            vel_ned=[0.0, 0.0, -10.0],
            omega_body=[0.0, 0.0, 0.0],
            fin_deflections=[0.0, 0.0, 0.0, 0.0],
            any_saturated=False,
            altitude=100.0,
            current_stage=0,
        )
    ]
    frg = SimpleNamespace(
        phase=2,
        virtual_fin_cmd=[0.0, 0.0, 0.0],
        active_gains=[0.0, 0.014376824876317343, 0.0, 0.0],
        pitch_rate_feedback_mode=0,
        terminal_yaw_law=0,
        terminal_bias_limit_g=0.0,
        terminal_pitch_limit_g=0.0,
        terminal_yaw_limit_g=0.0,
        terminal_pitch_gate_blocked=False,
        terminal_yaw_gate_blocked=False,
        terminal_signed_downrange_m=0.0,
        terminal_forward_velocity_mps=0.0,
    )
    trace = [
        SimpleNamespace(
            t=23.61,
            gnc_input_time_s=23.60,
            guidance=SimpleNamespace(frg_reference=frg),
            actual=SimpleNamespace(any_saturated=False),
            nav=SimpleNamespace(omega_body=[0.0, 0.0, 0.0]),
        )
    ]

    diagnostics = subject.flight_diagnostics(
        SimpleNamespace(history=history, gnc_trace=trace)
    )
    phase = diagnostics["phase_stats"]["2"]
    assert phase["first_time_s"] == pytest.approx(23.60)
    assert phase["last_time_s"] == pytest.approx(23.60)
    assert phase["first_plant_time_s"] == pytest.approx(23.61)
    assert phase["last_plant_time_s"] == pytest.approx(23.61)


def test_equation_diagnostics_compare_homologous_law_terms() -> None:
    legacy = subject._load_json(subject.LEGACY_CLOSED_LOOP_TRACE)[
        "trace_summary"
    ]["startup_window"]
    old_law = min(legacy, key=lambda row: abs(float(row["time_s"]) - 0.50))
    old_plant = min(legacy, key=lambda row: abs(float(row["time_s"]) - 0.51))
    gains = [
        old_law["pitch_gain_att"],
        old_law["pitch_gain_rate"],
        old_law["pitch_gain_int"],
        0.0,
    ]
    frg = SimpleNamespace(
        phase=int(old_law["phase"]),
        launch_gate_held=False,
        pressure_coordinate_semantics=1,
        yaw_command_axis_convention=1,
        angular_rate_reference=1,
        roll_attitude_reference=1,
        control_bank_angle_rad=math.radians(old_law["roll_deg"]),
        accel_feedback_output_semantics=1,
        pitch_measured_rad=math.radians(old_law["pitch_deg"]),
        effective_qbar_pa=old_law["control_q_native_n_cm2"] * 1.0e4,
        control_input_cmd=[
            old_law["pitch_guidance_raw_rad"],
            -old_law["yaw_guidance_raw_rad"],
            0.0,
        ],
        active_gains=gains,
        pitch_command_applied_rad=old_law["pitch_command_applied_rad"],
        pitch_integrand_applied_rad=old_law["pitch_integrand_applied_rad"],
        pitch_rate_filter_body_z_rad_s=old_law[
            "pitch_rate_filter_body_z_rad_s"
        ],
        pitch_rate_feedback_rad_s=old_law["pitch_rate_feedback_rad_s"],
        pitch_outer_integrator_rad=old_law["pitch_outer_integrator_rad"],
        pitch_attitude_term_rad=old_law["pitch_attitude_term_rad"],
        pitch_rate_term_rad=old_law["pitch_rate_term_rad"],
        pitch_inner_integrator_term_rad=old_law[
            "pitch_inner_integrator_term_rad"
        ],
        pitch_output_pre_rotation_rad=old_law[
            "pitch_output_pre_rotation_rad"
        ],
        pitch_equation_residual_rad=0.0,
        yaw_command_applied_rad=-old_law["yaw_command_applied_rad"],
        yaw_integrand_applied_rad=-old_law["yaw_integrand_applied_rad"],
        yaw_rate_filter_body_y_rad_s=-old_law[
            "yaw_rate_filter_body_y_rad_s"
        ],
        yaw_rate_feedback_rad_s=-old_law["yaw_rate_feedback_rad_s"],
        yaw_gain_att=old_law["yaw_gain_att"],
        yaw_gain_rate=old_law["yaw_gain_rate"],
        yaw_gain_int=old_law["yaw_gain_int"],
        yaw_outer_integrator_rad=-old_law["yaw_outer_integrator_rad"],
        yaw_attitude_term_rad=-old_law["yaw_attitude_term_rad"],
        yaw_rate_term_rad=-old_law["yaw_rate_term_rad"],
        yaw_inner_integrator_term_rad=-old_law[
            "yaw_inner_integrator_term_rad"
        ],
        yaw_output_pre_rotation_rad=-old_law[
            "yaw_output_pre_rotation_rad"
        ],
        yaw_equation_sum_rad=-old_law["yaw_equation_sum_rad"],
        yaw_equation_residual_rad=0.0,
        yaw_command_limit_rad=old_law["yaw_command_limit_rad"],
        lateral_pos_cmd_m=old_law["yaw_lateral_pos_cmd_m"],
        lateral_vel_cmd_mps=old_law["yaw_lateral_vel_cmd_mps"],
        lateral_pos_measured_m=old_law["yaw_lateral_pos_measured_m"],
        lateral_vel_measured_mps=old_law[
            "yaw_lateral_vel_measured_mps"
        ],
        lateral_pos_error_m=old_law["yaw_lateral_pos_error_m"],
        lateral_vel_error_mps=old_law["yaw_lateral_vel_error_mps"],
        lateral_vel_error_weighted_m=old_law[
            "yaw_lateral_vel_error_weighted_m"
        ],
        lateral_gain=old_law["yaw_lateral_gain"],
        lateral_limit_g=old_law["yaw_lateral_limit_g"],
        lateral_accel_cmd_g=old_law["yaw_lateral_accel_reference_g"],
        accel_feedback_yaw_g=old_law[
            "yaw_lateral_feedback_at_guidance_g"
        ],
    )
    trace = SimpleNamespace(
        t=float(old_plant["time_s"]),
        gnc_input_time_s=float(old_law["time_s"]),
        guidance=SimpleNamespace(frg_reference=frg),
        nav=SimpleNamespace(
            accel_body=[
                old_law["accel_body_x_mps2"],
                old_law["accel_body_z_mps2"],
                -old_law["accel_body_y_mps2"],
            ],
            quat=[1.0, 0.0, 0.0, 0.0],
            omega_body=(
                subject.np.array(
                    [
                        old_law["roll_rate_rad_s"],
                        old_law["pitch_rate_rad_s"],
                        -old_law["yaw_rate_rad_s"],
                    ]
                )
                - subject.np.array(
                    subject.m13_native.geodesy.earth_rotation_rate_ned(0.0)
                )
            ),
        ),
        actual=SimpleNamespace(
            fin_deflections=[
                math.radians(old_plant[f"fin_actual_{index}_deg"])
                for index in range(1, 5)
            ],
            alpha=math.radians(old_plant["alpha_deg"]),
            mach=old_plant["mach"],
            dynamic_pressure=old_plant["dynamic_pressure_native"],
            CM_static=old_plant["cm_static"],
            CM_control=old_plant["cm_control"],
            CM_damping=old_plant["cm_pitch_damping"],
            CM_reference_transfer=old_plant[
                "pitch_aero_reference_transfer_cm"
            ],
            CM=(
                old_plant["cm_total"]
                + old_plant["pitch_aero_reference_transfer_cm"]
            ),
            forces_body=[
                old_plant["aero_force_x_n"],
                old_plant["aero_force_z_n"],
                -old_plant["aero_force_y_n"],
            ],
            moments_body=[
                0.0,
                old_plant["pitch_effective_aero_moment_nm"],
                old_plant["yaw_effective_aero_moment_nm"],
            ],
        ),
    )

    diagnostics = subject.early_closed_loop_causal_diagnostics(
        SimpleNamespace(gnc_trace=[trace]),
        launch_latitude_deg=0.0,
        horizon_s=0.51,
    )

    assert diagnostics["aligned_samples"] == 1
    assert all(
        sample is None
        for sample in diagnostics["first_material_by_field"].values()
    )
    assert all(
        sample is None
        for sample in diagnostics[
            "first_material_plant_response_by_field"
        ].values()
    )
    # Raj's M_aero output is about the authored reference station.  f6dm273na
    # then transfers the side force to the live CG on the old body-y axis.
    # The comparator must use that effective moment, not -mab[1] alone.
    assert old_law["yaw_effective_aero_moment_nm"] == pytest.approx(
        old_law["yaw_coefficient_moment_nm"]
        + old_law["yaw_aero_reference_transfer_moment_nm"]
    )


def test_full_checkpoint_diagnostic_compares_exact_causal_clock() -> None:
    summary = subject._load_json(subject.LEGACY_CLOSED_LOOP_TRACE)[
        "trace_summary"
    ]
    old_rows = summary["comparison_samples"]
    old_plant_rows = summary["plant_comparison_samples"]
    old = next(row for row in old_rows if float(row["time_s"]) >= 6.0)
    time_s = float(old["time_s"])
    old_plant = next(
        row
        for row in old_plant_rows
        if round(float(row["time_s"]) - time_s, 8) == 0.01
    )
    frg = SimpleNamespace(
        phase=int(old["phase"]),
        pitch_measured_rad=math.radians(float(old["pitch_deg"])),
        pitch_rate_feedback_rad_s=float(old["pitch_rate_feedback_rad_s"]),
        pitch_output_pre_rotation_rad=float(
            old["pitch_output_pre_rotation_rad"]
        ),
        accel_feedback_pitch_g=float(old["pitch_accel_feedback_g"]),
    )
    trace = SimpleNamespace(
        t=time_s + 0.01,
        gnc_input_time_s=time_s,
        guidance=SimpleNamespace(frg_reference=frg),
        nav=SimpleNamespace(
            vel_ned=[
                float(old["velocity_x_mps"]),
                float(old["velocity_y_mps"]),
                float(old["velocity_z_mps"]),
            ],
            mass=float(old["mass_kg"]),
            thrust=float(old["thrust_n"]),
            alt=float(old["altitude_m"]),
            actuator_positions=[
                math.radians(float(old[f"fin_actual_{index}_deg"]))
                for index in range(1, 5)
            ],
        ),
        actual=SimpleNamespace(
            dynamic_pressure=float(old_plant["dynamic_pressure_native"]),
            alpha=math.radians(float(old_plant["alpha_deg"])),
            CM_static=float(old_plant["cm_static"]),
            CM_control=float(old_plant["cm_control"]),
            CM_damping=float(old_plant["cm_pitch_damping"]),
            moments_body=[
                0.0,
                float(old_plant["pitch_effective_aero_moment_nm"]),
                0.0,
            ],
        ),
    )

    diagnostics = subject.full_closed_loop_checkpoint_diagnostics(
        SimpleNamespace(
            gnc_trace=[trace],
            history=[
                SimpleNamespace(
                    t=time_s + 0.01,
                    pitch_inertia_kg_m2=float(
                        old_plant["pitch_inertia_kg_m2"]
                    ),
                )
            ],
        )
    )

    assert diagnostics["status"] == "evaluated"
    assert diagnostics["aligned_samples"] == 1
    assert diagnostics["ranked_first_material"] == []


def test_public_endpoint_resolution_is_unique() -> None:
    assert callable(subject._public_run_endpoint())


def test_comparison_request_uses_isolated_historical_terminal_surface() -> None:
    mission_request, context, _ = subject.build_run_request(
        pitch_offset_deg=0.0,
        bearing_offset_deg=0.0,
        dt_s=0.01,
        duration_s=500.0,
        history_min_dt_s=0.05,
    )
    assert mission_request.stop_on_ground_impact is True
    assert mission_request.run_purpose == "mission_simulation"
    # The operational reference scenario is terrain-locked.  The old source
    # reference is not: it authored a 2200 m atmosphere origin explicitly.
    assert mission_request.launch_altitude_m != pytest.approx(
        context["launch"]["altitude_m"]
    )
    # Executed legacy Phase 5 forces Teta_launch=70 deg.  The generated
    # tetac/psic trajectory package has separate solved/reference angles and
    # must never replace the mission's physical initial attitude.
    assert mission_request.launch_pitch_deg == pytest.approx(70.0)
    # The body is aimed inside the firing frame. Treating the firing azimuth
    # itself as body heading removes the source case's real cross-track state.
    assert mission_request.launch_heading_deg == pytest.approx(
        67.29016577 - 0.202296
    )
    # The sealed source case disables the modern modified-Newtonian layer.
    # This value must survive the full reference -> context -> scenario ->
    # RunRequest chain instead of being replaced by the operational catalog
    # policy while assembling the comparison.
    assert context["enable_high_mach_corrections"] is False
    assert mission_request.enable_high_mach_corrections is False
    # The old-result comparison must fly the exact old source table, not the
    # independent modern Page-2.9 table (which starts at 64.774262 deg).
    assert mission_request.frg_params is not None
    assert mission_request.frg_params.boost_pitch_schedule_deg[0] == pytest.approx(
        64.769262
    )
    assert (
        mission_request.frg_params.boost_burnout_reference_speed_mps
        == pytest.approx(2316.754036)
    )
    binding = mission_request.guidance_reference_package
    assert binding is not None
    generated = subject.rt.load_generated_reference(binding.artifact_sha256)
    assert generated.generation["mode"] == "source_compatibility_replay"
    assert (
        generated.generation["reference_authority"]
        == "engineering_source_compatibility"
    )
    adopted_attitude = generated.reference_package.attitude_schedule.model_dump(
        mode="json"
    )
    assert mission_request.frg_params.boost_pre_table_pitch_hold_deg == pytest.approx(
        adopted_attitude["pre_table_pitch_hold_deg"]
    )
    assert (
        mission_request.frg_params.boost_pre_table_bearing_hold_deg
        == pytest.approx(adopted_attitude["pre_table_bearing_hold_deg"])
    )
    assert "burnout_reference" in binding.applied_components
    request = subject._with_replacement_reference_termination(
        mission_request,
        context,
    )
    assert request.stop_on_ground_impact is False
    assert request.run_purpose == "gnc_design"
    assert request.launch_altitude_m == pytest.approx(
        context["launch"]["altitude_m"]
    )
    assert request.target_geodetic is None
    assert request.target_pose.position_ned == pytest.approx(
        context["target_position_ned_m"]
    )
    assert mission_request.launch_altitude_m != request.launch_altitude_m
    assert request.design_case is not None
    assert request.design_case.case_id == "comparison:raj_v4_bl5t1"
    assert request.design_case.target_position_ned == pytest.approx(
        request.target_pose.position_ned
    )
    assert (
        request.design_case.terminal_altitude_shell_hae_m
        == pytest.approx(context["target"]["altitude_hae_m"])
    )
    assert (
        request.design_case.terminal_altitude_shell_min_time_s
        == pytest.approx(subject.rt._LEGACY_TARGET_SHELL_MIN_TIME_S)
    )


def test_raw_legacy_roll_parser_failure_is_visible_in_same_state_replay() -> None:
    diagnostics = subject.legacy_same_state_aero_diagnostics()

    assert diagnostics["effective_roll_moment_contract_closed"] is False
    roll = diagnostics["channels"]["roll_effective_moment_nm"]
    assert roll["first_material"] is not None
    assert roll["max_abs"] > roll["material_threshold"]


def test_tuning_offsets_fail_closed_until_structural_gate_passes() -> None:
    with pytest.raises(subject.ModernComparisonError, match="tuning is blocked"):
        subject.build_run_request(
            pitch_offset_deg=0.5,
            bearing_offset_deg=0.0,
            dt_s=0.02,
            duration_s=30.0,
            history_min_dt_s=0.1,
        )
