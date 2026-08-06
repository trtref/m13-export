"""R9.0.4 — `_rule_software_fault` detects non-physical trajectory discontinuities.

The diagnostic engine now knows nine root causes. This suite proves
the software rule:

  1. Fires on synthetic speed glitches (|Δspeed| > 50 m/s per frame)
     and yields ``root_cause="software"``.
  2. Fires on non-physical values (speed ≤ 0 or alt ≤ 0 during boost).
  3. Suggests ``scheduler.guidance_rate_hz`` BASELINE param.
  4. Confidence scales with glitch count.
  5. Stays silent on a nominal log.
  6. Stays silent on under-length boost (< 10 frames).
  7. Registered in ``_RULES`` and reachable via ``diagnose()``.
  8. ``DiagnosticReport.to_dict()`` serialises correctly.
  9. Does not conflict with the sensor rule.

@req SR-DIAG-SOFTWARE-001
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


def _build_glitchy_log(n_boost: int = 100, glitch_count: int = 5) -> list[dict]:
    frames = _build_nominal_log(n_boost, 50)
    boost_indices = [i for i, f in enumerate(frames) if f.get("phase") == "boost"]
    step = max(1, len(boost_indices) // (glitch_count + 1))
    for g in range(glitch_count):
        idx = boost_indices[min(step * (g + 1), len(boost_indices) - 1)]
        frames[idx] = dict(frames[idx])
        frames[idx]["speed"] = frames[idx]["speed"] + 200.0
    return frames


def _build_nonphysical_log(n_boost: int = 100) -> list[dict]:
    frames = _build_nominal_log(n_boost, 50)
    boost_indices = [i for i, f in enumerate(frames) if f.get("phase") == "boost"]
    for idx in boost_indices[20:23]:
        frames[idx] = dict(frames[idx])
        frames[idx]["speed"] = 0.0
    for idx in boost_indices[40:42]:
        frames[idx] = dict(frames[idx])
        frames[idx]["alt"] = -100.0
    return frames


# ---------------------------------------------------------------------------
# 1. Positive — software rule fires
# ---------------------------------------------------------------------------
def test_software_rule_fires_on_speed_glitches() -> None:
    real = _build_glitchy_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    sw_failures = [f for f in report.failures if f.root_cause == "software"]
    assert sw_failures, (
        f"expected software rule to fire on speed glitches; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = sw_failures[0]
    assert f.code == "software_fault"
    assert f.severity == "warn"
    assert 0.0 < f.confidence <= 0.85


def test_software_rule_fires_on_nonphysical_values() -> None:
    real = _build_nonphysical_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    sw_failures = [f for f in report.failures if f.root_cause == "software"]
    assert sw_failures, (
        f"expected software rule to fire on nonphysical values; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = sw_failures[0]
    assert f.code == "software_fault"


def test_software_rule_suggests_scheduler_param() -> None:
    real = _build_glitchy_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    sw = next(f for f in report.failures if f.root_cause == "software")
    keys = {a.param_key for a in sw.suggested_actions}
    assert "scheduler.guidance_rate_hz" in keys
    assert "scheduler.guidance_rate_hz" in tuning.BASELINE


def test_software_confidence_scales_with_glitch_count() -> None:
    expected = _build_nominal_log()

    mild = diagnostic.diagnose(_build_glitchy_log(glitch_count=2), expected)
    severe = diagnostic.diagnose(_build_glitchy_log(glitch_count=8), expected)

    mild_sw = next(f for f in mild.failures if f.root_cause == "software")
    severe_sw = next(f for f in severe.failures if f.root_cause == "software")
    assert severe_sw.confidence > mild_sw.confidence, (
        f"severe ({severe_sw.confidence:.2f}) should outscore "
        f"mild ({mild_sw.confidence:.2f})"
    )


# ---------------------------------------------------------------------------
# 2. Negative — software rule stays silent
# ---------------------------------------------------------------------------
def test_software_rule_silent_on_nominal_log() -> None:
    report = diagnostic.diagnose(_build_nominal_log(), _build_nominal_log())
    sw = [f for f in report.failures if f.root_cause == "software"]
    assert not sw, f"unexpected software failure on nominal: {sw}"


def test_software_rule_silent_on_short_boost() -> None:
    short = [
        {
            "t": 0.05 * i, "alt": 1.0, "speed": 5.0, "vz": 5.0,
            "g": 1.5, "q": 100.0, "thrust": 800.0,
            "pitch": 90.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        }
        for i in range(1, 6)
    ]
    report = diagnostic.diagnose(short, short)
    sw = [f for f in report.failures if f.root_cause == "software"]
    assert not sw


# ---------------------------------------------------------------------------
# 3. Integration
# ---------------------------------------------------------------------------
def test_software_rule_registered_in_rules_tuple() -> None:
    assert diagnostic._rule_software_fault in diagnostic._RULES


def test_root_cause_software_reachable_via_diagnose() -> None:
    real = _build_glitchy_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)
    root_causes = {f.root_cause for f in report.failures}
    assert "software" in root_causes


def test_software_failure_serialises_via_to_dict() -> None:
    real = _build_glitchy_log()
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)
    payload = report.to_dict()

    entries = [f for f in payload["failures"] if f["rootCause"] == "software"]
    assert entries
    entry = entries[0]
    assert entry["code"] == "software_fault"
    assert entry["suggestedActions"]
    assert entry["suggestedActions"][0]["paramKey"] == "scheduler.guidance_rate_hz"


# ---------------------------------------------------------------------------
# 4. Co-existence with sensor rule
# ---------------------------------------------------------------------------
def test_software_and_sensor_rules_do_not_conflict() -> None:
    expected = _build_nominal_log()

    glitch_report = diagnostic.diagnose(_build_glitchy_log(), expected)
    sensor_in_glitch = [f for f in glitch_report.failures if f.root_cause == "sensor"]
    assert not sensor_in_glitch, "sensor should not fire on glitch scenario"

    sw_in_nominal = [
        f for f in diagnostic.diagnose(expected, expected).failures
        if f.root_cause == "software"
    ]
    assert not sw_in_nominal, "software should not fire on nominal scenario"
