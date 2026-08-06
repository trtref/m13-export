"""Sprint 4 §6.2 — pybind11 parity tests for the max-Q envelope check.

Mirrors the C++ GTests in core_cpp/tests/test_design_q_envelope.cpp.
The pybind layer must surface bit-exact thresholds + verdicts so the
Python-side tooling (notebook studies, mission-DB validators) agrees
with the wizard surface and the simulator.

@req SR-DSN-Q-ENVELOPE-001
"""
from __future__ import annotations

import pytest

import m13_py

core = m13_py

# Convenience aliases — keeps the test bodies short.
SC = core.design.StructuralClass
V = core.design.QEnvelopeVerdict


# ─── Threshold table — bit-exact mirror of the C++ constants ───────────────


def test_class_thresholds_match_published_table() -> None:
    assert core.design.q_threshold_for_class(SC.Hobby) == 50_000.0
    assert core.design.q_threshold_for_class(SC.Amateur) == 100_000.0
    assert core.design.q_threshold_for_class(SC.Sounding) == 200_000.0
    assert core.design.q_threshold_for_class(SC.Tactical) == 400_000.0
    assert core.design.q_threshold_for_class(SC.Exotic) == 800_000.0


def test_module_constants_match_lookup() -> None:
    assert core.design.Q_THRESHOLD_HOBBY_PA == 50_000.0
    assert core.design.Q_THRESHOLD_AMATEUR_PA == 100_000.0
    assert core.design.Q_THRESHOLD_SOUNDING_PA == 200_000.0
    assert core.design.Q_THRESHOLD_TACTICAL_PA == 400_000.0
    assert core.design.Q_THRESHOLD_EXOTIC_PA == 800_000.0
    assert core.design.Q_MARGIN_WARNING_RATIO == 0.30


# ─── Label helpers ─────────────────────────────────────────────────────────


def test_verdict_labels_round_trip() -> None:
    assert core.design.q_envelope_verdict_label(V.Safe) == "safe"
    assert core.design.q_envelope_verdict_label(V.Marginal) == "marginal"
    assert core.design.q_envelope_verdict_label(V.Danger) == "danger"
    assert core.design.q_envelope_verdict_label(V.NotEvaluated) == "not_evaluated"


def test_class_labels_round_trip() -> None:
    assert core.design.q_envelope_class_label(SC.Hobby) == "hobby"
    assert core.design.q_envelope_class_label(SC.Amateur) == "amateur"
    assert core.design.q_envelope_class_label(SC.Sounding) == "sounding"
    assert core.design.q_envelope_class_label(SC.Tactical) == "tactical"
    assert core.design.q_envelope_class_label(SC.Exotic) == "exotic"


# ─── Verdict transitions — Sounding class (default) ────────────────────────


def test_well_below_threshold_is_safe() -> None:
    r = core.design.evaluate_q_envelope(50_000.0, SC.Sounding)
    assert r.verdict == V.Safe
    assert r.margin_ratio == pytest.approx(0.75)
    assert r.q_threshold_pa == 200_000.0
    assert r.max_q_pa == 50_000.0
    assert r.applied_class == SC.Sounding


def test_warning_band_transition_is_strict() -> None:
    # margin == 0.30 exactly → Safe; margin < 0.30 → Marginal.
    safe = core.design.evaluate_q_envelope(140_000.0, SC.Sounding)
    assert safe.verdict == V.Safe
    marginal = core.design.evaluate_q_envelope(140_001.0, SC.Sounding)
    assert marginal.verdict == V.Marginal


def test_within_warning_band_is_marginal() -> None:
    r = core.design.evaluate_q_envelope(180_000.0, SC.Sounding)
    assert r.verdict == V.Marginal
    assert r.margin_ratio == pytest.approx(0.10)


def test_at_exact_threshold_is_marginal_not_danger() -> None:
    r = core.design.evaluate_q_envelope(200_000.0, SC.Sounding)
    assert r.verdict == V.Marginal
    assert r.margin_ratio == pytest.approx(0.0)


def test_above_threshold_is_danger() -> None:
    r = core.design.evaluate_q_envelope(350_000.0, SC.Sounding)
    assert r.verdict == V.Danger
    assert r.margin_ratio == pytest.approx(-0.75)


def test_far_above_threshold_still_danger() -> None:
    r = core.design.evaluate_q_envelope(2_000_000.0, SC.Sounding)
    assert r.verdict == V.Danger
    assert r.margin_ratio < -5.0


# ─── Class sweep ──────────────────────────────────────────────────────────


def test_same_q_different_class_changes_verdict() -> None:
    q = 80_000.0
    assert core.design.evaluate_q_envelope(q, SC.Hobby).verdict == V.Danger
    assert core.design.evaluate_q_envelope(q, SC.Amateur).verdict == V.Marginal
    assert core.design.evaluate_q_envelope(q, SC.Sounding).verdict == V.Safe
    assert core.design.evaluate_q_envelope(q, SC.Tactical).verdict == V.Safe


# ─── Degenerate / not-evaluated branch ─────────────────────────────────────


def test_zero_q_is_not_evaluated() -> None:
    r = core.design.evaluate_q_envelope(0.0, SC.Sounding)
    assert r.verdict == V.NotEvaluated
    assert r.max_q_pa == 0.0
    assert r.margin_ratio == 0.0
    # Class context still propagates.
    assert r.q_threshold_pa == 200_000.0
    assert r.applied_class == SC.Sounding


def test_negative_q_is_not_evaluated() -> None:
    r = core.design.evaluate_q_envelope(-100.0, SC.Tactical)
    assert r.verdict == V.NotEvaluated
    assert r.max_q_pa == 0.0


def test_default_class_is_sounding() -> None:
    # Optional `sclass` falls back to Sounding.
    # 150 kPa @ 200 kPa Sounding threshold → margin = 0.25 < 0.30 → Marginal.
    r = core.design.evaluate_q_envelope(150_000.0)
    assert r.applied_class == SC.Sounding
    assert r.q_threshold_pa == 200_000.0
    assert r.verdict == V.Marginal
    assert r.margin_ratio == pytest.approx(0.25)
