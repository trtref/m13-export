#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""J-R7.10.1 — Rule #17 Acceptance-Metric Completeness CI gate.

Closes the F13 fault class: a controller release accepted by `RunResponse.
acceptance` that ships with a missing canonical metric — the Pydantic schema
enforces the 8 required fields at the wire (Rule #13), but no gate enforces
that EVERY supported controller in `_ATTITUDE_CONTROLLERS |
_ANGULAR_ACCEL_CONTROLLERS | {"three-loop"}` actually has a wire-level test
proving the 8 metrics are populated. Without this gate a controller can be
added to the acceptance pipeline (acceptance.py) and ship without a
threshold-asserting acceptance test, satisfying Rule #14 (schema parity)
while silently violating Rule #17 (completeness).

This gate enforces, for every controller in the acceptance scope
(`acceptance.py::_ATTITUDE_CONTROLLERS | _ANGULAR_ACCEL_CONTROLLERS |
{"three-loop"}`), one of:

  (a) a wire-level test in `py_glue/tests/` that:
        * posts `control_backend="<controller>"` to `/api/runs`
        * asserts `acceptance is not None` for that response
        * mentions ALL 8 canonical metric names in assertion context
        * the `acceptance.py` module IMPORTS and recognises the
          controller (so the report path actually runs)
  (b) an `acceptance_coverage_pending` entry in `MOCK_DEBT.yaml`
      naming the controller + a `remove_by_session` field.

Rule #15 single-source-of-truth: the controller list is parsed AT GATE
TIME from `acceptance.py` AST (frozenset literals + `"three-loop"` branch),
so adding a controller to the runtime automatically widens this gate's
scope without a separate registry. Companion of `tools/check_robustness_
margins.py` (J-R7.10.1) — same exit-code contract, same waiver pattern,
distinct invariant.

The 8 canonical metrics MUST exactly match the `AcceptanceReport`
field set in `py_glue/m13_py/server/acceptance.py` — the gate parses
that AST too (no hand-coded list) and fails if a metric is renamed
without updating the wire tests.

Exit codes:

    0   every controller in scope has a complete acceptance test (or
        a documented `acceptance_coverage_pending` waiver).
    1   one or more controllers have no acceptance test / a partial
        test / a missing waiver.
    2   usage error (bad CLI / missing source files).

Usage:

    python3 tools/check_acceptance_completeness.py            # check default scope
    python3 tools/check_acceptance_completeness.py --report   # list status per controller
    python3 tools/check_acceptance_completeness.py --json     # machine-readable

@req SR-DSN-RULE17-COMPLETENESS-GATE-001 Rule #17 completeness CI gate.
"""
from __future__ import annotations

import argparse
import ast
import dataclasses
import json
import re
import sys
from pathlib import Path
from typing import Iterable


try:
    from tools.mock_debt_registry import load_mock_debt
except ModuleNotFoundError:  # direct ``python tools/...`` execution
    from mock_debt_registry import load_mock_debt


REPO_ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE_PY = REPO_ROOT / "py_glue" / "m13_py" / "server" / "acceptance.py"
MOCK_DEBT_YAML = REPO_ROOT / "docs" / "system" / "MOCK_DEBT.yaml"
TEST_DIR = REPO_ROOT / "py_glue" / "tests"

# The acceptance-coverage waiver kind in MOCK_DEBT.yaml. The gate accepts
# an entry of this kind for a controller with no acceptance test, provided
# the entry names the controller + carries `remove_by_session`.
WAIVER_KIND = "acceptance_coverage_pending"

# The three-loop controller is the only one that the acceptance module
# handles as a special case (the analytic Jackson §VII path) — every other
# closed-loop controller is in the frozenset constants. We seed the scope
# with three-loop so the gate is correct even if a future refactor moves
# it into one of the frozensets.
THREE_LOOP_NAME = "three-loop"


@dataclasses.dataclass
class Issue:
    controller: str
    kind: str
    detail: str

    def to_dict(self) -> dict[str, str]:
        return dataclasses.asdict(self)


# ---------------------------------------------------------------------------
# Source-of-truth parsing (Rule #15 — single SoT, no duplication)
# ---------------------------------------------------------------------------
def _parse_acceptance_controller_scope() -> set[str]:
    """Return the set of controllers in the Rule #17 acceptance scope by
    parsing `acceptance.py` AST: the two frozenset literals + the explicit
    "three-loop" branch. Raises if the AST cannot be parsed (Rule #13).
    """
    src = ACCEPTANCE_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    out: set[str] = {THREE_LOOP_NAME}
    for node in ast.walk(tree):
        # Match `_ATTITUDE_CONTROLLERS = frozenset({"a", "b", ...})` etc.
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


def _parse_canonical_metric_names() -> list[str]:
    """Return the canonical metric field names by parsing the AcceptanceReport
    Pydantic class in `acceptance.py` (Rule #15 — single SoT). Excludes the
    discriminator `command_kind`.
    """
    src = ACCEPTANCE_PY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    metrics: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "AcceptanceReport":
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    name = stmt.target.id
                    if name == "command_kind":
                        continue
                    metrics.append(name)
            break
    if not metrics:
        raise RuntimeError("could not parse AcceptanceReport fields from acceptance.py")
    return metrics


# ---------------------------------------------------------------------------
# Waivers from MOCK_DEBT
# ---------------------------------------------------------------------------
def _load_waivers() -> dict[str, dict]:
    """Return {controller_name: entry_dict} for every `acceptance_coverage_pending`
    entry in MOCK_DEBT.yaml. The `controller:` field names the controller; the
    entry must carry `remove_by_session`.
    """
    raw = load_mock_debt(MOCK_DEBT_YAML, include_archive=True)
    out: dict[str, dict] = {}
    entries = raw.get("entries") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("kind") != WAIVER_KIND:
            continue
        ctrl = entry.get("controller")
        if isinstance(ctrl, str):
            out[ctrl] = entry
    return out


# ---------------------------------------------------------------------------
# Test discovery (AST FUNCTION-scoped — Rule #15)
# ---------------------------------------------------------------------------
# Detection is FUNCTION-scoped: an assertion in a sibling test does NOT
# count for this controller. Without this, a test asserting thresholds for
# `three-loop` would make `pid-cascade` (in the same file) appear "complete"
# even when its dedicated test explicitly does NOT assert the thresholds
# (per `test_attitude_controller_populates_acceptance`: "Gate PASS/FAIL is
# NOT asserted — a poorly-tuned default may honestly fail").
_CONTROL_BACKEND_RE = re.compile(
    # Match BOTH `control_backend="lqr"` (kwarg) AND
    # `"control_backend": "lqr"` (JSON dict literal). The real tests use
    # the kwarg form via `_payload(**overrides)`, but a dict literal is
    # equally valid and the gate must catch it (Rule #15 — the regex
    # contract is "the test posts the controller", not "the test calls
    # _payload").
    r'''["']?control_backend["']?\s*[=:]\s*["']([a-z0-9_\-]+)["']'''
)


def _function_source(func: ast.FunctionDef | ast.AsyncFunctionDef, file_src: str) -> str:
    """Return the raw source text of one test function (lineno-bounded)."""
    lines = file_src.splitlines()
    start = func.lineno - 1
    # `end_lineno` is set on all Python ≥ 3.8 AST nodes.
    end = (func.end_lineno or func.lineno)
    return "\n".join(lines[start:end])


def _iter_test_functions(tree: ast.Module) -> Iterable[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Yield every `test_*` function (module-level OR inside a test class)."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            yield node
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) and sub.name.startswith("test_"):
                    yield sub


def _collect_module_string_constants(tree: ast.Module) -> dict[str, set[str]]:
    """Return module-level NAME → set-of-string-literals for any tuple/list/
    set/dict-keys assignment whose elements are all string constants.

    The canonical pattern this captures is the `_CANONICAL` tuple in
    `test_run_endpoint_acceptance.py` that lists the 8 metric names so the
    test can `for k in _CANONICAL: assert k in acc`. Without this expansion
    the gate would falsely conclude that a function "mentions" only the
    metrics that are also asserted by NUMERIC threshold further down.
    """
    out: dict[str, set[str]] = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if len(node.targets) != 1:
            continue
        tgt = node.targets[0]
        if not isinstance(tgt, ast.Name):
            continue
        value = node.value
        strings: set[str] = set()
        if isinstance(value, (ast.Tuple, ast.List, ast.Set)):
            for elt in value.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    strings.add(elt.value)
        elif isinstance(value, ast.Dict):
            for key in value.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    strings.add(key.value)
        if strings:
            out[tgt.id] = strings
    return out


def _referenced_names(func: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Return every `Name` identifier the function references in its body."""
    out: set[str] = set()
    for node in ast.walk(func):
        if isinstance(node, ast.Name):
            out.add(node.id)
    return out


def _effective_mention_set(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
    func_src: str,
    module_consts: dict[str, set[str]],
) -> set[str]:
    """Compute the effective set of strings a function 'mentions', expanding
    references to module-level string-tuple constants. This is the closure
    of (raw substrings in func_src) ∪ (strings in any module-level constant
    the function references by Name).
    """
    mentioned: set[str] = set()
    # Direct substring presence in the function source.
    for const_strings in module_consts.values():
        for s in const_strings:
            if s in func_src:
                mentioned.add(s)
    # Indirect via referenced module-level constants.
    refs = _referenced_names(func)
    for name in refs & module_consts.keys():
        mentioned.update(module_consts[name])
    # The above only covers strings that ALSO appear in some const; a metric
    # name typed literally in an assertion would already be in func_src and
    # captured at the call site. Final union with direct substring scan:
    return mentioned


def _find_acceptance_tests_for(controller: str, metrics: Iterable[str]) -> dict[str, list[str]]:
    """Function-scoped classification for `controller`. Returns 4 buckets of
    "<file>::<func>" labels. A function is `complete` iff it posts the
    controller AND asserts acceptance is not None AND its EFFECTIVE mention
    set covers every canonical metric (direct substring OR via a referenced
    module-level string-tuple constant). All three conditions in the SAME
    function body.
    """
    metrics_list = list(metrics)
    metrics_set = set(metrics_list)
    buckets: dict[str, list[str]] = {
        "posts_controller": [],
        "asserts_acceptance_not_none": [],
        "mentions_all_metrics": [],
        "complete": [],
    }
    for test_path in sorted(TEST_DIR.glob("test_*.py")):
        try:
            file_src = test_path.read_text(encoding="utf-8", errors="ignore")
            tree = ast.parse(file_src, filename=str(test_path))
        except SyntaxError:
            continue
        rel = str(test_path.relative_to(REPO_ROOT))
        module_consts = _collect_module_string_constants(tree)
        for func in _iter_test_functions(tree):
            func_src = _function_source(func, file_src)
            label = f"{rel}::{func.name}"
            # I1 — posts the controller (in THIS function)?
            posts = any(m.group(1) == controller for m in _CONTROL_BACKEND_RE.finditer(func_src))
            if not posts:
                continue
            buckets["posts_controller"].append(label)
            # I2 — asserts acceptance not None (in THIS function)?
            asserts_not_none = (
                "acceptance is not None" in func_src
                or "assert acc is not None" in func_src
                or "assert acceptance is not None" in func_src
                or "assert acc[" in func_src
            )
            if asserts_not_none:
                buckets["asserts_acceptance_not_none"].append(label)
            # I3 — effective mention set covers all canonical metrics?
            mentioned = {m for m in metrics_set if m in func_src}
            mentioned |= _effective_mention_set(func, func_src, module_consts)
            mentions_all = metrics_set.issubset(mentioned)
            if mentions_all:
                buckets["mentions_all_metrics"].append(label)
            if asserts_not_none and mentions_all:
                buckets["complete"].append(label)
    return buckets


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------
def audit() -> tuple[list[Issue], dict[str, dict]]:
    """Run the gate. Returns (issues, per-controller-report)."""
    controllers = _parse_acceptance_controller_scope()
    metrics = _parse_canonical_metric_names()
    waivers = _load_waivers()

    issues: list[Issue] = []
    report: dict[str, dict] = {}

    for controller in sorted(controllers):
        buckets = _find_acceptance_tests_for(controller, metrics)
        waiver = waivers.get(controller)
        complete_funcs = list(buckets["complete"])
        report[controller] = {
            "complete_tests": complete_funcs,
            "posts_controller_only": [
                label for label in buckets["posts_controller"]
                if label not in buckets["complete"]
            ],
            "waiver": {
                "remove_by_session": waiver.get("remove_by_session") if waiver else None,
                "reason": waiver.get("reason") if waiver else None,
            } if waiver else None,
        }

        if complete_funcs:
            # Coverage satisfied — even if a waiver exists alongside, the
            # test takes precedence (and the waiver should be retired).
            continue

        if waiver:
            # Waiver MUST carry remove_by_session; otherwise it's debt drift.
            if not waiver.get("remove_by_session"):
                issues.append(
                    Issue(
                        controller=controller,
                        kind="waiver_missing_remove_by_session",
                        detail=(
                            f"MOCK_DEBT::{WAIVER_KIND} for controller "
                            f"{controller!r} has no `remove_by_session` field "
                            f"— Rule #11 closure discipline."
                        ),
                    )
                )
            continue

        # No complete test + no waiver = blocker.
        if buckets["posts_controller"]:
            # At least one test posts this controller but doesn't cover the
            # full 8-metric assertion contract IN THE SAME FUNCTION.
            incomplete = list(buckets["posts_controller"])
            issues.append(
                Issue(
                    controller=controller,
                    kind="acceptance_test_incomplete",
                    detail=(
                        f"controller {controller!r} has test function(s) "
                        f"{incomplete!r} but none asserts `acceptance is not None` "
                        f"AND mentions all 8 canonical metrics {metrics!r} in the "
                        f"SAME function body. Either complete the test or waive in "
                        f"MOCK_DEBT::{WAIVER_KIND}."
                    ),
                )
            )
        else:
            issues.append(
                Issue(
                    controller=controller,
                    kind="acceptance_test_missing",
                    detail=(
                        f"controller {controller!r} has no wire-level test "
                        f"function that posts `control_backend=\"{controller}\"` "
                        f"and asserts the 8 acceptance metrics. Add a test in "
                        f"py_glue/tests/test_run_endpoint_acceptance.py (canonical "
                        f"pattern: `test_three_loop_run_populates_acceptance`), or "
                        f"add a MOCK_DEBT::{WAIVER_KIND} entry naming "
                        f"`{controller}` + `remove_by_session`."
                    ),
                )
            )

    return issues, report


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
def _print_report(report: dict[str, dict]) -> None:
    print()
    print("Rule #17 Acceptance-Metric Completeness — coverage report")
    print(f"  scope:    {ACCEPTANCE_PY.relative_to(REPO_ROOT)}")
    print(f"  tests:    {TEST_DIR.relative_to(REPO_ROOT)}")
    print(f"  waivers:  {MOCK_DEBT_YAML.relative_to(REPO_ROOT)}::{WAIVER_KIND}")
    print()
    print(f"  {'controller':<28}  {'status':<16}  details")
    print(f"  {'-'*28}  {'-'*16}  -------")
    for ctrl in sorted(report):
        info = report[ctrl]
        if info["complete_tests"]:
            status = "complete"
            detail = info["complete_tests"][0]
        elif info["waiver"]:
            status = "waived"
            detail = (
                f"remove_by_session={info['waiver']['remove_by_session']!r}"
            )
        elif info["posts_controller_only"]:
            status = "incomplete"
            detail = info["posts_controller_only"][0] + " (no 8-metric assertion)"
        else:
            status = "missing"
            detail = "(no test, no waiver)"
        print(f"  {ctrl:<28}  {status:<16}  {detail}")
    print()


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Rule #17 Acceptance-Metric Completeness gate — every controller in "
            "the acceptance scope must have a wire-level test that proves the 8 "
            "canonical metrics reach the operator (or a documented "
            "acceptance_coverage_pending waiver)."
        )
    )
    parser.add_argument(
        "--report",
        action="store_true",
        help="Print the per-controller coverage report (audit mode, exit 0).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit the audit as machine-readable JSON (exit 0 on any input).",
    )
    args = parser.parse_args()

    issues, report = audit()

    if args.json:
        print(
            json.dumps(
                {
                    "issues": [issue.to_dict() for issue in issues],
                    "report": report,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    if args.report:
        _print_report(report)
        if issues:
            print(f"  ({len(issues)} blocker(s) — see `python3 {Path(__file__).name}`)")
        return 0

    if not issues:
        n_complete = sum(1 for info in report.values() if info["complete_tests"])
        n_waived = sum(
            1 for info in report.values()
            if not info["complete_tests"] and info["waiver"]
        )
        n_total = len(report)
        print(
            f"OK: Rule #17 completeness — {n_complete}/{n_total} controllers have "
            f"a complete acceptance test; {n_waived} waived ({WAIVER_KIND})."
        )
        return 0

    print(
        f"FAIL: Rule #17 (J-R7.10.1) — {len(issues)} controller(s) without a "
        f"complete acceptance test and without a documented waiver."
    )
    print(
        "      Either add the wire-level test (canonical pattern: "
        "`py_glue/tests/test_run_endpoint_acceptance.py::test_three_loop_run_"
        "populates_acceptance`), or add a MOCK_DEBT entry of kind "
        f"`{WAIVER_KIND}` + `remove_by_session`."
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
