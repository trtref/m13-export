"""J-R9.0-NEW-17 — ``_rule_vibration_overload`` detects structural vibration
overload during boost.

This is the **seventeenth** diagnostic rule and the second rule in the
structure domain (after ``_rule_thermal_overload``).  It detects excessive
body-rate vibrations during the boost phase when correlated with high
dynamic pressure (transonic / max-Q region).

The twelve tests below cover:

  1.  High omega + high q → fires (warn, condition A).
  2.  Low omega (< 3 deg/s) → silent.
  3.  Low q (< 30 kPa) even with high omega → silent.
  4.  Short boost (< 20 frames) → silent.
  5.  Moderate omega + moderate q → fires (advice, condition B).
  6.  Confidence scales with rms_omega.
  7.  Suggested action param_keys resolve to ``tuning.BASELINE``.
  8.  ``_rule_vibration_overload`` registered in ``_RULES`` at [16] (17th).
  9.  ``to_dict`` serialises the failure correctly.
 10.  Coexists with thermal_overload.
 11.  Narration blurbs present (EN + AR).
 12.  Silent when no omega_body field on frames.

@req SR-DIAG-VIBRATION-001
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


def _vib_frame(
    t: float,
    *,
    phase: str = "boost",
    omega_x: float = 0.0,
    omega_y: float = 0.0,
    omega_z: float = 0.0,
    q: float = 30_000.0,
    include_omega: bool = True,
    ablation: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    f: Dict[str, Any] = {
        "t": t,
        "alt": 500.0 + 50.0 * t,
        "speed": 100.0 + 20.0 * t,
        "vz": 80.0,
        "g": 2.0,
        "dynamic_pressure": q,
        "q": q,
        "thrust": 2000.0 if phase == "boost" else 0.0,
        "pitch": 90.0,
        "roll": 0.0,
        "yaw": 0.0,
        "lat": 0.0,
        "lon": 0.0,
        "phase": phase,
    }
    if include_omega:
        f["omega_body_x"] = omega_x
        f["omega_body_y"] = omega_y
        f["omega_body_z"] = omega_z
    if ablation is not None:
        f["ablation"] = ablation
    return f


def _build_vib_log(
    n: int = 30,
    *,
    omega_x: float = 0.0,
    omega_y: float = 0.0,
    omega_z: float = 0.0,
    q: float = 30_000.0,
    include_omega: bool = True,
) -> List[Dict[str, Any]]:
    return [
        _vib_frame(
            _DT * i,
            omega_x=omega_x,
            omega_y=omega_y,
            omega_z=omega_z,
            q=q,
            include_omega=include_omega,
        )
        for i in range(n)
    ]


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
# 1. High omega + high q → fires (warn)
# ===========================================================================
def test_rule_fires_on_high_omega_high_q() -> None:
    """omega_x=0.15 rad/s → rms ~8.6 deg/s > 5.0, q=60 kPa > 50 kPa → warn."""
    real = _build_vib_log(n=30, omega_x=0.15, q=60_000.0)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "vibration_overload"]
    assert fails, (
        f"vibration_overload must fire on high omega+q; got: "
        f"{[f.code for f in report.failures]}"
    )
    f = fails[0]
    assert f.root_cause == "structure"
    assert f.severity == "warn"
    assert 0.5 < f.confidence <= 0.90
    evidence_flat = " ".join(f.evidence)
    assert "rmsOmegaDps" in evidence_flat
    assert "meanDynamicPressurePa" in evidence_flat
    assert "high_vibration_high_q" in evidence_flat


# ===========================================================================
# 2. Low omega → silent
# ===========================================================================
def test_rule_silent_on_low_omega() -> None:
    """rms ~0.57 deg/s < 3.0 → silent even with q=60 kPa."""
    real = _build_vib_log(n=30, omega_x=0.01, q=60_000.0)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "vibration_overload"]
    assert not fails, f"must be silent on low omega; got: {fails}"


# ===========================================================================
# 3. Low q → silent (even with high omega)
# ===========================================================================
def test_rule_silent_on_low_q() -> None:
    """mean_q=20 kPa < 30 kPa → silent even with rms ~8.6 deg/s."""
    real = _build_vib_log(n=30, omega_x=0.15, q=20_000.0)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "vibration_overload"]
    assert not fails, f"must be silent on low q; got: {fails}"


# ===========================================================================
# 4. Short boost (< 20 frames) → silent
# ===========================================================================
def test_rule_silent_on_short_boost() -> None:
    """Only 15 boost frames — too few for meaningful RMS."""
    real = _build_vib_log(n=15, omega_x=0.15, q=60_000.0)
    empty = diagnostic.analyse([])
    out = diagnostic._rule_vibration_overload(
        empty, empty, real, [],
    )
    assert out is None, f"must be silent on <20 frames; got: {out and out.code}"


# ===========================================================================
# 5. Moderate omega + moderate q → fires (advice)
# ===========================================================================
def test_rule_fires_advice_on_moderate_omega_q() -> None:
    """omega_x=0.07 → rms ~4.0 deg/s > 3.0, q=40 kPa > 30 kPa → advice.
    Condition A not met (rms < 5.0), so condition B fires."""
    real = _build_vib_log(n=30, omega_x=0.07, q=40_000.0)
    report = diagnostic.diagnose(real, _build_nominal_log())

    fails = [f for f in report.failures if f.code == "vibration_overload"]
    assert fails, (
        f"vibration_overload must fire (advice) on moderate omega+q; got: "
        f"{[f.code for f in report.failures]}"
    )
    f = fails[0]
    assert f.severity == "advice"
    assert f.root_cause == "structure"
    evidence_flat = " ".join(f.evidence)
    assert "moderate_vibration_moderate_q" in evidence_flat


# ===========================================================================
# 6. Confidence scales with rms_omega
# ===========================================================================
def test_confidence_scales_with_omega() -> None:
    """Higher omega → higher confidence. 0.25 rad/s caps at 0.90."""
    real_lo = _build_vib_log(n=30, omega_x=0.12, q=60_000.0)
    report_lo = diagnostic.diagnose(real_lo, _build_nominal_log())
    fails_lo = [f for f in report_lo.failures if f.code == "vibration_overload"]
    assert fails_lo

    real_hi = _build_vib_log(n=30, omega_x=0.25, q=60_000.0)
    report_hi = diagnostic.diagnose(real_hi, _build_nominal_log())
    fails_hi = [f for f in report_hi.failures if f.code == "vibration_overload"]
    assert fails_hi

    c_lo = fails_lo[0].confidence
    c_hi = fails_hi[0].confidence
    assert c_hi > c_lo, (
        f"confidence must increase with omega: c_lo={c_lo:.3f}, c_hi={c_hi:.3f}"
    )
    assert c_hi == pytest.approx(0.90, abs=1e-9), (
        f"very high omega should cap at 0.90; got {c_hi:.4f}"
    )


# ===========================================================================
# 7. Suggested action param_keys resolve to tuning.BASELINE
# ===========================================================================
def test_suggested_actions_carry_baseline_keys() -> None:
    """Every param_key the rule emits must exist in tuning.BASELINE."""
    expected_keys = [
        "structure.stiffness_factor",
        "aero.fin_cant_angle_deg",
    ]
    for key in expected_keys:
        assert key in tuning.BASELINE, (
            f"suggested_action param_key {key!r} is not in "
            "tuning.BASELINE — the action would not resolve"
        )

    real = _build_vib_log(n=30, omega_x=0.15, q=60_000.0)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "vibration_overload"]
    assert fails
    for a in fails[0].suggested_actions:
        assert a.param_key in tuning.BASELINE, (
            f"runtime suggested action {a.param_key!r} not in BASELINE"
        )

    actions = {a.param_key: a for a in fails[0].suggested_actions}
    assert actions["structure.stiffness_factor"].direction == pytest.approx(+1.0)
    assert actions["aero.fin_cant_angle_deg"].direction == pytest.approx(-1.0)


# ===========================================================================
# 8. Registered in _RULES at [16] (17th overall)
# ===========================================================================
def test_rule_registered_in_rules_tuple() -> None:
    """``_rule_vibration_overload`` is ``_RULES[16]`` (17th entry)."""
    assert diagnostic._rule_vibration_overload in diagnostic._RULES
    assert diagnostic._RULES[16] is diagnostic._rule_vibration_overload
    assert len(diagnostic._RULES) >= 17
    assert diagnostic._RULES[15] is diagnostic._rule_launch_conditions


# ===========================================================================
# 9. to_dict serialises the failure
# ===========================================================================
def test_to_dict_serialises() -> None:
    """DiagnosticReport.to_dict() must include vibration_overload
    with camelCase keys and structured evidence/suggestedActions."""
    real = _build_vib_log(n=30, omega_x=0.15, q=60_000.0)
    report = diagnostic.diagnose(real, _build_nominal_log())
    d = report.to_dict()
    assert "failures" in d
    vib = [f for f in d["failures"] if f["code"] == "vibration_overload"]
    assert vib, "vibration_overload must appear in to_dict output"
    vf = vib[0]
    assert vf["rootCause"] == "structure"
    assert vf["severity"] in ("warn", "advice")
    assert isinstance(vf["evidence"], list)
    assert isinstance(vf["suggestedActions"], list)
    assert len(vf["suggestedActions"]) >= 2
    for sa in vf["suggestedActions"]:
        assert "paramKey" in sa
        assert "direction" in sa
        assert "rationale" in sa


# ===========================================================================
# 10. Coexists with thermal_overload
# ===========================================================================
def test_coexists_with_thermal_overload() -> None:
    """A log that triggers both vibration_overload (high omega+q during
    boost) AND thermal_overload (burn-through ablation) must produce both."""
    ab = {
        "material": "pica",
        "fraction_remaining": 0.0,
        "burn_through": True,
        "final_mass_loss_kg": 0.5,
        "final_recession_m": 0.01,
    }
    frames: List[Dict[str, Any]] = []
    for i in range(30):
        frames.append(
            _vib_frame(
                _DT * i,
                omega_x=0.15,
                q=60_000.0,
                ablation=ab if i == 29 else None,
            )
        )

    report = diagnostic.diagnose(frames, _build_nominal_log())
    codes = {f.code for f in report.failures}
    assert "vibration_overload" in codes, (
        f"vibration_overload must fire alongside thermal_overload; got {codes}"
    )
    assert "thermal_overload" in codes, (
        f"thermal_overload must fire alongside vibration_overload; got {codes}"
    )
    root_causes = {f.root_cause for f in report.failures}
    assert "structure" in root_causes


# ===========================================================================
# 11. Narration EN + AR present
# ===========================================================================
def test_narration_has_en_and_ar() -> None:
    """Narration template has both English and Arabic blurbs."""
    blurb = narration._FAILURE_BLURB.get("vibration_overload")
    assert blurb is not None, "_FAILURE_BLURB missing vibration_overload entry"
    assert "en" in blurb and "ar" in blurb
    assert len(blurb["en"]) > 60, "EN blurb too short"
    assert len(blurb["ar"]) > 60, "AR blurb too short"
    en_lower = blurb["en"].lower()
    assert "vibration" in en_lower or "bending" in en_lower or "stiff" in en_lower


# ===========================================================================
# 12. Silent when no omega_body field
# ===========================================================================
def test_rule_silent_without_omega_fields() -> None:
    """Frames without omega_body_{x,y,z} → rms = 0 → silent."""
    real = _build_vib_log(n=30, q=60_000.0, include_omega=False)
    report = diagnostic.diagnose(real, _build_nominal_log())
    fails = [f for f in report.failures if f.code == "vibration_overload"]
    assert not fails, f"must be silent without omega_body fields; got: {fails}"
