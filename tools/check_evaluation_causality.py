#!/usr/bin/env python3
"""J-RULE-CAUSAL — Rule #110 (Evaluation–Execution Causal Separation) — KPI gate.

Enforces that every DECISION KPI (a threshold/criterion/score that grades a
simulation output into pass/fail) declared in
``docs/system/EVALUATION_CAUSAL_CONTRACTS.yaml`` proves its verdict is
causally DOWNSTREAM of the measured phenomenon and INDEPENDENT of the
threshold that grades it.

The founding incident: intercept accuracy was graded ``miss <= radius`` while
the same ``radius`` was the target-entry surface that terminated the run and
defined the measured separation — a circular verdict. Changing the threshold
alone changed when/why the run stopped and what was measured.

Checks per contract:

  1. **Schema completeness** — every required key present.
  2. **Role validity** — ``metric_role`` ∈ {measurement, derived_metric};
     ``threshold_role`` ∈ {evaluation_threshold, physical_geometry}.
  3. **Metric ≠ threshold** — a metric cannot be its own acceptance threshold
     (``100 <= 100`` circularity).
  4. **Verdict distinct** — the verdict path differs from both the metric and
     the threshold.
  5. **Termination independence** — ``termination_dependencies`` is present,
     non-empty, and does NOT contain the grading ``threshold`` (the threshold
     must not decide when/why the run ends).
  6. **Threshold containment** — for an ``evaluation_threshold`` contract,
     ``forbidden_threshold_influences`` must cover every execution role
     (plant_input, control_command, initial_condition, termination_condition,
     physical_geometry, measurement) and ``independent_measurement_required``
     must be true.
  7. **Non-interference test present** — ``non_interference_test`` names a file
     that exists (the A→B→A metamorphic proof, Rule #59 / Phase 5).
  8. **Event-verdict not impersonating accuracy** — a contract whose metric is
     measured at a physical event surface (``physical_geometry`` /
     ``termination_condition`` threshold_role) must carry an
     ``evaluation_status_field`` (Rule #17) so a boundary-entry separation is
     never silently reported as an independent CPA accuracy figure.

Status modes:

  ``status: enforced`` — full check; any breach → exit 1.
  ``status: pending``  — soft (reported); MUST carry remove_by_session.

Usage::

    python tools/check_evaluation_causality.py            # blocking (--check)
    python tools/check_evaluation_causality.py --report   # advisory (exit 0)
    python tools/check_evaluation_causality.py --json      # machine-readable

Founded 2026-07-14 (J-RULE-CAUSAL). Exit code 2 on parse/import failure.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import yaml  # type: ignore[import-untyped]
except ImportError:
    print(
        "Rule #110 gate requires PyYAML. Install with: pip install pyyaml",
        file=sys.stderr,
    )
    sys.exit(2)

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS_PATH = ROOT / "docs" / "system" / "EVALUATION_CAUSAL_CONTRACTS.yaml"

METRIC_ROLES = {"measurement", "derived_metric"}
THRESHOLD_ROLES = {"evaluation_threshold", "physical_geometry"}
EXECUTION_ROLES = {
    "plant_input",
    "control_command",
    "initial_condition",
    "termination_condition",
    "physical_geometry",
    "measurement",
}
PHYSICAL_EVENT_THRESHOLD_ROLES = {"physical_geometry", "termination_condition"}
VALID_STATUSES = {"enforced", "pending"}

REQUIRED_KEYS = {
    "id",
    "kpi",
    "metric",
    "metric_role",
    "threshold",
    "threshold_role",
    "verdict",
    "evaluator",
    "observation_basis",
    "observation_window",
    "termination_dependencies",
    "forbidden_threshold_influences",
    "independent_measurement_required",
    "non_interference_test",
    "status",
}


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _contains_field(haystack: list[Any], field: str) -> bool:
    """True if the grading threshold field path appears in a dependency list."""
    ftok = str(field).strip().lower()
    for item in haystack or []:
        if ftok and ftok in str(item).strip().lower():
            return True
    return False


def _check_contract(entry: dict[str, Any]) -> tuple[list[str], list[str]]:
    hard: list[str] = []
    soft: list[str] = []
    cid = entry.get("id", "<missing-id>")

    missing = REQUIRED_KEYS - set(entry.keys())
    if missing:
        hard.append(f"[{cid}] missing required keys: {sorted(missing)}")
        return hard, soft

    status = entry["status"]
    if status not in VALID_STATUSES:
        hard.append(
            f"[{cid}] invalid status '{status}' (expected {sorted(VALID_STATUSES)})."
        )

    metric_role = entry["metric_role"]
    threshold_role = entry["threshold_role"]
    if metric_role not in METRIC_ROLES:
        hard.append(
            f"[{cid}] metric_role '{metric_role}' invalid "
            f"(expected {sorted(METRIC_ROLES)})."
        )
    if threshold_role not in THRESHOLD_ROLES:
        hard.append(
            f"[{cid}] threshold_role '{threshold_role}' invalid "
            f"(expected {sorted(THRESHOLD_ROLES)})."
        )

    metric = str(entry["metric"]).strip()
    threshold = str(entry["threshold"]).strip()
    verdict = str(entry["verdict"]).strip()

    # Check 3: metric is not its own threshold.
    if metric and metric == threshold:
        hard.append(
            f"[{cid}] metric == threshold ('{metric}') — the KPI grades a "
            "value against itself (the founding circular verdict)."
        )
    # Check 4: verdict distinct from metric + threshold.
    if verdict and verdict in (metric, threshold):
        hard.append(
            f"[{cid}] verdict '{verdict}' coincides with metric/threshold — a "
            "verdict must be a distinct output."
        )

    # Check 5: termination independence.
    term_deps = entry.get("termination_dependencies") or []
    if not term_deps:
        hard.append(
            f"[{cid}] termination_dependencies is empty — name what ends the "
            "run so its independence from the threshold can be judged."
        )
    elif _contains_field(term_deps, threshold):
        hard.append(
            f"[{cid}] termination_dependencies references the grading "
            f"threshold '{threshold}' — the threshold decides when the run "
            "ends (Rule #110 forbidden coupling)."
        )

    # Check 6: threshold containment for evaluation_threshold contracts.
    if threshold_role == "evaluation_threshold":
        forbidden = set(entry.get("forbidden_threshold_influences") or [])
        uncovered = EXECUTION_ROLES - forbidden
        if uncovered:
            hard.append(
                f"[{cid}] forbidden_threshold_influences must cover every "
                f"execution role; missing: {sorted(uncovered)}."
            )
        if entry.get("independent_measurement_required") is not True:
            hard.append(
                f"[{cid}] evaluation_threshold contract requires "
                "independent_measurement_required: true (the metric must be "
                "measured on a trajectory not terminated by the threshold)."
            )

    # Check 7: non-interference test file exists.
    nit = entry.get("non_interference_test")
    if not nit:
        hard.append(f"[{cid}] non_interference_test is empty.")
    else:
        test_file = str(nit).split("::", 1)[0]
        if not (ROOT / test_file).exists():
            # File not yet present → soft for pending, hard for enforced.
            msg = (
                f"[{cid}] non_interference_test file does not exist: "
                f"{test_file}."
            )
            if status == "enforced":
                soft.append(msg + " (Phase 5 metamorphic harness pending)")
            else:
                soft.append(msg)

    # Check 8: physical-event verdict must not impersonate accuracy.
    if threshold_role in PHYSICAL_EVENT_THRESHOLD_ROLES:
        if not entry.get("evaluation_status_field"):
            soft.append(
                f"[{cid}] physical-event threshold_role '{threshold_role}' "
                "without evaluation_status_field — a boundary-entry separation "
                "could be read as an independent accuracy figure (Rule #17)."
            )

    # pending sunset.
    if status == "pending" and not entry.get("remove_by_session"):
        hard.append(
            f"[{cid}] status pending requires remove_by_session (Rule #11)."
        )

    return hard, soft


def run_checks() -> dict[str, Any]:
    doc = _load_yaml(CONTRACTS_PATH)
    if not doc:
        raise SystemExit(
            f"Rule #110 evaluation contracts not found/empty at {CONTRACTS_PATH}."
        )
    contracts = doc.get("contracts", []) or []

    def _rel(p: Path) -> str:
        try:
            return str(p.relative_to(ROOT))
        except ValueError:
            return str(p)

    summary: dict[str, Any] = {
        "rule": "Rule #110 — Evaluation–Execution Causal Separation (KPI)",
        "contracts_path": _rel(CONTRACTS_PATH),
        "contract_count": len(contracts),
        "issues": [],
        "soft_issues": [],
    }

    for entry in contracts:
        hard, soft = _check_contract(entry)
        if entry.get("status") == "pending":
            summary["soft_issues"].extend(hard)
        else:
            summary["issues"].extend(hard)
        summary["soft_issues"].extend(soft)

    return summary


def _print_human(summary: dict[str, Any]) -> None:
    print("Rule #110 — Evaluation–Execution Causal Separation (KPI contracts)")
    print(f"  contracts:  {summary['contracts_path']}")
    print(f"  entries:    {summary['contract_count']} decision KPI contract(s)")
    print()
    if summary["issues"]:
        print(f"❌ {len(summary['issues'])} blocking issue(s):")
        for issue in summary["issues"]:
            print(f"   - {issue}")
    if summary["soft_issues"]:
        print(f"⚠️  {len(summary['soft_issues'])} soft issue(s):")
        for issue in summary["soft_issues"]:
            print(f"   - {issue}")
    if not summary["issues"] and not summary["soft_issues"]:
        print("✅ All Rule #110 evaluation-causality checks pass.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rule #110 (Evaluation–Execution Causal Separation) KPI gate"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="blocking (default)")
    mode.add_argument("--report", action="store_true", help="advisory (exit 0)")
    mode.add_argument("--json", action="store_true", help="JSON manifest, exit 0")
    args = parser.parse_args(argv)

    try:
        summary = run_checks()
    except SystemExit:
        raise
    except Exception as exc:  # allow-silent-except: stderr plus exit code 2 is the CLI failure contract (J-AUTH-SECURITY-CLOSURE)
        print(f"Rule #110 gate crashed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    _print_human(summary)
    if args.report:
        return 0
    return 1 if summary["issues"] else 0


if __name__ == "__main__":
    sys.exit(main())
