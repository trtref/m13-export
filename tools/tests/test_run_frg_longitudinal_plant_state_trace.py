from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest

import run_frg_longitudinal_plant_state_trace as trace


def _row(
    time_s: float,
    distance_m: float,
    pitch_rate_deg_s: float,
    *,
    mass_kg: float = 100.0,
    speed_rate_m_s2: float = 0.0,
    support_axial_aero_term_body_n: float = 0.0,
) -> dict[str, float]:
    return {
        "time_s": time_s,
        "downrange_m": distance_m,
        "state_altitude_m": 0.0,
        "pitch_deg": 65.0,
        "pitch_rate_deg_s": pitch_rate_deg_s,
        "speed_m_s": 10.0,
        "mass_kg": mass_kg,
        "speed_rate_m_s2": speed_rate_m_s2,
        "support_axial_aero_term_body_n":
            support_axial_aero_term_body_n,
    }


def test_launcher_transition_locates_entry_release_and_rate_divergence() -> None:
    pairs = [
        (_row(0.01, 0.0, 0.0), _row(0.01, 0.0, 0.0)),
        (_row(0.02, 4.2, 0.0), _row(0.02, 4.3, -0.2)),
        (_row(0.03, 5.0, -0.1), _row(0.03, 5.1, -0.4)),
    ]

    result = trace.launcher_transition_analysis(
        pairs,
        rail_effective_length_m=5.0,
        support_transition_length_m=0.8,
    )

    assert result["sources"]["legacy"]["transition_entry"]["time_s"] == 0.02
    assert result["sources"]["modern"]["geometric_release"]["time_s"] == 0.03
    assert result["transition_entry_time_delta_s"] == 0.0
    assert result["geometric_release_time_delta_s"] == 0.0
    assert result["event_times_match"] is True
    assert result["first_material_pitch_rate_divergence"]["time_s"] == 0.02
    assert result["pitch_rate_divergence_during_transition"] is True

    metrics = {field: {"first_material": None} for field in trace.MATERIAL_LIMITS}
    metrics["downrange_m"]["first_material"] = {
        "time_s": 0.02,
        "delta": 0.2,
    }
    verdict = trace.classify_first_divergence(metrics, result)
    assert (
        verdict["attribution"]
        == "launcher_supported_translation_application_phase_divergence"
    )


def test_launcher_transition_rejects_negative_start() -> None:
    with pytest.raises(trace.PlantStateTraceError, match="before the rail"):
        trace.launcher_transition_analysis(
            [],
            rail_effective_length_m=1.0,
            support_transition_length_m=2.0,
        )


def test_launcher_transition_attributes_legacy_positive_caa_contract() -> None:
    pairs = [
        (
            _row(
                0.46,
                4.0,
                0.0,
                mass_kg=615.0,
                speed_rate_m_s2=50.020,
                support_axial_aero_term_body_n=8.0,
            ),
            _row(
                0.46,
                4.0,
                0.0,
                mass_kg=615.0,
                speed_rate_m_s2=50.0,
                support_axial_aero_term_body_n=-4.6,
            ),
        ),
        (_row(0.47, 4.3, 0.0), _row(0.47, 4.3, 0.0)),
        (_row(0.50, 5.0, 0.0), _row(0.50, 5.0, 0.0)),
    ]

    result = trace.launcher_transition_analysis(
        pairs,
        rail_effective_length_m=5.0,
        support_transition_length_m=0.8,
    )
    contract = result["axial_aero_contract_analysis"]

    assert contract["status"] == "attributed_nonphysical_legacy_contract"
    assert contract["opposite_sign_semantics"] is True
    assert contract["compatibility_profile_matches"] is False
    assert contract["legacy_applied_axial_term_n"] == 8.0
    assert contract["modern_applied_axial_force_n"] == -4.6
    assert abs(contract["residual_m_s2"]) <= contract["residual_limit_m_s2"]


def test_launcher_transition_accepts_explicit_compatibility_profile() -> None:
    pairs = [
        (
            _row(
                0.46,
                4.0,
                0.0,
                mass_kg=615.0,
                speed_rate_m_s2=50.0200,
                support_axial_aero_term_body_n=8.0,
            ),
            _row(
                0.46,
                4.0,
                0.0,
                mass_kg=615.0,
                speed_rate_m_s2=50.0199,
                support_axial_aero_term_body_n=7.95,
            ),
        ),
        (_row(0.47, 4.3, 0.0), _row(0.47, 4.3, 0.0)),
        (_row(0.50, 5.0, 0.0), _row(0.50, 5.0, 0.0)),
    ]

    result = trace.launcher_transition_analysis(
        pairs,
        rail_effective_length_m=5.0,
        support_transition_length_m=0.8,
    )
    contract = result["axial_aero_contract_analysis"]

    assert (
        contract["status"]
        == "compatibility_profile_matches_recovered_contract"
    )
    assert contract["compatibility_profile_matches"] is True
    assert contract["opposite_sign_semantics"] is False


def test_launcher_transition_window_bounds_are_stable() -> None:
    pairs = [
        (_row(0.41, 4.0, 0.0), _row(0.41, 4.0, 0.0)),
        (_row(0.42, 4.1, 0.0), _row(0.42, 4.1, 0.0)),
        (_row(0.52, 5.0, -0.1), _row(0.52, 5.0, -0.1)),
        (_row(0.53, 5.1, -0.1), _row(0.53, 5.1, -0.1)),
    ]

    window = [
        {"legacy": legacy, "modern": modern}
        for legacy, modern in pairs
        if 0.42 <= float(modern["time_s"]) <= 0.52
    ]

    assert [sample["modern"]["time_s"] for sample in window] == [0.42, 0.52]


def test_field_metrics_reports_first_material_sample() -> None:
    pairs = [
        ({"time_s": 0.01, "mass_kg": 10.0}, {"time_s": 0.01, "mass_kg": 10.0}),
        ({"time_s": 0.02, "mass_kg": 9.9}, {"time_s": 0.02, "mass_kg": 9.92}),
    ]

    result = trace.field_metrics(pairs, "mass_kg")

    assert result["first_material"]["time_s"] == 0.02
    assert result["first_material"]["delta"] == pytest.approx(0.02)


def test_frame_incomparable_pitch_is_not_a_parity_failure() -> None:
    pairs = [
        (
            {"time_s": 0.01, "pitch_deg": 65.0},
            {"time_s": 0.01, "pitch_deg": 66.0},
        )
    ]

    result = trace.field_metrics(pairs, "pitch_deg")

    assert result["first_material"] is not None
    assert result["parity_eligible"] is False
    assert "body_to_local" in result["comparison_semantics"]


def test_system_wide_analysis_finds_exact_angular_rhs_mass_and_stage_event() -> None:
    def row(
        time_s: float,
        *,
            mass_kg: float,
            stage_state: float,
            separation_state: float = 0.0,
            yaw_rhs_rad_s2: float = 0.0,
    ) -> dict[str, float]:
        result = {
            "time_s": time_s,
            "mass_kg": mass_kg,
                "thrust_n": 1000.0,
                "pitch_omega_body_rad_s": 0.0,
                "roll_omega_body_rad_s": 0.0,
                "yaw_omega_body_rad_s": 0.0,
                "roll_boundary_angular_accel_rad_s2": 0.0,
                "pitch_boundary_angular_accel_rad_s2": 0.0,
                "yaw_boundary_angular_accel_rad_s2": yaw_rhs_rad_s2,
            "stage_state": stage_state,
            "mass_flow_kg_s": 10.0,
            "motor_on": 1.0,
            "propellant_consumed_kg": 100.0 - mass_kg,
            "separation_state": separation_state,
            "air_velocity_local_x_m_s": 10.0,
            "air_velocity_local_y_m_s": 0.0,
            "air_velocity_local_z_m_s": 0.0,
            "specific_force_local_x_m_s2": 0.0,
            "specific_force_local_y_m_s2": 0.0,
            "specific_force_local_z_m_s2": 0.0,
        }
        for r in range(3):
            for c in range(3):
                result[f"body_to_local_r{r}{c}"] = 1.0 if r == c else 0.0
        return result

    pairs = [
        (
            row(0.01, mass_kg=100.0, stage_state=1.0),
            row(0.01, mass_kg=100.0, stage_state=0.0),
        ),
        (
            row(0.02, mass_kg=99.9, stage_state=1.0),
            row(
                0.02,
                mass_kg=99.8,
                stage_state=0.0,
                yaw_rhs_rad_s2=2.0e-7,
            ),
        ),
        (
            row(0.03, mass_kg=99.8, stage_state=1.0),
            row(
                0.03,
                mass_kg=99.8,
                stage_state=1.0,
                separation_state=1.0,
            ),
        ),
    ]
    metrics = {
        field: {"first_material": None}
        for field in trace.MATERIAL_LIMITS
    }
    free_flight_chain = {
        "fields": {
            field: {"first_material": None}
            for field in trace.FREE_FLIGHT_CHAIN_LIMITS
        }
    }

    result = trace.system_wide_causal_analysis(
        pairs,
        metrics=metrics,
        release_time_s=0.01,
        free_flight_chain=free_flight_chain,
    )

    assert (
        result["derivative_channels"]["mass_rate_kg_s"]["first_material"][
            "time_s"
        ]
        == 0.02
    )
    assert (
        result["derivative_channels"]["exact_yaw_angular_rhs_rad_s2"][
            "first_material"
        ]["time_s"]
        == 0.02
    )
    assert result["stage_event_analysis"]["first_mismatch"]["time_s"] == 0.03
    assert result["stage_event_analysis"]["first_mismatch"]["reason"] == (
        "semantic_event_count_mismatch"
    )
    assert result["first_semantic_divergence_groups"] == [
        "attitude_and_angular_integration",
        "propulsion_and_mass",
    ]


def test_free_flight_equation_chain_reports_first_link_only_after_release() -> None:
    def chain_row(time_s: float, alpha_deg: float) -> dict[str, float]:
        return {
            "time_s": time_s,
            **{field: 0.0 for field in trace.FREE_FLIGHT_CHAIN_LIMITS},
            "alpha_deg": alpha_deg,
            "pitch_deg": 0.0,
            "downrange_velocity_m_s": 0.0,
            "altitude_velocity_m_s": 0.0,
            "air_velocity_local_x_m_s": 0.0,
            "air_velocity_local_y_m_s": 0.0,
            "air_velocity_local_z_m_s": 0.0,
            "body_to_local_r00": 1.0,
            "body_to_local_r01": 0.0,
            "body_to_local_r02": 0.0,
            "body_to_local_r10": 0.0,
            "body_to_local_r11": 1.0,
            "body_to_local_r12": 0.0,
            "body_to_local_r20": 0.0,
            "body_to_local_r21": 0.0,
            "body_to_local_r22": 1.0,
        }

    pairs = [
        (chain_row(0.49, 0.0), chain_row(0.49, 1.0)),
        (chain_row(0.50, 0.0), chain_row(0.50, 0.0)),
        (chain_row(0.51, 0.0), chain_row(0.51, 0.001)),
    ]

    result = trace.free_flight_equation_chain_analysis(
        pairs, release_time_s=0.50
    )

    assert result["first_material_time_s"] == 0.51
    assert result["first_material_fields"] == ["alpha_deg"]
    assert result["causal_frontier_layer"] == "angle_of_attack"
    assert result["status"] == "isolated"


def test_quaternion_body_velocity_identity() -> None:
    assert trace._quaternion_body_velocity(
        [1.0, 0.0, 0.0, 0.0], [3.0, -2.0, 7.0]
    ) == pytest.approx((3.0, -2.0, 7.0))


def test_full_3d_decomposition_separates_source_from_frame() -> None:
    base = {
        "time_s": 0.50,
        **{field: 0.0 for field in trace.FREE_FLIGHT_CHAIN_LIMITS},
        "alpha_deg": 0.0,
        "pitch_deg": 0.0,
        "downrange_velocity_m_s": 0.0,
        "altitude_velocity_m_s": 0.0,
        "air_velocity_local_x_m_s": 10.0,
        "air_velocity_local_y_m_s": 0.0,
        "air_velocity_local_z_m_s": 0.0,
        "body_to_local_r00": 1.0,
        "body_to_local_r01": 0.0,
        "body_to_local_r02": 0.0,
        "body_to_local_r10": 0.0,
        "body_to_local_r11": 1.0,
        "body_to_local_r12": 0.0,
        "body_to_local_r20": 0.0,
        "body_to_local_r21": 0.0,
        "body_to_local_r22": 1.0,
    }
    legacy = dict(base)
    modern = dict(base)
    modern["air_velocity_local_z_m_s"] = 0.25
    modern["air_velocity_pitch_normal_body_m_s"] = 0.25

    result = trace.free_flight_equation_chain_analysis(
        [(legacy, modern)], release_time_s=0.50
    )
    decomposition = result["release_full_3d_decomposition"]

    assert decomposition["closure_status"] == "closed"
    assert decomposition["translation_state_contribution_body_m_s"][2] == 0.25
    assert decomposition["frame_transform_contribution_body_m_s"][2] == 0.0
    assert decomposition["dominant_pitch_normal_contributor"] == "translation_state"
    contract = result["attitude_rate_frame_contract"]
    assert contract["modern_attitude_state"] == "body_to_launch_fixed_ned"
    assert (
        contract["earth_rate_subtraction_in_quaternion_derivative_required"]
        is False
    )
    assert (
        contract[
            "transport_rate_subtraction_in_quaternion_derivative_required"
        ]
        is False
    )
    assert contract["missing_modern_quaternion_frame_rate_defect"] is False
    assert contract["full_rotating_frame_rigid_body_dynamics_evaluated"] is False


def test_full_3d_decomposition_classifies_legacy_earth_rate_signature() -> None:
    release_time_s = 0.50
    theta_rad = 7.2921150e-5 * release_time_s
    cosine = math.cos(theta_rad)
    sine = math.sin(theta_rad)
    base = {
        "time_s": release_time_s,
        **{field: 0.0 for field in trace.FREE_FLIGHT_CHAIN_LIMITS},
        "alpha_deg": 0.0,
        "pitch_deg": 0.0,
        "downrange_velocity_m_s": 0.0,
        "altitude_velocity_m_s": 0.0,
        "air_velocity_local_x_m_s": 10.0,
        "air_velocity_local_y_m_s": 0.0,
        "air_velocity_local_z_m_s": 0.0,
        "body_to_local_r00": 1.0,
        "body_to_local_r01": 0.0,
        "body_to_local_r02": 0.0,
        "body_to_local_r10": 0.0,
        "body_to_local_r11": 1.0,
        "body_to_local_r12": 0.0,
        "body_to_local_r20": 0.0,
        "body_to_local_r21": 0.0,
        "body_to_local_r22": 1.0,
        "air_velocity_axial_body_m_s": 10.0,
        "air_velocity_pitch_normal_body_m_s": 0.0,
    }
    legacy = dict(base)
    modern = dict(base)
    modern.update(
        {
            "body_to_local_r00": cosine,
            "body_to_local_r02": sine,
            "body_to_local_r20": -sine,
            "body_to_local_r22": cosine,
            "air_velocity_axial_body_m_s": 10.0 * cosine,
            "air_velocity_pitch_normal_body_m_s": 10.0 * sine,
        }
    )

    result = trace.free_flight_equation_chain_analysis(
        [(legacy, modern)], release_time_s=release_time_s
    )
    contract = result["attitude_rate_frame_contract"]

    assert (
        contract[
            "legacy_zero_inertial_rate_earth_rotation_signature_detected"
        ]
        is True
    )
    assert (
        contract["classification"]
        == "legacy_inertial_zero_rate_projection_compatibility_difference"
    )
    assert (
        result["release_full_3d_decomposition"][
            "relative_angle_to_earth_rotation_ratio"
        ]
        == pytest.approx(1.0, abs=1.0e-12)
    )


def test_frame_harmonized_translation_closes_rotating_direction_chain() -> None:
    earth_rate_rad_s = 7.2921150e-5

    def row(
        time_s: float,
        *,
        attitude_angle_rad: float,
        velocity_angle_rad: float,
    ) -> dict[str, float]:
        attitude_cosine = math.cos(attitude_angle_rad)
        attitude_sine = math.sin(attitude_angle_rad)
        velocity_cosine = math.cos(velocity_angle_rad)
        velocity_sine = math.sin(velocity_angle_rad)
        return {
            "time_s": time_s,
            "air_velocity_local_x_m_s": 10.0 * velocity_cosine,
            "air_velocity_local_y_m_s": 10.0 * velocity_sine,
            "air_velocity_local_z_m_s": 0.0,
            "downrange_m": time_s * 10.0 * velocity_cosine,
            "crossrange_m": time_s * 10.0 * velocity_sine,
            "state_altitude_m": 0.0,
            "body_to_local_r00": attitude_cosine,
            "body_to_local_r01": -attitude_sine,
            "body_to_local_r02": 0.0,
            "body_to_local_r10": attitude_sine,
            "body_to_local_r11": attitude_cosine,
            "body_to_local_r12": 0.0,
            "body_to_local_r20": 0.0,
            "body_to_local_r21": 0.0,
            "body_to_local_r22": 1.0,
            "gravity_m_s2": 9.8,
            "thrust_n": 1000.0,
            "mass_kg": 100.0,
            "support_axial_aero_term_body_n": 0.0,
        }

    pairs = []
    for time_s in (0.01, 0.50):
        pairs.append(
            (
                row(
                    time_s,
                    attitude_angle_rad=0.0,
                    velocity_angle_rad=0.0,
                ),
                row(
                    time_s,
                    attitude_angle_rad=earth_rate_rad_s * time_s,
                    velocity_angle_rad=0.5 * earth_rate_rad_s * time_s,
                ),
            )
        )

    result = trace.frame_harmonized_translation_analysis(
        pairs, release_time_s=0.50
    )

    assert result["closure_status"] == "closed"
    assert (
        result["classification"]
        == "downstream_of_legacy_rotating_direction_contract"
    )
    assert result["first_upstream_producer"] == "body_to_local_transform"
    assert result["new_force_magnitude_defect_detected"] is False
    assert result["release"]["direction_dominance_ratio"] == pytest.approx(1.0)
    assert (
        result["release"][
            "velocity_direction_to_half_earth_rotation_ratio"
        ]
        == pytest.approx(1.0)
    )
    assert max(
        abs(value)
        for value in result["release"]["decomposition_residual_local_m_s"]
    ) <= 1.0e-12


def test_frame_harmonized_translation_rejects_magnitude_only_delta() -> None:
    def row(speed_m_s: float) -> dict[str, float]:
        return {
            "time_s": 0.50,
            "air_velocity_local_x_m_s": speed_m_s,
            "air_velocity_local_y_m_s": 0.0,
            "air_velocity_local_z_m_s": 0.0,
            "downrange_m": 1.0,
            "crossrange_m": 0.0,
            "state_altitude_m": 0.0,
            "body_to_local_r00": 1.0,
            "body_to_local_r01": 0.0,
            "body_to_local_r02": 0.0,
            "body_to_local_r10": 0.0,
            "body_to_local_r11": 1.0,
            "body_to_local_r12": 0.0,
            "body_to_local_r20": 0.0,
            "body_to_local_r21": 0.0,
            "body_to_local_r22": 1.0,
            "gravity_m_s2": 9.8,
            "thrust_n": 1000.0,
            "mass_kg": 100.0,
            "support_axial_aero_term_body_n": 0.0,
        }

    result = trace.frame_harmonized_translation_analysis(
        [(row(10.0), row(10.1))], release_time_s=0.50
    )

    assert result["closure_status"] == "open"
    assert result["classification"] == "translation_source_not_closed"
    assert result["first_upstream_producer"] == "not_closed"


def test_next_action_keeps_control_trace_blocked_until_ballistic_parity() -> None:
    result = trace.parity_gated_next_action(
        generated_reference_parity_pass=False,
        ballistic_first_divergence_closed=True,
        legacy_attitude_signature_detected=True,
        axial_contract_closed=True,
    )

    assert "J-FRG-BALLISTIC-GENERATED-REFERENCE-PARITY-CLOSURE" in result
    assert "generated_reference_parity_pass=true" in result
    assert "do not proceed" in result


def test_next_action_orders_post_parity_review_and_migration_before_law() -> None:
    result = trace.parity_gated_next_action(
        generated_reference_parity_pass=True,
        ballistic_first_divergence_closed=True,
        legacy_attitude_signature_detected=True,
        axial_contract_closed=True,
    )

    assert "J-FRG-POST-PARITY-ISOLATED-COMPATIBILITY-POLICY-REVIEW" in result
    assert "J-FRG-GLOBAL-BODY-FRAME-FUR-MIGRATION" in result
    assert result.index("J-FRG-GLOBAL-BODY-FRAME-FUR-MIGRATION") < result.index(
        "J-FRG-LEGACY-LAW-CALL-TRACE"
    )


def test_align_rows_fails_loud_when_grid_is_incomplete() -> None:
    with pytest.raises(trace.PlantStateTraceError, match="must cover every"):
        trace.align_rows([{"time_s": 0.01}], [{"time_s": 0.01}])


def test_separation_device_pulse_window_matches_source_ticks() -> None:
    pairs = [
        (
            {"time_s": 0.1, "separation_device_force_body_n": 0.0},
            {"time_s": 0.1, "separation_device_force_body_n": 0.35},
        )
    ]
    for centisecond in range(4570, 4577):
        time_s = centisecond / 100.0
        force_n = 10000.0 if 4571 <= centisecond < 4575 else 0.0
        legacy = {
            "time_s": time_s,
            "separation_device_force_body_n": force_n,
        }
        modern = {
            "time_s": time_s,
            "separation_device_force_body_n": force_n,
        }
        pairs.append((legacy, modern))

    result = trace.separation_device_pulse_window_analysis(pairs)

    assert result["status"] == "pass"
    assert result["mismatches"] == []
    assert result["active_ticks_s"]["legacy"] == [45.71, 45.72, 45.73, 45.74]
    assert result["active_ticks_s"]["modern"] == [45.71, 45.72, 45.73, 45.74]


def test_legacy_trace_is_written_after_all_current_boundary_producers(
    tmp_path: Path,
) -> None:
    m273n = tmp_path / "M273N.CPP"
    subsys = tmp_path / "SUBSYS.CPP"
    m273n.write_text(
        "\n".join(
            (
                "FILE *mfp1, *mfp_vah2, *sl_1, *sl_2,*f5,*f6,*lan,*trgt; // ,*popof;",
                '            m_z = fopen("zm.dat", "wt");',
                "\t\t\t",
                "            simulate();",
            )
        ),
        encoding="utf-8",
    )
    subsys.write_text(
        "\n".join(
            (
                "   trmf();",
                "   NED_function( Re,rmn_);",
                "   M_char(&xbc, &mass, &ixx, &iyy, &izz);",
                "   atmosp(hm, &temp, &press, &dens, &sound_speed, &rmu);",
                "   m273na_thrust(ftb, mtb);",
                "   M_aero(sound_speed, dens, vbwb, y + 6, fab, mab);",
                "   M_attitude(mi2b, &phim, &tetam, &psim);",
                "   ",
                "   fngb0 = fngb[0];",
            )
        ),
        encoding="utf-8",
    )

    evidence = trace._patch_legacy_trace_sources(m273n, subsys)
    patched = subsys.read_text(encoding="utf-8")
    write_index = patched.index("std::fprintf(")

    for producer in (
        "trmf();",
        "NED_function(",
        "M_char(",
        "atmosp(",
        "m273na_thrust(",
        "M_aero(",
        "M_attitude(",
    ):
        assert patched.index(producer) < write_index
    assert evidence["mixed_tick_rows_forbidden"] is True
    assert evidence["sampling_phase"].startswith("current outer boundary")


def test_modern_trace_keeps_boundary_coherent_producer_fields(monkeypatch) -> None:
    def snapshot(
        time_s: float, position_north_m: float, thrust_n: float, density: float
    ) -> SimpleNamespace:
        return SimpleNamespace(
            t=time_s,
            pos_ned=[position_north_m, 0.0, 0.0],
            vel_ned=[position_north_m, 0.0, 0.0],
            quat=[1.0, 0.0, 0.0, 0.0],
            mass=100.0 - position_north_m,
            thrust=thrust_n,
            altitude_msl_m=2200.0,
            density=density,
            temperature=280.0,
            pressure=80_000.0 + position_north_m,
            dynamic_pressure=10.0 * position_north_m,
            mach=0.1 * position_north_m,
            current_stage=0,
            omega_body=[0.0, -0.01 * position_north_m, 0.0],
            moments_body=[0.0, 5.0 * position_north_m, 0.0],
            forces_body=[thrust_n, 0.0, 0.0],
            CA=0.0,
            CN=0.0,
            CM=0.0,
            CM_reference_transfer=0.0,
            alpha=0.001 * position_north_m,
                pitch_inertia_kg_m2=10.0,
                pitch_angular_accel_rad_s2=0.0,
                angular_accel_body_rad_s2=[0.0, 0.0, 0.0],
                gravity_ned_m_s2=[0.0, 0.0, 9.8],
                separation_device_force_body_n=[0.0, 0.0, 0.0],
                separation_device_moment_body_nm=[0.0, 0.0, 0.0],
            )

    history = [
        snapshot(0.01, 1.0, 100.0, 1.00),
        snapshot(0.02, 2.0, 200.0, 0.99),
    ]
    monkeypatch.setattr(
        trace.rt,
        "_integrated_pitch_state",
        lambda _run, **_kwargs: [
            {"time_s": 0.01, "state_deg": 0.0},
            {"time_s": 0.02, "state_deg": 0.0},
        ],
    )
    monkeypatch.setattr(trace.rt, "_quat_pitch_rad", lambda _quat: 0.0)
    monkeypatch.setattr(
        trace.rt, "_plant_gravity_magnitude_m_s2", lambda _snap: 9.8
    )

    stage = SimpleNamespace(
        mass_propellant=0.0,
        mass_dry=100.0,
        xcg_dry=1.0,
        xcg_full=1.0,
        moment_reference_point_m=1.0,
        moment_reference_semantics="fixed_reference_station",
        reference_area_m2=0.1,
        body_diameter_m=0.2,
    )
    preset = SimpleNamespace(
        stages=[stage], S_ref=0.1, D_body=0.2, L_ref=1.0
    )
    rows = trace._modern_trace_rows(
        SimpleNamespace(history=history),
        target_azimuth_deg=0.0,
        preset=preset,
    )

    assert rows[0]["downrange_m"] == 1.0
    assert rows[0]["mass_kg"] == 99.0
    assert rows[0]["thrust_n"] == 100.0
    assert rows[0]["density_kg_m3"] == 1.00
    assert rows[0]["pitch_omega_body_rad_s"] == -0.01
    assert rows[0]["pitch_moment_body_n_m"] == 5.0
    assert rows[0]["alpha_native"] == 0.001
    assert rows[0]["pitch_aero_moment_body_n_m"] == 5.0
    assert rows[0]["pitch_thrust_moment_body_n_m"] == 0.0
    assert rows[0]["pitch_cg_offset_moment_body_n_m"] == 0.0

    class ConstantSupportAero:
        @staticmethod
        def has_launcher_support_axial_table() -> bool:
            return True

        @staticmethod
        def launcher_support_axial_coefficient(
            _mach: float,
            _reynolds_per_m: float,
        ) -> float:
            return 0.5

    compatibility_rows = trace._modern_trace_rows(
        SimpleNamespace(history=history),
        target_azimuth_deg=0.0,
        preset=preset,
        launcher_config={
            "rail_effective_length_m": 5.0,
            "support_axial_aero_semantics":
                "recovered_positive_coefficient_grid",
        },
        launcher_support_aero_model=ConstantSupportAero(),
    )
    assert compatibility_rows[0]["thrust_n"] == 200.0
    assert compatibility_rows[0]["density_kg_m3"] == 0.99
    assert compatibility_rows[0][
        "support_axial_aero_term_body_n"
    ] == pytest.approx(1.0)


def test_tetac_causal_isolation_keeps_rk4_and_rejects_table_first_cause() -> None:
    result = trace.tetac_causal_isolation(
        metrics={
            "y19_deg": {
                "first_material": {
                    "time_s": 1.13,
                    "delta": -0.0101,
                },
                "last": {"delta": -0.9352},
                "rmse": 0.6694,
            }
        },
        first_divergence={"first_equation_input_time_s": 0.48},
        system_wide={
            "ranked_causal_frontiers": [
                {
                    "group": "kinematics_and_integration",
                    "fields": ["local_acceleration_x_m_s2"],
                    "first_time_s": 0.02,
                }
            ]
        },
        recovered_legacy_vs_frozen_tetac={
            "samples": 132,
            "byte_exact": False,
            "rmse_deg": 0.1,
            "max_abs_deg": 0.2,
        },
        integrator="rk4",
    )

    assert result["status"] == "isolated"
    assert result["runtime_integrator_policy"] == "rk4_only"
    assert result["recovered_legacy_executable_rerun_performed"] is True
    assert result["causal_ordering_proven"] is True
    assert result["recovered_trace_equation_is_first_cause"] is False
    assert result["frozen_tetac_oracle_reproduction_proven"] is False
    assert result["frozen_tetac_oracle_causal_attribution_closed"] is False
    assert result["plant_correction_authorized"] is False
    assert result["phase_2_6a_effect"] == (
        "remains_fail_formal_parity_not_evaluable"
    )


def test_recovered_trace_is_not_promoted_to_frozen_tetac_authority() -> None:
    result = trace.recovered_legacy_vs_frozen_tetac_metrics(
        [
            {"time_s": 1.0, "y19_deg": -1.0},
            {"time_s": 2.0, "y19_deg": -2.0},
        ],
        [
            SimpleNamespace(time_s=1.0, legacy_y19_deg=-1.1),
            SimpleNamespace(time_s=2.0, legacy_y19_deg=-2.2),
        ],
    )

    assert result["samples"] == 2
    assert result["byte_exact"] is False
    assert result["rmse_deg"] == pytest.approx(math.sqrt(0.025))
    assert result["last"]["delta_deg"] == pytest.approx(0.2)
    assert result["role"].startswith("provenance_limit_only")


def test_cli_refuses_recovered_legacy_rerun_without_explicit_opt_in() -> None:
    with pytest.raises(SystemExit) as exc:
        trace.main([])

    assert exc.value.code == 2
