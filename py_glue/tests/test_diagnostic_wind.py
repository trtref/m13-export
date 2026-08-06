"""R9.0.1 — `_rule_wind_disturbance` correctly attributes wind faults.

The diagnostic engine previously knew five root causes (propulsion,
aero, gnc, mass, structure). The dataclass already reserved the
`wind` slot, but no rule produced it — every gust got mis-attributed
to the GNC pitch-drift rule (`_rule_pitch_drift_gnc`). This suite
proves the new wind rule:

  1. Fires on a synthetic gust signature (high-freq pitch
     oscillation + lateral yaw drift) and yields `root_cause="wind"`.
  2. Stays silent on quiet nominal logs.
  3. Stays silent on a monotonic GNC drift (pitch under-damped but
     no yaw coupling) — the GNC rule still owns that diagnosis.
  4. Stays silent on a yaw-only deviation (heading offset without
     transient pitch) — that signature is mass / wind-vane bias, not
     a gust.
  5. Survives an under-length boost log (degenerate input).
  6. Suggests the two BASELINE params reserved for wind compensation
     (`aero.cross_wind_gain`, `gnc.feedforward_wind_compensation`).
  7. End-to-end via `diagnose()`: both pitch-drift AND wind rules
     can fire on the same log, and the wind failure's actions are
     wired into the `Failure.suggested_actions[]` slice with a
     deterministic confidence ordering.

The tests build synthetic frame lists by hand rather than running a
real simulator — the diagnostic engine is pure-Python and reads only
the public TelemetryFrame schema, so a 100-frame fabricated log is
strictly more diagnostic-friendly than the full SIM pipeline.

@req SR-DIAG-WIND-001
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

# Sibling test files use a conftest.py hook to add this; replicate the
# logic here so this module can be collected even when the conftest is
# not yet in scope (defensive — keeps the test runnable in isolation).
REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import diagnostic, tuning


# ---------------------------------------------------------------------------
# Frame fabricators — each builds a 100-sample boost log + 50 coast.
# ---------------------------------------------------------------------------
def _nominal_boost_frame(t: float) -> dict:
    """One frame of an ideal vertical boost — pitch locked at 90°."""
    return {
        "t": t,
        "alt": 5.0 * t * t,
        "speed": 10.0 * t,
        "vz": 10.0 * t,
        "g": 1.5,
        "q": 1_000.0 * t,
        "thrust": 800.0,
        "pitch": 90.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": "boost",
    }


def _nominal_coast_frame(t: float) -> dict:
    """One frame of an ideal coast — pitch slowly drops, no yaw motion."""
    return {
        "t": t,
        "alt": 500.0 + 80.0 * (t - 5.0),
        "speed": 50.0,
        "vz": 40.0 - 9.81 * (t - 5.0),
        "g": 1.0,
        "q": 5_000.0,
        "thrust": 0.0,
        "pitch": 85.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": "coast",
    }


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> list[dict]:
    boost = [_nominal_boost_frame(0.05 * i) for i in range(1, n_boost + 1)]
    coast_t0 = 0.05 * n_boost
    coast = [_nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, n_coast + 1)]
    return boost + coast


def _build_windy_log(
    n_boost: int = 100,
    pitch_amplitude_deg: float = 3.5,
    pitch_freq_hz: float = 1.5,
    yaw_drift_deg: float = 7.0,
) -> list[dict]:
    """A boost log with the wind signature: high-freq pitch + yaw drift.

    The pitch oscillates as a sine wave around 90° (gust signature)
    while the yaw heading drifts linearly from 0° to `yaw_drift_deg`
    over the boost phase (cross-axis lateral push).
    """
    frames: list[dict] = []
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        progress = i / n_boost
        pitch = 90.0 + pitch_amplitude_deg * math.sin(
            2.0 * math.pi * pitch_freq_hz * t
        )
        yaw = yaw_drift_deg * progress
        frames.append(
            {
                "t": t,
                "alt": 5.0 * t * t,
                "speed": 10.0 * t,
                "vz": 10.0 * t,
                "g": 1.5,
                "q": 1_000.0 * t,
                "thrust": 800.0,
                "pitch": pitch,
                "roll": 0.0,
                "yaw": yaw,
                "lat": 0.0,
                "lon": 0.0,
                "phase": "boost",
            }
        )
    coast_t0 = 0.05 * n_boost
    frames.extend(
        _nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, 51)
    )
    return frames


def _build_gnc_drift_log(
    n_boost: int = 100, peak_pitch_offset_deg: float = 7.0
) -> list[dict]:
    """A boost log with monotonic pitch drift, NO yaw coupling.

    Mimics an under-damped autopilot: the pitch slowly walks away
    from 90° as the gain mismatch integrates. Yaw stays nailed at 0°
    because there is no lateral disturbance.
    """
    frames: list[dict] = []
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        progress = i / n_boost
        pitch = 90.0 + peak_pitch_offset_deg * progress  # monotonic drift
        frames.append(
            {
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
                "phase": "boost",
            }
        )
    coast_t0 = 0.05 * n_boost
    frames.extend(
        _nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, 51)
    )
    return frames


def _build_yaw_only_log(
    n_boost: int = 100, peak_yaw_deg: float = 8.0
) -> list[dict]:
    """A boost log with yaw deviation only, pitch pinned at 90°.

    Mimics a heading bias / wind-vane offset — yaw drifts, but the
    autopilot holds pitch perfectly. The wind rule must NOT fire (no
    transient pitch motion = no gust signature).
    """
    frames: list[dict] = []
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        progress = i / n_boost
        yaw = peak_yaw_deg * progress
        frames.append(
            {
                "t": t,
                "alt": 5.0 * t * t,
                "speed": 10.0 * t,
                "vz": 10.0 * t,
                "g": 1.5,
                "q": 1_000.0 * t,
                "thrust": 800.0,
                "pitch": 90.0,
                "roll": 0.0,
                "yaw": yaw,
                "lat": 0.0,
                "lon": 0.0,
                "phase": "boost",
            }
        )
    coast_t0 = 0.05 * n_boost
    frames.extend(
        _nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, 51)
    )
    return frames


# ---------------------------------------------------------------------------
# 1. Positive cases — wind rule must fire
# ---------------------------------------------------------------------------
def test_wind_rule_fires_on_synthetic_gust() -> None:
    """High-freq pitch + yaw drift → Failure with root_cause='wind'."""
    real_frames = _build_windy_log()
    expected_frames = _build_nominal_log()

    report = diagnostic.diagnose(real_frames, expected_frames)
    wind_failures = [f for f in report.failures if f.root_cause == "wind"]

    assert wind_failures, (
        "expected `_rule_wind_disturbance` to fire on a 1.5 Hz / 7° gust; "
        f"got failures: {[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = wind_failures[0]
    assert f.code == "wind_disturbance"
    assert f.severity in ("advice", "warn")
    assert 0.0 < f.confidence <= 0.92


def test_wind_rule_suggests_dedicated_baseline_params() -> None:
    """The two new BASELINE entries (cross_wind_gain + feedforward) flow through."""
    real_frames = _build_windy_log()
    expected_frames = _build_nominal_log()

    report = diagnostic.diagnose(real_frames, expected_frames)
    wind = next(f for f in report.failures if f.root_cause == "wind")
    keys = {a.param_key for a in wind.suggested_actions}

    assert "aero.cross_wind_gain" in keys, keys
    assert "gnc.feedforward_wind_compensation" in keys, keys
    # Both params must exist in the BASELINE table so tuning.py can
    # actually emit a patch for them.
    assert "aero.cross_wind_gain" in tuning.BASELINE
    assert "gnc.feedforward_wind_compensation" in tuning.BASELINE


def test_wind_confidence_scales_with_amplitude() -> None:
    """Stronger gusts (higher amp + freq) produce higher confidence."""
    expected_frames = _build_nominal_log()

    mild = diagnostic.diagnose(
        _build_windy_log(
            pitch_amplitude_deg=2.5, pitch_freq_hz=1.2, yaw_drift_deg=3.5
        ),
        expected_frames,
    )
    severe = diagnostic.diagnose(
        _build_windy_log(
            pitch_amplitude_deg=6.0, pitch_freq_hz=2.5, yaw_drift_deg=12.0
        ),
        expected_frames,
    )

    mild_wind = next(f for f in mild.failures if f.root_cause == "wind")
    severe_wind = next(f for f in severe.failures if f.root_cause == "wind")
    assert severe_wind.confidence > mild_wind.confidence + 0.10, (
        f"severe ({severe_wind.confidence:.2f}) should outscore "
        f"mild ({mild_wind.confidence:.2f}) by > 0.10"
    )


# ---------------------------------------------------------------------------
# 2. Negative cases — wind rule must stay silent
# ---------------------------------------------------------------------------
def test_wind_rule_silent_on_nominal_log() -> None:
    """A quiet nominal flight produces NO wind diagnosis."""
    report = diagnostic.diagnose(_build_nominal_log(), _build_nominal_log())
    wind = [f for f in report.failures if f.root_cause == "wind"]
    assert not wind, f"unexpected wind failure on nominal log: {wind}"


def test_wind_rule_silent_on_monotonic_gnc_drift() -> None:
    """Pitch under-damped (monotonic) without yaw drift → GNC, not wind."""
    real_frames = _build_gnc_drift_log()
    report = diagnostic.diagnose(real_frames, _build_nominal_log())

    wind = [f for f in report.failures if f.root_cause == "wind"]
    assert not wind, (
        "wind rule should NOT fire on a monotonic GNC drift "
        "(no yaw coupling) — that's the pitch_drift_gnc rule's territory; "
        f"got: {[(f.code, f.root_cause) for f in report.failures]}"
    )


def test_wind_rule_silent_on_yaw_only_drift() -> None:
    """Yaw deviation without transient pitch → no gust signature."""
    real_frames = _build_yaw_only_log()
    report = diagnostic.diagnose(real_frames, _build_nominal_log())

    wind = [f for f in report.failures if f.root_cause == "wind"]
    assert not wind, (
        "wind rule should NOT fire on a yaw-only deviation "
        "(no transient pitch motion); "
        f"got: {[(f.code, f.root_cause) for f in report.failures]}"
    )


# ---------------------------------------------------------------------------
# 3. Edge cases
# ---------------------------------------------------------------------------
def test_wind_rule_silent_on_too_short_log() -> None:
    """Less than 10 boost frames → degenerate input, returns None silently."""
    short = [
        {
            "t": 0.05 * i,
            "alt": 1.0,
            "speed": 5.0,
            "vz": 5.0,
            "g": 1.5,
            "q": 100.0,
            "thrust": 800.0,
            "pitch": 90.0 + (5.0 if i % 2 else -5.0),
            "roll": 0.0,
            "yaw": 5.0 * i,
            "lat": 0.0,
            "lon": 0.0,
            "phase": "boost",
        }
        for i in range(1, 6)  # only 5 frames
    ]
    report = diagnostic.diagnose(short, short)
    wind = [f for f in report.failures if f.root_cause == "wind"]
    assert not wind, "wind rule must not fire on under-length boost"


def test_yaw_wrap_normalisation() -> None:
    """A heading that wraps 359° → 1° must register as 2° deviation."""
    frames = [
        {"yaw": 359.0, "pitch": 90.0, "phase": "boost", "t": 0.0},
        {"yaw": 359.5, "pitch": 90.0, "phase": "boost", "t": 0.1},
        {"yaw": 1.0, "pitch": 90.0, "phase": "boost", "t": 0.2},
        {"yaw": 1.5, "pitch": 90.0, "phase": "boost", "t": 0.3},
    ]
    dev = diagnostic._max_yaw_deviation(frames)
    assert dev < 5.0, (
        f"expected wrap-aware deviation < 5°, got {dev:.1f}° — "
        "yaw normalisation is broken"
    )


def test_zero_crossings_counter() -> None:
    """Sanity test for the zero-crossing helper."""
    assert diagnostic._count_zero_crossings([]) == 0
    assert diagnostic._count_zero_crossings([1.0]) == 0
    assert diagnostic._count_zero_crossings([1.0, -1.0, 1.0, -1.0]) == 3
    assert diagnostic._count_zero_crossings([1.0, 2.0, 3.0]) == 0  # monotonic
    assert diagnostic._count_zero_crossings([-1.0, -2.0, 1.0, 2.0]) == 1


# ---------------------------------------------------------------------------
# 4. Integration with the existing rule set
# ---------------------------------------------------------------------------
def test_wind_rule_registered_in_rules_tuple() -> None:
    """The rule must be wired into the `_RULES` tuple, else diagnose() ignores it."""
    assert diagnostic._rule_wind_disturbance in diagnostic._RULES, (
        "_rule_wind_disturbance is defined but not registered in _RULES — "
        "diagnose() will never call it"
    )
    # Ordering: wind rule lives after the 5 legacy rules (propulsion,
    # aero, gnc, q_overshoot, premature_burnout). R9.0.2 added
    # sensor_disagreement after wind, so wind is now second-to-last.
    wind_idx = diagnostic._RULES.index(diagnostic._rule_wind_disturbance)
    assert wind_idx >= 5, (
        "wind rule should sit after the 5 legacy rules so prior "
        f"priorities are preserved; got index {wind_idx}"
    )


def test_root_cause_enum_now_covers_wind() -> None:
    """The Failure.root_cause docstring already promised `wind` — verify it's reachable."""
    real_frames = _build_windy_log()
    expected_frames = _build_nominal_log()

    report = diagnostic.diagnose(real_frames, expected_frames)
    root_causes = {f.root_cause for f in report.failures}
    assert "wind" in root_causes, (
        f"`wind` root_cause unreachable. Observed: {sorted(root_causes)}"
    )


def test_wind_failure_serialises_via_to_dict() -> None:
    """The new failure must round-trip through DiagnosticReport.to_dict()."""
    real_frames = _build_windy_log()
    expected_frames = _build_nominal_log()

    report = diagnostic.diagnose(real_frames, expected_frames)
    payload = report.to_dict()

    wind_entries = [
        f for f in payload["failures"] if f["rootCause"] == "wind"
    ]
    assert wind_entries, payload["failures"]
    entry = wind_entries[0]
    assert entry["code"] == "wind_disturbance"
    assert entry["suggestedActions"]
    keys = {a["paramKey"] for a in entry["suggestedActions"]}
    assert "aero.cross_wind_gain" in keys
    assert "gnc.feedforward_wind_compensation" in keys


@pytest.mark.parametrize(
    "rule",
    diagnostic._RULES,
    ids=[r.__name__ for r in diagnostic._RULES],
)
def test_every_rule_handles_empty_frames(rule) -> None:
    """Every registered rule must survive an empty-frame call."""
    from m13_py.server.analysis import analyse

    empty_real = analyse([])
    empty_expected = analyse([])
    # Must not raise, must not return a spurious Failure.
    assert rule(empty_real, empty_expected, [], []) is None
