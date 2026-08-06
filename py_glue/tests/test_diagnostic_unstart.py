"""J-R9.0.5 — `_rule_air_breathing_unstart` detects ramjet / scramjet unstart.

The diagnostic engine now knows ten root-cause patterns (post-J-R9.0.5).
This suite proves the air-breathing unstart rule:

  1. Fires when cruise-phase thrust collapses for ≥ 5 consecutive frames
     while fuel is still on board, and yields ``root_cause="propulsion"``
     with ``code="air_breathing_unstart"`` (distinct from
     ``underperformance_propulsion`` and ``premature_burnout``).
  2. Stays silent on a nominal cruise log (no dropout).
  3. Stays silent on a natural burnout (fuel exhausts ⇒ thrust drops,
     but propellant_remaining → 0).
  4. Stays silent on a pure solid-rocket profile (no sustainer plateau
     ⇒ rule's air-breathing detector skips the trace).
  5. Stays silent on under-length logs (< 30 boost frames).
  6. Confidence scales with dropout-run length + envelope_breach events.
  7. Suggests ``propulsion.inlet_capture_margin`` (+) and
     ``gnc.envelope_warning_threshold`` (−) — both new BASELINE params.
  8. Registered in ``_RULES`` and reachable via ``diagnose()``.
  9. ``DiagnosticReport.to_dict()`` serialises the new code correctly.
 10. Does NOT conflict with other R9.0 rules (wind / sensor / actuator /
     software) on co-existence scenarios.
 11. Anti-confounding: if the *expected* log shows the same dropout
     pattern (generator artefact), the rule stays silent.
 12. ``narration._FAILURE_BLURB`` carries the EN + AR text for the new code.

@req SR-DIAG-RAMJET-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import diagnostic, narration, tuning  # noqa: E402


# ---------------------------------------------------------------------------
# Frame fabricators — produce synthetic boost frames with a ramjet-class
# thrust profile (solid-booster spike at t ≈ 0-0.5 s, then a sustainer
# plateau through cruise).  All units match the diagnostic's ``_safe``
# expectations (SI, "thrust" in N, "propellant_remaining" in kg).
# ---------------------------------------------------------------------------

_BOOST_HZ = 20.0  # 50 ms frames
_DT = 1.0 / _BOOST_HZ
_BOOST_PEAK_N = 22_000.0   # solid booster peak thrust
_SUSTAINER_N = 5_000.0     # ramjet cruise thrust
_FUEL_TOTAL_KG = 50.0
_BURNOUT_S = 60.0  # nominal endurance


def _boost_frame(
    t: float,
    *,
    thrust: float,
    fuel_remaining: float,
    speed: float = 800.0,
    alt: float = 12_000.0,
    pitch: float = 90.0,
) -> dict:
    """One air-breathing boost-phase frame.

    Defaults track a Meteor-class cruise sustainer at 12 km / Mach 3.
    """
    return {
        "t": t,
        "thrust": thrust,
        "propellant_remaining": fuel_remaining,
        "mass": 120.0 + fuel_remaining,
        "speed": speed,
        "alt": alt,
        "vz": 0.0,
        "g": 1.0,
        "q": 30_000.0,
        "pitch": pitch,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "mach": speed / 295.0,
        "phase": "boost",
    }


def _coast_frame(t: float, alt: float = 12_000.0) -> dict:
    return {
        "t": t,
        "thrust": 0.0,
        "propellant_remaining": 0.0,
        "mass": 120.0,
        "speed": 600.0,
        "alt": alt,
        "vz": -20.0,
        "g": 1.0,
        "q": 15_000.0,
        "pitch": 80.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "mach": 2.0,
        "phase": "coast",
    }


def _nominal_air_breathing_log(burn_s: float = _BURNOUT_S) -> list[dict]:
    """A ramjet-class cruise: 0.5 s booster spike + flat-top sustainer
    that naturally exhausts fuel at burn_s, then a brief coast."""
    boost_frames: list[dict] = []
    n_boost = int(burn_s / _DT)
    # Total fuel burned linearly across the burn.
    fuel_per_frame = _FUEL_TOTAL_KG / n_boost
    fuel = _FUEL_TOTAL_KG
    for i in range(n_boost):
        t = i * _DT
        # First 10 frames (~0.5 s) are the solid booster spike.
        if i < 10:
            thrust = _BOOST_PEAK_N
        else:
            thrust = _SUSTAINER_N
        fuel = max(_FUEL_TOTAL_KG - fuel_per_frame * i, 0.0)
        boost_frames.append(_boost_frame(t, thrust=thrust, fuel_remaining=fuel))
    coast = [_coast_frame(burn_s + 0.1 * i) for i in range(1, 20)]
    return boost_frames + coast


def _unstart_log(
    burn_s: float = _BURNOUT_S,
    dropout_start_frac: float = 0.50,
    dropout_run: int = 8,
) -> list[dict]:
    """Same air-breathing profile but with a mid-cruise thrust collapse.

    ``dropout_run`` consecutive frames carry thrust ≈ 0 while fuel is
    still on board — the unstart signature the rule should catch.
    """
    frames = _nominal_air_breathing_log(burn_s)
    boost_indices = [i for i, f in enumerate(frames) if f.get("phase") == "boost"]
    if not boost_indices:
        return frames
    start = boost_indices[int(dropout_start_frac * len(boost_indices))]
    for idx in range(start, min(start + dropout_run, len(boost_indices))):
        # Snap thrust ~0 but leave fuel untouched (the model would
        # carry fuel forward, since the inlet failed, not the tank).
        frames[idx] = dict(frames[idx])
        frames[idx]["thrust"] = 100.0  # < 30 % of 5000 N baseline
    return frames


def _solid_only_log(burn_s: float = 4.0) -> list[dict]:
    """Pure solid booster: high thrust for burn_s, then zero (no
    sustainer plateau).  The rule must skip this — there is no inlet."""
    boost_frames: list[dict] = []
    n_boost = int(burn_s / _DT)
    fuel_per_frame = _FUEL_TOTAL_KG / n_boost
    for i in range(n_boost):
        t = i * _DT
        thrust = _BOOST_PEAK_N if i < (n_boost - 5) else 0.0
        fuel = max(_FUEL_TOTAL_KG - fuel_per_frame * i, 0.0)
        boost_frames.append(_boost_frame(t, thrust=thrust, fuel_remaining=fuel))
    coast = [_coast_frame(burn_s + 0.1 * i) for i in range(1, 100)]
    return boost_frames + coast


# ---------------------------------------------------------------------------
# 1. Positive — rule fires on a clean unstart trace.
# ---------------------------------------------------------------------------

def test_rule_fires_on_unstart_trace() -> None:
    real = _unstart_log()
    expected = _nominal_air_breathing_log()
    report = diagnostic.diagnose(real, expected)
    unstart = [
        f for f in report.failures
        if f.code == "air_breathing_unstart"
    ]
    assert unstart, (
        f"expected air-breathing unstart rule to fire on dropout trace; got "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = unstart[0]
    assert f.root_cause == "propulsion"
    assert f.severity == "warn"
    assert 0.40 < f.confidence <= 0.92


# ---------------------------------------------------------------------------
# 2. Negative — nominal cruise.
# ---------------------------------------------------------------------------

def test_rule_silent_on_nominal_cruise() -> None:
    real = _nominal_air_breathing_log()
    expected = _nominal_air_breathing_log()
    report = diagnostic.diagnose(real, expected)
    unstart = [f for f in report.failures if f.code == "air_breathing_unstart"]
    assert not unstart, (
        f"unstart rule must stay silent on a nominal cruise log; got "
        f"{[(f.code, f.confidence) for f in unstart]}"
    )


# ---------------------------------------------------------------------------
# 3. Negative — natural burnout (fuel exhausts ⇒ thrust drops, propellant=0).
# ---------------------------------------------------------------------------

def test_rule_silent_on_natural_burnout() -> None:
    # In _nominal_air_breathing_log, fuel exhausts as t → burn_s and
    # thrust naturally goes to ~ 5 kN until the LAST coast frame; so this
    # is really the same case as nominal — we additionally force the
    # final 5 % of frames to have zero thrust AND zero fuel.
    real = _nominal_air_breathing_log()
    boost_indices = [i for i, f in enumerate(real) if f.get("phase") == "boost"]
    cutoff = int(0.96 * len(boost_indices))
    for idx in boost_indices[cutoff:]:
        real[idx] = dict(real[idx])
        real[idx]["thrust"] = 0.0
        real[idx]["propellant_remaining"] = 0.0
    expected = _nominal_air_breathing_log()
    report = diagnostic.diagnose(real, expected)
    unstart = [f for f in report.failures if f.code == "air_breathing_unstart"]
    assert not unstart, (
        f"unstart rule must not classify a natural burnout (fuel→0) as "
        f"an unstart; got {len(unstart)} failures"
    )


# ---------------------------------------------------------------------------
# 4. Negative — pure solid rocket (no sustainer plateau).
# ---------------------------------------------------------------------------

def test_rule_silent_on_pure_solid_rocket() -> None:
    real = _solid_only_log()
    expected = _solid_only_log()
    report = diagnostic.diagnose(real, expected)
    unstart = [f for f in report.failures if f.code == "air_breathing_unstart"]
    assert not unstart, (
        "unstart rule must skip pure-solid profiles (no air-breathing "
        "inlet to unstart)"
    )


# ---------------------------------------------------------------------------
# 5. Negative — under-length boost (< 30 frames).
# ---------------------------------------------------------------------------

def test_rule_silent_on_short_log() -> None:
    real = _nominal_air_breathing_log()[:25]
    expected = _nominal_air_breathing_log()[:25]
    report = diagnostic.diagnose(real, expected)
    unstart = [f for f in report.failures if f.code == "air_breathing_unstart"]
    assert not unstart


# ---------------------------------------------------------------------------
# 6. Confidence scaling — longer dropout run + envelope_breach events.
# ---------------------------------------------------------------------------

def test_confidence_scales_with_dropout_run() -> None:
    nominal = _nominal_air_breathing_log()
    short = _unstart_log(dropout_run=5)
    long = _unstart_log(dropout_run=12)
    f_short = next(
        (f for f in diagnostic.diagnose(short, nominal).failures
         if f.code == "air_breathing_unstart"),
        None,
    )
    f_long = next(
        (f for f in diagnostic.diagnose(long, nominal).failures
         if f.code == "air_breathing_unstart"),
        None,
    )
    assert f_short is not None
    assert f_long is not None
    assert f_long.confidence >= f_short.confidence, (
        f"longer dropout run must not lower confidence — got "
        f"{f_short.confidence:.3f} short vs {f_long.confidence:.3f} long"
    )


# ---------------------------------------------------------------------------
# 7. Suggested actions point at the new BASELINE params.
# ---------------------------------------------------------------------------

def test_suggested_actions_carry_new_baseline_keys() -> None:
    real = _unstart_log()
    expected = _nominal_air_breathing_log()
    report = diagnostic.diagnose(real, expected)
    failure = next(
        f for f in report.failures if f.code == "air_breathing_unstart"
    )
    keys = {a.param_key for a in failure.suggested_actions}
    assert "propulsion.inlet_capture_margin" in keys
    assert "gnc.envelope_warning_threshold" in keys
    # And both keys must exist in BASELINE — anti-orphan check.
    for k in keys:
        assert k in tuning.BASELINE, (
            f"suggested_action param_key {k!r} is not in tuning.BASELINE — "
            "the action would not resolve to a tunable knob"
        )


# ---------------------------------------------------------------------------
# 8. Rule is registered in _RULES + reachable via diagnose().
# ---------------------------------------------------------------------------

def test_rule_registered_in_rules_tuple() -> None:
    assert diagnostic._rule_air_breathing_unstart in diagnostic._RULES


# ---------------------------------------------------------------------------
# 9. Serialisation round-trip — failure code appears in to_dict().
# ---------------------------------------------------------------------------

def test_to_dict_serialises_air_breathing_unstart() -> None:
    real = _unstart_log()
    expected = _nominal_air_breathing_log()
    report = diagnostic.diagnose(real, expected)
    payload = report.to_dict()
    codes = [f["code"] for f in payload["failures"]]
    assert "air_breathing_unstart" in codes
    failure = next(
        f for f in payload["failures"] if f["code"] == "air_breathing_unstart"
    )
    assert failure["rootCause"] == "propulsion"
    assert failure["severity"] == "warn"
    assert isinstance(failure["evidence"], list) and failure["evidence"]
    assert isinstance(failure["suggestedActions"], list)
    assert len(failure["suggestedActions"]) == 2


# ---------------------------------------------------------------------------
# 10. Co-existence with other R9.0 rules.
# ---------------------------------------------------------------------------

def test_coexists_with_other_r9_rules() -> None:
    """The unstart rule should not block / be blocked by other R9.0 rules
    on a log that triggers both unstart AND another fault — for example,
    a software glitch superimposed on an unstart trace."""
    real = _unstart_log()
    # Inject 6 speed-glitch frames into the boost portion (software rule trigger).
    boost_indices = [i for i, f in enumerate(real) if f.get("phase") == "boost"]
    step = max(1, len(boost_indices) // 8)
    for k in range(6):
        idx = boost_indices[min(step * (k + 1), len(boost_indices) - 1)]
        real[idx] = dict(real[idx])
        real[idx]["speed"] = real[idx]["speed"] + 200.0
    expected = _nominal_air_breathing_log()
    report = diagnostic.diagnose(real, expected)
    codes = {f.code for f in report.failures}
    # Both rules should be able to fire concurrently.
    assert "air_breathing_unstart" in codes
    assert "software_fault" in codes


# ---------------------------------------------------------------------------
# 11. Anti-confounding — symmetric dropouts in real + expected stay silent.
# ---------------------------------------------------------------------------

def test_silent_when_expected_log_shows_same_dropout() -> None:
    real = _unstart_log()
    expected = _unstart_log()  # same artefact on both sides
    report = diagnostic.diagnose(real, expected)
    unstart = [f for f in report.failures if f.code == "air_breathing_unstart"]
    assert not unstart, (
        "unstart rule must treat matching real+expected dropouts as a "
        "generator artefact (anti-confounding clause)"
    )


# ---------------------------------------------------------------------------
# 12. Narration carries en + ar blurbs for the new code.
# ---------------------------------------------------------------------------

def test_narration_has_en_and_ar_blurb() -> None:
    blurb = narration._FAILURE_BLURB.get("air_breathing_unstart")
    assert blurb is not None, "_FAILURE_BLURB missing air_breathing_unstart entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 80, "EN blurb too short — should explain the fix"
    assert len(blurb["ar"]) > 80, "AR blurb too short"
    # Sanity: the term "unstart" / "نفّاث" should appear so operators recognise it.
    assert "unstart" in blurb["en"].lower()
    assert "نفّاث" in blurb["ar"] or "unstart" in blurb["ar"].lower()
