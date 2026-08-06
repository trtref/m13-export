/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/design/q_envelope.hpp — GAPS §6.2 closure (Sprint 4).
//
// Design-time max-Q envelope check. Maps the trajectory's worst-case
// dynamic pressure (already produced by the ballistic estimator /
// 6-DoF simulator) to a discrete structural class limit and emits a
// 3-tier verdict (safe / marginal / danger) the wizard surfaces in
// Stage 4 RunVerdict.
//
// The thresholds are conservative envelope limits drawn from the
// tactical-rocket structural-design literature, NOT FEA-derived
// numbers. They are intentionally a *first-cut* sanity check so the
// operator catches obvious frame-vs-trajectory mismatches before
// committing a run to the bench / range. A full FEA pass remains
// the authoritative verdict for any production design.
//
// References
// ----------
// - MIL-HDBK-310 §C.2: tactical-missile typical dynamic-pressure
//   envelope (200 kPa class).
// - NASA STD-5001A §4.3: Cat-A 1.5× ultimate safety factor → drives
//   the 30 % "marginal band" warning threshold.
// - Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed. §15.6:
//   structural-class breakdown by airframe material + wall.
//
// SR backing: SR-DSN-Q-ENVELOPE-001
//
// @req SR-DSN-Q-ENVELOPE-001

#pragma once

#include <string>

namespace jihad::design {

// -----------------------------------------------------------------------------
// Structural class — discrete bins ordered by ascending max-Q ceiling.
// -----------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding StructuralClass requires:
//   - q_envelope.cpp Q_THRESHOLD_*_PA per-class constant
//   - design feedback UI + Pydantic schema
//   - Page19Review verdict mapping + Rule #34 advisory contract
//   - DAL D reviewer pass (design-time structural classification)
// Rationale: 5 classes cover the industry q-envelope hierarchy (Hobby
// 50kPa / Amateur 100kPa / Sounding 200kPa / Tactical 400kPa / Exotic
// 800kPa). Each maps to a material + build-quality tier. A new value =
// new structural category with empirical threshold.
enum class StructuralClass {
    /// PLA / foamboard / plywood — model-rocket grade.
    Hobby      = 0,
    /// Thin aluminum (< 2 mm wall) or fiberglass — amateur HPR.
    Amateur    = 1,
    /// Standard aluminum (2–3 mm wall) — sounding rocket grade. **Default.**
    Sounding   = 2,
    /// Steel / composite / ribbed aluminum — tactical-missile grade.
    Tactical   = 3,
    /// FEA-validated mature design — exotic high-Q vehicles.
    Exotic     = 4,
};

// -----------------------------------------------------------------------------
// Tunable defaults — thresholds + safety bands exposed for tests + UI.
// -----------------------------------------------------------------------------

/// Class-specific max-Q ceilings (Pa). See the table in the file header.
constexpr double Q_THRESHOLD_HOBBY_PA    =  50000.0;  //  50 kPa
constexpr double Q_THRESHOLD_AMATEUR_PA  = 100000.0;  // 100 kPa
constexpr double Q_THRESHOLD_SOUNDING_PA = 200000.0;  // 200 kPa
constexpr double Q_THRESHOLD_TACTICAL_PA = 400000.0;  // 400 kPa
constexpr double Q_THRESHOLD_EXOTIC_PA   = 800000.0;  // 800 kPa

/// Safety-margin band — when (threshold - q) / threshold falls below
/// this ratio the verdict is `Marginal` rather than `Safe`. 0.30 mirrors
/// the NASA STD-5001A Cat-A 1.5× ultimate factor of safety (the residual
/// 33 % is the "warning shoulder" before the hard limit).
constexpr double Q_MARGIN_WARNING_RATIO  = 0.30;

// -----------------------------------------------------------------------------
// Inputs / outputs.
// -----------------------------------------------------------------------------

// CLOSED-ENUM (Rule #24): adding QEnvelopeVerdict requires:
//   - q_envelope.cpp classify-branch + Q_MARGIN_WARNING_RATIO
//   - Page19Review verdict UI + Rule #34 advisory contract
//   - DAL D reviewer pass (design-time structural verdict)
// Rationale: 4 verdicts (Safe ≥30% margin / Marginal / Danger / NotEvaluated)
// cover the q-envelope margin lattice. A new value = new margin policy
// or new "not yet" state.
enum class QEnvelopeVerdict {
    /// max_q comfortably below the class limit (margin ≥ 30 %).
    Safe         = 0,
    /// max_q within 30 % of the class limit — operator should know.
    Marginal     = 1,
    /// max_q exceeds the class limit — frame WILL fail in flight.
    Danger       = 2,
    /// max_q ≤ 0 (no trajectory yet) — not evaluated.
    NotEvaluated = 3,
};

struct QEnvelopeResult {
    /// The trajectory peak dynamic pressure that drove the verdict (Pa).
    double max_q_pa            = 0.0;
    /// The class-specific limit applied (Pa).
    double q_threshold_pa      = 0.0;
    /// (threshold − q) / threshold. Negative when q exceeds the limit.
    /// Returns 0 when the verdict is `NotEvaluated`.
    double margin_ratio        = 0.0;
    /// 3-tier verdict — caller-visible enum.
    QEnvelopeVerdict verdict   = QEnvelopeVerdict::NotEvaluated;
    /// The structural class the threshold came from (echoed for UI).
    StructuralClass applied_class = StructuralClass::Sounding;
};

// -----------------------------------------------------------------------------
// Primitive — exposed for unit tests + reuse by other engine code.
// -----------------------------------------------------------------------------

/// Resolve the max-Q ceiling for a given structural class (Pa).
double q_threshold_for_class(StructuralClass sclass);

/// Stable string label for a verdict — used by UI binding code so the
/// wizard never has to switch on the enum integer.
std::string verdict_label(QEnvelopeVerdict v);

/// Stable string label for a structural class.
std::string class_label(StructuralClass c);

// -----------------------------------------------------------------------------
// Top-level evaluator.
// -----------------------------------------------------------------------------

/// Evaluate the max-Q envelope against the picked structural class.
/// Returns `NotEvaluated` when max_q_pa ≤ 0 (no trajectory data yet);
/// the UI must render an "awaiting run" branch in that case.
[[nodiscard]] QEnvelopeResult evaluate_q_envelope(
    double max_q_pa,
    StructuralClass sclass = StructuralClass::Sounding);

}  // namespace jihad::design
