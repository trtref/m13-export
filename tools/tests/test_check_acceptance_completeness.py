# SPDX-License-Identifier: Apache-2.0
"""J-R7.10.1 — Rule #17 contract tests for `tools/check_acceptance_completeness.py`.

Pins:
  * AST function-scoping: an assertion in a sibling test does NOT count
    for this controller (Rule #15 — without this, a test asserting `acc
    is not None` for three-loop would falsely credit pid-cascade in the
    same file).
  * Module-level string-tuple constants are inlined when computing the
    "mentions all 8 metrics" predicate (the canonical `_CANONICAL` tuple
    in `test_run_endpoint_acceptance.py`).
  * Waiver acceptance requires `remove_by_session` (Rule #11 closure
    discipline).
  * Live-file regression guard: the 5 baseline pending entries are present
    in the real `MOCK_DEBT.yaml` and the gate accepts them (exit 0).
  * Metric scope parity with the `AcceptanceReport` Pydantic class — the
    gate computes the 8 metric names from the source, so renaming a field
    in `acceptance.py` is automatically picked up.

@req SR-DSN-RULE17-COMPLETENESS-GATE-001 Rule #17 / J-R7.10.1
@req Rule #11 (Session Closure — closed gaps don't regress)
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml


_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    # Register BEFORE exec so `@dataclass` (which inspects sys.modules in
    # _is_type) can resolve the module — otherwise importlib raises
    # AttributeError on `sys.modules.get(cls.__module__).__dict__`.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_acceptance_completeness")

# Snapshot the live module globals so the live-registry regression guard
# (test #5/#6/#7 below) can restore them after a tmp-path test mutated them
# in place. `importlib.reload` doesn't work cleanly with `spec_from_file_
# location`-loaded modules, so we restore by direct assignment instead.
_LIVE_ACCEPTANCE_PY = gate.ACCEPTANCE_PY
_LIVE_MOCK_DEBT_YAML = gate.MOCK_DEBT_YAML
_LIVE_TEST_DIR = gate.TEST_DIR
_LIVE_REPO_ROOT = gate.REPO_ROOT


def _restore_gate_to_live() -> None:
    gate.ACCEPTANCE_PY = _LIVE_ACCEPTANCE_PY
    gate.MOCK_DEBT_YAML = _LIVE_MOCK_DEBT_YAML
    gate.TEST_DIR = _LIVE_TEST_DIR
    gate.REPO_ROOT = _LIVE_REPO_ROOT


# ---------------------------------------------------------------------------
# Helpers — make the gate point at fixture files
# ---------------------------------------------------------------------------
def _materialise_acceptance_py(tmp_path: Path, controllers: dict[str, set[str]] | None = None) -> Path:
    """Materialise a fake `acceptance.py` with given controller scope.

    `controllers` maps a frozenset name → set of controller strings, e.g.
    ``{"_ATTITUDE_CONTROLLERS": {"lqr"}, "_ANGULAR_ACCEL_CONTROLLERS": set()}``.
    Three-loop is always added to scope by the gate (it's the special case).
    """
    if controllers is None:
        controllers = {
            "_ATTITUDE_CONTROLLERS": {"lqr"},
            "_ANGULAR_ACCEL_CONTROLLERS": set(),
        }
    acceptance = tmp_path / "py_glue" / "m13_py" / "server" / "acceptance.py"
    acceptance.parent.mkdir(parents=True, exist_ok=True)
    lines = ["from pydantic import BaseModel, Field"]
    for name, names_set in controllers.items():
        elems = ", ".join(f'"{x}"' for x in sorted(names_set)) or '"unused-sentinel"'
        # Use a set literal — the gate accepts Set/List/Tuple inside frozenset().
        lines.append(f"{name} = frozenset({{{elems}}})")
    # Minimal AcceptanceReport with 8 canonical fields (gate parses fields).
    lines += [
        "class AcceptanceReport(BaseModel):",
        '    command_kind: str = Field(...)',
        '    rise_time_s: float = Field(...)',
        '    settling_time_s: float = Field(...)',
        '    overshoot_pct: float = Field(...)',
        '    steady_state_error_pct: float = Field(...)',
        '    cross_coupling_pct: float = Field(...)',
        '    gain_margin_db: float = Field(...)',
        '    phase_margin_deg: float = Field(...)',
        '    command_to_motion_lag_ms: float = Field(...)',
    ]
    acceptance.write_text("\n".join(lines), encoding="utf-8")
    return acceptance


def _materialise_mock_debt(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    mock = tmp_path / "docs" / "system" / "MOCK_DEBT.yaml"
    mock.parent.mkdir(parents=True, exist_ok=True)
    mock.write_text(yaml.safe_dump({"entries": entries}), encoding="utf-8")
    return mock


def _materialise_test_dir(tmp_path: Path, files: dict[str, str]) -> Path:
    test_dir = tmp_path / "py_glue" / "tests"
    test_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        (test_dir / name).write_text(content, encoding="utf-8")
    return test_dir


def _point_gate_at(tmp_path: Path) -> None:
    gate.ACCEPTANCE_PY = tmp_path / "py_glue" / "m13_py" / "server" / "acceptance.py"
    gate.MOCK_DEBT_YAML = tmp_path / "docs" / "system" / "MOCK_DEBT.yaml"
    gate.TEST_DIR = tmp_path / "py_glue" / "tests"
    # REPO_ROOT is used by `_audit_controller`'s `test_path.relative_to`,
    # so it must agree with TEST_DIR's parent — point it at tmp_path.
    gate.REPO_ROOT = tmp_path


# ---------------------------------------------------------------------------
# 1. Function-scoped detection (Rule #15) — sibling test does NOT credit
# ---------------------------------------------------------------------------
def test_function_scoping_rejects_sibling_assertion(tmp_path: Path) -> None:
    """A `pid-cascade` test that does NOT assert the 8 metrics is incomplete,
    even if a sibling `three-loop` test in the SAME file does.
    """
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"pid-cascade"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [])
    _materialise_test_dir(tmp_path, {
        "test_run_endpoint_acceptance.py": (
            "_CANONICAL = ('rise_time_s', 'settling_time_s', 'overshoot_pct',\n"
            "              'steady_state_error_pct', 'cross_coupling_pct',\n"
            "              'gain_margin_db', 'phase_margin_deg', 'command_to_motion_lag_ms')\n"
            "\n"
            "def test_three_loop_complete(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'three-loop'})\n"
            "    acc = r.json()['acceptance']\n"
            "    assert acc is not None\n"
            "    for k in _CANONICAL:\n"
            "        assert k in acc\n"
            "\n"
            "def test_pid_cascade_partial(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'pid-cascade'})\n"
            "    acc = r.json()['acceptance']\n"
            "    assert acc is not None\n"
            "    assert acc['command_kind'] == 'attitude'\n"
        ),
    })
    _point_gate_at(tmp_path)
    issues, report = gate.audit()
    # pid-cascade has a test that POSTS it + asserts acc is not None — but
    # does NOT mention the 8 canonical metrics in THIS function.
    assert "pid-cascade" in [i.controller for i in issues], \
        "function-scoping must reject sibling-only assertion (Rule #15)"
    assert report["pid-cascade"]["complete_tests"] == []
    assert any(
        "test_pid_cascade_partial" in label
        for label in report["pid-cascade"]["posts_controller_only"]
    )


# ---------------------------------------------------------------------------
# 2. Module-level constant inlining
# ---------------------------------------------------------------------------
def test_canonical_tuple_constant_is_inlined(tmp_path: Path) -> None:
    """A function that iterates `_CANONICAL` (instead of typing all 8 metric
    names) still counts as mentioning all 8 metrics.
    """
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"three-loop-fake"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [])
    _materialise_test_dir(tmp_path, {
        "test_x.py": (
            "_CANONICAL = ('rise_time_s', 'settling_time_s', 'overshoot_pct',\n"
            "              'steady_state_error_pct', 'cross_coupling_pct',\n"
            "              'gain_margin_db', 'phase_margin_deg', 'command_to_motion_lag_ms')\n"
            "\n"
            "def test_three_loop_fake(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'three-loop-fake'})\n"
            "    acc = r.json()['acceptance']\n"
            "    assert acc is not None\n"
            "    for k in _CANONICAL:\n"
            "        assert k in acc\n"
        ),
    })
    _point_gate_at(tmp_path)
    issues, report = gate.audit()
    # three-loop-fake must be complete via const expansion (the function
    # body itself does not type all 8 names).
    assert report["three-loop-fake"]["complete_tests"], \
        f"const inlining failed: {report['three-loop-fake']}"
    assert "three-loop-fake" not in [i.controller for i in issues]


# ---------------------------------------------------------------------------
# 3. Waiver acceptance — must carry remove_by_session
# ---------------------------------------------------------------------------
def test_waiver_without_remove_by_session_fails(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"orphan-controller"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [
        {
            "id": "acceptance-coverage-pending-orphan",
            "kind": "acceptance_coverage_pending",
            "controller": "orphan-controller",
            "reason": "no test yet",
            # Missing remove_by_session — must fail.
        }
    ])
    _materialise_test_dir(tmp_path, {})
    _point_gate_at(tmp_path)
    issues, _ = gate.audit()
    kinds = [i.kind for i in issues if i.controller == "orphan-controller"]
    assert "waiver_missing_remove_by_session" in kinds


def test_waiver_with_remove_by_session_passes(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"orphan-controller"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [
        {
            "id": "acceptance-coverage-pending-orphan",
            "kind": "acceptance_coverage_pending",
            "controller": "orphan-controller",
            "reason": "no test yet",
            "remove_by_session": "J-R7.10.2-ORPHAN",
        }
    ])
    _materialise_test_dir(tmp_path, {})
    _point_gate_at(tmp_path)
    issues, _ = gate.audit()
    assert not any(i.controller == "orphan-controller" for i in issues)


# ---------------------------------------------------------------------------
# 4. No test, no waiver = blocker with the right error kind
# ---------------------------------------------------------------------------
def test_no_test_no_waiver_is_missing(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"naked-controller"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [])
    _materialise_test_dir(tmp_path, {})
    _point_gate_at(tmp_path)
    issues, _ = gate.audit()
    kinds = [i.kind for i in issues if i.controller == "naked-controller"]
    assert "acceptance_test_missing" in kinds


# ---------------------------------------------------------------------------
# 5. Live registry regression guard — the J-R7.10.1 baseline is accepted
# ---------------------------------------------------------------------------
def test_live_gate_passes_with_baseline_debt() -> None:
    """The real `acceptance.py` + the real `MOCK_DEBT.yaml` entries shipped
    in J-R7.10.1 (5 acceptance_coverage_pending) must satisfy the gate."""
    _restore_gate_to_live()
    issues, report = gate.audit()
    assert not issues, (
        f"J-R7.10.1 baseline must pass — got {len(issues)} issue(s):\n"
        + "\n".join(f"  [{i.kind}] {i.controller}: {i.detail}" for i in issues)
    )
    # Sanity: scope includes the 5 attitude + 1 angular-accel + three-loop.
    assert "three-loop" in report
    assert "pid-cascade" in report
    assert "lqr" in report
    assert "h-infinity" in report
    assert "sliding-mode-control" in report
    assert "linear-mpc" in report
    assert "dynamic-inversion" in report


# ---------------------------------------------------------------------------
# 6. AcceptanceReport schema parity — gate's metric list matches Pydantic
# ---------------------------------------------------------------------------
def test_canonical_metric_set_matches_pydantic_schema() -> None:
    """The gate reads canonical metrics from `acceptance.py` AST. The set
    MUST equal the AcceptanceReport field set (minus the discriminator).
    """
    _restore_gate_to_live()
    metrics = set(gate._parse_canonical_metric_names())
    from m13_py.server.acceptance import AcceptanceReport
    pydantic_fields = set(AcceptanceReport.model_fields.keys()) - {"command_kind"}
    assert metrics == pydantic_fields, (
        f"gate metric set drift: gate={sorted(metrics)} vs pydantic={sorted(pydantic_fields)}"
    )


# ---------------------------------------------------------------------------
# 7. Controller scope parity — gate matches acceptance.py runtime constants
# ---------------------------------------------------------------------------
def test_controller_scope_matches_acceptance_module() -> None:
    """The gate parses `_ATTITUDE_CONTROLLERS | _ANGULAR_ACCEL_CONTROLLERS |
    {"three-loop"}` from the AST. It MUST match what `acceptance.py` runs
    against at runtime — otherwise the gate scope drifts from the live
    `compute_acceptance_report` dispatch.
    """
    _restore_gate_to_live()
    scope = gate._parse_acceptance_controller_scope()
    from m13_py.server.acceptance import _ATTITUDE_CONTROLLERS, _ANGULAR_ACCEL_CONTROLLERS
    expected = set(_ATTITUDE_CONTROLLERS) | set(_ANGULAR_ACCEL_CONTROLLERS) | {"three-loop"}
    assert scope == expected, (
        f"gate scope drift: gate={sorted(scope)} vs acceptance.py={sorted(expected)}"
    )
