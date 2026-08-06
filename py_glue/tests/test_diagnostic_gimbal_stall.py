"""J-R9.0-NEW — ``_rule_gimbal_stall`` detects sustained gimbal saturation.

This is the **third** seeker-domain diagnostic rule (after
``_rule_seeker_lock_loss`` and ``_rule_clutter_overwhelm`` from R11.8.4).
Where the existing pair attributes lock loss to *signal* problems
(centroid extraction / radiometric clutter), ``_rule_gimbal_stall``
attributes lock loss to a *mechanical* problem — the seeker gimbal
cannot follow the target maneuver because the commanded angle change
per dt exceeds the slew-rate or accel envelope.

The thirteen tests below cover:

  1. Positive — rule fires on a sustained saturation event correlated
     with lock loss (``code="gimbal_stall"`` + ``root_cause="seeker"``).
  2. Negative — engagement present but zero saturation → silent.
  3. Negative — engagement shorter than 10 frames → silent.
  4. Negative — no gimbal-saturation field on any frame → silent.
  5. Saturation without lock loss → severity = ``advice`` (informational).
  6. Saturation correlated with lock loss → severity = ``warn``.
  7. Confidence scales monotonically with the number of saturated frames.
  8. Longest consecutive sat run reported correctly (3 + 7 → 7).
  9. Suggested actions carry the two new BASELINE knobs
     (``gimbal.max_slew_rate_deg_s`` + ``gimbal.damping_ratio``).
 10. Rule is registered in ``_RULES`` so ``diagnose()`` reaches it.
 11. ``DiagnosticReport.to_dict()`` round-trip preserves the new code.
 12. Co-existence — a log that triggers both the lock-loss rule AND the
     gimbal-stall rule yields both failures, not one suppressing the other.
 13. ``narration._FAILURE_BLURB`` carries EN + AR copy for the new code.

@req SR-DIAG-GIMBAL-STALL-001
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
# pure Python and never touches any native binding — stubbing the three
# missing attributes here lets `m13_py.server.diagnostic`,
# `m13_py.server.tuning`, and `m13_py.server.narration` resolve without
# rebuilding the C++ extension. The stub is local to this test module;
# production code is untouched.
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
# diagnostic rules consume:
#
#   seeker_active           — engagement marker (this rule + lock-loss)
#   seeker_locked           — track state (this rule + lock-loss)
#   gimbal_slew_saturated   — mechanical envelope hit flag (THIS RULE)
#   gimbal_slew_saturation_events — optional numeric counter (also accepted)
#
# Keeping the fabricators here (rather than importing from the seeker_rules
# test suite) keeps the two suites independent — a refactor of one frame
# schema does not have to ripple through both files.
# ---------------------------------------------------------------------------

_DT = 0.05  # 20 Hz, matches the simulator's default telemetry rate
_T_START = 5.0  # engagement window begins 5 s into the flight


def _gimbal_frame(
    t: float,
    *,
    seeker_active: bool = True,
    seeker_locked: bool = True,
    gimbal_slew_saturated: Optional[bool] = None,
    gimbal_slew_saturation_events: Optional[int] = None,
    phase: str = "terminal",
    pitch: float = 90.0,
) -> Dict[str, object]:
    """Build one synthetic telemetry frame for the gimbal-stall suite.

    ``gimbal_slew_saturated`` defaults to ``None`` (key omitted entirely)
    so we can exercise the "log without gimbal telemetry" silent branch.
    Pass ``False`` to assert the field is present but unsaturated.
    """
    frame: Dict[str, object] = {
        "t": t,
        "alt": 5.0 * t * t,
        "speed": 10.0 * t,
        "vz": 10.0 * t,
        "g": 1.5,
        "q": 1_000.0 * t,
        "thrust": 800.0,
        "pitch": pitch,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": phase,
        "seeker_active": seeker_active,
        "seeker_locked": seeker_locked,
    }
    if gimbal_slew_saturated is not None:
        frame["gimbal_slew_saturated"] = gimbal_slew_saturated
    if gimbal_slew_saturation_events is not None:
        frame["gimbal_slew_saturation_events"] = gimbal_slew_saturation_events
    return frame


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> List[Dict[str, object]]:
    """Reference log with NO seeker / gimbal telemetry — all seeker rules
    (lock-loss, clutter, gimbal-stall) must stay silent on this trace.

    The same shape as ``_build_nominal_log`` in
    ``test_diagnostic_seeker_rules.py`` so the regression behaviour is
    identical across the seeker rule family.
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


def _build_engagement_with_sat(
    n_frames: int = 100,
    sat_indices: Optional[List[int]] = None,
    unlock_indices: Optional[List[int]] = None,
    sat_uses_counter: bool = False,
    *,
    field_absent: bool = False,
) -> List[Dict[str, object]]:
    """Engagement window of ``n_frames`` at 20 Hz starting at ``_T_START``.

    ``sat_indices``  — frames flagged ``gimbal_slew_saturated=True`` (or
                       ``gimbal_slew_saturation_events=2`` if
                       ``sat_uses_counter=True``).  All other frames carry
                       ``gimbal_slew_saturated=False`` so the field exists
                       per-frame.  Pass ``field_absent=True`` to omit the
                       field entirely on every frame.
    ``unlock_indices`` — frames flagged ``seeker_locked=False``.

    The seeker is active on every frame so the rule's engagement counter
    equals ``n_frames`` directly.
    """
    sat_set = set(sat_indices or [])
    unlock_set = set(unlock_indices or [])
    frames: List[Dict[str, object]] = []
    for i in range(n_frames):
        t = _T_START + i * _DT
        locked = i not in unlock_set
        if field_absent:
            sat_flag = None
            sat_count = None
        elif sat_uses_counter:
            sat_flag = None
            sat_count = 2 if i in sat_set else 0
        else:
            sat_flag = i in sat_set
            sat_count = None
        frames.append(
            _gimbal_frame(
                t,
                seeker_active=True,
                seeker_locked=locked,
                gimbal_slew_saturated=sat_flag,
                gimbal_slew_saturation_events=sat_count,
            )
        )
    return frames


# ===========================================================================
# 1. Positive — rule fires on sustained saturation correlated with lock loss
# ===========================================================================
def test_rule_fires_on_sustained_saturation() -> None:
    """100-frame engagement, 10 saturated frames all coinciding with lock
    loss → rule fires with ``root_cause='seeker'``, ``code='gimbal_stall'``,
    severity='warn' (cond_b satisfied), confidence pushed toward the cap."""
    sat = list(range(10, 20))
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=sat,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    stall = [f for f in report.failures if f.code == "gimbal_stall"]
    assert stall, (
        "expected gimbal-stall rule to fire on 10 sat frames + lock loss; "
        f"got: {[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = stall[0]
    assert f.root_cause == "seeker"
    assert f.severity == "warn"
    # 10 sat (clamped to 8 in the confidence formula) + 100 % lock-loss
    # correlation → 0.50 + 0.40 + 0.20 = 1.10 → capped to 0.92.
    assert f.confidence == pytest.approx(0.92, abs=1e-9)
    # Title + detail must reference the gimbal subsystem so the operator
    # immediately understands the mechanical-envelope framing.
    assert "gimbal" in f.title.lower()
    assert "slew" in f.detail.lower() or "saturat" in f.detail.lower()


# ===========================================================================
# 2. Negative — engagement present but zero saturated frames → silent
# ===========================================================================
def test_rule_silent_on_zero_saturation() -> None:
    """The seeker engages for 100 frames but never reports gimbal
    saturation — the rule must NOT fire even though the channel exists."""
    real = _build_engagement_with_sat(n_frames=100, sat_indices=[])
    report = diagnostic.diagnose(real, _build_nominal_log())

    stall = [f for f in report.failures if f.code == "gimbal_stall"]
    assert not stall, (
        "gimbal-stall rule must stay silent when no frame reports "
        f"saturation; got: {stall}"
    )

    # Helper-level sanity check — the contract is what every downstream
    # rule reads, so lock it in here.
    engagement, sat_frames, locked_sat, longest_run, sat_fraction = (
        diagnostic._seeker_gimbal_telemetry(real)
    )
    assert engagement == 100
    assert sat_frames == 0
    assert locked_sat == 0
    assert longest_run == 0
    assert sat_fraction == 0.0


# ===========================================================================
# 3. Negative — engagement shorter than 10 frames → silent
# ===========================================================================
def test_rule_silent_on_short_engagement() -> None:
    """The rule needs at least 10 engaged frames to assert a sustained
    pattern. Below that gate the rule short-circuits regardless of how
    many of those frames are saturated."""
    # 8 engaged frames, ALL saturated and unlocked — would fire on a
    # 100-frame log, must stay silent here.
    real = _build_engagement_with_sat(
        n_frames=8, sat_indices=list(range(8)), unlock_indices=list(range(8)),
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    stall = [f for f in report.failures if f.code == "gimbal_stall"]
    assert not stall, (
        "gimbal-stall rule must stay silent on engagements shorter than "
        f"10 frames; got: {stall}"
    )


# ===========================================================================
# 4. Negative — no gimbal-saturation field on any frame → silent
# ===========================================================================
def test_rule_silent_when_no_gimbal_field() -> None:
    """Pre-R11.8.2 telemetry frames omit the gimbal channel entirely;
    the rule must stay silent so existing analyse() consumers do not
    suddenly see a flood of false positives after the rule lands."""
    real = _build_engagement_with_sat(n_frames=100, field_absent=True)
    report = diagnostic.diagnose(real, _build_nominal_log())

    stall = [f for f in report.failures if f.code == "gimbal_stall"]
    assert not stall, (
        "gimbal-stall rule must stay silent when no frame carries the "
        f"`gimbal_slew_saturated` field; got: {stall}"
    )

    engagement, sat_frames, *_ = diagnostic._seeker_gimbal_telemetry(real)
    assert engagement == 100
    assert sat_frames == 0


# ===========================================================================
# 5. Saturation without lock loss → severity = "advice"
# ===========================================================================
def test_rule_fires_advice_when_no_lock_loss_correlation() -> None:
    """8 saturated frames, ALL still locked. The threshold-A gate fires
    (sat_frames >= 5), but cond_b (lock-loss correlation > 50 %) does
    NOT, so the verdict is the informational ``advice`` severity rather
    than the actionable ``warn``."""
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=list(range(20, 28)), unlock_indices=[],
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(
        (x for x in report.failures if x.code == "gimbal_stall"),
        None,
    )
    assert f is not None, "rule must fire on 8 sat frames"
    assert f.severity == "advice"
    # 8 sat + 0 % lock-loss correlation → 0.50 + 0.40 + 0 = 0.90.
    assert f.confidence == pytest.approx(0.90, abs=1e-9)


# ===========================================================================
# 6. Saturation correlated with lock loss → severity = "warn"
# ===========================================================================
def test_rule_fires_warn_when_lock_loss_correlated() -> None:
    """8 saturated frames, 5 of them also unlocked → cond_b satisfied
    (5/8 = 62.5 % > 50 %), severity escalates from advice to warn."""
    sat = list(range(20, 28))
    unlock = sat[:5]  # 5 of the 8 sat frames lose lock
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=unlock,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(
        (x for x in report.failures if x.code == "gimbal_stall"),
        None,
    )
    assert f is not None
    assert f.severity == "warn"
    # 8 sat + 62.5 % lock-loss → 0.50 + 0.40 + 0.10 * 0.125 * 4 = 0.95 → 0.92.
    assert f.confidence == pytest.approx(0.92, abs=1e-9)


# ===========================================================================
# 7. Confidence scales monotonically with the number of saturated frames
# ===========================================================================
def test_confidence_scales_with_sat_frame_count() -> None:
    """Holding lock-loss correlation fixed (zero, to isolate the count
    term), confidence must be non-decreasing as the number of saturated
    frames grows. The confidence formula caps the count contribution at
    8 frames, so 8 → 10 → 15 should all flatten at 0.90."""
    cases = []
    for n_sat in (5, 7, 10):
        real = _build_engagement_with_sat(
            n_frames=100,
            sat_indices=list(range(20, 20 + n_sat)),
            unlock_indices=[],
        )
        report = diagnostic.diagnose(real, _build_nominal_log())
        f = next(x for x in report.failures if x.code == "gimbal_stall")
        cases.append((n_sat, f.confidence))

    # Monotonic non-decreasing.
    confs = [c for _, c in cases]
    assert confs == sorted(confs), (
        f"confidence must rise (or flatten) with sat count; got {cases}"
    )
    # Concrete values per the formula.
    assert cases[0][1] == pytest.approx(0.75, abs=1e-9)  # 5 sat → 0.50 + 0.25
    assert cases[1][1] == pytest.approx(0.85, abs=1e-9)  # 7 sat → 0.50 + 0.35
    assert cases[2][1] == pytest.approx(0.90, abs=1e-9)  # 10 sat → cap at 8


# ===========================================================================
# 8. Longest consecutive sat run reported correctly (3 + 7 → 7)
# ===========================================================================
def test_longest_run_evidence_correct() -> None:
    """Two saturation runs (3 frames + 7 frames) separated by an
    unsaturated engaged frame. The ``worstConsecutiveSatRun`` evidence
    field must report 7, not the total count (10) and not 3 (first run)."""
    run_a = list(range(20, 23))          # 3 sat frames
    # idx 23 stays engaged but unsaturated (resets current_run to 0)
    run_b = list(range(24, 31))          # 7 sat frames
    sat = run_a + run_b
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=sat,
    )

    # Helper-level contract first.
    engagement, sat_frames, locked_sat, longest_run, sat_fraction = (
        diagnostic._seeker_gimbal_telemetry(real)
    )
    assert engagement == 100
    assert sat_frames == 10
    assert locked_sat == 10
    assert longest_run == 7
    assert sat_fraction == pytest.approx(0.10, abs=1e-9)

    # End-to-end through diagnose() — the evidence row must carry "7".
    report = diagnostic.diagnose(real, _build_nominal_log())
    f = next(x for x in report.failures if x.code == "gimbal_stall")
    run_evidence = [e for e in f.evidence if "worstConsecutiveSatRun" in e]
    assert run_evidence, f"missing worstConsecutiveSatRun row: {f.evidence}"
    assert run_evidence[0].endswith(" 7"), run_evidence[0]


# ===========================================================================
# 9. Suggested actions carry both new BASELINE keys
# ===========================================================================
def test_suggested_actions_carry_baseline_keys() -> None:
    """The rule must emit two SuggestedAction records:
    ``gimbal.max_slew_rate_deg_s`` (direction = +1) and
    ``gimbal.damping_ratio`` (direction = -1). Both keys must resolve to
    a ``tuning.BASELINE`` entry so the patch generator can apply them."""
    sat = list(range(10, 20))
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=sat,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    f = next(x for x in report.failures if x.code == "gimbal_stall")

    by_key = {a.param_key: a for a in f.suggested_actions}
    assert "gimbal.max_slew_rate_deg_s" in by_key, by_key
    assert "gimbal.damping_ratio" in by_key, by_key
    assert by_key["gimbal.max_slew_rate_deg_s"].direction == pytest.approx(+1.0)
    assert by_key["gimbal.damping_ratio"].direction == pytest.approx(-1.0)

    # Anti-orphan: every key must exist in BASELINE so tuning.generate_patch
    # does not silently drop the action.
    for key in by_key:
        assert key in tuning.BASELINE, (
            f"suggested_action param_key {key!r} is not in tuning.BASELINE — "
            "the action would not resolve to a tunable knob"
        )

    # Rationales must mention the mechanical envelope for tooltip clarity.
    rationales = " ".join(a.rationale for a in f.suggested_actions).lower()
    assert "slew" in rationales
    assert "damping" in rationales


# ===========================================================================
# 10. Rule is registered in _RULES so diagnose() reaches it
# ===========================================================================
def test_rule_registered_in_rules_tuple() -> None:
    """Without registration the rule lives in module scope but is never
    invoked by ``diagnose()`` — the single most common regression for a
    new rule. Lock it in deterministically."""
    assert diagnostic._rule_gimbal_stall in diagnostic._RULES


# ===========================================================================
# 11. DiagnosticReport.to_dict() round-trip preserves the new code
# ===========================================================================
def test_to_dict_serialises_gimbal_stall() -> None:
    """The JSON wire format used by `/api/gcs/.../diagnose` must carry
    the new failure end-to-end: code, rootCause, severity, evidence
    list (non-empty), and suggestedActions list (length 2)."""
    sat = list(range(10, 20))
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=sat,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    payload = report.to_dict()

    entries = [f for f in payload["failures"] if f["code"] == "gimbal_stall"]
    assert entries, (
        "gimbal_stall must appear in serialised report; got: "
        f"{[f['code'] for f in payload['failures']]}"
    )
    entry = entries[0]
    assert entry["rootCause"] == "seeker"
    assert entry["severity"] == "warn"
    assert isinstance(entry["evidence"], list) and entry["evidence"]
    # Every required evidence row is present.
    flat = " ".join(entry["evidence"])
    for marker in (
        "engagementFrames",
        "saturatedFrames",
        "saturatedFraction",
        "lockLossDuringSatRatio",
        "worstConsecutiveSatRun",
    ):
        assert marker in flat, f"missing evidence row '{marker}': {entry['evidence']}"
    assert isinstance(entry["suggestedActions"], list)
    assert len(entry["suggestedActions"]) == 2
    action_keys = {a["paramKey"] for a in entry["suggestedActions"]}
    assert action_keys == {"gimbal.max_slew_rate_deg_s", "gimbal.damping_ratio"}


# ===========================================================================
# 12. Co-existence — the lock-loss rule AND the gimbal-stall rule both fire
# ===========================================================================
def test_coexists_with_seeker_lock_loss_rule() -> None:
    """A log that exhibits BOTH a long lock-loss period AND a sustained
    gimbal saturation event should produce BOTH failures — neither rule
    suppresses the other. This is the converse of the
    `_rule_clutter_overwhelm` <-> `_rule_seeker_lock_loss` co-fire
    pattern from R11.8.4: the analyst can compare the three rules side
    by side to attribute lock loss to mechanical, radiometric, or
    geometric causes."""
    # 100-frame engagement, 70 frames unlocked (lock-loss ratio = 70 %),
    # 8 of those unlocked frames are also gimbal-saturated.
    unlock = list(range(0, 70))
    sat = list(range(40, 48))  # 8 sat frames, all inside the unlock window
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=unlock,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    codes = {f.code for f in report.failures}
    assert "seeker_lock_instability" in codes, (
        f"lock-loss rule must fire on 70 % unlock; got codes={codes}"
    )
    assert "gimbal_stall" in codes, (
        f"gimbal-stall rule must fire alongside lock-loss; got codes={codes}"
    )

    # And both record root_cause='seeker' so the failure_analyzer
    # downstream can group them under one subsystem section.
    seeker_fails = [f for f in report.failures if f.root_cause == "seeker"]
    assert len(seeker_fails) >= 2


# ===========================================================================
# 13. Narration carries EN + AR copy for the new code
# ===========================================================================
def test_narration_has_en_and_ar_blurb_for_gimbal_stall() -> None:
    """Rule #11 (documentation-as-code): every rule that ships a new
    failure code must also ship a Narrative blurb so the operator UI
    can render a localised explanation rather than the raw detail."""
    blurb = narration._FAILURE_BLURB.get("gimbal_stall")
    assert blurb is not None, "_FAILURE_BLURB missing gimbal_stall entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 80, "EN blurb too short — must explain the fix"
    assert len(blurb["ar"]) > 80, "AR blurb too short — must explain the fix"

    # Both copies must name the gimbal so an operator skimming the UI
    # immediately recognises the subsystem under discussion.
    assert "gimbal" in blurb["en"].lower()
    assert "gimbal" in blurb["ar"].lower()
    # And the EN copy must mention either "slew" or the corrective term
    # "damping" so the next step is obvious from the headline alone.
    en_lower = blurb["en"].lower()
    assert "slew" in en_lower or "damping" in en_lower


# ===========================================================================
# Bonus — numeric counter form of the saturation channel also triggers
#
# Not part of the 13-test budget; defensive extension that locks the
# helper's contract for the `gimbal_slew_saturation_events` integer
# fallback documented in the rule's docstring.
# ===========================================================================
def test_numeric_counter_form_triggers_rule() -> None:
    """`gimbal_slew_saturation_events >= 1` is an accepted alternative
    encoding for the same physical event — exercise it end-to-end."""
    sat = list(range(10, 20))
    real = _build_engagement_with_sat(
        n_frames=100, sat_indices=sat, unlock_indices=sat,
        sat_uses_counter=True,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    stall = [f for f in report.failures if f.code == "gimbal_stall"]
    assert stall, (
        "rule must accept the numeric `gimbal_slew_saturation_events` "
        "channel as an equivalent saturation flag"
    )
