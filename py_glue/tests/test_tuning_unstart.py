"""J-R9.3.x — Auto-tuning patch closure for the air-breathing unstart loop.

J-R9.0.5 added the `_rule_air_breathing_unstart` diagnostic rule.  This
suite proves the **end-to-end auto-tuning loop**: a `Failure` from that
rule, fed through `tuning.generate_patch`, produces a `TuningPatch` that
flips the two new BASELINE knobs (`propulsion.inlet_capture_margin` +
`gnc.envelope_warning_threshold`) in the recovery direction; the patch
then survives `tuning.predict_improvement` with a non-zero KPI delta.

  1. `generate_patch` returns 2 entries when fed an unstart failure
     above the confidence floor — one for each new BASELINE param.
  2. The `propulsion.inlet_capture_margin` entry has direction +1
     (the patch *increases* the margin).
  3. The `gnc.envelope_warning_threshold` entry has direction −1
     (the patch *decreases* the threshold).
  4. The patch respects `ParamSpec.min_value` / `max_value` clamping —
     widening the margin past 0.40 saturates at 0.40.
  5. The patch is suppressed when `min_confidence` floor is set above
     the failure's confidence.
  6. The patch is suppressed when the param key is in the
     `param_blocklist`.
  7. `source_failures` carries the originating code
     (`"air_breathing_unstart"`) so the UI can trace back.
  8. End-to-end: failure → patch → `predict_improvement` returns
     a non-zero positive KPI delta on the unstart-failed flight.
  9. Patch dict serialises through `to_dict()` cleanly (UI contract).
 10. SENSITIVITY rows match the BASELINE keys (no orphan
     sensitivity rows, no missing rows for the new params).
 11. Multiple failures targeting the same param accumulate
     (J-R9.0.5 should NOT collide with R9.0.4 software_fault).
 12. End-to-end vs the live diagnostic engine: synthesise an unstart
     log, run `diagnose() → generate_patch()`, verify both knobs
     appear in the entries.

@req SR-TUN-UNSTART-001
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PY_GLUE = REPO_ROOT / "py_glue"
if str(PY_GLUE) not in sys.path:
    sys.path.insert(0, str(PY_GLUE))

from m13_py.server import diagnostic, tuning  # noqa: E402


# ---------------------------------------------------------------------------
# Synthesised diagnostic report — minimum payload that triggers the patch.
# ---------------------------------------------------------------------------

def _unstart_failure_dict(*, confidence: float = 0.78) -> dict:
    """A `DiagnosticReport.to_dict()`-compatible failure entry as if
    `_rule_air_breathing_unstart` had fired with the given confidence."""
    return {
        "code": "air_breathing_unstart",
        "title": "Air-breathing inlet unstart detected",
        "detail": "...",
        "severity": "warn",
        "rootCause": "propulsion",
        "confidence": confidence,
        "evidence": [
            "dropoutCount 8",
            "longestRun 8",
            "baselineThrust 5000",
            "fuelAtFirstDropout 25.000",
            "envelopeBreachEvents 0",
        ],
        "suggestedActions": [
            {
                "paramKey": "propulsion.inlet_capture_margin",
                "direction": +1.0,
                "rationale": "widen capture-area margin",
                "confidence": confidence,
            },
            {
                "paramKey": "gnc.envelope_warning_threshold",
                "direction": -1.0,
                "rationale": "throttle back earlier",
                "confidence": confidence,
            },
        ],
    }


def _report_with(failure: dict) -> dict:
    """Wrap one failure into a minimal DiagnosticReport.to_dict() payload."""
    return {
        "sampleCountReal": 1500,
        "sampleCountExpected": 1500,
        "summary": "test",
        "metrics": [
            {"key": "peakAltitudeM", "real": 8000.0, "expected": 12000.0,
             "delta": -4000.0, "deltaPct": -33.3},
            {"key": "impulseProxy", "real": 2500.0, "expected": 4000.0,
             "delta": -1500.0, "deltaPct": -37.5},
            {"key": "maxSpeedMps", "real": 600.0, "expected": 800.0,
             "delta": -200.0, "deltaPct": -25.0},
            {"key": "boostDurationS", "real": 35.0, "expected": 60.0,
             "delta": -25.0, "deltaPct": -41.7},
        ],
        "phases": [],
        "failures": [failure],
        "events": [],
    }


# ---------------------------------------------------------------------------
# 1. Patch contains both knobs.
# ---------------------------------------------------------------------------

def test_patch_has_two_entries() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(report).to_dict()
    keys = {e["paramKey"] for e in patch["entries"]}
    assert "propulsion.inlet_capture_margin" in keys
    assert "gnc.envelope_warning_threshold" in keys
    assert len(patch["entries"]) == 2


# ---------------------------------------------------------------------------
# 2. Inlet capture margin moves UP.
# ---------------------------------------------------------------------------

def test_inlet_capture_margin_direction_positive() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(report)
    e = next(
        x for x in patch.entries
        if x.param_key == "propulsion.inlet_capture_margin"
    )
    assert e.after > e.before, (
        f"inlet_capture_margin should move UP (recovery widens margin); "
        f"before={e.before:.4f} after={e.after:.4f}"
    )
    assert e.delta > 0


# ---------------------------------------------------------------------------
# 3. Envelope warning threshold moves DOWN.
# ---------------------------------------------------------------------------

def test_envelope_warning_threshold_direction_negative() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(report)
    e = next(
        x for x in patch.entries
        if x.param_key == "gnc.envelope_warning_threshold"
    )
    assert e.after < e.before, (
        f"envelope_warning_threshold should move DOWN (earlier throttle-back); "
        f"before={e.before:.4f} after={e.after:.4f}"
    )
    assert e.delta < 0


# ---------------------------------------------------------------------------
# 4. ParamSpec bounds are respected — saturation clamps to max_value.
# ---------------------------------------------------------------------------

def test_inlet_capture_margin_clamps_to_max() -> None:
    """A safety_factor of 1.0 + a single big bump cannot push the
    capture margin past its declared max_value (0.40)."""
    report = _report_with(_unstart_failure_dict(confidence=0.99))
    patch = tuning.generate_patch(report, safety_factor=1.0)
    e = next(
        x for x in patch.entries
        if x.param_key == "propulsion.inlet_capture_margin"
    )
    spec = tuning.BASELINE["propulsion.inlet_capture_margin"]
    assert e.after <= spec.max_value + 1e-9
    assert e.after >= spec.min_value - 1e-9


def test_envelope_warning_threshold_clamps_to_min() -> None:
    report = _report_with(_unstart_failure_dict(confidence=0.99))
    patch = tuning.generate_patch(report, safety_factor=1.0)
    e = next(
        x for x in patch.entries
        if x.param_key == "gnc.envelope_warning_threshold"
    )
    spec = tuning.BASELINE["gnc.envelope_warning_threshold"]
    assert e.after >= spec.min_value - 1e-9
    assert e.after <= spec.max_value + 1e-9


# ---------------------------------------------------------------------------
# 5. Confidence floor suppresses the patch.
# ---------------------------------------------------------------------------

def test_low_confidence_failure_yields_no_patch() -> None:
    report = _report_with(_unstart_failure_dict(confidence=0.30))
    patch = tuning.generate_patch(report, min_confidence=0.50).to_dict()
    keys = {e["paramKey"] for e in patch["entries"]}
    assert "propulsion.inlet_capture_margin" not in keys
    assert "gnc.envelope_warning_threshold" not in keys
    # Both should appear in `skipped` with reason "below min_confidence".
    skipped_keys = {s["paramKey"] for s in patch["skipped"]}
    assert "propulsion.inlet_capture_margin" in skipped_keys
    assert "gnc.envelope_warning_threshold" in skipped_keys


# ---------------------------------------------------------------------------
# 6. Blocklist suppresses individual params.
# ---------------------------------------------------------------------------

def test_blocklist_skips_inlet_capture_margin() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(
        report, param_blocklist=["propulsion.inlet_capture_margin"]
    ).to_dict()
    keys = {e["paramKey"] for e in patch["entries"]}
    assert "propulsion.inlet_capture_margin" not in keys
    # The other knob still applies.
    assert "gnc.envelope_warning_threshold" in keys
    # And the blocked one shows up in skipped.
    skipped_reasons = {
        (s["paramKey"], s["reason"]) for s in patch["skipped"]
    }
    assert ("propulsion.inlet_capture_margin", "in blocklist") in skipped_reasons


# ---------------------------------------------------------------------------
# 7. source_failures carries the unstart code.
# ---------------------------------------------------------------------------

def test_source_failures_include_unstart_code() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(report)
    for e in patch.entries:
        assert "air_breathing_unstart" in e.source_failures


# ---------------------------------------------------------------------------
# 8. End-to-end: predict_improvement returns positive KPI delta.
# ---------------------------------------------------------------------------

def test_predict_improvement_yields_positive_kpi_delta() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(report).to_dict()
    verification = tuning.predict_improvement(report, patch)
    payload = verification.to_dict()
    # `peakAltitudeM` was 33% short of expected (real=8000, exp=12000).
    # The patch should close some fraction of that gap.
    altitude = next(
        m for m in payload["metrics"]
        if m["key"] == "peakAltitudeM"
    )
    assert altitude["gapBeforePct"] is not None
    assert altitude["gapAfterPct"] is not None
    assert altitude["gapAfterPct"] < altitude["gapBeforePct"], (
        f"patch should close peakAltitudeM gap: "
        f"before={altitude['gapBeforePct']:.2f}% "
        f"after={altitude['gapAfterPct']:.2f}%"
    )
    # The two new keys must appear in `contributingParams`.
    assert "propulsion.inlet_capture_margin" in payload["contributingParams"]
    assert "gnc.envelope_warning_threshold" in payload["contributingParams"]
    # And the verdict should be a non-empty string.
    assert isinstance(payload["verdict"], str) and payload["verdict"]


# ---------------------------------------------------------------------------
# 9. Patch dict serialisation is well-formed (UI contract).
# ---------------------------------------------------------------------------

def test_patch_dict_serialisation() -> None:
    report = _report_with(_unstart_failure_dict())
    patch = tuning.generate_patch(report).to_dict()
    assert isinstance(patch, dict)
    assert {"safetyFactor", "minConfidence", "summary", "entries", "skipped"} <= set(patch.keys())
    for e in patch["entries"]:
        assert {"paramKey", "label", "unit", "category", "before", "after",
                "delta", "deltaPct", "confidence", "rationale",
                "sourceFailures"} <= set(e.keys())
        # The two new params live in their declared categories.
        if e["paramKey"] == "propulsion.inlet_capture_margin":
            assert e["category"] == "propulsion"
        elif e["paramKey"] == "gnc.envelope_warning_threshold":
            assert e["category"] == "gnc"


# ---------------------------------------------------------------------------
# 10. SENSITIVITY ↔ BASELINE alignment for the new keys.
# ---------------------------------------------------------------------------

def test_sensitivity_rows_match_baseline_for_new_keys() -> None:
    for key in ("propulsion.inlet_capture_margin", "gnc.envelope_warning_threshold"):
        assert key in tuning.BASELINE, f"{key} missing from BASELINE"
        assert key in tuning.SENSITIVITY, (
            f"{key} missing from SENSITIVITY — predict_improvement would treat the "
            "patch as no-op"
        )
        # SENSITIVITY values must reference real diagnostic metric keys.
        valid_metrics = {"peakAltitudeM", "apogeeT", "maxSpeedMps", "maxQpa",
                         "rmsPitchDevDeg", "maxPitchDevDeg",
                         "boostDurationS", "coastDurationS", "impulseProxy"}
        for metric_key in tuning.SENSITIVITY[key].keys():
            assert metric_key in valid_metrics, (
                f"SENSITIVITY[{key!r}] references unknown metric {metric_key!r}"
            )


# ---------------------------------------------------------------------------
# 11. Coexistence with R9.0.4 software_fault — non-overlapping params.
# ---------------------------------------------------------------------------

def test_unstart_does_not_collide_with_software_fault() -> None:
    """Both rules can fire on the same flight log; their suggested
    actions must not target overlapping BASELINE params (otherwise the
    aggregator would average their directions and could cancel out)."""
    unstart = _unstart_failure_dict()
    sw_fault = {
        "code": "software_fault",
        "title": "...",
        "detail": "...",
        "severity": "warn",
        "rootCause": "software",
        "confidence": 0.65,
        "evidence": [],
        "suggestedActions": [
            {
                "paramKey": "scheduler.guidance_rate_hz",
                "direction": -1.0,
                "rationale": "lower the guidance rate",
                "confidence": 0.65,
            },
        ],
    }
    report = {
        "sampleCountReal": 1500,
        "sampleCountExpected": 1500,
        "summary": "combined",
        "metrics": [],
        "phases": [],
        "failures": [unstart, sw_fault],
        "events": [],
    }
    patch = tuning.generate_patch(report).to_dict()
    keys = [e["paramKey"] for e in patch["entries"]]
    # All three knobs present — no aggregation collision.
    assert "propulsion.inlet_capture_margin" in keys
    assert "gnc.envelope_warning_threshold" in keys
    assert "scheduler.guidance_rate_hz" in keys
    assert len(set(keys)) == len(keys), "duplicate paramKey in entries"


# ---------------------------------------------------------------------------
# 12. Live integration — diagnose() → generate_patch().
# ---------------------------------------------------------------------------

def _build_unstart_log() -> tuple[list, list]:
    """Replay the J-R9.0.5 unstart fabricator (same physics)."""
    _BOOST_HZ = 20.0
    _DT = 1.0 / _BOOST_HZ
    _BOOST_PEAK_N = 22_000.0
    _SUSTAINER_N = 5_000.0
    _FUEL_TOTAL_KG = 50.0
    _BURN_S = 60.0

    def _frame(t, thrust, fuel, phase="boost"):
        return {
            "t": t, "thrust": thrust, "propellant_remaining": fuel,
            "mass": 120.0 + fuel, "speed": 800.0, "alt": 12_000.0,
            "vz": 0.0, "g": 1.0, "q": 30_000.0, "pitch": 90.0,
            "roll": 0.0, "yaw": 0.0, "lat": 0.0, "lon": 0.0,
            "mach": 800.0 / 295.0, "phase": phase,
        }

    def _coast_frame(t):
        return {
            "t": t, "thrust": 0.0, "propellant_remaining": 0.0,
            "mass": 120.0, "speed": 600.0, "alt": 12_000.0, "vz": -20.0,
            "g": 1.0, "q": 15_000.0, "pitch": 80.0, "roll": 0.0,
            "yaw": 0.0, "lat": 0.0, "lon": 0.0, "mach": 2.0, "phase": "coast",
        }

    def _nominal():
        n = int(_BURN_S / _DT)
        fuel_per = _FUEL_TOTAL_KG / n
        out = []
        for i in range(n):
            t = i * _DT
            thr = _BOOST_PEAK_N if i < 10 else _SUSTAINER_N
            fuel = max(_FUEL_TOTAL_KG - fuel_per * i, 0.0)
            out.append(_frame(t, thr, fuel))
        out += [_coast_frame(_BURN_S + 0.1 * i) for i in range(1, 20)]
        return out

    expected = _nominal()
    real = _nominal()
    boost_idx = [i for i, f in enumerate(real) if f.get("phase") == "boost"]
    start = boost_idx[int(0.50 * len(boost_idx))]
    for idx in range(start, min(start + 8, len(boost_idx))):
        real[idx] = dict(real[idx])
        real[idx]["thrust"] = 100.0
    return real, expected


def test_live_diagnose_to_patch_pipeline() -> None:
    real, expected = _build_unstart_log()
    report = diagnostic.diagnose(real, expected).to_dict()
    # The unstart rule must have fired (J-R9.0.5 contract).
    codes = [f["code"] for f in report["failures"]]
    assert "air_breathing_unstart" in codes
    # And the resulting patch must include the two new BASELINE keys.
    patch = tuning.generate_patch(report).to_dict()
    keys = {e["paramKey"] for e in patch["entries"]}
    assert "propulsion.inlet_capture_margin" in keys
    assert "gnc.envelope_warning_threshold" in keys
