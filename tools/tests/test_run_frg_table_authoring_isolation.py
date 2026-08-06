from __future__ import annotations

from types import SimpleNamespace

import pytest

import run_frg_table_authoring_isolation as isolation


def _legacy(values: list[float]):
    return [
        SimpleNamespace(time_s=float(index), legacy_y19_deg=value)
        for index, value in enumerate(values)
    ]


def test_state_metrics_reports_first_last_and_limit() -> None:
    metrics = isolation.state_metrics([0.0, -1.1, -2.2], _legacy([0.0, -1.0, -2.0]))

    assert metrics["samples"] == 3
    assert metrics["rmse_deg"] == pytest.approx((0.0**2 + 0.1**2 + 0.2**2) ** 0.5 / 3**0.5)
    assert metrics["first"]["error_deg"] == pytest.approx(0.0)
    assert metrics["last"]["error_deg"] == pytest.approx(-0.2)
    assert metrics["pass"] is True


def test_residual_verdict_keeps_tuning_closed_when_parity_fails() -> None:
    constant = {
        "rmse_deg": 0.58,
        "pass": False,
        "first": {"candidate_state_deg": -0.49, "error_deg": -0.02},
        "last": {"candidate_state_deg": -31.68, "error_deg": -0.81},
    }
    corrected = {
        "rmse_deg": 0.51,
        "pass": False,
        "first": {"candidate_state_deg": -0.49, "error_deg": -0.02},
        "last": {"candidate_state_deg": -31.47, "error_deg": -0.59},
    }
    left = {
        "rmse_deg": 0.51,
        "pass": False,
        "first": {"candidate_state_deg": -0.47, "error_deg": 0.0},
        "last": {"candidate_state_deg": -31.47, "error_deg": -0.59},
    }

    verdict = isolation.residual_verdict(
        constant_metrics=constant,
        corrected_metrics=corrected,
        left_metrics=left,
    )

    assert verdict["gravity_source_fix_improved_parity"] is True
    assert verdict["status"] == "partial"
    assert verdict["controller_tuning_authorized"] is False
    assert "plant_trace" in verdict["attribution"]


def test_state_metrics_rejects_shape_drift() -> None:
    with pytest.raises(isolation.TableAuthoringIsolationError, match="equal-length"):
        isolation.state_metrics([0.0], _legacy([0.0, -1.0]))
