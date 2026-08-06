from __future__ import annotations

from tools.check_frg_fast_runner_equivalence import (
    DEFAULT_BASELINE,
    DEFAULT_FAST,
    _load_json,
    build_equivalence_report,
)


def _report(wall_time_s: float, value: float = 1.0) -> dict:
    return {
        "status": "fail",
        "generation_status": "generated_but_parity_limits_failed",
        "execution": {"wall_time_s": wall_time_s},
        "payload": {"value": value, "items": [value]},
    }


def test_equivalence_passes_with_small_numeric_diff_and_fast_boundary() -> None:
    baseline = _report(100.0, 1.0)
    fast = _report(5.0, 1.0 + 1.0e-9)
    fast["fast_native_runner"] = {"status": "pass"}

    report = build_equivalence_report(
        baseline,
        fast,
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )

    assert report["status"] == "pass"
    assert report["checks"]["numeric_equivalence"] is True
    assert report["checks"]["speedup"] is True


def test_equivalence_fails_when_speedup_is_too_small() -> None:
    baseline = _report(100.0)
    fast = _report(20.0)
    fast["fast_native_runner"] = {"status": "pass"}

    report = build_equivalence_report(
        baseline,
        fast,
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )

    assert report["status"] == "fail"
    assert report["checks"]["speedup"] is False


def test_equivalence_fails_when_shape_changes() -> None:
    baseline = _report(100.0)
    fast = _report(5.0)
    fast["fast_native_runner"] = {"status": "pass"}
    fast["payload"]["extra"] = True

    report = build_equivalence_report(
        baseline,
        fast,
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )

    assert report["status"] == "fail"
    assert report["checks"]["same_schema_excluding_execution_and_runner"] is False


def test_equivalence_fails_when_numeric_error_exceeds_budget() -> None:
    baseline = _report(100.0, 1.0)
    fast = _report(5.0, 1.1)
    fast["fast_native_runner"] = {"status": "pass"}

    report = build_equivalence_report(
        baseline,
        fast,
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )

    assert report["status"] == "fail"
    assert report["checks"]["numeric_equivalence"] is False


def test_equivalence_fails_when_fast_boundary_fails() -> None:
    baseline = _report(100.0)
    fast = _report(5.0)
    fast["fast_native_runner"] = {"status": "fail"}

    report = build_equivalence_report(
        baseline,
        fast,
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )

    assert report["status"] == "fail"
    assert report["checks"]["fast_native_runner_boundary"] is False


def test_equivalence_fails_when_generation_status_changes() -> None:
    baseline = _report(100.0)
    fast = _report(5.0)
    fast["generation_status"] = "generated"
    fast["fast_native_runner"] = {"status": "pass"}

    report = build_equivalence_report(
        baseline,
        fast,
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )

    assert report["status"] == "fail"
    assert report["checks"]["same_generation_status"] is False


def test_smoke_live_repository_evidence_passes() -> None:
    report = build_equivalence_report(
        _load_json(DEFAULT_BASELINE),
        _load_json(DEFAULT_FAST),
        max_abs_diff=1.0e-6,
        min_speedup=10.0,
    )
    assert report["status"] == "pass"
    assert all(report["checks"].values())
