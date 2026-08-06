"""R9.0.2 — `_rule_sensor_disagreement` correctly attributes IMU bias faults.

The diagnostic engine now knows seven root causes. This suite proves
the sensor rule:

  1. Fires on a synthetic IMU-bias signature (monotonic pitch bias +
     elevated roll RMS + nominal propulsion) and yields
     ``root_cause="sensor"``.
  2. Suggests the ``sensor.imu_cross_validation_threshold`` BASELINE
     param (which exists in ``tuning.BASELINE``).
  3. Stays silent on a nominal log (no bias, no roll elevation).
  4. Stays silent on a wind-driven oscillation (high-freq pitch, NOT
     monotonic — that's the wind rule's territory).
  5. Stays silent when propulsion is the dominant issue (short boost
     duration ≫ 8 % — the propulsion rule owns that diagnosis).
  6. Stays silent on under-length boost log (< 10 frames).
  7. Confidence scales with bias fraction + roll excess.
  8. Helper functions (`_pitch_monotonic_bias`, `_roll_rms`) return
     sane values on edge-case inputs.
  9. The rule is registered in ``_RULES`` and reachable via
     ``diagnose()``.
  10. ``DiagnosticReport.to_dict()`` serialises ``rootCause="sensor"``
      correctly.

@req SR-DIAG-SENSOR-001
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

from m13_py.server import diagnostic, tuning


# ---------------------------------------------------------------------------
# Frame fabricators
# ---------------------------------------------------------------------------
def _nominal_boost_frame(t: float) -> dict:
    return {
        "t": t, "alt": 5.0 * t * t, "speed": 10.0 * t, "vz": 10.0 * t,
        "g": 1.5, "q": 1_000.0 * t, "thrust": 800.0,
        "pitch": 90.0, "roll": 0.0, "yaw": 0.0,
        "lat": 0.0, "lon": 0.0, "phase": "boost",
    }


def _nominal_coast_frame(t: float) -> dict:
    return {
        "t": t, "alt": 500.0 + 80.0 * (t - 5.0), "speed": 50.0,
        "vz": 40.0 - 9.81 * (t - 5.0), "g": 1.0, "q": 5_000.0,
        "thrust": 0.0, "pitch": 85.0, "roll": 0.0, "yaw": 0.0,
        "lat": 0.0, "lon": 0.0, "phase": "coast",
    }


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> list[dict]:
    boost = [_nominal_boost_frame(0.05 * i) for i in range(1, n_boost + 1)]
    coast_t0 = 0.05 * n_boost
    coast = [_nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, n_coast + 1)]
    return boost + coast


def _build_sensor_bias_log(
    n_boost: int = 100,
    pitch_bias_deg: float = 4.0,
    roll_rms_deg: float = 5.0,
) -> list[dict]:
    """A boost log with monotonic pitch bias + elevated roll.

    The pitch drifts linearly from 90° to 90°+bias (always same sign),
    while roll oscillates at elevated amplitude. Propulsion is nominal
    (same thrust/speed/alt as the nominal log).
    """
    frames: list[dict] = []
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        progress = i / n_boost
        pitch = 90.0 + pitch_bias_deg * progress
        roll = roll_rms_deg * math.sin(2.0 * math.pi * 2.0 * t)
        frames.append({
            "t": t, "alt": 5.0 * t * t, "speed": 10.0 * t, "vz": 10.0 * t,
            "g": 1.5, "q": 1_000.0 * t, "thrust": 800.0,
            "pitch": pitch, "roll": roll, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        })
    coast_t0 = 0.05 * n_boost
    frames.extend(
        _nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, 51)
    )
    return frames


def _build_wind_oscillation_log(n_boost: int = 100) -> list[dict]:
    """Pitch oscillates rapidly (wind-like) — NOT monotonic bias."""
    frames: list[dict] = []
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        pitch = 90.0 + 3.5 * math.sin(2.0 * math.pi * 1.5 * t)
        frames.append({
            "t": t, "alt": 5.0 * t * t, "speed": 10.0 * t, "vz": 10.0 * t,
            "g": 1.5, "q": 1_000.0 * t, "thrust": 800.0,
            "pitch": pitch, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        })
    coast_t0 = 0.05 * n_boost
    frames.extend(
        _nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, 51)
    )
    return frames


def _build_propulsion_fault_log(n_boost: int = 60) -> list[dict]:
    """Short boost (60 frames vs nominal 100) — propulsion issue.

    Even with pitch bias and roll, the sensor rule should NOT fire
    because the boost duration delta > 8 %.
    """
    frames: list[dict] = []
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        progress = i / n_boost
        pitch = 90.0 + 4.0 * progress
        roll = 4.0 * math.sin(2.0 * math.pi * 2.0 * t)
        frames.append({
            "t": t, "alt": 5.0 * t * t, "speed": 10.0 * t, "vz": 10.0 * t,
            "g": 1.5, "q": 1_000.0 * t, "thrust": 800.0,
            "pitch": pitch, "roll": roll, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        })
    coast_t0 = 0.05 * n_boost
    frames.extend(
        _nominal_coast_frame(coast_t0 + 0.10 * i) for i in range(1, 51)
    )
    return frames


# ---------------------------------------------------------------------------
# 1. Positive — sensor rule fires
# ---------------------------------------------------------------------------
def test_sensor_rule_fires_on_monotonic_bias_with_roll() -> None:
    real = _build_sensor_bias_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    sensor_failures = [f for f in report.failures if f.root_cause == "sensor"]
    assert sensor_failures, (
        f"expected sensor rule to fire; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = sensor_failures[0]
    assert f.code == "sensor_disagreement"
    assert f.severity in ("advice", "warn")
    assert 0.0 < f.confidence <= 0.90


def test_sensor_rule_suggests_cross_validation_threshold() -> None:
    real = _build_sensor_bias_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    sensor = next(f for f in report.failures if f.root_cause == "sensor")
    keys = {a.param_key for a in sensor.suggested_actions}
    assert "sensor.imu_cross_validation_threshold" in keys
    assert "sensor.imu_cross_validation_threshold" in tuning.BASELINE


def test_sensor_confidence_scales_with_severity() -> None:
    expected = _build_nominal_log()

    # Mild: just above the 2.0° roll-excess threshold (3.0° → RMS ≈ 2.12°).
    # Severe: well above → hits the 0.90 confidence cap.
    mild = diagnostic.diagnose(
        _build_sensor_bias_log(pitch_bias_deg=2.0, roll_rms_deg=3.5),
        expected,
    )
    severe = diagnostic.diagnose(
        _build_sensor_bias_log(pitch_bias_deg=8.0, roll_rms_deg=14.0),
        expected,
    )
    mild_s = next(f for f in mild.failures if f.root_cause == "sensor")
    severe_s = next(f for f in severe.failures if f.root_cause == "sensor")
    assert severe_s.confidence > mild_s.confidence, (
        f"severe ({severe_s.confidence:.2f}) should outscore "
        f"mild ({mild_s.confidence:.2f})"
    )


# ---------------------------------------------------------------------------
# 2. Negative — sensor rule stays silent
# ---------------------------------------------------------------------------
def test_sensor_rule_silent_on_nominal_log() -> None:
    report = diagnostic.diagnose(_build_nominal_log(), _build_nominal_log())
    sensor = [f for f in report.failures if f.root_cause == "sensor"]
    assert not sensor, f"unexpected sensor failure on nominal: {sensor}"


def test_sensor_rule_silent_on_wind_oscillation() -> None:
    """High-freq pitch oscillation is NOT monotonic → sensor must stay silent."""
    report = diagnostic.diagnose(_build_wind_oscillation_log(), _build_nominal_log())
    sensor = [f for f in report.failures if f.root_cause == "sensor"]
    assert not sensor, (
        "sensor rule should NOT fire on oscillating pitch (that's wind)"
    )


def test_sensor_rule_silent_when_propulsion_is_dominant() -> None:
    """Short boost (>8% deficit) → propulsion owns the diagnosis."""
    report = diagnostic.diagnose(_build_propulsion_fault_log(), _build_nominal_log())
    sensor = [f for f in report.failures if f.root_cause == "sensor"]
    assert not sensor, (
        "sensor rule should NOT fire when boost duration mismatch > 8 %"
    )


def test_sensor_rule_silent_on_short_boost() -> None:
    short = [
        {
            "t": 0.05 * i, "alt": 1.0, "speed": 5.0, "vz": 5.0,
            "g": 1.5, "q": 100.0, "thrust": 800.0,
            "pitch": 93.0, "roll": 5.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        }
        for i in range(1, 6)
    ]
    report = diagnostic.diagnose(short, short)
    sensor = [f for f in report.failures if f.root_cause == "sensor"]
    assert not sensor


# ---------------------------------------------------------------------------
# 3. Helpers
# ---------------------------------------------------------------------------
def test_pitch_monotonic_bias_helper() -> None:
    all_positive = [{"pitch": 91.0, "phase": "boost"} for _ in range(20)]
    assert diagnostic._pitch_monotonic_bias(all_positive) == 1.0

    alternating = [
        {"pitch": 91.0 if i % 2 == 0 else 89.0, "phase": "boost"}
        for i in range(20)
    ]
    assert diagnostic._pitch_monotonic_bias(alternating) == 0.5

    # All exactly 90° → deviation = 0 → no bias evidence → 0.0.
    all_zero = [{"pitch": 90.0, "phase": "boost"} for _ in range(20)]
    assert diagnostic._pitch_monotonic_bias(all_zero) == 0.0

    assert diagnostic._pitch_monotonic_bias([]) == 0.0
    assert diagnostic._pitch_monotonic_bias([{"pitch": 91.0}]) == 0.0


def test_roll_rms_helper() -> None:
    assert diagnostic._roll_rms([]) == 0.0

    flat = [{"roll": 3.0} for _ in range(10)]
    assert abs(diagnostic._roll_rms(flat) - 3.0) < 0.01

    mixed = [{"roll": 5.0}, {"roll": -5.0}, {"roll": 5.0}, {"roll": -5.0}]
    assert abs(diagnostic._roll_rms(mixed) - 5.0) < 0.01


# ---------------------------------------------------------------------------
# 4. Integration
# ---------------------------------------------------------------------------
def test_sensor_rule_registered_in_rules_tuple() -> None:
    assert diagnostic._rule_sensor_disagreement in diagnostic._RULES


def test_root_cause_sensor_reachable_via_diagnose() -> None:
    real = _build_sensor_bias_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)
    root_causes = {f.root_cause for f in report.failures}
    assert "sensor" in root_causes


def test_sensor_failure_serialises_via_to_dict() -> None:
    real = _build_sensor_bias_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)
    payload = report.to_dict()

    entries = [f for f in payload["failures"] if f["rootCause"] == "sensor"]
    assert entries
    entry = entries[0]
    assert entry["code"] == "sensor_disagreement"
    assert entry["suggestedActions"]
    assert entry["suggestedActions"][0]["paramKey"] == "sensor.imu_cross_validation_threshold"


# ---------------------------------------------------------------------------
# 5. Co-existence with the wind rule
# ---------------------------------------------------------------------------
def test_sensor_and_wind_rules_do_not_conflict() -> None:
    """Wind and sensor use different discriminants — both can exist in
    _RULES without false-positive overlap on each other's scenarios."""
    expected = _build_nominal_log()

    wind_report = diagnostic.diagnose(
        _build_wind_oscillation_log(), expected,
    )
    sensor_in_wind = [f for f in wind_report.failures if f.root_cause == "sensor"]
    assert not sensor_in_wind, "sensor should not fire on wind scenario"

    sensor_report = diagnostic.diagnose(
        _build_sensor_bias_log(), expected,
    )
    wind_in_sensor = [f for f in sensor_report.failures if f.root_cause == "wind"]
    assert not wind_in_sensor, "wind should not fire on sensor scenario"
