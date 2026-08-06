"""J-GS.2.8 — Per-cell tuning extension tests.

Covers the additive Phase-2 extension that adds a ``List[float]`` per-anchor
gain-schedule knob alongside the existing scalar
``gnc.gain_schedule_mach1_scale``. Three contract layers are exercised:

  1. ``tuning.TUNING_KNOBS`` carries the new ``list[float]`` entry AND keeps
     mirroring the scalar mach1 knob (backward compatibility — Rule #24).
  2. ``tuning.apply_per_cell_scale`` returns the input instance on ``None``
     (pass-through identity — Rule #20), scales each anchor's ``K`` matrix
     when given a length-matched array, and fails LOUD on length /
     non-finite errors (Rule #13).
  3. ``diagnostic._rule_gain_schedule_per_cell_effect`` reports the active /
     inactive states honestly + ranks the top-3 most-modified cells (Rule
     #38).
  4. ``retry_orchestrator.detect_per_cell_change`` returns per-cell delta
     records, an empty list when nothing moved, and a warning record on
     length mismatch.

Backward compatibility is verified BOTH by the explicit regression test in
this file AND by NOT regressing ``test_tuning_unstart.py`` /
``test_retry_orchestrator.py`` / ``test_diagnostic_*.py`` (run together in
the closure check).

@req SR-GS-TUNING-PER-CELL-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import diagnostic, retry_orchestrator, tuning  # noqa: E402
from m13_py.server.controls_design import (  # noqa: E402
    GainScheduleAnchor,
    GainScheduleData,
)


# ---------------------------------------------------------------------------
# Fixtures — a 2×2 (Mach × altitude) LQR schedule with unit K matrices so a
# per-cell scale of ``s`` produces a K whose first element is exactly ``s``.
# ---------------------------------------------------------------------------
def _unit_lqr_anchor(mach: float, altitude_m: float) -> GainScheduleAnchor:
    return GainScheduleAnchor(
        mach=mach,
        altitude_m=altitude_m,
        dynamic_pressure_pa=0.0,
        K=[[1.0] * 6 for _ in range(3)],   # 3×6 row-major (matches gain_table.hpp)
        P=None,
    )


def _failed_lqr_anchor(mach: float, altitude_m: float) -> GainScheduleAnchor:
    """Anchor whose pole placement failed — ``K is None`` + ``design_error`` set
    (Rule #38 honest design-error reporting)."""
    return GainScheduleAnchor(
        mach=mach,
        altitude_m=altitude_m,
        dynamic_pressure_pa=0.0,
        K=None,
        P=None,
        design_error="DARE solver diverged at this (Mach, alt) cell (test fixture)",
    )


def _make_schedule(
    anchors: list[GainScheduleAnchor],
    *,
    mach_count: int = 2,
    altitude_count: int = 2,
) -> GainScheduleData:
    assert len(anchors) == mach_count * altitude_count
    return GainScheduleData(
        preset_id="test",
        controller_kind="lqr",
        mach_axis=[0.5, 1.0],
        altitude_axis_m=[0.0, 5000.0],
        anchors=anchors,
        design_params={},
        mach_count=mach_count,
        altitude_count=altitude_count,
        derived_at_iso="2026-06-02T00:00:00Z",
        derived_from=[],
        success_count=sum(1 for a in anchors if a.K is not None),
        failure_count=sum(1 for a in anchors if a.K is None),
    )


def _unit_22_schedule() -> GainScheduleData:
    return _make_schedule([
        _unit_lqr_anchor(0.5, 0.0),
        _unit_lqr_anchor(0.5, 5000.0),
        _unit_lqr_anchor(1.0, 0.0),
        _unit_lqr_anchor(1.0, 5000.0),
    ])


# ---------------------------------------------------------------------------
# 1. TUNING_KNOBS metadata registry.
# ---------------------------------------------------------------------------
def test_per_cell_scale_knob_registered() -> None:
    """The new list-shaped knob is queryable from TUNING_KNOBS."""
    assert "gnc.gain_schedule_per_cell_scale" in tuning.TUNING_KNOBS
    spec = tuning.TUNING_KNOBS["gnc.gain_schedule_per_cell_scale"]
    assert spec["type"] == "list[float]"
    assert spec["default"] is None
    assert spec["category"] == "gnc"
    assert "description" in spec and isinstance(spec["description"], str)


def test_existing_mach1_scale_unchanged() -> None:
    """Regression: the existing scalar knob keeps its old metadata shape.

    TUNING_KNOBS mirrors BASELINE for every scalar entry so the new dict
    surface does not silently re-type a long-standing knob. The BASELINE
    ParamSpec itself is left untouched — only mirrored.
    """
    assert "gnc.gain_schedule_mach1_scale" in tuning.TUNING_KNOBS
    spec = tuning.TUNING_KNOBS["gnc.gain_schedule_mach1_scale"]
    assert spec["type"] == "float"
    assert spec["default"] == 1.0
    # And BASELINE itself — the patch-generator surface — is preserved.
    baseline = tuning.BASELINE["gnc.gain_schedule_mach1_scale"]
    assert isinstance(baseline, tuning.ParamSpec)
    assert baseline.value == 1.0
    assert baseline.min_value == 0.5
    assert baseline.max_value == 2.0


# ---------------------------------------------------------------------------
# 2. apply_per_cell_scale — pass-through identity + scaling + errors.
# ---------------------------------------------------------------------------
def test_apply_passthrough_when_none() -> None:
    """``None`` ⇒ same instance (Rule #20 — identity preserved when no work)."""
    data = _unit_22_schedule()
    out = tuning.apply_per_cell_scale(data, None)
    assert out is data


def test_apply_scales_each_anchor() -> None:
    """Each anchor's K is element-wise multiplied by its per-cell scale."""
    data = _unit_22_schedule()
    scaled = tuning.apply_per_cell_scale(data, [1.0, 2.0, 3.0, 4.0])
    # Original is untouched (frozen-dataclass replace ⇒ new instance).
    assert scaled is not data
    for original_anchor in data.anchors:
        # The original anchors retain K[0][0] == 1.0.
        assert original_anchor.K is not None
        assert original_anchor.K[0][0] == 1.0
    # Each new anchor's K is scaled by its slot.
    expected_first_elem = [1.0, 2.0, 3.0, 4.0]
    for i, anchor in enumerate(scaled.anchors):
        assert anchor.K is not None
        assert anchor.K[0][0] == pytest.approx(expected_first_elem[i])
        # Whole matrix shape preserved.
        assert len(anchor.K) == 3
        assert all(len(row) == 6 for row in anchor.K)
        # Every element scaled — not just [0][0].
        for row in anchor.K:
            for v in row:
                assert v == pytest.approx(expected_first_elem[i])
    # Schedule metadata (axes, counts, provenance) is preserved.
    assert scaled.mach_count == data.mach_count
    assert scaled.altitude_count == data.altitude_count
    assert scaled.mach_axis == data.mach_axis
    assert scaled.altitude_axis_m == data.altitude_axis_m
    assert scaled.preset_id == data.preset_id


def test_apply_length_mismatch_raises() -> None:
    """Length ≠ mach_count × altitude_count is a Rule #13 fail-loud error."""
    data = _unit_22_schedule()
    with pytest.raises(ValueError, match="length"):
        tuning.apply_per_cell_scale(data, [1.0, 2.0, 3.0])  # 3 not 4
    with pytest.raises(ValueError, match="length"):
        tuning.apply_per_cell_scale(data, [1.0])  # 1 not 4
    with pytest.raises(ValueError, match="length"):
        tuning.apply_per_cell_scale(data, [1.0] * 5)  # 5 not 4


def test_apply_nan_raises() -> None:
    """A non-finite entry (NaN / ±Inf) in the scale array is rejected."""
    data = _unit_22_schedule()
    with pytest.raises(ValueError, match="finite"):
        tuning.apply_per_cell_scale(data, [1.0, float("nan"), 1.0, 1.0])
    with pytest.raises(ValueError, match="finite"):
        tuning.apply_per_cell_scale(data, [1.0, 1.0, float("inf"), 1.0])
    with pytest.raises(ValueError, match="finite"):
        tuning.apply_per_cell_scale(data, [1.0, 1.0, 1.0, float("-inf")])


def test_apply_non_list_raises() -> None:
    """Non-list (e.g. tuple, ndarray-ish object) is rejected — keeps the
    contract explicit so callers must pass the documented shape."""
    data = _unit_22_schedule()
    with pytest.raises(ValueError, match="list"):
        tuning.apply_per_cell_scale(data, (1.0, 2.0, 3.0, 4.0))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="list"):
        tuning.apply_per_cell_scale(data, 1.0)  # type: ignore[arg-type]


def test_apply_preserves_failed_anchor_with_none_K() -> None:
    """Design-failed anchors (K is None, design_error set) flow through
    unchanged — scaling None × s is meaningless, so the honest report wins
    (Rule #38)."""
    data = _make_schedule([
        _unit_lqr_anchor(0.5, 0.0),
        _failed_lqr_anchor(0.5, 5000.0),
        _unit_lqr_anchor(1.0, 0.0),
        _failed_lqr_anchor(1.0, 5000.0),
    ])
    scaled = tuning.apply_per_cell_scale(data, [2.0, 7.0, 3.0, 9.0])
    # Successful anchors scaled.
    assert scaled.anchors[0].K is not None
    assert scaled.anchors[0].K[0][0] == pytest.approx(2.0)
    assert scaled.anchors[2].K is not None
    assert scaled.anchors[2].K[0][0] == pytest.approx(3.0)
    # Failed anchors untouched (K still None, design_error preserved).
    assert scaled.anchors[1].K is None
    assert scaled.anchors[1].design_error is not None
    assert "DARE" in scaled.anchors[1].design_error
    assert scaled.anchors[3].K is None
    assert scaled.anchors[3].design_error is not None


# ---------------------------------------------------------------------------
# 3. Diagnostic rule — active / inactive / top-3 ranking.
# ---------------------------------------------------------------------------
def test_diagnostic_rule_inactive_when_none() -> None:
    out = diagnostic._rule_gain_schedule_per_cell_effect({}, {})
    assert out["active"] is False
    assert "not set" in out["summary"]


def test_diagnostic_rule_inactive_when_all_ones() -> None:
    out = diagnostic._rule_gain_schedule_per_cell_effect(
        {},
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0, 1.0, 1.0]},
    )
    assert out["active"] is False
    assert "passthrough" in out["summary"]
    assert out["anchor_count"] == 4


def test_diagnostic_rule_inactive_when_wrong_type() -> None:
    """Non-list payload (e.g. a fat-fingered scalar) reports inactive +
    explains why instead of crashing — Rule #13 makes the failure visible
    without aborting the diagnostic pipeline."""
    out = diagnostic._rule_gain_schedule_per_cell_effect(
        {},
        {"gnc.gain_schedule_per_cell_scale": 1.4},  # scalar, not list
    )
    assert out["active"] is False
    assert "float" in out["summary"]


def test_diagnostic_rule_active_reports_top_3() -> None:
    """Active state ranks the most-modified cells (Rule #38 honesty —
    surface SPECIFIC cells, not an aggregate-only summary)."""
    # Cell index 2 has the largest deviation from 1.0 (|0.5 - 1.0| = 0.5),
    # then cell 1 (|1.4 - 1.0| = 0.4), then cell 3 (|1.2 - 1.0| = 0.2),
    # finally cell 0 (no deviation).
    out = diagnostic._rule_gain_schedule_per_cell_effect(
        {},
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.4, 0.5, 1.2]},
    )
    assert out["active"] is True
    assert out["anchor_count"] == 4
    # Summary carries min / max / mean.
    assert "min=0.500" in out["summary"]
    assert "max=1.400" in out["summary"]
    top = out["top_modified_cells"]
    assert len(top) == 3
    indices = [entry["cell_index"] for entry in top]
    assert indices == [2, 1, 3]
    # Top entry is cell 2 (delta 0.5).
    assert top[0]["scale"] == pytest.approx(0.5)
    assert top[0]["delta_from_1"] == pytest.approx(0.5)


def test_diagnostic_rule_in_tuning_registry() -> None:
    """The new rule is wired into the sibling tuple, so future iterators
    over _TUNING_DIAGNOSTIC_RULES pick it up — keeps the rule registry
    discoverable (mirrors the _RULES pattern for failure rules)."""
    assert diagnostic._rule_gain_schedule_per_cell_effect in diagnostic._TUNING_DIAGNOSTIC_RULES


# ---------------------------------------------------------------------------
# 4. Retry orchestrator — per-cell change detection.
# ---------------------------------------------------------------------------
def test_retry_detect_no_change_when_both_none() -> None:
    assert retry_orchestrator.detect_per_cell_change({}, {}) == []


def test_retry_detect_no_change_when_arrays_equal() -> None:
    out = retry_orchestrator.detect_per_cell_change(
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0, 1.0]},
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0, 1.0]},
    )
    assert out == []


def test_retry_detect_per_cell_change_lists_deltas() -> None:
    out = retry_orchestrator.detect_per_cell_change(
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0, 1.0, 1.0]},
        {"gnc.gain_schedule_per_cell_scale": [1.2, 1.0, 0.8, 1.0]},
    )
    indices = [entry["cell_index"] for entry in out]
    assert indices == [0, 2]
    assert out[0]["prev"] == pytest.approx(1.0)
    assert out[0]["new"] == pytest.approx(1.2)
    assert out[0]["delta"] == pytest.approx(0.2)
    assert out[1]["prev"] == pytest.approx(1.0)
    assert out[1]["new"] == pytest.approx(0.8)
    assert out[1]["delta"] == pytest.approx(-0.2)


def test_retry_detect_default_unity_when_prev_missing() -> None:
    """A fresh per-cell scale of [1.2, 0.8] reports two intentional bumps,
    not "nothing happened" — the absent prev defaults to an all-ones array
    of matching length."""
    out = retry_orchestrator.detect_per_cell_change(
        {},
        {"gnc.gain_schedule_per_cell_scale": [1.2, 0.8]},
    )
    assert len(out) == 2
    indices = [entry["cell_index"] for entry in out]
    assert indices == [0, 1]
    assert out[0]["prev"] == pytest.approx(1.0)
    assert out[1]["prev"] == pytest.approx(1.0)


def test_retry_length_mismatch_returns_warning() -> None:
    """Length mismatch is surfaced as a warning entry, not silently aligned
    (Rule #13). The schedule shape may have been re-derived between rounds."""
    out = retry_orchestrator.detect_per_cell_change(
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0, 1.0]},
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0, 1.0, 1.0]},
    )
    assert len(out) == 1
    assert "warning" in out[0]
    assert "length mismatch" in out[0]["warning"]
    assert "prev=3" in out[0]["warning"] and "new=4" in out[0]["warning"]


def test_retry_ignores_below_eps_change() -> None:
    """Sub-eps differences are JSON round-trip noise, not operator intent —
    they must not show up as retries-worth deltas."""
    eps = retry_orchestrator._PER_CELL_DELTA_EPS / 10.0
    out = retry_orchestrator.detect_per_cell_change(
        {"gnc.gain_schedule_per_cell_scale": [1.0, 1.0]},
        {"gnc.gain_schedule_per_cell_scale": [1.0 + eps, 1.0 - eps]},
    )
    assert out == []
