"""Rule #18 gate contract — tools/check_algorithm_applicability.py.

Locks: (a) the live tree passes (all controller/guidance/estimator .deps.yaml
declare valid classifications); (b) the gate flags a missing field; (c) the gate
flags an out-of-set value. Mirrors the other gate-tool unit tests.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_GATE = _ROOT / "tools" / "check_algorithm_applicability.py"

pytestmark = pytest.mark.skipif(
    not _GATE.is_file(), reason="Rule #18 gate tool not present")

_spec = importlib.util.spec_from_file_location("check_algo_applicability", _GATE)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)  # type: ignore[union-attr]


def test_live_tree_passes():
    errs, checked = _mod.scan(_ROOT)
    assert errs == [], f"Rule #18 applicability violations: {errs}"
    assert checked >= 25, f"expected ≥25 in-scope algorithms, got {checked}"


def test_missing_classification_flagged():
    errs = _mod._check_list(
        None, _mod.VALID_CLASSIFICATIONS, "applicable_classifications", "x")
    assert errs and "missing" in errs[0]


def test_invalid_classification_flagged():
    errs = _mod._check_list(
        ["bogus"], _mod.VALID_CLASSIFICATIONS,
        "applicable_classifications", "x")
    assert errs and "invalid" in errs[0]


def test_empty_list_flagged():
    errs = _mod._check_list(
        [], _mod.VALID_CLASSIFICATIONS, "applicable_classifications", "x")
    assert errs and "non-empty" in errs[0]


def test_lqr_is_marginal_unstable_only():
    """The Rule #18 baseline: LQR is not for stable airframes (over-engineered)."""
    import yaml
    data = yaml.safe_load(
        (_ROOT / "core_cpp/src/gnc/lqr_controller.deps.yaml").read_text())
    assert data["applicable_classifications"] == ["marginal", "unstable"]


def test_pid_base_not_unstable_via_three_loop():
    """Three-loop autopilot must exclude `unstable` (limited gain margin)."""
    import yaml
    data = yaml.safe_load(
        (_ROOT / "core_cpp/src/gnc/three_loop_autopilot.deps.yaml").read_text())
    assert "unstable" not in data["applicable_classifications"]
