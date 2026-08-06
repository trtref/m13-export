# SPDX-License-Identifier: Apache-2.0
"""J-R7.10.1 — Rule #17 contract tests for `tools/check_robustness_margins.py`.

Sibling of `test_check_acceptance_completeness.py`. Pins:
  * AST function-scoping (Rule #15) on threshold-assertion detection.
  * Strictness-vs-direction: a tighter bound passes, a looser one fails.
  * Waiver acceptance requires BOTH `reason` AND `remove_by_session`.
  * Live registry regression guard — the J-R7.10.1 baseline (6
    `robustness_waiver` entries) is accepted.

@req SR-DSN-RULE17-MARGINS-GATE-001 Rule #17 / J-R7.10.1
@req Rule #11 (Session Closure — closed gaps don't regress)
"""
from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Any

import yaml


_REPO_ROOT = Path(__file__).resolve().parents[2]
_TOOLS = _REPO_ROOT / "tools"


def _load_tool(name: str):
    path = _TOOLS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"_test_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    # Register BEFORE exec so `@dataclass` (which inspects sys.modules in
    # _is_type) can resolve the module — same workaround as the
    # completeness sibling test.
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


gate = _load_tool("check_robustness_margins")

_LIVE_ACCEPTANCE_PY = gate.ACCEPTANCE_PY
_LIVE_MOCK_DEBT_YAML = gate.MOCK_DEBT_YAML
_LIVE_TEST_DIR = gate.TEST_DIR
_LIVE_REPO_ROOT = gate.REPO_ROOT


def _restore_gate_to_live() -> None:
    gate.ACCEPTANCE_PY = _LIVE_ACCEPTANCE_PY
    gate.MOCK_DEBT_YAML = _LIVE_MOCK_DEBT_YAML
    gate.TEST_DIR = _LIVE_TEST_DIR
    gate.REPO_ROOT = _LIVE_REPO_ROOT


# Materialisation helpers — copy of the completeness helpers but pointing
# at the robustness gate's module globals.
def _materialise_acceptance_py(tmp_path: Path, controllers: dict[str, set[str]] | None = None) -> Path:
    if controllers is None:
        controllers = {
            "_ATTITUDE_CONTROLLERS": {"lqr"},
            "_ANGULAR_ACCEL_CONTROLLERS": set(),
        }
    acceptance = tmp_path / "py_glue" / "m13_py" / "server" / "acceptance.py"
    acceptance.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for name, names_set in controllers.items():
        elems = ", ".join(f'"{x}"' for x in sorted(names_set)) or '"unused-sentinel"'
        lines.append(f"{name} = frozenset({{{elems}}})")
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
    gate.REPO_ROOT = tmp_path


# ---------------------------------------------------------------------------
# 1. Function-scoping (Rule #15)
# ---------------------------------------------------------------------------
def test_function_scoping_rejects_sibling_thresholds(tmp_path: Path) -> None:
    """A `pid-cascade` test that doesn't assert thresholds is FAIL, even if a
    sibling three-loop test in the same file asserts all 5.
    """
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"pid-cascade"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [])
    _materialise_test_dir(tmp_path, {
        "test_x.py": (
            "def test_three_loop(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'three-loop'})\n"
            "    acc = r.json()['acceptance']\n"
            "    assert acc['gain_margin_db'] >= 8.0\n"
            "    assert acc['phase_margin_deg'] >= 45.0\n"
            "    assert acc['overshoot_pct'] <= 20.0\n"
            "    assert acc['steady_state_error_pct'] <= 2.0\n"
            "    assert acc['cross_coupling_pct'] <= 5.0\n"
            "\n"
            "def test_pid_cascade(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'pid-cascade'})\n"
            "    acc = r.json()['acceptance']\n"
            "    assert acc is not None\n"
        ),
    })
    _point_gate_at(tmp_path)
    issues, report = gate.audit()
    assert "pid-cascade" in [i.controller for i in issues]
    assert all(not v for v in report["pid-cascade"]["passed"].values()), \
        "function-scoping must isolate pid-cascade from three-loop's thresholds"


# ---------------------------------------------------------------------------
# 2. Strictness: tighter bound passes, looser fails
# ---------------------------------------------------------------------------
def test_tighter_bound_passes(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"strict-ctrl"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [])
    _materialise_test_dir(tmp_path, {
        "test_x.py": (
            "def test_strict(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'strict-ctrl'})\n"
            "    acc = r.json()['acceptance']\n"
            # Each assertion is TIGHTER than the Jackson §VII gate.
            "    assert acc['gain_margin_db'] >= 9.0\n"
            "    assert acc['phase_margin_deg'] >= 40.0\n"
            "    assert acc['overshoot_pct'] <= 25.0\n"
            "    assert acc['steady_state_error_pct'] <= 3.0\n"
            "    assert acc['cross_coupling_pct'] <= 8.0\n"
        ),
    })
    _point_gate_at(tmp_path)
    issues, report = gate.audit()
    assert not any(i.controller == "strict-ctrl" for i in issues)
    assert all(report["strict-ctrl"]["passed"].values())


def test_looser_bound_fails(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"loose-ctrl"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [])
    _materialise_test_dir(tmp_path, {
        "test_x.py": (
            "def test_loose(client):\n"
            "    r = client.post('/api/runs', json={'control_backend': 'loose-ctrl'})\n"
            "    acc = r.json()['acceptance']\n"
            # GM ≥ 4.0 is LOOSER than ≥ 6.0 — must fail.
            "    assert acc['gain_margin_db'] >= 4.0\n"
            "    assert acc['phase_margin_deg'] >= 30.0\n"
            "    assert acc['overshoot_pct'] <= 30.0\n"
            "    assert acc['steady_state_error_pct'] <= 5.0\n"
            "    assert acc['cross_coupling_pct'] <= 10.0\n"
        ),
    })
    _point_gate_at(tmp_path)
    issues, report = gate.audit()
    fail_kinds = [i.kind for i in issues if i.controller == "loose-ctrl"]
    assert "robustness_threshold_unenforced" in fail_kinds
    # Only GM should be failing (the others meet the threshold exactly).
    assert report["loose-ctrl"]["failing"] == ["gain_margin_db"]


# ---------------------------------------------------------------------------
# 3. Waiver requirements (Rule #11 + reason)
# ---------------------------------------------------------------------------
def test_waiver_without_reason_or_session_fails(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"orphan-ctrl"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [
        {
            "id": "robustness-waiver-orphan",
            "kind": "robustness_waiver",
            "controller": "orphan-ctrl",
            # Missing both `reason` and `remove_by_session`.
        }
    ])
    _materialise_test_dir(tmp_path, {})
    _point_gate_at(tmp_path)
    issues, _ = gate.audit()
    kinds = [i.kind for i in issues if i.controller == "orphan-ctrl"]
    assert "waiver_missing_remove_by_session" in kinds
    assert "waiver_missing_reason" in kinds


def test_complete_waiver_passes(tmp_path: Path) -> None:
    _materialise_acceptance_py(
        tmp_path,
        controllers={"_ATTITUDE_CONTROLLERS": {"orphan-ctrl"}, "_ANGULAR_ACCEL_CONTROLLERS": set()},
    )
    _materialise_mock_debt(tmp_path, [
        {
            "id": "robustness-waiver-orphan",
            "kind": "robustness_waiver",
            "controller": "orphan-ctrl",
            "reason": "Default config not tuned against canonical plant yet.",
            "remove_by_session": "J-R7.10.2-ORPHAN",
        }
    ])
    _materialise_test_dir(tmp_path, {})
    _point_gate_at(tmp_path)
    issues, _ = gate.audit()
    assert not any(i.controller == "orphan-ctrl" for i in issues)


# ---------------------------------------------------------------------------
# 4. Live registry regression guard — J-R7.10.1 baseline accepted
# ---------------------------------------------------------------------------
def test_live_gate_passes_with_baseline_debt() -> None:
    _restore_gate_to_live()
    issues, report = gate.audit()
    assert not issues, (
        f"J-R7.10.1 robustness baseline must pass — got {len(issues)} issue(s):\n"
        + "\n".join(f"  [{i.kind}] {i.controller}: {i.detail}" for i in issues)
    )
    # Three-loop must be the one controller with all 5 thresholds enforced.
    assert all(report["three-loop"]["passed"].values())


# ---------------------------------------------------------------------------
# 5. Jackson §VII threshold values are the published industry gates
# ---------------------------------------------------------------------------
def test_jackson_thresholds_match_industry_baseline() -> None:
    """Lock the threshold values themselves — drifting any of these silently
    weakens the certification gate."""
    expected = {
        ("gain_margin_db",         ">=", 6.0,   "ge"),
        ("phase_margin_deg",       ">=", 30.0,  "ge"),
        ("overshoot_pct",          "<=", 30.0,  "le"),
        ("steady_state_error_pct", "<=", 5.0,   "le"),
        ("cross_coupling_pct",     "<=", 10.0,  "le"),
    }
    assert set(gate.JACKSON_THRESHOLDS) == expected
