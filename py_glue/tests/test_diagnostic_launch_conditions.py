"""J-R9.0-NEW-16 — ``_rule_launch_conditions`` detects pre-launch anomalies.

This is the **sixteenth** diagnostic rule (after ``_rule_thermal_overload``)
and the first rule that attributes a launch-conditions failure.  It checks
frame[0] for four conditions: excessive wind, launch angle out of band,
carrier speed too low (air-launch), and carrier altitude too low
(air-launch).  All four are deterministic checks on the opening frame —
no comparison against an expected trajectory is required.

The fourteen tests below cover:

  1.  Wind > 15 m/s → fires (warn, confidence 0.85).
  2.  Wind = 5 m/s → silent.
  3.  Ground pitch = 40° (below 55° band floor) → fires.
  4.  Ground pitch = 100° (above 95° band ceiling) → fires.
  5.  Ground pitch = 75° (mid-band) → silent.
  6.  Air-launch carrier speed = 80 m/s → fires.
  7.  Air-launch carrier speed = 250 m/s → silent.
  8.  Air-launch carrier altitude = 150 m → fires.
  9.  No launch fields on frame[0] → silent.
 10.  < 5 frames → silent (too short to diagnose).
 11.  ``_rule_launch_conditions`` registered in ``_RULES`` at [15] (16th).
 12.  Narration blurbs present (EN + AR).
 13.  All suggested action param_keys resolve to ``tuning.BASELINE``.
 14.  Coexistence — thermal_overload AND launch_conditions both fire.

@req SR-DIAG-LAUNCH-001
"""
from __future__ import annotations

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


def _frame(
    t: float,
    *,
    phase: str = "boost",
    wind_n: float = 0.0,
    wind_e: float = 0.0,
    wind_d: float = 0.0,
    launch_pitch_deg: Optional[float] = 90.0,
    launch_mode: str = "ground",
    carrier_speed_mps: Optional[float] = None,
    carrier_altitude_m: Optional[float] = None,
    ablation: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    f: Dict[str, Any] = {
        "t": t,
        "alt": 100.0 + 5.0 * t,
        "speed": 50.0 + 10.0 * t,
        "vz": 40.0,
        "g": 1.5,
        "q": 1000.0 * t,
        "thrust": 800.0 if phase == "boost" else 0.0,
        "pitch": 90.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": phase,
        "wind_ned_0": wind_n,
        "wind_ned_1": wind_e,
        "wind_ned_2": wind_d,
        "launch_mode": launch_mode,
    }
    if launch_pitch_deg is not None:
        f["launch_pitch_deg"] = launch_pitch_deg
    if carrier_speed_mps is not None:
        f["carrier_speed_mps"] = carrier_speed_mps
    if carrier_altitude_m is not None:
        f["carrier_altitude_m"] = carrier_altitude_m
    if ablation is not None:
        f["ablation"] = ablation
    return f


def _build_log(
    n: int = 20,
    *,
    wind_n: float = 0.0,
    wind_e: float = 0.0,
    wind_d: float = 0.0,
    launch_pitch_deg: Optional[float] = 90.0,
    launch_mode: str = "ground",
    carrier_speed_mps: Optional[float] = None,
    carrier_altitude_m: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Build an n-frame log. Only frame[0] gets launch fields; the rest
    are plain boost/coast frames so other rules stay silent."""
    frames: List[Dict[str, Any]] = []
    for i in range(n):
        t = _DT * i
        if i == 0:
            frames.append(
                _frame(
                    t,
                    wind_n=wind_n,
                    wind_e=wind_e,
                    wind_d=wind_d,
                    launch_pitch_deg=launch_pitch_deg,
                    launch_mode=launch_mode,
                    carrier_speed_mps=carrier_speed_mps,
                    carrier_altitude_m=carrier_altitude_m,
                )
            )
        else:
            frames.append(
                _frame(t, launch_pitch_deg=None, launch_mode=launch_mode)
            )
    return frames


def _build_nominal_log(n_boost: int = 100, n_coast: int = 50) -> List[Dict[str, Any]]:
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


# ===========================================================================
# 1. Wind > 15 m/s → fires
# ===========================================================================
def test_rule_fires_on_excessive_wind() -> None:
    """20 m/s wind (north component alone) exceeds the 15 m/s threshold.
    Severity = warn, confidence = 0.85."""
    real = _build_log(n=20, wind_n=20.0)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert fails, (
        f"launch_conditions must fire on 20 m/s wind; got: "
        f"{[(f.code, f.root_cause) for f in report.failures]}"
    )
    f = fails[0]
    assert f.root_cause == "launch"
    assert f.severity == "warn"
    assert f.confidence == pytest.approx(0.85, abs=1e-9)
    evidence_flat = " ".join(f.evidence)
    assert "windSpeedMps" in evidence_flat
    assert "wind_too_strong" in evidence_flat


# ===========================================================================
# 2. Wind = 5 m/s → silent
# ===========================================================================
def test_rule_silent_on_calm_wind() -> None:
    """5 m/s is well within the safe band — no launch_conditions failure."""
    real = _build_log(n=20, wind_n=3.0, wind_e=3.0, wind_d=2.0)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert not fails, f"must be silent on calm wind; got: {fails}"


# ===========================================================================
# 3. Ground pitch = 40° → fires (too shallow)
# ===========================================================================
def test_rule_fires_on_launch_angle_too_shallow() -> None:
    """pitch=40° is 15° below the ground-launch floor of 55°."""
    real = _build_log(n=20, launch_pitch_deg=40.0)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert fails, f"must fire on pitch=40°; got codes: {[f.code for f in report.failures]}"
    f = fails[0]
    assert f.root_cause == "launch"
    evidence_flat = " ".join(f.evidence)
    assert "launch_angle_too_shallow" in evidence_flat

    actions = {a.param_key: a for a in f.suggested_actions}
    assert "launch.pitch_deg" in actions
    assert actions["launch.pitch_deg"].direction == pytest.approx(+1.0)


# ===========================================================================
# 4. Ground pitch = 100° → fires (too steep)
# ===========================================================================
def test_rule_fires_on_launch_angle_too_steep() -> None:
    """pitch=100° is 5° above the ground-launch ceiling of 95°."""
    real = _build_log(n=20, launch_pitch_deg=100.0)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert fails, f"must fire on pitch=100°; got codes: {[f.code for f in report.failures]}"
    f = fails[0]
    evidence_flat = " ".join(f.evidence)
    assert "launch_angle_too_steep" in evidence_flat

    actions = {a.param_key: a for a in f.suggested_actions}
    assert "launch.pitch_deg" in actions
    assert actions["launch.pitch_deg"].direction == pytest.approx(-1.0)


# ===========================================================================
# 5. Ground pitch = 75° → silent (mid-band)
# ===========================================================================
def test_rule_silent_on_normal_angle() -> None:
    """75° is well within [55°, 95°] — no launch_conditions failure."""
    real = _build_log(n=20, launch_pitch_deg=75.0)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert not fails, f"must be silent on pitch=75°; got: {fails}"


# ===========================================================================
# 6. Air-launch, carrier speed = 80 m/s → fires
# ===========================================================================
def test_rule_fires_on_slow_carrier() -> None:
    """80 m/s is below the 100 m/s threshold for air-launch."""
    real = _build_log(
        n=20,
        launch_mode="air",
        launch_pitch_deg=10.0,
        carrier_speed_mps=80.0,
        carrier_altitude_m=5000.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert fails, f"must fire on carrier_speed=80; got codes: {[f.code for f in report.failures]}"
    f = fails[0]
    assert f.root_cause == "launch"
    evidence_flat = " ".join(f.evidence)
    assert "carrier_speed_too_low" in evidence_flat

    actions = {a.param_key: a for a in f.suggested_actions}
    assert "launch.carrier_speed_mps" in actions
    assert actions["launch.carrier_speed_mps"].direction == pytest.approx(+1.0)


# ===========================================================================
# 7. Air-launch, carrier speed = 250 m/s → silent
# ===========================================================================
def test_rule_silent_on_fast_carrier() -> None:
    """250 m/s is well above the 100 m/s threshold."""
    real = _build_log(
        n=20,
        launch_mode="air",
        launch_pitch_deg=10.0,
        carrier_speed_mps=250.0,
        carrier_altitude_m=5000.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert not fails, f"must be silent on carrier_speed=250; got: {fails}"


# ===========================================================================
# 8. Air-launch, carrier altitude = 150 m → fires
# ===========================================================================
def test_rule_fires_on_low_altitude_air_launch() -> None:
    """150 m is below the 300 m minimum for safe air-launch."""
    real = _build_log(
        n=20,
        launch_mode="air",
        launch_pitch_deg=10.0,
        carrier_speed_mps=250.0,
        carrier_altitude_m=150.0,
    )
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert fails, f"must fire on carrier_alt=150; got codes: {[f.code for f in report.failures]}"
    f = fails[0]
    assert f.root_cause == "launch"
    evidence_flat = " ".join(f.evidence)
    assert "carrier_altitude_too_low" in evidence_flat

    actions = {a.param_key: a for a in f.suggested_actions}
    assert "launch.carrier_altitude_m" in actions
    assert actions["launch.carrier_altitude_m"].direction == pytest.approx(+1.0)


# ===========================================================================
# 9. No launch fields on frame[0] → silent
# ===========================================================================
def test_rule_silent_without_launch_fields() -> None:
    """Legacy logs without wind/launch fields on frame[0] → silent."""
    frames: List[Dict[str, Any]] = [
        {
            "t": _DT * i, "alt": 100.0, "speed": 50.0, "vz": 40.0,
            "g": 1.5, "q": 1000.0, "thrust": 800.0,
            "pitch": 90.0, "roll": 0.0, "yaw": 0.0,
            "lat": 0.0, "lon": 0.0, "phase": "boost",
        }
        for i in range(20)
    ]
    report = diagnostic.diagnose(frames, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "launch_conditions"]
    assert not fails, f"must be silent without launch fields; got: {fails}"


# ===========================================================================
# 10. < 5 frames → silent
# ===========================================================================
def test_rule_silent_on_short_log() -> None:
    """Fewer than 5 frames — sim didn't run long enough to diagnose."""
    real = _build_log(n=3, wind_n=30.0)
    empty = diagnostic.analyse([])
    out = diagnostic._rule_launch_conditions(
        empty, empty, real, [],
    )
    assert out is None, f"must be silent on <5 frames; got: {out and out.code}"


# ===========================================================================
# 11. Registered in _RULES at [15] (16th overall)
# ===========================================================================
def test_rule_registered_in_rules_tuple() -> None:
    """Lock the position: ``_rule_launch_conditions`` is ``_RULES[15]``
    (16th entry), with the 15 prior rules unchanged."""
    assert diagnostic._rule_launch_conditions in diagnostic._RULES
    assert diagnostic._RULES[15] is diagnostic._rule_launch_conditions
    assert len(diagnostic._RULES) >= 16
    assert diagnostic._RULES[14] is diagnostic._rule_thermal_overload


# ===========================================================================
# 12. Narration carries EN + AR copy
# ===========================================================================
def test_narration_has_en_and_ar() -> None:
    """Rule #11 (documentation-as-code): the new code must have blurbs."""
    blurb = narration._FAILURE_BLURB.get("launch_conditions")
    assert blurb is not None, "_FAILURE_BLURB missing launch_conditions entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 60, "EN blurb too short"
    assert len(blurb["ar"]) > 60, "AR blurb too short"
    en_lower = blurb["en"].lower()
    assert "launch" in en_lower or "wind" in en_lower or "carrier" in en_lower

    cause = narration._ROOT_CAUSE_NAME.get("launch")
    assert cause is not None, "_ROOT_CAUSE_NAME missing 'launch' entry"
    assert "en" in cause and "ar" in cause


# ===========================================================================
# 13. Suggested action param_keys resolve to BASELINE
# ===========================================================================
def test_suggested_actions_carry_baseline_keys() -> None:
    """Every param_key the rule can emit must exist in tuning.BASELINE
    so the patch generator resolves them (not silently dropped)."""
    expected_keys = [
        "launch.max_wind_speed_mps",
        "launch.pitch_deg",
        "launch.carrier_speed_mps",
        "launch.carrier_altitude_m",
    ]
    for key in expected_keys:
        assert key in tuning.BASELINE, (
            f"suggested_action param_key {key!r} is not in "
            "tuning.BASELINE — the action would not resolve"
        )

    real_wind = _build_log(n=20, wind_n=20.0)
    report_wind = diagnostic.diagnose(real_wind, _build_nominal_log())
    wind_fails = [f for f in report_wind.failures if f.code == "launch_conditions"]
    assert wind_fails
    for a in wind_fails[0].suggested_actions:
        assert a.param_key in tuning.BASELINE, (
            f"runtime suggested action {a.param_key!r} not in BASELINE"
        )

    real_carrier = _build_log(
        n=20, launch_mode="air", launch_pitch_deg=10.0,
        carrier_speed_mps=60.0, carrier_altitude_m=5000.0,
    )
    report_carrier = diagnostic.diagnose(real_carrier, _build_nominal_log())
    carrier_fails = [f for f in report_carrier.failures if f.code == "launch_conditions"]
    assert carrier_fails
    for a in carrier_fails[0].suggested_actions:
        assert a.param_key in tuning.BASELINE


# ===========================================================================
# 14. Coexists with thermal_overload
# ===========================================================================
def test_coexists_with_thermal_overload() -> None:
    """A log that triggers both launch_conditions (wind=20) AND
    thermal_overload (burn-through) must produce both failures."""
    ab = {
        "material": "pica",
        "fraction_remaining": 0.0,
        "burn_through": True,
        "final_mass_loss_kg": 0.5,
        "final_recession_m": 0.01,
    }
    frames: List[Dict[str, Any]] = []
    for i in range(30):
        t = _DT * i
        f: Dict[str, Any] = {
            "t": t,
            "alt": 5000.0,
            "speed": 1500.0,
            "vz": 0.0,
            "g": 1.0,
            "q": 50000.0,
            "thrust": 0.0,
            "pitch": 90.0,
            "roll": 0.0,
            "yaw": 0.0,
            "lat": 0.0,
            "lon": 0.0,
            "phase": "coast",
            "wind_ned_0": 20.0,
            "wind_ned_1": 0.0,
            "wind_ned_2": 0.0,
            "launch_mode": "ground",
            "launch_pitch_deg": 90.0,
        }
        if i == 29:
            f["ablation"] = ab
        frames.append(f)

    report = diagnostic.diagnose(frames, _build_nominal_log())
    codes = {f.code for f in report.failures}
    assert "launch_conditions" in codes, (
        f"launch_conditions must fire alongside thermal_overload; got {codes}"
    )
    assert "thermal_overload" in codes, (
        f"thermal_overload must fire alongside launch_conditions; got {codes}"
    )
    root_causes = {f.root_cause for f in report.failures}
    assert "launch" in root_causes
    assert "structure" in root_causes
