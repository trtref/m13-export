/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc/seeker_spectral.hpp — shared spectral / environment lock gate.
//
//
// PURPOSE: a single source of truth (Rule #23) for whether a seeker can detect
// its target AT ALL given its modality (kind) and the engagement environment,
// INDEPENDENT of geometry (FOV / range / SNR). Three physical denials:
//
//   * RFSemiActive needs its illuminator (parent radar) painting the target —
//     without it there is no reflected energy to home on (IlluminatorOff).
//   * RF seekers (Active + SemiActive) are denied by a jammer / countermeasure
//     swamping the receiver (Jammed).
//   * Optical (visible-band) needs daylight — at night (sun below the daylight
//     horizon) there is no reflected sunlight to image (DaylightFailure).
//
// Both the post-run tactical analyser (jihad::gnc::SeekerModel::measure) and the
// LIVE in-the-loop seeker (jihad::sim::sensor_models::SeekerLosModel, the
// ClosedLoopRunner tick) consume this so the operator's authored seeker KIND +
// environment governs the report AND the simulated intercept with IDENTICAL
// logic (no copy-paste drift — Rule #15 / Rule #23). These conditions are
// CONSTANT across a (short) engagement, so a spectrally-blind seeker simply
// never acquires → the homing loop coasts ballistic → a real miss.
//
// The kind is taken as an int that MIRRORS jihad::gnc::SeekerKind (a static_assert
// in seeker_model.cpp pins the mapping so it can never drift). This keeps the
// primitive lightweight — the flight seeker_los_model never includes the heavy
// seeker_model.hpp (gimbal / scene_matcher / smoke — Rule #6 source-set).
//
// IEEE 754 audit (Rule #12): the only scalar comparison (sun zenith vs the
//   daylight max) is written so a NaN sun_zenith does NOT spuriously pass
//   (NaN > max == false ⇒ "available"); callers floor/validate the zenith at
//   the wire (schemas.py ge=0,le=pi) so a NaN never reaches here in practice.
// Rule #20 determinism: pure function, no state, no RNG, no wall clock.
// Rule #21 portability: no transcendentals, Scalar fixed-width.
// Rule #25 self-documenting: named kind constants + unit-suffixed angles.
//
// @req SR-SEE-002 the seeker shall gate detection on its modality + environment
//                 (illuminator / jammer / daylight) before any geometric lock.
// @req SR-SIM-SEEKER-LOS-006 the LIVE seeker shall reuse the SAME spectral gate
//                 as the post-run analyser so the operator's KIND + environment
//                 govern the simulated intercept.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::gnc {

// Seeker-kind indices — MUST mirror jihad::gnc::SeekerKind (seeker_model.hpp).
// Pinned by a static_assert in seeker_model.cpp (Rule #23 drift guard); kept as
// ints here so the lightweight flight seeker_los_model needn't pull the heavy
// seeker_model.hpp (Rule #6). -1 = no spectral gate (the off-sentinel).
inline constexpr int kSeekerKindIR = 0;
inline constexpr int kSeekerKindRFActive = 1;
inline constexpr int kSeekerKindRFSemiActive = 2;
inline constexpr int kSeekerKindOptical = 3;
inline constexpr int kSeekerKindMultispectral = 4;
inline constexpr int kSeekerKindSpectralGateOff = -1;

// CLOSED-ENUM (Rule #24): adding SeekerSpectralFail requires:
//   - seeker_spectral.hpp::seeker_spectral_check + seeker_model.cpp
//   - SeekerModel::measure FailReason mapping and seeker tracking consumers
//   - test_seeker_spectral.cpp + tests under R11 seeker family
//   - DAL B reviewer pass (drives lock-health decisions on engagement)
// Rationale: 4 outcomes cover the modality-denial taxonomy independent
// of geometry — none, illuminator-off (semi-active RF), jammed (RF), and
// daylight-failure (optical at night). A new value = a new sensor
// modality or environmental gate, not an enum extension.
// Why a spectrally-modelled seeker cannot detect (independent of geometry).
enum class SeekerSpectralFail {
    None = 0,
    IlluminatorOff,    // RFSemiActive without an active illuminator
    Jammed,            // RF (Active|SemiActive) under countermeasure
    DaylightFailure,   // Optical at night (sun below the daylight horizon)
};

// Spectral / environment availability check (the modality denials above).
// Returns SeekerSpectralFail::None when the seeker can proceed to the geometric
// (FOV / range / SNR) pipeline. The check order (illuminator → jam → daylight)
// matches SeekerModel::measure exactly. kind == kSeekerKindSpectralGateOff (or
// any value outside [0,4]) ⇒ None (gate off — legacy bit-exact path).
inline SeekerSpectralFail seeker_spectral_check(
    int kind, bool illuminator_on, bool countermeasure, Scalar sun_zenith_rad,
    Scalar daylight_zenith_max_rad) noexcept {
    if (kind == kSeekerKindRFSemiActive && !illuminator_on) {
        return SeekerSpectralFail::IlluminatorOff;
    }
    if ((kind == kSeekerKindRFActive || kind == kSeekerKindRFSemiActive) &&
        countermeasure) {
        return SeekerSpectralFail::Jammed;
    }
    // Optical daylight gate. NaN-safe (Rule #12): NaN > max == false ⇒ the
    // night-fail branch is NOT taken on a poisoned zenith (treated as daylight).
    if (kind == kSeekerKindOptical &&
        sun_zenith_rad > daylight_zenith_max_rad) {
        return SeekerSpectralFail::DaylightFailure;
    }
    return SeekerSpectralFail::None;
}

// Convenience predicate for the live loop: true when the seeker is spectrally
// able to detect (None) — false when blind (any denial). A gate-off kind is
// always available.
inline bool seeker_spectrally_available(
    int kind, bool illuminator_on, bool countermeasure, Scalar sun_zenith_rad,
    Scalar daylight_zenith_max_rad) noexcept {
    return seeker_spectral_check(kind, illuminator_on, countermeasure,
                                 sun_zenith_rad, daylight_zenith_max_rad) ==
           SeekerSpectralFail::None;
}

}  // namespace jihad::gnc
