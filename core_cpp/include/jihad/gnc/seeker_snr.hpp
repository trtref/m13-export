// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/seeker_snr.hpp — shared range→SNR→lock primitive.
//
//
// PURPOSE: a single source of truth (Rule #23) for the range-dependent
// signal-to-noise ratio (SNR) of a homing seeker and the SNR→lock mapping.
// Both the post-run tactical analyser (jihad::gnc::SeekerModel) and the LIVE
// in-the-loop seeker (jihad::sim::sensor_models::SeekerLosModel, the
// ClosedLoopRunner tick) consume these functions, so the operator's authored
// SNR spec governs the report AND the simulated intercept with IDENTICAL math
// (no copy-paste drift — Rule #15 / Rule #23).
//
// PHYSICS (Rule #19 industry anchor — Skolnik, "Introduction to Radar
// Systems", 3rd ed., §1.2 the radar range equation; the received signal power
// falls as R^-4 for a two-way radar return and R^-2 for a one-way / radiometric
// (IR) source). Expressed in decibels relative to a calibrated operating point
// (nominal SNR at a reference range):
//
//     SNR(R) [dB] = nominal_snr_db + 10·n·log10(R_ref / R)
//
// with n = range_snr_exponent (n = 4 radar, n = 2 IR/radiometric). Detection
// requires SNR ≥ threshold; between threshold and saturation the probability of
// lock ramps smoothly (Hermite smoothstep) — a standard detection-statistics
// soft gate (Skolnik §2 probability of detection vs. SNR).
//
// IEEE 754 audit (Rule #12):
// - Non-finite / non-positive range or reference falls back to the nominal SNR
//   (the operating point) rather than producing −inf from log10(0).
// - The LIVE acquisition gate (snr_locks) ends on a std::isfinite check, so a
//   NaN SNR (e.g. NaN range fed through the formula) REJECTS — never spuriously
//   acquires (NaN >= threshold == false).
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5).
//
// Rule #20 determinism: pure functions of their arguments, no state, no RNG,
//   no wall clock — same inputs ⇒ bit-identical output on every platform.
// Rule #21 portability: std::log10 + std::isfinite only; Scalar fixed-width.
// Rule #25 self-documenting: every parameter unit-suffixed; named constants.
//
// @req SR-SEE-003 the seeker shall model a range-dependent SNR (radar range
//                 equation, R^-n) and gate lock on an SNR threshold.
// @req SR-SIM-SEEKER-LOS-005 the LIVE seeker LOS model shall reuse the SAME
//                 range→SNR→lock primitive as the post-run analyser so the
//                 operator's SNR spec governs the simulated intercept.

#pragma once

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"

#include <cmath>

namespace jihad::gnc {

// Range floor below which the 1/R radar equation is meaningless (contact). At
// or below it (or for a non-finite range / reference) the SNR is the calibrated
// operating point, not −inf (Rule #12 — no log10(0)). Matches the legacy
// SeekerModel kEpsilon so delegation is bit-identical.
inline constexpr Scalar kSeekerSnrRangeFloorM = static_cast<Scalar>(1.0e-12);

// Range-based SNR in decibels: nominal + 10·n·log10(R_ref / R) (Skolnik §1.2).
// Bit-identical to the legacy SeekerModel::snr_db_at_range body; a sub-floor or
// non-finite range/reference returns the nominal operating point (no log10(0)).
inline Scalar snr_db_at_range(Scalar nominal_snr_db, Scalar reference_range_m,
                              Scalar range_m, Scalar exponent) noexcept {
    JIHAD_ASSERT(std::isfinite(exponent));  // Holzmann Rule 5 — physical R^-n law
    if (range_m <= kSeekerSnrRangeFloorM ||
        reference_range_m <= kSeekerSnrRangeFloorM) {
        return nominal_snr_db;
    }
    return nominal_snr_db +
           static_cast<Scalar>(10) * exponent *
               std::log10(reference_range_m / range_m);
}

// Probability of lock from SNR: 0 below threshold, 1 above saturation, Hermite
// smoothstep (3t² − 2t³) in between. Bit-identical to the legacy
// SeekerModel::p_lock_from_snr body (the post-run report's soft detection ramp).
inline Scalar p_lock_from_snr(Scalar snr_db, Scalar threshold_db,
                              Scalar saturation_db) noexcept {
    JIHAD_ASSERT(std::isfinite(threshold_db) && std::isfinite(saturation_db));
    if (snr_db <= threshold_db) return static_cast<Scalar>(0);
    if (snr_db >= saturation_db) return static_cast<Scalar>(1);
    if (saturation_db <= threshold_db + kSeekerSnrRangeFloorM) {
        return snr_db >= threshold_db ? static_cast<Scalar>(1)
                                      : static_cast<Scalar>(0);
    }
    const Scalar t = (snr_db - threshold_db) / (saturation_db - threshold_db);
    return t * t * (static_cast<Scalar>(3) - static_cast<Scalar>(2) * t);
}

// Hard acquisition gate for the LIVE loop (Rule #20 deterministic — no RNG
// draw): the seeker detects the target iff its SNR at the current range meets
// the threshold. NaN-safe (Rule #12): a non-finite SNR rejects
// (NaN >= threshold == false; the trailing std::isfinite makes the intent
// explicit). This is the live analogue of the report's FailReason::SnrTooLow.
inline bool snr_locks(Scalar nominal_snr_db, Scalar reference_range_m,
                      Scalar range_m, Scalar exponent,
                      Scalar threshold_db) noexcept {
    const Scalar snr_db =
        snr_db_at_range(nominal_snr_db, reference_range_m, range_m, exponent);
    return std::isfinite(snr_db) && snr_db >= threshold_db;
}

}  // namespace jihad::gnc
