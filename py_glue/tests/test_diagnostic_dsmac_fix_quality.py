"""J-R9.0-NEW-14 — ``_rule_dsmac_fix_quality`` detects degraded DSMAC
scene-matching correlation during the cruise phase.

This is the **fourth** seeker-domain diagnostic rule (after
``_rule_seeker_lock_loss`` + ``_rule_clutter_overwhelm`` from R11.8.4 and
``_rule_gimbal_stall`` from the previous batch). Where those three
attribute lock loss to *signal* problems (centroid / radiance) or to
*mechanical* problems (gimbal envelope), ``_rule_dsmac_fix_quality``
attributes a different failure entirely — the missile is still tracking
something, but the DSMAC (Digital Scene-Matching Area Correlator) used
for INS drift correction is no longer producing fixes the GNC stack
can trust. Below the SeekerSpec ``dsmac_min_correlation`` floor (0.6
default in seeker_model.hpp:142), the verdict cascade trends toward
NoFix / MultipleStrongMatches and the missile dead-reckons on INS
alone — position error grows linearly with flight time.

The thirteen tests below cover:

  1. Positive — rule fires on a sustained low-correlation engagement
     correlated with a large mean fix error
     (``code="dsmac_fix_quality"`` + ``root_cause="seeker"``).
  2. Negative — frames lack ``dsmac_correlation_peak`` entirely
     (non-DSMAC rocket) → silent.
  3. Negative — engagement shorter than 10 frames → silent.
  4. Negative — all correlations above the 0.65 floor → silent.
  5. Negative — every low-correlation frame is in the first 25 % of
     the engagement (DSMAC warmup carve-out) → silent.
  6. Severity — low correlation but small mean fix error → ``advice``.
  7. Severity — low correlation AND large mean fix error → ``warn``.
  8. Confidence — scales monotonically with the count of
     low-correlation frames.
  9. Suggested actions — both ``seeker.dsmac_search_window_px`` (+1)
     and ``seeker.dsmac_min_correlation`` (−1) appear and resolve to
     ``tuning.BASELINE``.
 10. Registration — ``_rule_dsmac_fix_quality`` is wired into
     ``diagnostic._RULES`` (the most common new-rule regression).
 11. Serialisation — ``DiagnosticReport.to_dict()`` round-trip
     preserves the new failure code + evidence rows.
 12. Co-existence — a log that triggers both
     ``_rule_clutter_overwhelm`` AND ``_rule_dsmac_fix_quality``
     yields both failures (neither rule suppresses the other).
 13. Narration — ``_FAILURE_BLURB`` carries EN + AR copy for the new
     code.

@req SR-DIAG-DSMAC-QUALITY-001
"""
from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
M13_PY_DIR = PY_GLUE / "m13_py"
for _p in (str(PY_GLUE), str(M13_PY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
# The bundled `jihad_py` .so in this checkout pre-dates the R10
# air-breathing engine bindings (ramjet / scramjet / airbreath), so
# `m13_py/__init__.py` fails at import with `AttributeError: module
# 'jihad_py' has no attribute 'airbreath'`. The diagnostic engine is
# pure Python and never touches any native binding — stubbing the
# three missing attributes here lets `m13_py.server.diagnostic`,
# `m13_py.server.tuning`, and `m13_py.server.narration` resolve
# without rebuilding the C++ extension. The stub is local to this
# test module; production code is untouched.
try:  # pragma: no cover — guards against environments with a fresh .so
    import jihad_py as _native  # noqa: E402

    for _attr in ("airbreath", "ramjet", "scramjet"):
        if not hasattr(_native, _attr):
            setattr(_native, _attr, types.SimpleNamespace())
except Exception:  # pragma: no cover — fall through to the real import error
    pass

from m13_py.server import diagnostic, narration, tuning  # noqa: E402


# ---------------------------------------------------------------------------
# Frame fabricators
#
# Hand-rolled telemetry frames carrying the four channels the seeker
# diagnostic rules consume relevant to THIS rule:
#
#   seeker_active             — engagement marker (shared with all
#                               seeker rules)
#   dsmac_correlation_peak    — scene-match quality, the primary
#                               channel for this rule (R11.6
#                               SeekerReport extension)
#   dsmac_position_fix_m      — fix-error magnitude; differentiates
#                               "advice" from "warn" severity
#   seeker_background_snr_db  — needed for the co-existence test
#   seeker_target_snr_db        with `_rule_clutter_overwhelm`
#
# Keeping the fabricators here (rather than importing from another
# seeker test suite) keeps the suites independent — a refactor of one
# frame schema does not have to ripple through both files.
# ---------------------------------------------------------------------------

_DT = 0.05          # 20 Hz, matches the simulator's default telemetry rate
_T_START = 5.0      # engagement window begins 5 s into the flight


def _dsmac_frame(
    t: float,
    *,
    seeker_active: bool = True,
    dsmac_correlation_peak: Optional[float] = None,
    dsmac_position_fix_m: Optional[float] = None,
    seeker_background_snr_db: Optional[float] = None,
    seeker_target_snr_db: Optional[float] = None,
    phase: str = "coast",
    pitch: float = 5.0,
) -> Dict[str, object]:
    """Build one synthetic telemetry frame for the DSMAC-quality suite.

    Every DSMAC channel defaults to ``None`` (key omitted entirely) so
    we can exercise the "log without DSMAC telemetry" silent branch by
    simply leaving the kwargs at their defaults. Set
    ``dsmac_correlation_peak`` to ``None`` on a frame to mark it as
    "no DSMAC sample this tick".
    """
    frame: Dict[str, object] = {
        "t": t,
        "alt": 1_000.0,                    # cruise altitude
        "speed": 250.0,                    # subsonic cruise
        "vz": 0.0,
        "g": 1.0,
        "q": 10_000.0,
        "thrust": 0.0,                     # gliding / sustainer-off cruise
        "pitch": pitch,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": phase,
        "seeker_active": seeker_active,
    }
    if dsmac_correlation_peak is not None:
        frame["dsmac_correlation_peak"] = dsmac_correlation_peak
    if dsmac_position_fix_m is not None:
        frame["dsmac_position_fix_m"] = dsmac_position_fix_m
    if seeker_background_snr_db is not None:
        frame["seeker_background_snr_db"] = seeker_background_snr_db
    if seeker_target_snr_db is not None:
        frame["seeker_target_snr_db"] = seeker_target_snr_db
    return frame


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> List[Dict[str, object]]:
    """Reference log with NO seeker / DSMAC telemetry — every seeker
    rule (lock-loss, clutter, gimbal-stall, dsmac-fix-quality) must
    stay silent on this trace.
    """
    boost = [
        {
            "t": 0.05 * i, "alt": 5.0 * (0.05 * i) ** 2, "speed": 10.0 * 0.05 * i,
            "vz": 10.0 * 0.05 * i, "g": 1.5, "q": 1_000.0 * 0.05 * i, "thrust": 800.0,
            "pitch": 90.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        }
        for i in range(1, n_boost + 1)
    ]
    coast_t0 = 0.05 * n_boost
    coast = [
        {
            "t": coast_t0 + 0.10 * i,
            "alt": 500.0 + 80.0 * (coast_t0 + 0.10 * i - 5.0),
            "speed": 50.0, "vz": 40.0 - 9.81 * (coast_t0 + 0.10 * i - 5.0),
            "g": 1.0, "q": 5_000.0, "thrust": 0.0,
            "pitch": 85.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "coast",
        }
        for i in range(1, n_coast + 1)
    ]
    return boost + coast


def _build_dsmac_engagement(
    n_frames: int = 100,
    low_indices: Optional[List[int]] = None,
    *,
    field_absent: bool = False,
    low_corr: float = 0.5,
    high_corr: float = 0.9,
    low_fix_m: float = 150.0,
    high_fix_m: float = 20.0,
    clutter_indices: Optional[List[int]] = None,
    active_indices_override: Optional[List[int]] = None,
) -> List[Dict[str, object]]:
    """Engagement window of ``n_frames`` at 20 Hz starting at
    ``_T_START``.

    Parameters
    ----------
    n_frames
        Total frame count in the synthesised log.
    low_indices
        Frame indices flagged as low-correlation
        (``dsmac_correlation_peak = low_corr``). Every other DSMAC-
        active frame gets ``dsmac_correlation_peak = high_corr``.
    field_absent
        When True the DSMAC field is omitted on every frame entirely,
        exercising the "non-DSMAC rocket" silent branch.
    low_corr / high_corr
        Override the correlation values used for low / high frames.
        ``low_corr < 0.65`` triggers the rule's low-correlation
        accumulator; ``high_corr >= 0.65`` is treated as a healthy fix.
    low_fix_m / high_fix_m
        ``dsmac_position_fix_m`` injected into low / high frames.
        The rule's mean-fix-error metric is computed only over the
        low-correlation subset, so ``low_fix_m`` is what differentiates
        ``advice`` from ``warn`` severity.
    clutter_indices
        Optional indices flagged with ``seeker_background_snr_db = 12``
        and ``seeker_target_snr_db = 4`` so the co-existence test can
        also trip ``_rule_clutter_overwhelm`` on the same log.
    active_indices_override
        When provided, only these frame indices are flagged
        ``seeker_active = True``; the rest carry ``seeker_active =
        False``. Lets the warmup carve-out test create a sparse
        engagement where the rule's helper actually has to compute a
        large span vs a small active-frame count.
    """
    low_set = set(low_indices or [])
    clutter_set = set(clutter_indices or [])
    if active_indices_override is None:
        active_set: Optional[set] = None
    else:
        active_set = set(active_indices_override)
    frames: List[Dict[str, object]] = []
    for i in range(n_frames):
        t = _T_START + i * _DT
        is_active = True if active_set is None else (i in active_set)
        is_low = i in low_set
        if field_absent or not is_active:
            corr = None
            fix = None
        else:
            corr = low_corr if is_low else high_corr
            fix = low_fix_m if is_low else high_fix_m
        bg_db = 12.0 if i in clutter_set else None
        tg_db = 4.0 if i in clutter_set else None
        frames.append(
            _dsmac_frame(
                t,
                seeker_active=is_active,
                dsmac_correlation_peak=corr,
                dsmac_position_fix_m=fix,
                seeker_background_snr_db=bg_db,
                seeker_target_snr_db=tg_db,
            )
        )
    return frames


# ===========================================================================
# 1. Positive — rule fires on sustained low correlation + large fix error
# ===========================================================================
def test_rule_fires_on_sustained_low_correlation() -> None:
    """30-frame DSMAC engagement, 20 frames with correlation = 0.5,
    each carrying a 150 m fix error → ``code='dsmac_fix_quality'``,
    ``root_cause='seeker'``, severity = warn (cond_b satisfied),
    confidence pushed to the 0.92 cap."""
    # Indices 5..24 = 20 low-corr frames. They stretch well past the
    # first 25 % of the engagement (cutoff ≈ idx 7) so the warmup
    # carve-out does not fire.
    low = list(range(5, 25))
    real = _build_dsmac_engagement(
        n_frames=30, low_indices=low, low_corr=0.5, low_fix_m=150.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    dsmac = [f for f in report.failures if f.code == "dsmac_fix_quality"]
    assert dsmac, (
        "expected dsmac-fix-quality rule to fire on 20/30 low-corr "
        f"frames + 150 m fix error; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = dsmac[0]
    assert f.root_cause == "seeker"
    assert f.severity == "warn"
    # 20 low (clamped to 10 in confidence formula) + (150/100 - 1)=0.5
    # → 0.50 + 0.50 + 0.05 = 1.05 → capped at 0.92.
    assert f.confidence == pytest.approx(0.92, abs=1e-9)
    # Title + detail must reference DSMAC so the operator immediately
    # understands the scene-matching framing.
    assert "dsmac" in f.title.lower()
    assert "correlation" in f.detail.lower() or "scene" in f.detail.lower()


# ===========================================================================
# 2. Negative — no DSMAC telemetry on any frame → silent
# ===========================================================================
def test_rule_silent_when_no_dsmac_telemetry() -> None:
    """Pre-R11.8.2 telemetry frames omit the DSMAC channels entirely;
    the rule must stay silent so existing analyse() consumers do not
    suddenly see a flood of false positives after the rule lands. A
    pure cruise-trajectory log with no seeker fields at all should
    also leave the rule silent — same code path."""
    real = _build_dsmac_engagement(n_frames=100, field_absent=True)
    report = diagnostic.diagnose(real, _build_nominal_log())

    dsmac = [f for f in report.failures if f.code == "dsmac_fix_quality"]
    assert not dsmac, (
        "dsmac-fix-quality must stay silent when no frame carries the "
        f"`dsmac_correlation_peak` field; got: {dsmac}"
    )

    # Helper-level contract — six zeros on a DSMAC-less log.
    eng, low_c, low_frac, mean_c, mean_f, worst_f = (
        diagnostic._seeker_dsmac_telemetry(real)
    )
    assert eng == 0
    assert low_c == 0
    assert low_frac == 0.0
    assert mean_c == 0.0
    assert mean_f == 0.0
    assert worst_f == 0.0


# ===========================================================================
# 3. Negative — engagement shorter than 10 frames → silent
# ===========================================================================
def test_rule_silent_on_short_engagement() -> None:
    """The rule needs at least 10 DSMAC-active frames to assert a
    sustained pattern. Below that gate the rule short-circuits even
    when every frame is low-correlation with a huge fix error."""
    # 8 active frames, ALL low-corr with large fix error — would fire
    # on a 30-frame log, must stay silent here.
    real = _build_dsmac_engagement(
        n_frames=8, low_indices=list(range(8)),
        low_corr=0.4, low_fix_m=300.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    dsmac = [f for f in report.failures if f.code == "dsmac_fix_quality"]
    assert not dsmac, (
        "dsmac-fix-quality must stay silent on engagements shorter "
        f"than 10 frames; got: {dsmac}"
    )


# ===========================================================================
# 4. Negative — all correlations above the 0.65 floor → silent
# ===========================================================================
def test_rule_silent_when_all_correlations_above_threshold() -> None:
    """30-frame DSMAC engagement, every frame at correlation = 0.9 →
    no low-correlation frame at all, rule stays silent."""
    real = _build_dsmac_engagement(
        n_frames=30, low_indices=[],
        high_corr=0.9, high_fix_m=20.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    dsmac = [f for f in report.failures if f.code == "dsmac_fix_quality"]
    assert not dsmac, (
        "dsmac-fix-quality must stay silent when every fix is above "
        f"the correlation floor; got: {dsmac}"
    )

    eng, low_c, low_frac, mean_c, mean_f, worst_f = (
        diagnostic._seeker_dsmac_telemetry(real)
    )
    assert eng == 30
    assert low_c == 0
    assert mean_c == pytest.approx(0.9, abs=1e-9)
    assert worst_f == pytest.approx(20.0, abs=1e-9)


# ===========================================================================
# 5. Negative — low-correlation frames concentrated in warmup window
# ===========================================================================
def test_rule_silent_when_low_correlations_in_warmup_window() -> None:
    """50-frame DSMAC engagement, the first 10 frames at correlation
    = 0.4 (low) and the rest at 0.9 (healthy). DSMAC's reference-
    template matcher needs a handful of frames to lock onto its
    database, so a burst at the very start is expected warmup
    behaviour, not a fault. The rule must stay silent — at 10/50 =
    20 % low fraction the threshold-A gate silences it directly, and
    the warmup-window helper provides an additional carve-out for
    longer warmup bursts that DO clear threshold-A."""
    real = _build_dsmac_engagement(
        n_frames=50, low_indices=list(range(10)),
        low_corr=0.4, low_fix_m=200.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    dsmac = [f for f in report.failures if f.code == "dsmac_fix_quality"]
    assert not dsmac, (
        "dsmac-fix-quality must stay silent when low-correlation frames "
        f"are concentrated at the start (DSMAC warmup); got: {dsmac}"
    )


# ===========================================================================
# 5b. Bonus — warmup carve-out also short-circuits when threshold-A WOULD fire
# ===========================================================================
def test_rule_silent_when_warmup_helper_short_circuits() -> None:
    """Sparse engagement: 10 active frames at the very start (idx
    0..9) + 1 active frame far away (idx 99). Low-corr at idx 0..7
    (8 low frames). engagement = 11, low_fraction = 8/11 ≈ 0.73 (>
    50 % → threshold-A would fire), but every low frame sits inside
    the first 25 % of the active span (cutoff = int(0.25 × 99) = 24)
    → the warmup helper short-circuits the rule. Locks in the
    helper-level contract for the carve-out branch that test 5 cannot
    reach because threshold-A silences it first."""
    real = _build_dsmac_engagement(
        n_frames=100,
        low_indices=list(range(8)),
        active_indices_override=list(range(10)) + [99],
        low_corr=0.4, low_fix_m=200.0,
    )

    # Helper-level — the carve-out must be True for this config.
    assert diagnostic._low_correlation_warmup_concentrated(real)
    # Also: low fraction MUST exceed 50 % so we know threshold-A would
    # have fired without the warmup carve-out.
    eng, low_c, low_frac, _, _, _ = diagnostic._seeker_dsmac_telemetry(real)
    assert eng == 11
    assert low_c == 8
    assert low_frac > 0.50

    report = diagnostic.diagnose(real, _build_nominal_log())
    dsmac = [f for f in report.failures if f.code == "dsmac_fix_quality"]
    assert not dsmac, (
        "dsmac-fix-quality must stay silent when every low-corr frame "
        f"is in the first 25 % of the engagement span; got: {dsmac}"
    )


# ===========================================================================
# 6. Severity — low correlation but SMALL mean fix error → "advice"
# ===========================================================================
def test_rule_severity_advice_when_fix_error_small() -> None:
    """30-frame engagement, 20 frames at correlation = 0.5 but each
    carrying only 30 m fix error. cond_a fires (20/30 > 50 %) but
    cond_b does NOT (30 ≤ 100 m), so the verdict is the
    informational ``advice`` severity rather than the actionable
    ``warn``."""
    low = list(range(5, 25))
    real = _build_dsmac_engagement(
        n_frames=30, low_indices=low,
        low_corr=0.5, low_fix_m=30.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(
        (x for x in report.failures if x.code == "dsmac_fix_quality"),
        None,
    )
    assert f is not None, "rule must fire on 20/30 low-corr frames"
    assert f.severity == "advice"
    # 20 low (capped at 10) + (30/100 - 1) clamped to 0 → 0.50 +
    # 0.50 + 0 = 1.00 → capped at 0.92.
    assert f.confidence == pytest.approx(0.92, abs=1e-9)


# ===========================================================================
# 7. Severity — low correlation AND LARGE mean fix error → "warn"
# ===========================================================================
def test_rule_severity_warn_when_fix_error_large() -> None:
    """Same 20/30 low-corr engagement, but each low frame carries a
    200 m fix error. Both gates satisfied → severity escalates to
    ``warn`` and the operator's queue should sort this above ``advice``
    entries from other rules."""
    low = list(range(5, 25))
    real = _build_dsmac_engagement(
        n_frames=30, low_indices=low,
        low_corr=0.5, low_fix_m=200.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(
        (x for x in report.failures if x.code == "dsmac_fix_quality"),
        None,
    )
    assert f is not None
    assert f.severity == "warn"
    # 20 low (capped at 10) + (200/100 - 1) = 1 → 0.50 + 0.50 + 0.10 =
    # 1.10 → capped at 0.92.
    assert f.confidence == pytest.approx(0.92, abs=1e-9)


# ===========================================================================
# 8. Confidence scales monotonically with low-correlation frame count
# ===========================================================================
def test_confidence_scales_with_low_frame_count() -> None:
    """Holding mean fix error to 0 (so the fix-error term contributes
    nothing), confidence must be non-decreasing as the number of low-
    correlation frames grows. The formula caps the count contribution
    at 10 frames, so 6 → 8 → 10 should hit 0.80 → 0.90 → 0.92."""
    cases = []
    # We carefully choose (engagement, low_count) so that:
    #   * engagement >= 10 (above the short-engagement gate)
    #   * low_fraction > 0.50 (above threshold-A)
    #   * mean_fix_m = 0 (so the fix-error term contributes nothing)
    #   * low frames are NOT in the first 25 % of the engagement span
    #     (so the warmup helper does NOT short-circuit)
    for engagement, n_low in ((10, 6), (14, 8), (18, 10)):
        # Anchor low frames at the END of the engagement so the
        # warmup carve-out cannot suppress the rule.
        lows = list(range(engagement - n_low, engagement))
        real = _build_dsmac_engagement(
            n_frames=engagement, low_indices=lows,
            low_corr=0.5, low_fix_m=0.0, high_fix_m=0.0,
        )
        report = diagnostic.diagnose(real, _build_nominal_log())
        f = next(
            x for x in report.failures if x.code == "dsmac_fix_quality"
        )
        cases.append((n_low, f.confidence))

    confs = [c for _, c in cases]
    assert confs == sorted(confs), (
        f"confidence must rise (or flatten) with low-corr count; "
        f"got {cases}"
    )
    # Concrete values per the formula.
    assert cases[0][1] == pytest.approx(0.80, abs=1e-9)  # 6 low → 0.50 + 0.30
    assert cases[1][1] == pytest.approx(0.90, abs=1e-9)  # 8 low → 0.50 + 0.40
    assert cases[2][1] == pytest.approx(0.92, abs=1e-9)  # 10 low → 0.50 + 0.50 → cap


# ===========================================================================
# 9. Suggested actions carry both new BASELINE keys
# ===========================================================================
def test_suggested_actions_carry_baseline_keys() -> None:
    """The rule must emit two SuggestedAction records:
    ``seeker.dsmac_search_window_px`` (direction = +1, widen the
    matcher's search window) and ``seeker.dsmac_min_correlation``
    (direction = −1, lower the quality floor). Both keys must
    resolve to a ``tuning.BASELINE`` entry so the patch generator
    can apply them — otherwise the action is dropped silently
    downstream."""
    low = list(range(5, 25))
    real = _build_dsmac_engagement(
        n_frames=30, low_indices=low,
        low_corr=0.5, low_fix_m=150.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    f = next(x for x in report.failures if x.code == "dsmac_fix_quality")

    by_key = {a.param_key: a for a in f.suggested_actions}
    assert "seeker.dsmac_search_window_px" in by_key, by_key
    assert "seeker.dsmac_min_correlation" in by_key, by_key
    assert by_key["seeker.dsmac_search_window_px"].direction == pytest.approx(+1.0)
    assert by_key["seeker.dsmac_min_correlation"].direction == pytest.approx(-1.0)

    # Anti-orphan: every key must exist in BASELINE so
    # tuning.generate_patch does not silently drop the action.
    for key in by_key:
        assert key in tuning.BASELINE, (
            f"suggested_action param_key {key!r} is not in "
            "tuning.BASELINE — the action would not resolve to a "
            "tunable knob"
        )

    # Rationales must mention the search window and the correlation
    # floor for tooltip clarity in the UI.
    rationales = " ".join(a.rationale for a in f.suggested_actions).lower()
    assert "search window" in rationales or "window" in rationales
    assert "correlation" in rationales or "fix" in rationales


# ===========================================================================
# 10. Rule is registered in _RULES so diagnose() reaches it
# ===========================================================================
def test_rule_registered_in_rules_tuple() -> None:
    """Without registration the rule lives in module scope but is
    never invoked by ``diagnose()`` — the single most common
    regression for a new rule. Lock it in deterministically and pin
    the absolute position (14th rule overall = index 13) so any
    future reorder of ``_RULES`` surfaces in CI. The ``-1``
    (last-entry) pin and the exact-length count were relaxed when
    J-R9.0-NEW-15 (``_rule_thermal_overload``) landed as the 15th
    rule; ``_RULES[13]`` is the durable invariant for *this* rule's
    test."""
    assert diagnostic._rule_dsmac_fix_quality in diagnostic._RULES
    assert diagnostic._RULES[13] is diagnostic._rule_dsmac_fix_quality
    # At least 14 rules registered (the new rule lands at 14 ⇒ 15
    # total; future additions only grow this floor).
    assert len(diagnostic._RULES) >= 14


# ===========================================================================
# 11. DiagnosticReport.to_dict() round-trip preserves the new code
# ===========================================================================
def test_to_dict_serialises_dsmac_fix_quality() -> None:
    """The JSON wire format used by `/api/gcs/.../diagnose` must
    carry the new failure end-to-end: code, rootCause, severity,
    every evidence row, and the two suggestedActions with their
    paramKey + direction fields."""
    low = list(range(5, 25))
    real = _build_dsmac_engagement(
        n_frames=30, low_indices=low,
        low_corr=0.5, low_fix_m=150.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    payload = report.to_dict()

    entries = [
        f for f in payload["failures"] if f["code"] == "dsmac_fix_quality"
    ]
    assert entries, (
        "dsmac_fix_quality must appear in serialised report; got: "
        f"{[f['code'] for f in payload['failures']]}"
    )
    entry = entries[0]
    assert entry["rootCause"] == "seeker"
    assert entry["severity"] == "warn"
    assert isinstance(entry["evidence"], list) and entry["evidence"]
    flat = " ".join(entry["evidence"])
    for marker in (
        "engagementFrames",
        "lowCorrelationFrames",
        "lowFraction",
        "meanCorrelationPeak",
        "meanFixErrorM",
        "worstFixErrorM",
    ):
        assert marker in flat, (
            f"missing evidence row '{marker}': {entry['evidence']}"
        )
    assert isinstance(entry["suggestedActions"], list)
    assert len(entry["suggestedActions"]) == 2
    action_keys = {a["paramKey"] for a in entry["suggestedActions"]}
    assert action_keys == {
        "seeker.dsmac_search_window_px",
        "seeker.dsmac_min_correlation",
    }


# ===========================================================================
# 12. Co-existence — clutter rule AND dsmac-fix-quality both fire
# ===========================================================================
def test_coexists_with_clutter_overwhelm_rule() -> None:
    """A log that exhibits BOTH a background-clutter-dominated scene
    AND a sustained DSMAC correlation drop should produce BOTH
    failures — neither rule suppresses the other. This is the
    converse of the ``_rule_clutter_overwhelm`` ↔
    ``_rule_seeker_lock_loss`` co-fire pattern from R11.8.4: the
    analyst gets four orthogonal seeker failures (lock-loss,
    clutter, gimbal-stall, dsmac-quality) so the root-cause search
    space narrows by elimination."""
    # 50-frame DSMAC engagement; 30 frames carry corr = 0.5 (low) +
    # 150 m fix error; all 50 frames also flag background SNR > target
    # SNR (12 dB vs 4 dB) so `_seeker_engagement_durations` accumulates
    # > 30 % clutter time. Low frames anchored well past the warmup
    # cutoff (span 49 → cutoff 12).
    low = list(range(15, 45))
    clutter = list(range(50))
    real = _build_dsmac_engagement(
        n_frames=50, low_indices=low,
        clutter_indices=clutter,
        low_corr=0.5, low_fix_m=150.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    codes = {f.code for f in report.failures}
    assert "background_clutter_overwhelm" in codes, (
        f"clutter-overwhelm rule must fire on > 30 % background-"
        f"dominant frames; got codes={codes}"
    )
    assert "dsmac_fix_quality" in codes, (
        f"dsmac-fix-quality rule must fire alongside clutter; got "
        f"codes={codes}"
    )

    # Both record root_cause='seeker' so a downstream failure_analyzer
    # can group them under one subsystem section in the UI.
    seeker_fails = [f for f in report.failures if f.root_cause == "seeker"]
    assert len(seeker_fails) >= 2


# ===========================================================================
# 13. Narration carries EN + AR copy for the new code
# ===========================================================================
def test_narration_has_en_and_ar_blurb_for_dsmac_fix_quality() -> None:
    """Rule #11 (documentation-as-code): every rule that ships a new
    failure code must also ship a Narrative blurb so the operator UI
    can render a localised explanation rather than the raw detail
    sentence. Both copies must name DSMAC so the operator skimming
    the UI immediately recognises the subsystem under discussion."""
    blurb = narration._FAILURE_BLURB.get("dsmac_fix_quality")
    assert blurb is not None, "_FAILURE_BLURB missing dsmac_fix_quality entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 80, "EN blurb too short — must explain the fix"
    assert len(blurb["ar"]) > 80, "AR blurb too short — must explain the fix"

    # Both copies must name DSMAC so the operator immediately
    # recognises the subsystem in the UI.
    assert "dsmac" in blurb["en"].lower()
    assert "dsmac" in blurb["ar"].lower()
    # EN copy must mention either "search window" or "correlation"
    # or "INS" so the next-step direction is obvious from the
    # headline alone.
    en_lower = blurb["en"].lower()
    assert (
        "search window" in en_lower
        or "correlation" in en_lower
        or "ins" in en_lower
    )
