"""Tests for R9.3.1 — FailureAnalyzer feature extraction & mutation suggestions."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from m13_py.server.diagnostic import Failure, SuggestedAction
from m13_py.server.failure_analyzer import (
    FailureFeatures,
    MutationSuggestion,
    extract_features,
    rank_failures,
    suggest_mutations,
)

MUTATIONS_PATH = Path(__file__).resolve().parents[2] / "data" / "failure_mutations.yaml"


def _make_failure(
    *,
    root_cause: str = "wind",
    severity: str = "warn",
    confidence: float = 0.85,
    evidence: list | None = None,
    actions: list | None = None,
) -> Failure:
    return Failure(
        code=f"test_{root_cause}",
        title=f"Test {root_cause} failure",
        detail="Synthetic failure for testing.",
        severity=severity,
        root_cause=root_cause,
        confidence=confidence,
        evidence=evidence or [],
        suggested_actions=actions or [],
    )


def _wind_failure() -> Failure:
    return _make_failure(
        root_cause="wind",
        severity="warn",
        confidence=0.82,
        evidence=[
            "pitchOscillationRateHz Δ +1.20",
            "yawDeviationDeg Δ +4.5",
            "rmsPitchDevDeg Δ +3.1",
        ],
        actions=[
            SuggestedAction(
                param_key="aero.cross_wind_gain",
                direction=+1.0,
                rationale="Raise cross-wind gain.",
                confidence=0.82,
            ),
        ],
    )


# ── 1. Extract features from wind failure ──────────────────────────────
def test_extract_features_from_wind_failure():
    f = _wind_failure()
    ff = extract_features(f)
    assert ff.root_cause == "wind"
    assert ff.confidence == pytest.approx(0.82)
    assert ff.severity_score == pytest.approx(1.0)
    assert ff.action_count == 1
    assert ff.primary_param == "aero.cross_wind_gain"
    assert ff.primary_direction == pytest.approx(1.0)
    assert ff.evidence_count == 3
    assert ff.pitch_delta_deg == pytest.approx(1.2)


# ── 2. Severity mapping ────────────────────────────────────────────────
@pytest.mark.parametrize("sev,score", [("info", 0.0), ("advice", 0.5), ("warn", 1.0)])
def test_extract_features_severity_mapping(sev, score):
    f = _make_failure(severity=sev)
    ff = extract_features(f)
    assert ff.severity_score == pytest.approx(score)


# ── 3. Primary param extraction ────────────────────────────────────────
def test_extract_features_primary_param():
    actions = [
        SuggestedAction(
            param_key="gnc.pitch_rate_kd",
            direction=+1.0,
            rationale="Raise damping.",
            confidence=0.9,
        ),
        SuggestedAction(
            param_key="gnc.gain_schedule_mach1_scale",
            direction=+0.5,
            rationale="Stiffen schedule.",
            confidence=0.6,
        ),
    ]
    f = _make_failure(root_cause="gnc", actions=actions)
    ff = extract_features(f)
    assert ff.primary_param == "gnc.pitch_rate_kd"
    assert ff.primary_direction == pytest.approx(1.0)
    assert ff.action_count == 2


# ── 4. No actions → None primary param ─────────────────────────────────
def test_extract_features_no_actions():
    f = _make_failure(actions=[])
    ff = extract_features(f)
    assert ff.primary_param is None
    assert ff.primary_direction == pytest.approx(0.0)


# ── 5. Rank failures sorted by confidence ──────────────────────────────
def test_rank_failures_sorted_by_confidence():
    failures = [
        _make_failure(root_cause="aero", confidence=0.40),
        _make_failure(root_cause="gnc", confidence=0.90),
        _make_failure(root_cause="wind", confidence=0.65),
    ]
    ranked = rank_failures(failures)
    assert len(ranked) == 3
    assert ranked[0].confidence == pytest.approx(0.90)
    assert ranked[1].confidence == pytest.approx(0.65)
    assert ranked[2].confidence == pytest.approx(0.40)


# ── 6. Rank empty list ─────────────────────────────────────────────────
def test_rank_empty_list():
    assert rank_failures([]) == []


# ── 7. Suggest mutations for wind ──────────────────────────────────────
def test_suggest_mutations_for_wind():
    ff = extract_features(_wind_failure())
    mutations = suggest_mutations(ff)
    assert len(mutations) >= 1
    params = [m.param_key for m in mutations]
    assert "aero.cross_wind_gain" in params


# ── 8. Suggest mutations for sensor ────────────────────────────────────
def test_suggest_mutations_for_sensor():
    f = _make_failure(root_cause="sensor", severity="warn", confidence=0.78)
    ff = extract_features(f)
    mutations = suggest_mutations(ff)
    assert len(mutations) >= 1
    params = [m.param_key for m in mutations]
    assert "sensor.imu_cross_validation_threshold" in params


# ── 9. Suggest mutations for propulsion ────────────────────────────────
def test_suggest_mutations_for_propulsion():
    f = _make_failure(root_cause="propulsion", severity="advice", confidence=0.70)
    ff = extract_features(f)
    mutations = suggest_mutations(ff)
    assert len(mutations) >= 1
    params = [m.param_key for m in mutations]
    assert "propulsion.thrust_curve_scale" in params


# ── 10. YAML loads ──────────────────────────────────────────────────────
def test_mutations_yaml_loads():
    with open(MUTATIONS_PATH) as fh:
        data = yaml.safe_load(fh)
    assert "mutations" in data
    assert isinstance(data["mutations"], list)
    assert len(data["mutations"]) >= 7


# ── 11. YAML covers all 9 root causes ──────────────────────────────────
def test_mutations_yaml_covers_all_root_causes():
    with open(MUTATIONS_PATH) as fh:
        data = yaml.safe_load(fh)
    covered = {m["root_cause"] for m in data["mutations"]}
    required = {"propulsion", "aero", "gnc", "mass", "structure", "wind", "sensor", "actuator", "software"}
    assert required <= covered


# ── 12. Evidence parsing: real=X expected=Y format ─────────────────────
def test_extract_features_real_expected_format():
    f = _make_failure(
        root_cause="gnc",
        evidence=[
            "rmsPitchDevDeg real=4.50 expected=2.00",
            "maxPitchDevDeg real=8.00 expected=4.00",
        ],
    )
    ff = extract_features(f)
    assert ff.pitch_delta_deg == pytest.approx(125.0)


# ── 13. Evidence parsing: delta percentage ─────────────────────────────
def test_extract_features_delta_pct():
    f = _make_failure(
        root_cause="propulsion",
        evidence=[
            "boostDurationS Δ -8.5 %",
            "maxSpeedMps Δ +12.3 %",
        ],
    )
    ff = extract_features(f)
    assert ff.duration_delta_pct == pytest.approx(-8.5)
    assert ff.speed_delta_pct == pytest.approx(12.3)


# ── 14. Mutation delta scales with severity ────────────────────────────
def test_mutation_delta_scales_with_severity():
    f_warn = _make_failure(root_cause="gnc", severity="warn", confidence=0.8)
    f_info = _make_failure(root_cause="gnc", severity="info", confidence=0.8)
    m_warn = suggest_mutations(extract_features(f_warn))
    m_info = suggest_mutations(extract_features(f_info))
    assert len(m_warn) >= 1 and len(m_info) >= 1
    assert abs(m_warn[0].suggested_delta) > abs(m_info[0].suggested_delta)
