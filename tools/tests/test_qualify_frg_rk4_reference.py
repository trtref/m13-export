from __future__ import annotations

import math
from pathlib import Path

import pytest

import qualify_frg_rk4_reference as qualification


def test_refinement_protocol_freezes_outer_tick() -> None:
    assert qualification.OUTER_DT_S == 0.01
    assert qualification.RK4_CONTINUOUS_SUBSTEPS == (1, 2, 4)
    assert qualification.CONTINUOUS_DT_LEVELS_S == (0.01, 0.005, 0.0025)


def test_hybrid_invariance_requires_exact_events_and_launcher_metrics() -> None:
    base_run = {
        "events": [
            {"event": "phase:0", "time_s": 0.01},
            {"event": "phase:1", "time_s": 0.25},
        ],
        "launcher": {
            "exit_velocity_mps": 42.0,
            "tip_off_omega_rad_s": 0.01,
            "dispersion_cep_m": 0.0,
            "release_time_s": 0.25,
        },
    }
    levels = [{"run": base_run} for _ in range(3)]

    assert qualification.hybrid_invariance_assessment(levels)["pass"] is True

    shifted = [
        {"run": base_run},
        {"run": base_run},
        {
            "run": {
                **base_run,
                "events": [
                    {"event": "phase:0", "time_s": 0.01},
                    {"event": "phase:1", "time_s": 0.26},
                ],
            }
        },
    ]
    result = qualification.hybrid_invariance_assessment(shifted)
    assert result["event_order_exact"] is True
    assert result["event_timeline_exact"] is False
    assert result["pass"] is False


def test_fourth_order_uniform_integral_handles_even_and_odd_grids() -> None:
    # Integral of x^3 over [0, 1] is exactly 1/4 for both Simpson formulas.
    for intervals in (10, 11):
        step = 1.0 / intervals
        values = [(index * step) ** 3 for index in range(intervals + 1)]
        assert qualification.fourth_order_uniform_integral(values, step) == pytest.approx(
            0.25, abs=2.0e-15
        )


def test_refinement_assessment_uses_observed_order_richardson_factor() -> None:
    # Errors are h^4, so successive differences have ratio 16.
    truth = [2.0, -1.0]
    coarse = [value + 0.01 for value in truth]
    medium = [value + 0.01 / 16.0 for value in truth]
    fine = [value + 0.01 / 256.0 for value in truth]

    result = qualification.refinement_assessment(coarse, medium, fine)

    assert result["errors_decrease"] is True
    assert result["observed_order"] == pytest.approx(4.0)
    assert result["richardson_factor_from_observed_order"] == pytest.approx(16.0 / 15.0)
    assert result["formal_component_evaluable"] is True
    assert result["signed_leading_error_consistent"] is True


def test_refinement_assessment_rejects_direction_reversal() -> None:
    result = qualification.refinement_assessment(
        [1.0, 1.0],
        [0.0, 0.0],
        [0.5, 0.5],
    )

    assert result["errors_decrease"] is True
    assert result["successive_error_cosine_similarity"] == pytest.approx(-1.0)
    assert result["signed_leading_error_consistent"] is False
    assert result["formal_component_evaluable"] is False
    assert result["dt_refinement_bound"] is None


def test_worst_case_budget_refuses_missing_component() -> None:
    result = qualification.compose_worst_case_budget(
        {
            "source_precision_bound": 0.0005,
            "replay_repeatability_bound": 0.0,
            "dt_refinement_bound": 0.01,
            "cross_platform_bound": None,
            "alignment_bound": 0.0,
        }
    )

    assert result["acceptance_eligible"] is False
    assert result["acceptance_limit"] is None
    assert result["missing_components"] == ["cross_platform_bound"]


def test_platform_matrix_requires_two_real_architectures_for_same_case() -> None:
    one_arch = qualification.platform_matrix_status(
        [
            {
                "architecture": "x86_64",
                "case_hash": "case",
                "case_coverage": True,
                "result_hash": "result",
            },
            {
                "architecture": "x86_64",
                "case_hash": "case",
                "case_coverage": True,
                "result_hash": "result",
            },
        ],
        case_hash="case",
        expected_result_hash="result",
    )
    assert one_arch["complete"] is False

    two_arch = qualification.platform_matrix_status(
        [
            {
                "architecture": "x86_64",
                "case_hash": "case",
                "case_coverage": True,
                "result_hash": "result",
            },
            {
                "architecture": "aarch64",
                "case_hash": "case",
                "case_coverage": True,
                "result_hash": "result",
            },
        ],
        case_hash="case",
        expected_result_hash="result",
    )
    assert two_arch["complete"] is True

    differing_results = qualification.platform_matrix_status(
        [
            {
                "architecture": "x86_64",
                "case_hash": "case",
                "case_coverage": True,
                "result_hash": "result",
            },
            {
                "architecture": "aarch64",
                "case_hash": "case",
                "case_coverage": True,
                "result_hash": "different",
            },
        ],
        case_hash="case",
        expected_result_hash="result",
    )
    assert differing_results["complete"] is False


def test_independent_attitude_identity_at_zero_time() -> None:
    snapshot = type(
        "Snapshot",
        (),
        {"quat": [1.0, 0.0, 0.0, 0.0], "t": 0.0},
    )()
    roll, pitch, yaw = qualification.independent_inertial_attitude_rad(
        snapshot,
        launch_latitude_deg=0.0,
        firing_azimuth_deg=0.0,
    )
    assert math.degrees(roll) == pytest.approx(0.0)
    assert math.degrees(pitch) == pytest.approx(0.0)
    assert math.degrees(yaw) == pytest.approx(0.0)


def test_oracle_lane_does_not_call_production_table_evaluators() -> None:
    source = Path(qualification.__file__).read_text(encoding="utf-8")
    for forbidden_call in (
        "rt._rk4_y19_rows(",
        "rt._legacy_inertial_attitude_rad(",
        "rt._sample_snapshot_component(",
    ):
        assert forbidden_call not in source
