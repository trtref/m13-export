"""Regression tests for the end-of-run impact classifier."""

from m13_py.server.app import _classify_impact_kind


def classify(**overrides):
    values = {
        "final_phase": 6,
        "last_altitude_m": 1200.0,
        "peak_altitude_m": 5000.0,
        "stop_on_ground_impact": True,
    }
    values.update(overrides)
    return _classify_impact_kind(**values)


def test_phase_impact_is_ground_impact():
    assert classify(final_phase=13, last_altitude_m=0.0) == (
        "ground_impact",
        None,
    )


def test_navigation_failure_is_failed_not_horizon():
    assert classify(
        navigation_failure_reason="navigation_failed:5",
    ) == ("failed", "navigation_failed:5")


def test_simulation_failure_is_failed():
    assert classify(simulation_failure_reason="non_finite") == (
        "failed",
        "non_finite",
    )


def test_target_intercept_wins():
    assert classify(
        target_intercept=True,
        simulation_failure_reason="non_finite",
    ) == ("target_intercept", None)


def test_low_apogee_lob_is_ground_impact_not_horizon():
    assert classify(
        last_altitude_m=0.0,
        peak_altitude_m=22.47,
    ) == ("ground_impact", None)


def test_still_aloft_at_horizon_stays_horizon():
    assert classify() == ("horizon", None)


def test_never_lifted_off_is_not_ground_impact():
    assert classify(
        final_phase=2,
        last_altitude_m=0.0,
        peak_altitude_m=0.0,
    ) == ("horizon", None)


def test_ground_detection_disabled_stays_horizon():
    assert classify(
        last_altitude_m=0.0,
        peak_altitude_m=22.0,
        stop_on_ground_impact=False,
    ) == ("horizon", None)
