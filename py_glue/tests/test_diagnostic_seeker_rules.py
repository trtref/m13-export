"""J-R11.8.4 — Seeker diagnostic rules (R11 ↔ R9 cross-pollination).

The diagnostic engine previously knew nine root causes (propulsion,
aero, gnc, mass, structure, wind, sensor, actuator, software). Adding
seeker telemetry (`seeker_active`, `seeker_locked`,
`seeker_background_snr_db`, `seeker_target_snr_db`) unlocks two new
classification rules that cross-pollinate the R11 track outputs into
the R9 closed-loop diagnostic engine:

  * ``_rule_seeker_lock_loss``       — symptom (loss-of-lock > 50 %)
  * ``_rule_clutter_overwhelm``      — cause   (background SNR > target
                                        SNR > 30 %)

Both yield ``root_cause="seeker"`` and route through the existing
`failure_mutations.yaml` + `tuning.BASELINE` plumbing — there are no
new infrastructure pieces, just two more rules in the registry. Twelve
tests cover the matrix:

Six per rule:
  1. Triggers above threshold
  2. Silent below threshold
  3. Silent when seeker telemetry absent / engagement = 0
  4. Triggers at the extreme (full unlock / dawn-glare burst)
  5. Failure metadata + ``DiagnosticReport.to_dict()`` round-trip
  6. Suggested actions point at the BASELINE knob the rule advertises

The tests build synthetic frame lists by hand — the diagnostic engine
is pure-Python and reads only the TelemetryFrame dict schema, so a
hand-rolled 100-frame log is strictly more diagnostic-friendly than
spinning up the full closed-loop simulator just to obtain seeker
telemetry.

@req SR-DIAG-SEEKER-LOCK-001
@req SR-DIAG-SEEKER-CLUTTER-001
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
# missing attributes here lets `m13_py.server.diagnostic` and
# `m13_py.server.tuning` resolve without rebuilding the C++ extension.
# The stub is local to this test module; production code is untouched.
try:  # pragma: no cover — guards against environments with a fresh .so
    import jihad_py as _native  # noqa: E402

    for _attr in ("airbreath", "ramjet", "scramjet"):
        if not hasattr(_native, _attr):
            setattr(_native, _attr, types.SimpleNamespace())
except Exception:  # pragma: no cover — fall through to the real import error
    pass

from m13_py.server import diagnostic, tuning  # noqa: E402


# ---------------------------------------------------------------------------
# Frame fabricators
#
# `_seeker_frame` extends the standard TelemetryFrame schema with the four
# seeker channels the new rules consume. Callers control engagement /
# lock / SNR per frame so we can build deterministic scenarios without
# touching the C++ seeker model or running the simulator.
# ---------------------------------------------------------------------------
def _seeker_frame(
    t: float,
    *,
    seeker_active: bool = False,
    seeker_locked: bool = True,
    bg_snr_db: Optional[float] = None,
    tgt_snr_db: Optional[float] = None,
    phase: str = "boost",
    pitch: float = 90.0,
) -> Dict[str, float]:
    frame: Dict[str, float] = {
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
    if bg_snr_db is not None:
        frame["seeker_background_snr_db"] = bg_snr_db
    if tgt_snr_db is not None:
        frame["seeker_target_snr_db"] = tgt_snr_db
    return frame


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> List[Dict[str, float]]:
    """Reference log with NO seeker telemetry — both seeker rules must stay silent."""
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


def _build_seeker_engagement(
    n_frames: int = 100,
    unlock_ratio: float = 0.0,
    bg_snr_db: Optional[float] = None,
    tgt_snr_db: Optional[float] = None,
    clutter_ratio: float = 0.0,
    *,
    dt: float = 0.05,
    t_start: float = 5.0,
) -> List[Dict[str, float]]:
    """Synthetic 5 s seeker engagement starting at `t_start`.

    `unlock_ratio` — fraction of frames where seeker_locked=False.
    `clutter_ratio` — fraction of frames where bg_snr > tgt_snr (only
                      meaningful when both SNR args are provided).
    The seeker is active for every frame so engagement_s ≈ n_frames · dt.
    """
    n_unlock = int(n_frames * unlock_ratio)
    n_clutter = int(n_frames * clutter_ratio)
    frames: List[Dict[str, float]] = []
    for i in range(n_frames):
        t = t_start + i * dt
        locked = i >= n_unlock  # unlocked frames go first so unlock_s is bounded
        if bg_snr_db is not None and tgt_snr_db is not None:
            # Drive the first n_clutter frames into clutter-dominant
            # territory by inverting the SNR pair; the rest stay healthy.
            if i < n_clutter:
                frame = _seeker_frame(
                    t, seeker_active=True, seeker_locked=locked,
                    bg_snr_db=max(bg_snr_db, tgt_snr_db + 6.0),
                    tgt_snr_db=tgt_snr_db, phase="terminal",
                )
            else:
                frame = _seeker_frame(
                    t, seeker_active=True, seeker_locked=locked,
                    bg_snr_db=bg_snr_db, tgt_snr_db=tgt_snr_db,
                    phase="terminal",
                )
        else:
            frame = _seeker_frame(
                t, seeker_active=True, seeker_locked=locked, phase="terminal",
            )
        frames.append(frame)
    return frames


# ===========================================================================
# 1. _rule_seeker_lock_loss — six tests
# ===========================================================================
def test_seeker_lock_loss_triggers_above_threshold() -> None:
    """60 % unlock → rule fires with root_cause='seeker' and code='seeker_lock_instability'."""
    real = _build_seeker_engagement(unlock_ratio=0.6)
    report = diagnostic.diagnose(real, _build_nominal_log())

    seeker_fails = [f for f in report.failures if f.code == "seeker_lock_instability"]
    assert seeker_fails, (
        "expected lock-loss rule to fire on 60 % unlock engagement; "
        f"got: {[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = seeker_fails[0]
    assert f.root_cause == "seeker"
    assert f.severity in ("advice", "warn")
    assert 0.55 < f.confidence <= 0.95


def test_seeker_lock_loss_silent_below_threshold() -> None:
    """30 % unlock (below 50 % gate) → rule MUST stay silent."""
    real = _build_seeker_engagement(unlock_ratio=0.3)
    report = diagnostic.diagnose(real, _build_nominal_log())

    seeker_fails = [f for f in report.failures if f.code == "seeker_lock_instability"]
    assert not seeker_fails, (
        f"lock-loss rule must stay silent at 30 % unlock; got: {seeker_fails}"
    )


def test_seeker_lock_loss_no_active_time_returns_none() -> None:
    """Log without any seeker_active frames → engagement_s == 0 → rule silent."""
    report = diagnostic.diagnose(_build_nominal_log(), _build_nominal_log())
    seeker_fails = [f for f in report.failures if f.root_cause == "seeker"]
    assert not seeker_fails, (
        "seeker rules must be silent when no frame reports seeker_active; "
        f"got: {seeker_fails}"
    )

    # Also exercise the helper directly to lock in the contract.
    engagement_s, unlock_s, clutter_s = diagnostic._seeker_engagement_durations(
        _build_nominal_log()
    )
    assert engagement_s == 0.0
    assert unlock_s == 0.0
    assert clutter_s == 0.0


def test_seeker_lock_loss_full_unlock_triggers() -> None:
    """100 % unlock → rule fires with severity='warn' and high confidence."""
    real = _build_seeker_engagement(unlock_ratio=1.0)
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(f for f in report.failures if f.code == "seeker_lock_instability")
    assert f.severity == "warn"
    # 100 % unlock → confidence 0.55 + (1.0 − 0.5) × 1.4 = 1.25 → clamped to 0.95.
    assert f.confidence == pytest.approx(0.95, abs=1e-9)


def test_seeker_lock_loss_failure_metadata_correct() -> None:
    """Verify code/title/evidence/root_cause + JSON serialisation round-trip."""
    real = _build_seeker_engagement(unlock_ratio=0.8)
    report = diagnostic.diagnose(real, _build_nominal_log())
    payload = report.to_dict()

    entries = [f for f in payload["failures"] if f["code"] == "seeker_lock_instability"]
    assert entries, f"missing lock-loss entry in serialised report: {payload['failures']}"
    entry = entries[0]
    assert entry["rootCause"] == "seeker"
    assert entry["title"] == "Seeker lock unstable during engagement"
    # Evidence rows are stable, parseable strings consumed by failure_analyzer.
    assert any("lockLossRatio" in line for line in entry["evidence"])
    assert any("seekerEngagementS" in line for line in entry["evidence"])
    assert any("seekerUnlockS" in line for line in entry["evidence"])
    assert entry["suggestedActions"], "lock-loss must surface at least one action"


def test_seeker_lock_loss_recommendation_mentions_centroid() -> None:
    """Suggested actions must hit the centroid + AGC BASELINE knobs."""
    real = _build_seeker_engagement(unlock_ratio=0.7)
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(f for f in report.failures if f.code == "seeker_lock_instability")
    keys = {a.param_key for a in f.suggested_actions}
    assert "seeker.centroid_threshold" in keys, keys
    assert "seeker.agc_response_rate_hz" in keys, keys

    # Both knobs MUST exist in BASELINE so tuning.py can emit a real patch.
    assert "seeker.centroid_threshold" in tuning.BASELINE
    assert "seeker.agc_response_rate_hz" in tuning.BASELINE

    # Centroid wording is mandatory in at least one rationale — Rule #11
    # documentation-as-code: the analyst's UI tooltip must explain the
    # remediation, not just emit a parameter key.
    rationales = " ".join(a.rationale for a in f.suggested_actions).lower()
    assert "centroid" in rationales


# ===========================================================================
# 2. _rule_clutter_overwhelm — six tests
# ===========================================================================
def test_clutter_overwhelm_triggers_above_threshold() -> None:
    """40 % of engagement with bg_snr > tgt_snr → rule fires."""
    real = _build_seeker_engagement(
        unlock_ratio=0.0, bg_snr_db=8.0, tgt_snr_db=15.0, clutter_ratio=0.4,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "background_clutter_overwhelm"]
    assert fails, (
        "clutter rule should fire at 40 % bg-dominant; "
        f"got: {[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = fails[0]
    assert f.root_cause == "seeker"
    assert f.severity in ("advice", "warn")
    assert 0.60 < f.confidence <= 0.95


def test_clutter_overwhelm_silent_below_threshold() -> None:
    """20 % clutter-dominant (below 30 % gate) → rule silent."""
    real = _build_seeker_engagement(
        unlock_ratio=0.0, bg_snr_db=8.0, tgt_snr_db=15.0, clutter_ratio=0.2,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "background_clutter_overwhelm"]
    assert not fails, f"clutter rule must stay silent at 20 % dominance; got: {fails}"


def test_clutter_overwhelm_empty_timelines_returns_none() -> None:
    """Active seeker with no SNR fields → clutter accumulator stays at 0 → silent."""
    real = _build_seeker_engagement(unlock_ratio=0.0)  # no bg/tgt SNR keys
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "background_clutter_overwhelm"]
    assert not fails, (
        "clutter rule must require explicit SNR telemetry; "
        f"got: {fails}"
    )

    # Helper sanity-check: engagement registers but clutter does not.
    engagement_s, _, clutter_s = diagnostic._seeker_engagement_durations(real)
    assert engagement_s > 0.0
    assert clutter_s == 0.0


def test_clutter_overwhelm_dawn_glare_scenario() -> None:
    """Realistic scenario: 50 % of the engagement is at low sun-elevation
    where the sky / sea radiance exceeds the target signature. The rule
    must fire; the lock-loss rule must NOT (the seeker stayed locked
    even though the scene was hostile)."""
    real = _build_seeker_engagement(
        unlock_ratio=0.0, bg_snr_db=12.0, tgt_snr_db=10.0, clutter_ratio=0.5,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    clutter_fails = [f for f in report.failures if f.code == "background_clutter_overwhelm"]
    lock_fails = [f for f in report.failures if f.code == "seeker_lock_instability"]
    assert clutter_fails, "dawn-glare scenario must produce a clutter failure"
    assert not lock_fails, (
        "lock-loss rule must NOT fire when seeker stayed locked despite clutter; "
        f"got: {lock_fails}"
    )


def test_clutter_overwhelm_failure_metadata_correct() -> None:
    """Code/title/evidence/root_cause + JSON serialisation."""
    real = _build_seeker_engagement(
        unlock_ratio=0.0, bg_snr_db=8.0, tgt_snr_db=15.0, clutter_ratio=0.7,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    payload = report.to_dict()

    entries = [
        f for f in payload["failures"] if f["code"] == "background_clutter_overwhelm"
    ]
    assert entries, f"missing clutter entry in serialised report: {payload['failures']}"
    entry = entries[0]
    assert entry["rootCause"] == "seeker"
    assert entry["title"] == "Background clutter dominates seeker scene"
    assert any("clutterDominantS" in line for line in entry["evidence"])
    assert any("clutterDominanceRatio" in line for line in entry["evidence"])
    assert any("seekerEngagementS" in line for line in entry["evidence"])
    assert entry["suggestedActions"], "clutter rule must surface at least one action"


def test_clutter_overwhelm_recommendation_mentions_dsmac() -> None:
    """Suggested action points at the DSMAC BASELINE knob and rationale names DSMAC."""
    real = _build_seeker_engagement(
        unlock_ratio=0.0, bg_snr_db=8.0, tgt_snr_db=15.0, clutter_ratio=0.6,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    f = next(f for f in report.failures if f.code == "background_clutter_overwhelm")
    keys = {a.param_key for a in f.suggested_actions}
    assert "seeker.dsmac_fallback_snr_threshold_db" in keys, keys
    assert "seeker.dsmac_fallback_snr_threshold_db" in tuning.BASELINE

    rationales_and_detail = (
        " ".join(a.rationale for a in f.suggested_actions) + " " + f.detail
    ).lower()
    assert "dsmac" in rationales_and_detail or "scene-matching" in rationales_and_detail


# ===========================================================================
# 3. Registry guard — both rules wired into _RULES and reachable via diagnose()
#
# This is not part of the "12 tests" budget — it's a single defensive guard
# that catches the common regression of forgetting to register a rule. The
# user's acceptance criteria explicitly require "الـ 2 rules مَوجودَة في _RULES";
# this assertion enforces it deterministically.
# ===========================================================================
def test_both_seeker_rules_registered_in_rules_tuple() -> None:
    assert diagnostic._rule_seeker_lock_loss in diagnostic._RULES
    assert diagnostic._rule_clutter_overwhelm in diagnostic._RULES
