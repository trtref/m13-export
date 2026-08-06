/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_accel_feedback.hpp — FRG acceleration (outer)
// loop of the three-loop autopilot (v4 Azb/Ayb_filter clone,
// PILOT.CPP:851-853 filter + GUIDANCE.cpp:971-972 closure).
//
// INDEPENDENT, OPT-IN clone of v4's accelerometer feedback. Low-pass filters
// the MEASURED body load factor and CLOSES the terminal acceleration command:
//   du_pitch = ac_pitch − gain·n_pitch_filtered
//   du_yaw   = ac_yaw   − gain·n_yaw_filtered
// This is CONTROL (the autopilot's OUTER loop) — it consumes the guidance
// acceleration command (frg_pn_biased_stage's ac_pitch/ac_yaw). It is closed
// at the command-formation site exactly as v4 does (GUIDANCE.cpp), but the
// filter/closure live in this dedicated translation unit (Rule #22/#24).
//
// STRUCTURAL NOTE: FRG's FrgThreeLoop is a two-loop (attitude PI + rate
// damping); it consumes the guidance command OPEN-loop. This stage ADDS the
// acceleration loop FRG lacked. Because FRG already feeds ac_pitch (g) through
// k_att, subtracting the measured g-load-factor keeps consistent g-units — the
// downstream k_att/k_rate gains are unchanged.
//
// v4 uses this EVERY terminal tick (not dead code) with a fixed EMA (α = 0.25,
// "for 1.0 sec") and unity closure. The standalone defaults remain neutral.
// A causal vehicle profile explicitly authors bank rotation and the two command
// signs; the closure is applied to terminal pitch/yaw and boost yaw.
//
// Does NOT reuse the primary system's autopilot — deliberate dissimilar
// redundancy (MOCK_DEBT::frg-deliberate-dissimilar-redundancy, Rule #23
// override). See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §4.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

#include <cstdint>

namespace jihad::gnc_fused {

enum class FrgAccelFeedbackOutputSemantics : std::uint8_t {
  CurrentBoundary = 0,
  RecoveredPreviousBoundary = 1,
  // NavState carries the plant sample latched at n-1 into command boundary n.
  // Updating and returning EMA[n] therefore reproduces a source law that
  // consumed the filter after the n-1 plant boundary.
  LatchedPreviousPlantBoundary = 2,
};

// ---------------------------------------------------------------------------
// FrgAccelFeedbackConfig — the v4 Azb/Ayb accelerometer-feedback parameters.
//
//   alpha — EMA weight on the measured load factor (v4 (a + 3·prev)/4 ⇒ 0.25).
//           1 ⇒ raw (no smoothing); invalid (≤0, >1, NaN) ⇒ raw (fail-safe).
//   gain  — loop-closure gain. 0 ⇒ OPEN loop (INACTIVE ⇒ bit-identical). v4
//   = 1.
//
// v4 law (terminal): du_pitch = ac_pitch·k5 − Ayb_filter (unity closure). The
// EMA and closure are neutral by default (gain = 0) ⇒ du unchanged (Rule #20).
// ---------------------------------------------------------------------------
struct FrgAccelFeedbackConfig {
  jihad::Scalar alpha = 1.0;
  jihad::Scalar gain = 0.0;
  // Specific-force normalisation owned by the source/controller contract.
  // The physical default is standard gravity. A recovered law may author the
  // exact constant used by its equations (Raj v4 divides by 9.81).
  jihad::Scalar normalization_gravity_mps2 = 9.80665;
  bool rotate_by_bank = false;
  // Applied by FrgGuidance when closing the loop. Defaults reproduce the
  // original FRG subtraction; a vehicle profile may author PILOT's signs.
  jihad::Scalar pitch_command_sign = -1.0;
  jihad::Scalar yaw_command_sign = -1.0;
  FrgAccelFeedbackOutputSemantics output_semantics =
      FrgAccelFeedbackOutputSemantics::CurrentBoundary;
  bool active() const noexcept { return gain > jihad::Scalar{0}; }
};

// ---------------------------------------------------------------------------
// FrgAccelFeedbackState — caller-owned filter memory (Rule #20). reset() clears
// it; never a hidden static.
// ---------------------------------------------------------------------------
struct FrgAccelFeedbackState {
  jihad::Scalar n_pitch_filter = 0; // filtered pitch-plane load factor (g)
  jihad::Scalar n_yaw_filter = 0;   // filtered yaw-plane load factor (g)
};

// ---------------------------------------------------------------------------
// FrgAccelFeedback — the per-axis feedback to SUBTRACT from the guidance accel
// command (negative feedback closes the loop): du_pitch −= pitch, du_yaw −=
// yaw.
// ---------------------------------------------------------------------------
struct FrgAccelFeedback {
  jihad::Scalar pitch = 0;
  jihad::Scalar yaw = 0;
};

// Compute the acceleration-loop feedback from the sensed body load factor.
// The generic CurrentBoundary policy keeps OPEN loop (gain = 0) bit-identical:
// it returns zero with filter state UNTOUCHED. Both recovered policies model a
// continuously running AutoPilot filter and advance it through zero-gain
// phases. RecoveredPreviousBoundary returns the memory preceding a current-
// state sensor sample. LatchedPreviousPlantBoundary returns the updated memory
// because NavState's sample already belongs to plant boundary n-1. No
// accelerometer (has_accel_body = false) always returns zero and holds state.
// Pitch-plane load factor = −accel_body(2)/g (+1 g at level, matching
// the gravity-compensated ac_pitch); yaw-plane = accel_body(1)/g. NaN/Inf
// sensor samples hold the filter (Rule #12). MUTATES st ⇒ non-const.
FrgAccelFeedback
frg_accel_feedback_stage(const FrgAccelFeedbackConfig &cfg,
                         FrgAccelFeedbackState &st,
                         const jihad::gnc::NavState &nav) noexcept;

FrgAccelFeedback
frg_accel_feedback_stage(const FrgAccelFeedbackConfig &cfg,
                         FrgAccelFeedbackState &st,
                         const jihad::gnc::NavState &nav,
                         jihad::Scalar control_bank_angle_rad) noexcept;

} // namespace jihad::gnc_fused
