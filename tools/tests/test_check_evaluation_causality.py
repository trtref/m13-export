"""Rule #59 — unit tests for `tools/check_evaluation_causality.py` (Rule #110).

The gate validates `docs/system/EVALUATION_CAUSAL_CONTRACTS.yaml`: every
decision KPI must prove its verdict is causally downstream of the measured
phenomenon and independent of the grading threshold. The founding incident —
`miss <= radius` while `radius` also terminated the run and defined the
measurement — is frozen here as malicious fixtures so the gate proves it would
reject the general form.

Includes the mandatory malicious fixtures (plan Phase 4):
  * threshold changing end-time (threshold in termination_dependencies)
  * metric == threshold (the equal-value circular verdict)
  * evaluation_threshold not forbidding execution roles
  * physical-event verdict impersonating accuracy (no evaluation_status_field)
  * pending contract without remove_by_session
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
GATE_PATH = REPO_ROOT / "tools" / "check_evaluation_causality.py"


def _load_gate():
    spec = importlib.util.spec_from_file_location("check_evaluation_causality", GATE_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def gate():
    return _load_gate()


def _contract(**overrides):
    base = {
        "id": "c",
        "kpi": "Intercept accuracy",
        "metric": "MissReport.miss_distance_m",
        "metric_role": "measurement",
        "threshold": "RunRequest.success_radius_m",
        "threshold_role": "evaluation_threshold",
        "verdict": "MissReport.hit",
        "evaluator": "py_glue/m13_py/server/app.py::_build_miss_report",
        "observation_basis": "analytic CPA at closing->receding",
        "observation_window": "the CPA instant, not bounded by the threshold",
        "termination_dependencies": ["RunRequest.stop_on_ground_impact"],
        "forbidden_threshold_influences": [
            "plant_input",
            "control_command",
            "initial_condition",
            "termination_condition",
            "physical_geometry",
            "measurement",
        ],
        "independent_measurement_required": True,
        "non_interference_test": "tools/check_evaluation_causality.py",  # exists
        "evaluation_status_field": "MissReport.intercepted",
        "status": "enforced",
    }
    base.update(overrides)
    return base


# ── 1. Positive: the live registry passes ──────────────────────────────────
def test_live_contracts_have_no_blocking_issues(gate) -> None:
    summary = gate.run_checks()
    assert summary["issues"] == [], summary["issues"]


def test_complete_contract_passes(gate) -> None:
    hard, _ = gate._check_contract(_contract())
    assert hard == []


# ── 2. Schema completeness ─────────────────────────────────────────────────
def test_missing_keys_flagged(gate) -> None:
    hard, _ = gate._check_contract({"id": "x"})
    assert any("missing required keys" in i for i in hard)


# ── 3. Role validity ───────────────────────────────────────────────────────
def test_bad_metric_role_flagged(gate) -> None:
    hard, _ = gate._check_contract(_contract(metric_role="verdict"))
    assert any("metric_role" in i for i in hard)


def test_bad_threshold_role_flagged(gate) -> None:
    hard, _ = gate._check_contract(_contract(threshold_role="measurement"))
    assert any("threshold_role" in i for i in hard)


# ── 4. Metric == threshold (the equal-value circular verdict) ──────────────
def test_metric_equals_threshold_flagged(gate) -> None:
    # MALICIOUS: grade a value against itself (100 <= 100).
    hard, _ = gate._check_contract(
        _contract(
            metric="RunRequest.success_radius_m",
            threshold="RunRequest.success_radius_m",
        )
    )
    assert any("grades a value against itself" in i for i in hard)


def test_verdict_coincides_with_metric_flagged(gate) -> None:
    hard, _ = gate._check_contract(
        _contract(verdict="MissReport.miss_distance_m")
    )
    assert any("coincides with metric/threshold" in i for i in hard)


# ── 5. Termination independence (threshold changing end-time) ──────────────
def test_threshold_in_termination_dependencies_flagged(gate) -> None:
    # MALICIOUS: the grading threshold also terminates the run (founding class).
    hard, _ = gate._check_contract(
        _contract(
            termination_dependencies=[
                "RunRequest.success_radius_m",  # the threshold ends the run
            ]
        )
    )
    assert any("decides when the run ends" in i for i in hard)


def test_empty_termination_dependencies_flagged(gate) -> None:
    hard, _ = gate._check_contract(_contract(termination_dependencies=[]))
    assert any("termination_dependencies is empty" in i for i in hard)


# ── 6. Threshold containment ───────────────────────────────────────────────
def test_incomplete_forbidden_influences_flagged(gate) -> None:
    # MALICIOUS: forgets to forbid the threshold from reaching the plant.
    hard, _ = gate._check_contract(
        _contract(forbidden_threshold_influences=["plant_input"])
    )
    assert any("must cover every" in i for i in hard)


def test_independent_measurement_required_must_be_true(gate) -> None:
    hard, _ = gate._check_contract(
        _contract(independent_measurement_required=False)
    )
    assert any("independent_measurement_required: true" in i for i in hard)


# ── 7. Physical-event verdict impersonating accuracy ───────────────────────
def test_physical_event_without_status_field_soft_flagged(gate) -> None:
    # A physical_geometry threshold with no evaluation_status_field can read a
    # boundary-entry separation as an independent accuracy figure.
    _, soft = gate._check_contract(
        _contract(
            threshold="RunRequest.target_radius_m",
            threshold_role="physical_geometry",
            verdict="MissReport.physical_hit",
            forbidden_threshold_influences=["plant_input"],
            independent_measurement_required=False,
            evaluation_status_field=None,
        )
    )
    assert any("could be read as an independent accuracy figure" in i for i in soft)


# ── 8. Pending sunset ──────────────────────────────────────────────────────
def test_pending_without_remove_by_session_flagged(gate) -> None:
    hard, _ = gate._check_contract(_contract(status="pending"))
    assert any("remove_by_session" in i for i in hard)


# ── 9. Smoke: CLI runs on the live repo ────────────────────────────────────
def test_cli_report_mode_exits_zero(gate) -> None:
    assert gate.main(["--report"]) == 0


def test_cli_json_mode_exits_zero(gate) -> None:
    assert gate.main(["--json"]) == 0
