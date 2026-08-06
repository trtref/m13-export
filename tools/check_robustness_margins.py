#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R7.10.1 — Rule #17 Robustness Margins CI gate (Jackson §VII).

Sibling of `tools/check_acceptance_completeness.py`. Completeness asks "does
this controller have a test that PROVES the 8 metrics reach the operator?";
this gate asks "does that test ENFORCE the 5 Jackson §VII industry thresholds
on the metrics?".

The 5 Jackson §VII hard acceptance gates (Rule #17 — see
`AcceptanceReport.command_kind` docstring + `AGENTS.md` Rule #17):

    gain_margin_db          >= 6.0   dB
    phase_margin_deg        >= 30.0  deg
    overshoot_pct           <= 30.0  %
    steady_state_error_pct  <= 5.0   %
    cross_coupling_pct      <= 10.0  %

A controller release CAN populate all 8 metrics (passing the completeness
gate) yet ship with a 4 dB margin nobody checked. This gate closes that
specific F13-variant.

For every controller in the acceptance scope (parsed from `acceptance.py`),
the gate requires one of:

  (a) at least one test in `py_glue/tests/` that posts
      `control_backend="<controller>"` AND asserts every threshold:
        * `gain_margin_db        >= 6.0`
        * `phase_margin_deg      >= 30.0`
        * `overshoot_pct         <= 30.0`
        * `steady_state_error_pct <= 5.0`
        * `cross_coupling_pct    <= 10.0`
  (b) a `robustness_waiver` entry in `MOCK_DEBT.yaml` naming the controller
      + `reason` (documenting WHY the threshold cannot be met today) +
      `remove_by_session`.

Detection is REGEX on the test source — the `>=` / `<=` operator + the
numeric threshold must both be present in proximity to the metric name.
A test that asserts a tighter bound (e.g. `gain_margin_db >= 8.0`) is
accepted; a test that asserts a looser bound (e.g. `gain_margin_db >= 4.0`)
is rejected.

Exit codes:

    0   every controller in scope passes all 5 thresholds in at least one
        test (or carries a documented robustness_waiver).
    1   one or more controllers lack a threshold-asserting test / waiver.
    2   usage error.

Usage:

    python3 tools/check_robustness_margins.py
    python3 tools/check_robustness_margins.py --report
    python3 tools/check_robustness_margins.py --json

@req SR-DSN-RULE17-MARGINS-GATE-001 Rule #17 robustness CI gate.
"""
from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import re
import sys
from pathlib import Path


try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_PY = REPO_ROOT / "py_glue" / "m13_py" / "server" / "acceptance.py"
MOCK_DEBT_YAML = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
TEST_DIR = REPO_ROOT / "py_glue" / "tests"

WAIVER_KIND = "robustness_waiver"
THREE_LOOP_NAME = "three-loop"


# (field, operator, threshold, direction) — direction is "ge" (>=) or "le" (<=).
# Direction is used to accept TIGHTER assertions (e.g. >= 8.0 dB still
# passes the >= 6.0 dB gate, because any GM that passes 8.0 also passes 6.0).
JACKSON_THRESHOLDS = (
    ("gain_margin_db",         ">=", 6.0,   "ge"),
    ("phase_margin_deg",       ">=", 30.0,  "ge"),
    ("overshoot_pct",          "<=", 30.0,  "le"),
    ("steady_state_error_pct", "<=", 5.0,   "le"),
    ("cross_coupling_pct",     "<=", 10.0,  "le"),
)


@dataclasses.dataclass
class Issue:
    controller: str
    kind: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------------------
# SoT parsing (same as check_acceptance_completeness — Rule #15)
# ---------------------------------------------------------------------------
def _parse_acceptance_controller_scope() -> set[str]:
    src = ACCEPTANCE_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    out: set[str] = {THREE_LOOP_NAME}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if len(node.targets) != 1:
            continue
        tgt = node.targets[0]
        if not isinstance(tgt, ast.Name):
            continue
        if tgt.id not in {"_ATTITUDE_CONTROLLERS", "_ANGULAR_ACCEL_CONTROLLERS"}:
            continue
        value = node.value
        if (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "frozenset"
            and value.args
            and isinstance(value.args[0], (ast.Set, ast.List, ast.Tuple))
        ):
            for elt in value.args[0].elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    out.add(elt.value)
    return out


def _load_waivers() -> dict[str, dict]:
    raw = load_mock_debt(MOCK_DEBT_YAML, include_archive=True)
    out: dict[str, dict] = {}
    for entry in raw.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") != WAIVER_KIND:
            continue
        ctrl = entry.get("controller")
        if isinstance(ctrl, str):
            out[ctrl] = entry
    return out


# ---------------------------------------------------------------------------
# Threshold-assertion detection
# ---------------------------------------------------------------------------
_CONTROL_BACKEND_RE = re.compile(
    # Match BOTH `control_backend="lqr"` (kwarg) AND
    # `"control_backend": "lqr"` (JSON dict literal). Same convention as
    # the completeness gate.
    r'''["']?control_backend["']?\s*[=:]\s*["']([a-z0-9_\-]+)["']'''
)


def _build_threshold_re(field: str, op: str) -> re.Pattern[str]:
    """Match e.g. `acc["gain_margin_db"] >= 6.0` or
    `acceptance.gain_margin_db >= 6` or `report.gain_margin_db>=6.0` etc.
    The operator must appear in the same statement as the field name.
    """
    op_escaped = re.escape(op)
    field_escaped = re.escape(field)
    # Allow the field as a bracketed key OR an attribute, followed (with
    # optional whitespace) by the operator + a numeric literal.
    return re.compile(
        rf'''{field_escaped}["']?\s*\]?\s*{op_escaped}\s*([0-9]+(?:\.[0-9]+)?)'''
    )


def _check_threshold(
    text: str, field: str, op: str, threshold: float, direction: str
) -> tuple[bool, str | None]:
    """Return (passed, observed_text).

    `passed` is True when text contains an assertion that is AT LEAST AS
    STRICT as (field op threshold). A tighter bound passes; a looser one
    fails (and surfaces in `observed_text` for the failure message).
    """
    pattern = _build_threshold_re(field, op)
    matches = pattern.findall(text)
    if not matches:
        return False, None
    for raw in matches:
        try:
            observed = float(raw)
        except ValueError:
            continue
        if direction == "ge":
            # `field >= observed` is tighter when observed >= threshold
            if observed >= threshold:
                return True, raw
        elif direction == "le":
            if observed <= threshold:
                return True, raw
    # All matches were too loose — surface the strictest one we saw.
    return False, matches[0]


# Same AST function-scoping as the completeness gate (Rule #15 — without
# this, an assertion made in a `three-loop` test would falsely credit a
# `pid-cascade` test that lives in the same file).
def _function_source(func: ast.FunctionDef | ast.AsyncFunctionDef, file_src: str) -> str:
    lines = file_src.splitlines()
    start = func.lineno - 1
    end = (func.end_lineno or func.lineno)
    return "\n".join(lines[start:end])


def _iter_test_functions(tree: ast.Module):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            yield node
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test_"):
                    yield sub


def _audit_controller(
    controller: str,
) -> tuple[list[str], dict[str, tuple[bool, str | None]]]:
    """Return (function_labels_posting_controller, per-threshold-status).

    Per-threshold-status maps (field) -> (passed, observed_text). A threshold
    is `passed` only when SOME test function both posts the controller AND
    asserts the threshold inside its OWN body (function-scoped — Rule #15).
    """
    posting_funcs: list[tuple[str, str]] = []  # (label, func_src)
    for test_path in sorted(TEST_DIR.glob("test_*.py")):
        try:
            file_src = test_path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(file_src, filename=str(test_path))
        except SyntaxError:
            continue
        rel = str(test_path.relative_to(REPO_ROOT))
        for func in _iter_test_functions(tree):
            func_src = _function_source(func, file_src)
            if any(m.group(1) == controller for m in _CONTROL_BACKEND_RE.finditer(func_src)):
                posting_funcs.append((f"{rel}::{func.name}", func_src))
    per_threshold: dict[str, tuple[bool, str | None]] = {}
    for field, op, threshold, direction in JACKSON_THRESHOLDS:
        passed_overall = False
        last_observed: str | None = None
        for _label, func_src in posting_funcs:
            ok, observed = _check_threshold(func_src, field, op, threshold, direction)
            if observed is not None:
                last_observed = observed
            if ok:
                passed_overall = True
                break
        per_threshold[field] = (passed_overall, last_observed)
    return [label for label, _ in posting_funcs], per_threshold


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
def audit() -> tuple[list[Issue], dict[str, dict]]:
    controllers = _parse_acceptance_controller_scope()
    waivers = _load_waivers()

    issues: list[Issue] = []
    report: dict[str, dict] = {}

    for controller in sorted(controllers):
        posting_funcs, per_threshold = _audit_controller(controller)
        waiver = waivers.get(controller)
        passed = {k: v[0] for k, v in per_threshold.items()}
        failing = [k for k, (ok, _) in per_threshold.items() if not ok]
        report[controller] = {
            "tests_posting_controller": posting_funcs,
            "passed": passed,
            "failing": failing,
            "waiver": {
                "remove_by_session": waiver.get("remove_by_session") if waiver else None,
                "reason": waiver.get("reason") if waiver else None,
            } if waiver else None,
        }

        if not failing:
            continue

        if waiver:
            if not waiver.get("remove_by_session"):
                issues.append(
                    Issue(
                        controller=controller,
                        kind="waiver_missing_remove_by_session",
                        detail=(
                            f"MOCK_DEBT::{WAIVER_KIND} for {controller!r} has "
                            f"no `remove_by_session` (Rule #11)."
                        ),
                    )
                )
            if not waiver.get("reason"):
                issues.append(
                    Issue(
                        controller=controller,
                        kind="waiver_missing_reason",
                        detail=(
                            f"MOCK_DEBT::{WAIVER_KIND} for {controller!r} has "
                            f"no `reason` field — the waiver must document WHY "
                            f"the {failing!r} threshold(s) cannot be met."
                        ),
                    )
                )
            continue

        # No threshold assertions + no waiver = blocker.
        missing_details = []
        for field, op, threshold, _direction in JACKSON_THRESHOLDS:
            if field in failing:
                observed = per_threshold[field][1]
                if observed is None:
                    missing_details.append(
                        f"{field} {op} {threshold} — no assertion found"
                    )
                else:
                    missing_details.append(
                        f"{field} {op} {threshold} — too loose (observed bound {observed})"
                    )
        issues.append(
            Issue(
                controller=controller,
                kind="robustness_threshold_unenforced",
                detail=(
                    f"controller {controller!r} ships without a test asserting "
                    f"every Jackson §VII threshold:\n"
                    + "\n".join(f"  - {d}" for d in missing_details)
                    + f"\nEither add the assertion in a test that posts "
                    f"`control_backend=\"{controller}\"` (canonical pattern: "
                    f"`test_three_loop_run_populates_acceptance`), or add a "
                    f"MOCK_DEBT::{WAIVER_KIND} entry naming `{controller}` + "
                    f"`reason` + `remove_by_session`."
                ),
            )
        )

    return issues, report


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def _print_report(report: dict[str, dict]) -> None:
    print()
    print("Rule #17 Robustness Margins — Jackson §VII coverage")
    print(f"  scope:    {ACCEPTANCE_PY.relative_to(REPO_ROOT)}")
    print(f"  tests:    {TEST_DIR.relative_to(REPO_ROOT)}")
    print(f"  waivers:  {MOCK_DEBT_YAML.relative_to(REPO_ROOT)}::{WAIVER_KIND}")
    print()
    print(f"  {'controller':<28}  {'GM':<5} {'PM':<5} {'OS':<5} {'SS':<5} {'CC':<5} {'status':<10} details")
    print(f"  {'-'*28}  {'-'*5} {'-'*5} {'-'*5} {'-'*5} {'-'*5} {'-'*10} -------")
    for ctrl in sorted(report):
        info = report[ctrl]
        passed = info["passed"]
        marks = []
        for field, _, _, _ in JACKSON_THRESHOLDS:
            marks.append("✓" if passed.get(field) else "✗")
        if not info["failing"]:
            status = "complete"
            detail = info["tests_posting_controller"][0] if info["tests_posting_controller"] else ""
        elif info["waiver"]:
            status = "waived"
            detail = f"remove_by_session={info['waiver']['remove_by_session']!r}"
        else:
            status = "FAIL"
            detail = f"missing={info['failing']!r}"
        print(
            f"  {ctrl:<28}  {marks[0]:<5} {marks[1]:<5} {marks[2]:<5} "
            f"{marks[3]:<5} {marks[4]:<5} {status:<10} {detail}"
        )
    print()
    print("  Legend: GM ≥ 6 dB | PM ≥ 30° | OS ≤ 30% | SS ≤ 5% | CC ≤ 10%")
    print()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Rule #17 Robustness Margins gate (Jackson §VII) — every controller "
            "in the acceptance scope must have a test asserting the 5 industry "
            "thresholds (GM ≥ 6 dB, PM ≥ 30°, OS ≤ 30%, SS ≤ 5%, CC ≤ 10%), or "
            "carry a documented robustness_waiver."
        )
    )
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    issues, report = audit()

    if args.json:
        print(json.dumps({"issues": [i.to_dict() for i in issues], "report": report},
                         indent=2, sort_keys=True))
        return 0

    if args.report:
        _print_report(report)
        if issues:
            print(f"  ({len(issues)} blocker(s) — see `python3 {Path(__file__).name}`)")
        return 0

    if not issues:
        n_complete = sum(1 for info in report.values() if not info["failing"])
        n_waived = sum(
            1 for info in report.values()
            if info["failing"] and info["waiver"]
        )
        n_total = len(report)
        print(
            f"OK: Rule #17 robustness — {n_complete}/{n_total} controllers "
            f"enforce all 5 Jackson §VII thresholds; {n_waived} waived "
            f"({WAIVER_KIND})."
        )
        return 0

    print(
        f"FAIL: Rule #17 (J-R7.10.1) robustness — {len(issues)} controller(s) "
        f"without a threshold-asserting test and without a documented waiver."
    )
    print()
    for issue in issues:
        print(f"  [{issue.kind}] {issue.controller}")
        for line in issue.detail.splitlines():
            print(f"    {line}")
    print()
    return 1


if __name__ == "__main__":
    sys.exit(main())
