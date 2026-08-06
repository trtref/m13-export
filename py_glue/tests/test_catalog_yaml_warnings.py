# SPDX-License-Identifier: Apache-2.0
"""J-CATALOG-WIRE.5 — recommended_gnc + recommended_mission + validation.cep
divergence collectors regression suite (Phase 5 founding session).

Closes 3 P2 items in CATALOG_RUNTIME_WIRE_PLAN.md Phase 5:

  * `recommended_gnc` divergence — when the operator's chosen control/
    navigation/allocation triple differs from the catalog's derived
    recommended GNC stack. Sandbox-warn only (R7.34 sandbox philosophy
    — divergence is the wizard's whole point); never escalates to 422
    even under strict_physics_check.

  * `recommended_mission` divergence — same pattern for mission
    archetype + regime.

  * `validation.reference_cep_m` measured-vs-reference drift — after a
    Monte-Carlo run produces a measured CEP, compare it against the
    catalog's published spec CEP (`validation.reference_cep_m` + a
    `reference_source` citation per Rule #19). Escalates by ratio:
      * ratio ≤ 1.5 — no warning
      * 1.5 < ratio ≤ 2.5 — warn (advisory)
      * 2.5 < ratio ≤ 4.0 — error (sandbox+strict)
      * ratio > 4.0 — error (critical, always-loud)

The 18 tests cover:
  Recommended GNC (5):
    1. Exact match — 0 warnings
    2. Single-axis divergence (control only)
    3. All-axes divergence (3 warnings)
    4. Unknown rocket — 0 warnings (no raise)
    5. Operator None on an axis — skipped silently
  Recommended Mission (4):
    6. Exact match — 0 warnings
    7. Archetype divergence only
    8. Both archetype + regime — 2 warnings
    9. Unknown rocket — 0 warnings
  Validation CEP (7):
    10. Within ref (ratio ≤ 1.5) — 0 warnings
    11. Advisory band (1.5 < ratio ≤ 2.5) — warn
    12. Significant band (2.5 < ratio ≤ 4.0) — error
    13. Critical band (ratio > 4.0) — error + "critical" detail
    14. Missing measured CEP — 0 warnings
    15. Catalog without validation block (Qabthah1) — 0 warnings
    16. NaN measured CEP — 0 warnings (Rule #20 / #12 defense)
    17. Negative measured CEP — 0 warnings
  Cross-cutting (2):
    18. Severity policy — divergence is NEVER `error` (only CEP is)
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

_PY_GLUE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_PY_GLUE))
sys.path.insert(0, str(_PY_GLUE / "build"))

from m13_py.server import _warnings as W  # noqa: E402


# ---------------------------------------------------------------------------
# Recommended GNC divergence (5 tests)
# ---------------------------------------------------------------------------

def test_recommended_gnc_exact_match_no_warning() -> None:
    """When the operator's choice matches the catalog's recommendation
    on every axis, no warning fires."""
    # Qabthah1's recommended_gnc: control=pid-cascade, navigation=ekf15,
    # allocation=fins (J-CTRL-ALT-HOLD-MIGRATION 2026-07-10 — the M130-mirror
    # mission stack [boost-alt-hold → pn-biased] flies with the pid-cascade
    # controller carrying the relocated altitude-hold PID; supersedes the
    # three-loop pin).
    w = W.collect_recommended_gnc_divergence_warnings(
        rocket_id="Qabthah1",
        operator_control="pid-cascade",
        operator_navigation="ekf15",
        operator_allocation="fins",
    )
    assert w == []


def test_recommended_gnc_control_only_diverges() -> None:
    """Only the control axis diverges → exactly 1 warning."""
    w = W.collect_recommended_gnc_divergence_warnings(
        rocket_id="Qabthah1",
        operator_control="lqr",          # diverges from "pid-cascade"
        operator_navigation="ekf15",     # matches
        operator_allocation="fins",      # matches
    )
    assert len(w) == 1
    assert w[0].rule == "rule-98-recommended-gnc-divergence"
    assert w[0].severity == "warn"
    assert "control" in w[0].message
    assert "lqr" in w[0].message
    assert "pid-cascade" in w[0].message
    assert w[0].details["axis"] == "control"
    assert w[0].details["operator_choice"] == "lqr"
    assert w[0].details["catalog_recommendation"] == "pid-cascade"


def test_recommended_gnc_all_axes_diverge_three_warnings() -> None:
    """When all 3 axes diverge → 3 warnings (one per axis)."""
    w = W.collect_recommended_gnc_divergence_warnings(
        rocket_id="Qabthah1",
        operator_control="lqr",
        operator_navigation="ukf15",
        operator_allocation="rcs",
    )
    assert len(w) == 3
    axes = {ww.details["axis"] for ww in w}
    assert axes == {"control", "navigation", "allocation"}


def test_recommended_gnc_unknown_rocket_no_warning() -> None:
    """An unknown rocket id must not raise (the loader returns None)."""
    w = W.collect_recommended_gnc_divergence_warnings(
        rocket_id="totally_made_up_rocket_id_12345",
        operator_control="three-loop",
        operator_navigation="ekf15",
        operator_allocation="fins",
    )
    assert w == []


def test_recommended_gnc_operator_none_axis_skipped() -> None:
    """When the operator's choice on an axis is None (not set), that
    axis is silently skipped — the recommendation is irrelevant for
    "not set" choices because the factory uses its canonical default."""
    w = W.collect_recommended_gnc_divergence_warnings(
        rocket_id="Qabthah1",
        operator_control=None,           # skipped
        operator_navigation="ukf15",     # diverges (rec is ekf15)
        operator_allocation=None,        # skipped
    )
    assert len(w) == 1
    assert w[0].details["axis"] == "navigation"


# ---------------------------------------------------------------------------
# Recommended Mission divergence (4 tests)
# ---------------------------------------------------------------------------

def test_recommended_mission_exact_match_no_warning() -> None:
    """Qabthah1's recommended_mission: archetype=M-B, regime=ballistic
    (verified 2026-06-08)."""
    w = W.collect_recommended_mission_divergence_warnings(
        rocket_id="Qabthah1",
        operator_archetype="M-B",
        operator_regime="ballistic",
    )
    assert w == []


def test_recommended_mission_archetype_only_diverges() -> None:
    w = W.collect_recommended_mission_divergence_warnings(
        rocket_id="Qabthah1",
        operator_archetype="M-A",        # diverges
        operator_regime="ballistic",     # matches
    )
    assert len(w) == 1
    assert w[0].rule == "rule-98-recommended-mission-divergence"
    assert w[0].severity == "warn"
    assert w[0].details["axis"] == "archetype"


def test_recommended_mission_both_axes_diverge_two_warnings() -> None:
    w = W.collect_recommended_mission_divergence_warnings(
        rocket_id="Qabthah1",
        operator_archetype="M-A",
        operator_regime="intercept",
    )
    assert len(w) == 2
    axes = {ww.details["axis"] for ww in w}
    assert axes == {"archetype", "regime"}


def test_recommended_mission_unknown_rocket_no_warning() -> None:
    w = W.collect_recommended_mission_divergence_warnings(
        rocket_id="nonexistent_rocket_for_test",
        operator_archetype="M-A",
        operator_regime="intercept",
    )
    assert w == []


# ---------------------------------------------------------------------------
# Validation CEP drift (7 tests)
# ---------------------------------------------------------------------------

# aim9_lite's validation block: reference_cep_m = 5.0,
# reference_source = "DoD AIM-9X Blk II SAR ...", reference_confidence
# = "spec_sheet" (verified 2026-06-08).

def test_cep_drift_within_reference_no_warning() -> None:
    """Ratio ≤ 1.5 (measured ≤ 7.5 m for aim9_lite ref=5.0) — no warning."""
    for measured in [3.0, 5.0, 7.5]:
        w = W.collect_validation_cep_drift_warnings(
            rocket_id="aim9_lite",
            measured_cep_m=measured,
        )
        assert w == [], f"measured={measured} should produce no warning"


def test_cep_drift_advisory_band_warns() -> None:
    """1.5 < ratio ≤ 2.5 (7.5 < measured ≤ 12.5) → severity=warn,
    band=advisory."""
    w = W.collect_validation_cep_drift_warnings(
        rocket_id="aim9_lite",
        measured_cep_m=10.0,  # ratio 2.0
    )
    assert len(w) == 1
    assert w[0].rule == "rule-98-validation-cep-drift"
    assert w[0].severity == "warn"
    assert w[0].details["drift_band"] == "advisory"
    assert w[0].details["ratio"] == pytest.approx(2.0)
    assert "spec_sheet" in w[0].message  # citation included


def test_cep_drift_significant_band_errors() -> None:
    """2.5 < ratio ≤ 4.0 (12.5 < measured ≤ 20.0) → severity=error,
    band=significant."""
    w = W.collect_validation_cep_drift_warnings(
        rocket_id="aim9_lite",
        measured_cep_m=15.0,  # ratio 3.0
    )
    assert len(w) == 1
    assert w[0].severity == "error"
    assert w[0].details["drift_band"] == "significant"
    assert w[0].details["ratio"] == pytest.approx(3.0)


def test_cep_drift_critical_band_errors_loud() -> None:
    """ratio > 4.0 (measured > 20.0) → severity=error, band=critical."""
    w = W.collect_validation_cep_drift_warnings(
        rocket_id="aim9_lite",
        measured_cep_m=25.0,  # ratio 5.0
    )
    assert len(w) == 1
    assert w[0].severity == "error"
    assert w[0].details["drift_band"] == "critical"
    assert w[0].details["ratio"] == pytest.approx(5.0)


def test_cep_drift_missing_measured_no_warning() -> None:
    """measured_cep_m=None (no MC run) → no warning, no raise."""
    w = W.collect_validation_cep_drift_warnings(
        rocket_id="aim9_lite",
        measured_cep_m=None,
    )
    assert w == []


def test_cep_drift_catalog_without_validation_no_warning() -> None:
    """Qabthah1 has no `validation` block → no warning, no raise."""
    w = W.collect_validation_cep_drift_warnings(
        rocket_id="Qabthah1",
        measured_cep_m=20.0,
    )
    assert w == []


def test_cep_drift_nan_or_negative_measured_no_warning() -> None:
    """Rule #12 / #20 defense: NaN / Inf / ≤ 0 measured CEP → no warning."""
    for bad in [float("nan"), float("inf"), 0.0, -1.0]:
        w = W.collect_validation_cep_drift_warnings(
            rocket_id="aim9_lite",
            measured_cep_m=bad,
        )
        assert w == [], f"bad measured CEP {bad} must not produce a warning"


# ---------------------------------------------------------------------------
# Cross-cutting policy (2 tests)
# ---------------------------------------------------------------------------

def test_recommended_divergence_severity_is_always_warn_never_error() -> None:
    """Sandbox philosophy: recommended_* divergence is NEVER `error`.
    Only the CEP collector escalates to `error` (and only beyond the
    2.5× ratio). This is the Rule #34 «sandbox is the wizard's whole
    point» policy in test form.
    """
    # All-axes divergence on Qabthah1
    gnc_w = W.collect_recommended_gnc_divergence_warnings(
        rocket_id="Qabthah1",
        operator_control="lqr",
        operator_navigation="ukf15",
        operator_allocation="rcs",
    )
    mission_w = W.collect_recommended_mission_divergence_warnings(
        rocket_id="Qabthah1",
        operator_archetype="M-A",
        operator_regime="intercept",
    )
    all_warnings = gnc_w + mission_w
    assert all_warnings, "test setup must produce at least one warning"
    for w in all_warnings:
        assert w.severity == "warn", (
            f"Recommended divergence must always be 'warn' (never 'error'); "
            f"got severity={w.severity!r} for rule={w.rule!r}"
        )


def test_cep_drift_loaders_safe_on_garbage_rocket_id() -> None:
    """Defensive: rocket_id="" or None should not raise."""
    for bad_id in [None, "", "x" * 200]:
        # Should return [] cleanly for any garbage id
        w_gnc = W.collect_recommended_gnc_divergence_warnings(
            rocket_id=bad_id,
            operator_control="lqr",
            operator_navigation="ekf15",
            operator_allocation="fins",
        )
        w_mis = W.collect_recommended_mission_divergence_warnings(
            rocket_id=bad_id,
            operator_archetype="M-A",
            operator_regime="intercept",
        )
        w_cep = W.collect_validation_cep_drift_warnings(
            rocket_id=bad_id,
            measured_cep_m=10.0,
        )
        w_cap = W.collect_capabilities_compatibility_warnings(
            rocket_id=bad_id,
            operator_guidance="pn",
            operator_control="three-loop",
            operator_navigation="ekf15",
            operator_allocation="fins",
        )
        assert w_gnc == []
        assert w_mis == []
        assert w_cep == []
        assert w_cap == []


# ---------------------------------------------------------------------------
# Capabilities allow-list divergence (6 tests — J-CATALOG-WIRE.5.CAPABILITIES)
# ---------------------------------------------------------------------------

def test_capabilities_all_within_allow_list_no_warning() -> None:
    """When the operator picks ONLY backends in the rocket's capability
    allow-set, no warning fires. AIM-9 Lite's capabilities (verified by
    direct YAML inspection 2026-06-08):
      guidance: [pn, apn, optimal-pn]
      control: [pid-cascade, three-loop]
      navigation: [ekf15]
      allocation: [fins]
    """
    w = W.collect_capabilities_compatibility_warnings(
        rocket_id="aim9_lite",
        operator_guidance="pn",
        operator_control="three-loop",
        operator_navigation="ekf15",
        operator_allocation="fins",
    )
    assert w == []


def test_capabilities_single_axis_outside_allow_list_one_warning() -> None:
    """One axis outside the allow-list → exactly 1 warning."""
    w = W.collect_capabilities_compatibility_warnings(
        rocket_id="aim9_lite",
        operator_guidance="pn",                      # in allow-set
        operator_control="lqr",                      # OUTSIDE [pid-cascade, three-loop]
        operator_navigation="ekf15",                 # in allow-set
        operator_allocation="fins",                  # in allow-set
    )
    assert len(w) == 1
    assert w[0].rule == "rule-98-capabilities-divergence"
    assert w[0].severity == "warn"
    assert w[0].details["axis"] == "control"
    assert w[0].details["operator_choice"] == "lqr"
    assert "pid-cascade" in w[0].details["catalog_capabilities"]
    assert "three-loop" in w[0].details["catalog_capabilities"]


def test_capabilities_all_axes_diverge_four_warnings() -> None:
    """All 4 axes outside the allow-list → 4 warnings."""
    w = W.collect_capabilities_compatibility_warnings(
        rocket_id="aim9_lite",
        operator_guidance="impact-angle",            # outside [pn, apn, optimal-pn]
        operator_control="lqr",                      # outside [pid-cascade, three-loop]
        operator_navigation="ukf15",                 # outside [ekf15]
        operator_allocation="rcs",                   # outside [fins]
    )
    assert len(w) == 4
    axes = sorted(x.details["axis"] for x in w)
    assert axes == ["allocation", "control", "guidance", "navigation"]
    for warning in w:
        assert warning.severity == "warn"


def test_capabilities_unknown_rocket_no_warning() -> None:
    """Unknown rocket → loader returns None → 0 warnings."""
    w = W.collect_capabilities_compatibility_warnings(
        rocket_id="this-rocket-does-not-exist",
        operator_guidance="pn",
        operator_control="lqr",
        operator_navigation="ekf15",
        operator_allocation="fins",
    )
    assert w == []


def test_capabilities_rocket_without_block_no_warning() -> None:
    """Qabthah1 has no `capabilities` block (11/35 rockets are in this
    state). The collector silently returns [] — never fabricates a
    constraint where the catalog declares none.
    """
    w = W.collect_capabilities_compatibility_warnings(
        rocket_id="Qabthah1",
        operator_guidance="pn",
        operator_control="lqr",                      # would diverge from any rec
        operator_navigation="ukf15",
        operator_allocation="rcs",
    )
    assert w == []


def test_capabilities_operator_none_axis_skipped() -> None:
    """When the operator's choice is None (factory default), skip the
    axis — the wizard didn't override it and the factory's canonical
    default is assumed to be in the allow-set (or the operator's
    silence is consent).
    """
    w = W.collect_capabilities_compatibility_warnings(
        rocket_id="aim9_lite",
        operator_guidance=None,                      # skipped
        operator_control="lqr",                      # diverges → 1 warning
        operator_navigation=None,                    # skipped
        operator_allocation=None,                    # skipped
    )
    assert len(w) == 1
    assert w[0].details["axis"] == "control"
