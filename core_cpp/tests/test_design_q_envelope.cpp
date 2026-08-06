// SPDX-License-Identifier: Apache-2.0
// test_design_q_envelope.cpp — GTests for GAPS §6.2 max-Q envelope check.
//
// @req SR-DSN-Q-ENVELOPE-001

#include <gtest/gtest.h>
#include "jihad/design/q_envelope.hpp"

using namespace jihad::design;

// ─── q_threshold_for_class — primitive lookup ──────────────────────────────

TEST(QEnvelopeThresholds, MatchesPublishedTable) {
    EXPECT_DOUBLE_EQ(q_threshold_for_class(StructuralClass::Hobby),     50000.0);
    EXPECT_DOUBLE_EQ(q_threshold_for_class(StructuralClass::Amateur),  100000.0);
    EXPECT_DOUBLE_EQ(q_threshold_for_class(StructuralClass::Sounding), 200000.0);
    EXPECT_DOUBLE_EQ(q_threshold_for_class(StructuralClass::Tactical), 400000.0);
    EXPECT_DOUBLE_EQ(q_threshold_for_class(StructuralClass::Exotic),   800000.0);
}

TEST(QEnvelopeThresholds, ThresholdsAreStrictlyAscending) {
    // The class ordering is meaningful — a Hobby frame must always be the
    // weakest, Exotic always the strongest. Tests pin this invariant.
    EXPECT_LT(q_threshold_for_class(StructuralClass::Hobby),
              q_threshold_for_class(StructuralClass::Amateur));
    EXPECT_LT(q_threshold_for_class(StructuralClass::Amateur),
              q_threshold_for_class(StructuralClass::Sounding));
    EXPECT_LT(q_threshold_for_class(StructuralClass::Sounding),
              q_threshold_for_class(StructuralClass::Tactical));
    EXPECT_LT(q_threshold_for_class(StructuralClass::Tactical),
              q_threshold_for_class(StructuralClass::Exotic));
}

// ─── Labels — UI-facing helpers ────────────────────────────────────────────

TEST(QEnvelopeLabels, VerdictLabelsAreStable) {
    EXPECT_EQ(verdict_label(QEnvelopeVerdict::Safe),         "safe");
    EXPECT_EQ(verdict_label(QEnvelopeVerdict::Marginal),     "marginal");
    EXPECT_EQ(verdict_label(QEnvelopeVerdict::Danger),       "danger");
    EXPECT_EQ(verdict_label(QEnvelopeVerdict::NotEvaluated), "not_evaluated");
}

TEST(QEnvelopeLabels, ClassLabelsAreStable) {
    EXPECT_EQ(class_label(StructuralClass::Hobby),    "hobby");
    EXPECT_EQ(class_label(StructuralClass::Amateur),  "amateur");
    EXPECT_EQ(class_label(StructuralClass::Sounding), "sounding");
    EXPECT_EQ(class_label(StructuralClass::Tactical), "tactical");
    EXPECT_EQ(class_label(StructuralClass::Exotic),   "exotic");
}

// ─── Verdict transitions — Sounding class (default) ────────────────────────

TEST(QEnvelopeVerdicts, WellBelowThresholdIsSafe) {
    // 50 kPa vs 200 kPa Sounding threshold → margin = 0.75 → Safe.
    const auto r = evaluate_q_envelope(50000.0, StructuralClass::Sounding);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::Safe);
    EXPECT_NEAR(r.margin_ratio, 0.75, 1e-12);
    EXPECT_DOUBLE_EQ(r.q_threshold_pa, 200000.0);
    EXPECT_DOUBLE_EQ(r.max_q_pa, 50000.0);
    EXPECT_EQ(r.applied_class, StructuralClass::Sounding);
}

TEST(QEnvelopeVerdicts, AtExactlyWarningBandTransitionsToMarginal) {
    // Q at (1 - 0.30) × 200 = 140 kPa → margin = 0.30 → strictly NOT
    // less than 0.30 → still Safe. One ULP above → Marginal.
    const auto safe = evaluate_q_envelope(140000.0, StructuralClass::Sounding);
    EXPECT_EQ(safe.verdict, QEnvelopeVerdict::Safe);
    const auto marginal = evaluate_q_envelope(140001.0, StructuralClass::Sounding);
    EXPECT_EQ(marginal.verdict, QEnvelopeVerdict::Marginal);
}

TEST(QEnvelopeVerdicts, WithinWarningBandIsMarginal) {
    // 180 kPa vs 200 kPa → margin = 0.10 → Marginal.
    const auto r = evaluate_q_envelope(180000.0, StructuralClass::Sounding);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::Marginal);
    EXPECT_NEAR(r.margin_ratio, 0.10, 1e-12);
}

TEST(QEnvelopeVerdicts, AtExactThresholdIsMarginalNotDanger) {
    // margin == 0 exactly → still Marginal (strict < 0 for Danger).
    const auto r = evaluate_q_envelope(200000.0, StructuralClass::Sounding);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::Marginal);
    EXPECT_NEAR(r.margin_ratio, 0.0, 1e-12);
}

TEST(QEnvelopeVerdicts, AboveThresholdIsDanger) {
    // 350 kPa vs 200 kPa → margin = -0.75 → Danger.
    const auto r = evaluate_q_envelope(350000.0, StructuralClass::Sounding);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::Danger);
    EXPECT_NEAR(r.margin_ratio, -0.75, 1e-12);
}

TEST(QEnvelopeVerdicts, FarAboveThresholdStillDanger) {
    // 10× the threshold → strongly negative margin, still Danger.
    const auto r = evaluate_q_envelope(2000000.0, StructuralClass::Sounding);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::Danger);
    EXPECT_LT(r.margin_ratio, -5.0);
}

// ─── Verdict transitions across classes ────────────────────────────────────

TEST(QEnvelopeVerdicts, SameQDifferentClassChangesVerdict) {
    // 80 kPa: Danger for Hobby, Marginal for Amateur, Safe for Sounding+.
    EXPECT_EQ(evaluate_q_envelope(80000.0, StructuralClass::Hobby).verdict,
              QEnvelopeVerdict::Danger);
    EXPECT_EQ(evaluate_q_envelope(80000.0, StructuralClass::Amateur).verdict,
              QEnvelopeVerdict::Marginal);
    EXPECT_EQ(evaluate_q_envelope(80000.0, StructuralClass::Sounding).verdict,
              QEnvelopeVerdict::Safe);
    EXPECT_EQ(evaluate_q_envelope(80000.0, StructuralClass::Tactical).verdict,
              QEnvelopeVerdict::Safe);
}

// ─── Degenerate / not-evaluated branch ─────────────────────────────────────

TEST(QEnvelopeVerdicts, ZeroMaxQIsNotEvaluated) {
    const auto r = evaluate_q_envelope(0.0, StructuralClass::Sounding);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::NotEvaluated);
    EXPECT_DOUBLE_EQ(r.max_q_pa, 0.0);
    EXPECT_DOUBLE_EQ(r.margin_ratio, 0.0);
    // Threshold + class still propagate so the UI can render the
    // "Awaiting trajectory" branch with the chosen class label.
    EXPECT_DOUBLE_EQ(r.q_threshold_pa, 200000.0);
    EXPECT_EQ(r.applied_class, StructuralClass::Sounding);
}

TEST(QEnvelopeVerdicts, NegativeMaxQIsNotEvaluated) {
    const auto r = evaluate_q_envelope(-100.0, StructuralClass::Tactical);
    EXPECT_EQ(r.verdict, QEnvelopeVerdict::NotEvaluated);
    EXPECT_DOUBLE_EQ(r.max_q_pa, 0.0);  // Caller cannot interpret negative q.
}

TEST(QEnvelopeVerdicts, DefaultClassIsSounding) {
    // No second argument → default Sounding class wired through.
    const auto r = evaluate_q_envelope(150000.0);
    EXPECT_EQ(r.applied_class, StructuralClass::Sounding);
    EXPECT_DOUBLE_EQ(r.q_threshold_pa, 200000.0);
}
