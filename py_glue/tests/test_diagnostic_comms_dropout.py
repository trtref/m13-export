"""J-R9.0-NEW-18 — ``_rule_comms_dropout`` detects telemetry communication
dropout during flight.

This is the **eighteenth** diagnostic rule. It detects frozen telemetry
(consecutive frames with identical speed+altitude), sudden zero/NaN
mid-flight, and high frozen-frame ratios indicating communication loss
between the rocket and the ground station.

The twelve tests below cover:

  1.  Frozen telemetry (≥5 consecutive identical frames) → fires.
  2.  Sudden zero mid-flight → fires.
  3.  High frozen ratio (>10%) → fires.
  4.  Normal flight → silent.
  5.  Brief stutter (< 5 frames) → silent.
  6.  End-of-flight zeros → silent.
  7.  Confidence scales with frozen frame count.
  8.  Coexists with vibration_overload.
  9.  ``_rule_comms_dropout`` registered in ``_RULES`` at [17] (18th).
 10.  ``to_dict`` serialises the failure correctly.
 11.  Narration blurbs present (EN + AR).
 12.  Full ``diagnose()`` integration test.

@req SR-DIAG-COMMS-001
"""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
M13_PY_DIR = PY_GLUE / "m13_py"
for _p in (str(PY_GLUE), str(M13_PY_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    import jihad_py as _native

    for _attr in ("airbreath", "ramjet", "scramjet"):
        if not hasattr(_native, _attr):
            setattr(_native, _attr, types.SimpleNamespace())
except Exception:
    pass

from m13_py.server import diagnostic, narration, tuning  # noqa: E402


# ---------------------------------------------------------------------------
# Frame fabricators
# ---------------------------------------------------------------------------
_DT = 0.05


def _comms_frame(
    t: float,
    *,
    phase: str = "boost",
    speed: float = 200.0,
    alt: float = 500.0,
) -> Dict[str, Any]:
    return {
        "t": t,
        "alt": alt,
        "speed": speed,
        "vz": 80.0,
        "g": 2.0,
        "dynamic_pressure": 30_000.0,
        "q": 30_000.0,
        "thrust": 2000.0 if phase == "boost" else 0.0,
        "pitch": 90.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": phase,
    }


def _build_normal_flight(n: int = 40) -> List[Dict[str, Any]]:
    frames = []
    for i in range(n):
        t = _DT * i
        frames.append(_comms_frame(
            t,
            phase="boost" if i < n // 2 else "coast",
            speed=100.0 + 5.0 * i,
            alt=200.0 + 10.0 * i,
        ))
    return frames


def _build_frozen_flight(
    n: int = 40,
    freeze_start: int = 10,
    freeze_len: int = 8,
) -> List[Dict[str, Any]]:
    frames = _build_normal_flight(n)
    frozen_speed = frames[freeze_start]["speed"]
    frozen_alt = frames[freeze_start]["alt"]
    for j in range(freeze_start, min(freeze_start + freeze_len, n)):
        frames[j]["speed"] = frozen_speed
        frames[j]["alt"] = frozen_alt
    return frames


def _build_sudden_zero_flight(n: int = 40, zero_idx: int = 15) -> List[Dict[str, Any]]:
    frames = _build_normal_flight(n)
    frames[zero_idx]["speed"] = 0.0
    return frames


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> List[Dict[str, Any]]:
    boost = [
        {
            "t": 0.05 * i,
            "alt": 500.0 + 50.0 * 0.05 * i,
            "speed": 100.0 + 20.0 * 0.05 * i,
            "vz": 80.0,
            "g": 2.0,
            "q": 30_000.0,
            "thrust": 2000.0,
            "pitch": 90.0,
            "roll": 0.0,
            "yaw": 0.0,
            "lat": 0.0,
            "lon": 0.0,
            "phase": "boost",
        }
        for i in range(1, n_boost + 1)
    ]
    coast_t0 = 0.05 * n_boost
    coast = [
        {
            "t": coast_t0 + 0.10 * i,
            "alt": 750.0,
            "speed": 100.0,
            "vz": 10.0,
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
        for i in range(1, n_coast + 1)
    ]
    return boost + coast


# ===========================================================================
# 1. Frozen telemetry → fires
# ===========================================================================
def test_rule_fires_on_frozen_telemetry() -> None:
    """≥5 consecutive frames with identical speed+alt during boost → fires."""
    real = _build_frozen_flight(n=40, freeze_start=10, freeze_len=8)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "comms_dropout"]
    assert fails, (
        f"comms_dropout must fire on frozen telemetry; got: "
        f"{[f.code for f in report.failures]}"
    )
    f = fails[0]
    assert f.root_cause == "comms"
    assert f.confidence > 0.0
    evidence_flat = " ".join(f.evidence)
    assert "frozenFrameCount" in evidence_flat
    assert "maxFrozenRun" in evidence_flat


# ===========================================================================
# 2. Sudden zero mid-flight → fires
# ===========================================================================
def test_rule_fires_on_sudden_zero() -> None:
    """Speed drops to 0.0 mid-flight while previously > 10 → fires."""
    real = _build_sudden_zero_flight(n=40, zero_idx=15)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "comms_dropout"]
    assert fails, (
        f"comms_dropout must fire on sudden zero; got: "
        f"{[f.code for f in report.failures]}"
    )
    f = fails[0]
    assert f.root_cause == "comms"
    evidence_flat = " ".join(f.evidence)
    assert "suddenZeroCount" in evidence_flat


# ===========================================================================
# 3. High frozen ratio → fires
# ===========================================================================
def test_rule_fires_on_high_frozen_ratio() -> None:
    """Many short frozen bursts (each < 5) but total > 10% of frames."""
    n = 60
    real = _build_normal_flight(n)
    frozen_speed = 999.0
    frozen_alt = 999.0
    for burst_start in range(5, 55, 7):
        frozen_speed = real[burst_start]["speed"]
        frozen_alt = real[burst_start]["alt"]
        for j in range(burst_start, min(burst_start + 6, n)):
            real[j]["speed"] = frozen_speed
            real[j]["alt"] = frozen_alt

    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "comms_dropout"]
    assert fails, (
        f"comms_dropout must fire on high frozen ratio; got: "
        f"{[f.code for f in report.failures]}"
    )


# ===========================================================================
# 4. Normal flight → silent
# ===========================================================================
def test_rule_silent_on_normal_flight() -> None:
    """Smoothly varying speed and altitude → no comms_dropout."""
    real = _build_normal_flight(n=40)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "comms_dropout"]
    assert not fails, f"must be silent on normal flight; got: {fails}"


# ===========================================================================
# 5. Brief stutter (< 5 consecutive frames) → silent
# ===========================================================================
def test_rule_silent_on_brief_stutter() -> None:
    """3 consecutive identical frames — below the 5-frame threshold."""
    real = _build_frozen_flight(n=40, freeze_start=10, freeze_len=3)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "comms_dropout"]
    assert not fails, f"must be silent on brief stutter; got: {fails}"


# ===========================================================================
# 6. End-of-flight zeros → silent
# ===========================================================================
def test_rule_silent_on_end_of_flight_zeros() -> None:
    """Zeros in the last 2 frames (end of flight) → should not trigger."""
    real = _build_normal_flight(n=40)
    real[-1]["speed"] = 0.0
    real[-2]["speed"] = 0.0
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "comms_dropout"]
    assert not fails, f"must be silent on end-of-flight zeros; got: {fails}"


# ===========================================================================
# 7. Confidence scales with frozen frame count
# ===========================================================================
def test_confidence_scales_with_frozen_count() -> None:
    """More frozen frames → higher confidence, capped at 0.85."""
    real_short = _build_frozen_flight(n=40, freeze_start=10, freeze_len=6)
    report_short = diagnostic.diagnose(real_short, _build_nominal_log())
    fails_short = [f for f in report_short.failures if f.code == "comms_dropout"]

    real_long = _build_frozen_flight(n=60, freeze_start=10, freeze_len=25)
    report_long = diagnostic.diagnose(real_long, _build_nominal_log())
    fails_long = [f for f in report_long.failures if f.code == "comms_dropout"]

    assert fails_short and fails_long
    c_short = fails_short[0].confidence
    c_long = fails_long[0].confidence
    assert c_long >= c_short, (
        f"confidence must increase with frozen count: "
        f"c_short={c_short:.3f}, c_long={c_long:.3f}"
    )
    assert c_long <= 0.85 + 1e-9, (
        f"confidence must cap at 0.85; got {c_long:.4f}"
    )


# ===========================================================================
# 8. Coexists with vibration_overload
# ===========================================================================
def test_coexists_with_vibration_overload() -> None:
    """A log that triggers both comms_dropout AND vibration_overload."""
    n = 40
    frames: List[Dict[str, Any]] = []
    for i in range(n):
        t = _DT * i
        f: Dict[str, Any] = {
            "t": t,
            "alt": 200.0 + 10.0 * i,
            "speed": 100.0 + 5.0 * i,
            "vz": 80.0,
            "g": 2.0,
            "dynamic_pressure": 60_000.0,
            "q": 60_000.0,
            "thrust": 2000.0,
            "pitch": 90.0,
            "roll": 0.0,
            "yaw": 0.0,
            "lat": 0.0,
            "lon": 0.0,
            "phase": "boost",
            "omega_body_x": 0.15,
            "omega_body_y": 0.0,
            "omega_body_z": 0.0,
        }
        frames.append(f)

    frozen_speed = frames[12]["speed"]
    frozen_alt = frames[12]["alt"]
    for j in range(12, 20):
        frames[j]["speed"] = frozen_speed
        frames[j]["alt"] = frozen_alt

    report = diagnostic.diagnose(frames, _build_nominal_log())
    codes = {f.code for f in report.failures}
    assert "comms_dropout" in codes, (
        f"comms_dropout must fire; got {codes}"
    )
    assert "vibration_overload" in codes, (
        f"vibration_overload must fire alongside comms_dropout; got {codes}"
    )


# ===========================================================================
# 9. Registered in _RULES at [17] (18th entry)
# ===========================================================================
def test_rule_registered_in_rules_tuple() -> None:
    """``_rule_comms_dropout`` is ``_RULES[17]`` (18th entry)."""
    assert diagnostic._rule_comms_dropout in diagnostic._RULES
    assert diagnostic._RULES[17] is diagnostic._rule_comms_dropout
    assert len(diagnostic._RULES) >= 18
    assert diagnostic._RULES[16] is diagnostic._rule_vibration_overload


# ===========================================================================
# 10. to_dict serialises the failure
# ===========================================================================
def test_to_dict_serialises() -> None:
    """DiagnosticReport.to_dict() must include comms_dropout
    with camelCase keys and structured evidence/suggestedActions."""
    real = _build_frozen_flight(n=40, freeze_start=10, freeze_len=8)
    report = diagnostic.diagnose(real, _build_nominal_log())
    d = report.to_dict()
    assert "failures" in d
    comms = [f for f in d["failures"] if f["code"] == "comms_dropout"]
    assert comms, "comms_dropout must appear in to_dict output"
    cf = comms[0]
    assert cf["rootCause"] == "comms"
    assert cf["severity"] in ("warn", "advice")
    assert isinstance(cf["evidence"], list)
    assert isinstance(cf["suggestedActions"], list)
    assert len(cf["suggestedActions"]) >= 2
    for sa in cf["suggestedActions"]:
        assert "paramKey" in sa
        assert "direction" in sa
        assert "rationale" in sa


# ===========================================================================
# 11. Narration EN + AR present
# ===========================================================================
def test_narration_has_en_and_ar() -> None:
    """Narration template has both English and Arabic blurbs."""
    blurb = narration._FAILURE_BLURB.get("comms_dropout")
    assert blurb is not None, "_FAILURE_BLURB missing comms_dropout entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 60, "EN blurb too short"
    assert len(blurb["ar"]) > 60, "AR blurb too short"
    en_lower = blurb["en"].lower()
    assert "frozen" in en_lower or "telemetry" in en_lower or "antenna" in en_lower


# ===========================================================================
# 12. Full diagnose() integration test
# ===========================================================================
def test_full_diagnose_integration() -> None:
    """Full diagnose() call with frozen frames produces a valid report."""
    real = _build_frozen_flight(n=40, freeze_start=10, freeze_len=8)
    expected = _build_nominal_log()
    report = diagnostic.diagnose(real, expected)

    assert report.sample_count_real == 40
    assert isinstance(report.summary, str)
    assert len(report.summary) > 0

    d = report.to_dict()
    assert isinstance(d["sampleCountReal"], int)
    assert isinstance(d["metrics"], list)
    assert isinstance(d["failures"], list)

    comms = [f for f in report.failures if f.code == "comms_dropout"]
    assert comms
    f = comms[0]
    for a in f.suggested_actions:
        assert a.param_key in tuning.BASELINE, (
            f"suggested action {a.param_key!r} not in tuning.BASELINE"
        )
