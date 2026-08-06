"""R9.0.3 — `_rule_actuator_saturation` detects fin deflection saturation.

The diagnostic engine now knows eight root causes. This suite proves
the actuator rule:

  1. Fires on a synthetic saturated-fin signature and yields
     ``root_cause="actuator"``.
  2. Suggests ``gnc.control_authority_limit`` and ``allocation.bias``
     BASELINE params (which exist in ``tuning.BASELINE``).
  3. Stays silent on a nominal log.
  4. Stays silent when propulsion is the dominant issue.
  5. Stays silent on short boost (< 10 frames).
  6. Confidence scales with saturation fraction.
  7. The rule is registered in ``_RULES`` and reachable via
     ``diagnose()``.
  8. ``DiagnosticReport.to_dict()`` serialises ``rootCause="actuator"``
     correctly.
  9. Sensor and actuator rules do not conflict.

@req SR-DIAG-ACTUATOR-001
"""
from __future__ import annotations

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


def _build_saturated_log(
    n_boost: int = 100,
    sat_fraction: float = 0.30,
    overshoot_deg: float = 15.0,
) -> list[dict]:
    frames: list[dict] = []
    n_saturated = int(n_boost * sat_fraction)
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        pitch = 90.0 + overshoot_deg if i <= n_saturated else 90.0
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
    frames: list[dict] = []
    n_saturated = int(n_boost * 0.40)
    for i in range(1, n_boost + 1):
        t = 0.05 * i
        pitch = 90.0 + 15.0 if i <= n_saturated else 90.0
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


# ---------------------------------------------------------------------------
# 1. Positive — actuator rule fires
# ---------------------------------------------------------------------------
def test_actuator_rule_fires_on_saturated_fins() -> None:
    real = _build_saturated_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    actuator_failures = [f for f in report.failures if f.root_cause == "actuator"]
    assert actuator_failures, (
        f"expected actuator rule to fire; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = actuator_failures[0]
    assert f.code == "actuator_saturation"
    assert f.severity in ("advice", "warn")
    assert 0.0 < f.confidence <= 0.88


def test_actuator_rule_suggests_control_authority_params() -> None:
    real = _build_saturated_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    actuator = next(f for f in report.failures if f.root_cause == "actuator")
    keys = {a.param_key for a in actuator.suggested_actions}
    assert "gnc.control_authority_limit" in keys
    assert "allocation.bias" in keys
    assert "gnc.control_authority_limit" in tuning.BASELINE
    assert "allocation.bias" in tuning.BASELINE


def test_actuator_confidence_scales_with_sat_fraction() -> None:
    expected = _build_nominal_log()

    mild = diagnostic.diagnose(
        _build_saturated_log(sat_fraction=0.15), expected,
    )
    severe = diagnostic.diagnose(
        _build_saturated_log(sat_fraction=0.40), expected,
    )
    mild_a = next(f for f in mild.failures if f.root_cause == "actuator")
    severe_a = next(f for f in severe.failures if f.root_cause == "actuator")
    assert severe_a.confidence > mild_a.confidence, (
        f"severe ({severe_a.confidence:.2f}) should outscore "
        f"mild ({mild_a.confidence:.2f})"
    )


# ---------------------------------------------------------------------------
# 2. Negative — actuator rule stays silent
# ---------------------------------------------------------------------------
def test_actuator_rule_silent_on_nominal_log() -> None:
    report = diagnostic.diagnose(_build_nominal_log(), _build_nominal_log())
    actuator = [f for f in report.failures if f.root_cause == "actuator"]
    assert not actuator, f"unexpected actuator failure on nominal: {actuator}"


def test_actuator_rule_silent_when_propulsion_dominant() -> None:
    report = diagnostic.diagnose(_build_propulsion_fault_log(), _build_nominal_log())
    actuator = [f for f in report.failures if f.root_cause == "actuator"]
    assert not actuator, (
        "actuator rule should NOT fire when boost duration mismatch > 8 %"
    )


def test_actuator_rule_silent_on_short_boost() -> None:
    short = [
        {
            "t": 0.05 * i, "alt": 1.0, "speed": 5.0, "vz": 5.0,
            "g": 1.5, "q": 100.0, "thrust": 800.0,
            "pitch": 105.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        }
        for i in range(1, 6)
    ]
    report = diagnostic.diagnose(short, short)
    actuator = [f for f in report.failures if f.root_cause == "actuator"]
    assert not actuator


# ---------------------------------------------------------------------------
# 3. Integration
# ---------------------------------------------------------------------------
def test_actuator_rule_registered_in_rules_tuple() -> None:
    assert diagnostic._rule_actuator_saturation in diagnostic._RULES


def test_root_cause_actuator_reachable_via_diagnose() -> None:
    real = _build_saturated_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)
    root_causes = {f.root_cause for f in report.failures}
    assert "actuator" in root_causes


def test_actuator_failure_serialises_via_to_dict() -> None:
    real = _build_saturated_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)
    payload = report.to_dict()

    entries = [f for f in payload["failures"] if f["rootCause"] == "actuator"]
    assert entries
    entry = entries[0]
    assert entry["code"] == "actuator_saturation"
    assert entry["suggestedActions"]
    param_keys = {a["paramKey"] for a in entry["suggestedActions"]}
    assert "gnc.control_authority_limit" in param_keys
    assert "allocation.bias" in param_keys


# ---------------------------------------------------------------------------
# 4. Co-existence with the sensor rule
# ---------------------------------------------------------------------------
def test_actuator_and_sensor_rules_do_not_conflict() -> None:
    expected = _build_nominal_log()

    sat_report = diagnostic.diagnose(
        _build_saturated_log(), expected,
    )
    sensor_in_sat = [f for f in sat_report.failures if f.root_cause == "sensor"]
    assert not sensor_in_sat, "sensor should not fire on actuator scenario"
