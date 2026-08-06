/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance.cpp — FRG per-phase guidance DISPATCHER.
//
// Routes the current 6-phase bucket to its INDEPENDENT law (each in its own
// translation unit): boost table-tracking, midcourse gravity-turn, terminal
// biased-PN. Clone of v4 Guidance()'s s_s switch (GUIDANCE.cpp:875) — but the
// laws live in separate files (Rule #22/#24), unlike v4's one monolith.

#include "jihad/gnc_fused/fused_guidance.hpp"

namespace jihad::gnc_fused {

FrgGuidanceCmd FrgGuidance::stage(
    SixPhase phase, const jihad::gnc::NavState &nav,
    const std::optional<jihad::gnc::TargetState> &target, jihad::Scalar qbar_pa,
    bool terminal_falling_q,
    jihad::gnc::YawCommandAxisConvention yaw_command_axis_convention,
    bool skip_latched_accel_sample,
    jihad::Scalar control_bank_angle_rad) noexcept {
  diagnostics_ = FrgReferenceTrackingDiagnostics{};
  // Raj calls Guidance[n] before AutoPilot[n], so its command consumes the EMA
  // produced after plant[n-1]. Two sensor pipelines can reproduce that order:
  // a current-state sample returns the pre-update memory; a NavState sample
  // already latched from plant[n-1] updates and returns the current memory.
  // Both recovered policies run once before phase dispatch and track through
  // open-loop pages. Generic current-boundary profiles retain their historical
  // phase-local calls, so other vehicles are bit-identical.
  const bool recovered_previous =
      accel_fb_.output_semantics ==
      FrgAccelFeedbackOutputSemantics::RecoveredPreviousBoundary;
  const bool latched_previous_plant =
      accel_fb_.output_semantics ==
      FrgAccelFeedbackOutputSemantics::LatchedPreviousPlantBoundary;
  const bool continuous_filter = recovered_previous || latched_previous_plant;
  FrgAccelFeedback recovered_feedback{};
  if (continuous_filter &&
      !(latched_previous_plant && skip_latched_accel_sample)) {
    recovered_feedback =
        frg_accel_feedback_stage(accel_fb_, accel_fb_state_, nav,
                                 control_bank_angle_rad);
    diagnostics_.accel_feedback_pitch_g = recovered_feedback.pitch;
    diagnostics_.accel_feedback_yaw_g = recovered_feedback.yaw;
  }
  switch (phase) {
  case SixPhase::Boost1:
  case SixPhase::Boost2: {
    FrgGuidanceCmd cmd =
        frg_boost_stage(boost_, trim_, phase == SixPhase::Boost2, boost_state_,
                        nav, &diagnostics_);
    // v4 DEFAULT (psic_flg == 0) boost-yaw law: when a cross-track
    // profile is authored, REPLACE the bearing-angle closure
    // (du_yaw = psic − psim) with the cross-track acceleration law
    // (M_acc_yaw_command_0): du_yaw = −ayc + Azb_filter. This is what
    // raj's legacy sim actually flies in powered flight. INACTIVE (no
    // profile) ⇒ keep the bearing-angle closure (bit-identical,
    // Rule #20).
    if (lateral_dev_.active()) {
      const jihad::Scalar ayc = frg_lateral_deviation_accel_cmd(
          lateral_dev_, nav, qbar_pa, &diagnostics_);
      cmd.du_yaw = -ayc;
      // + Azb_filter: the SAME measured filtered load-factor inner
      // loop the terminal closes (Rule #23 shared stage). FRG's
      // terminal maps v4's +Azb_filter onto `-= fb.yaw`, so the boost
      // closure uses the identical convention. Neutral accel-feedback
      // (gain = 0) ⇒ fb.yaw = 0 ⇒ du_yaw = −ayc (Rule #20).
      const FrgAccelFeedback fb =
          continuous_filter
              ? recovered_feedback
              : frg_accel_feedback_stage(accel_fb_, accel_fb_state_, nav,
                                         control_bank_angle_rad);
      diagnostics_.accel_feedback_pitch_g = fb.pitch;
      diagnostics_.accel_feedback_yaw_g = fb.yaw;
      cmd.du_yaw += accel_fb_.yaw_command_sign * fb.yaw;
      // Convert the whole acceleration-loop command, including its
      // feedback term, once at the typed law boundary.
      cmd.du_yaw = jihad::gnc::canonical_body_yaw_command(
          cmd.du_yaw, yaw_command_axis_convention);
    }
    return cmd;
  }
  case SixPhase::MidcourseAsc:

  case SixPhase::DescentLowQ: {
    // Gravity-turn base (−α/−β) + optional midcourse trajectory-shaping
    // Δγ (v4 Gama_correction). Neutral gama ⇒ no change (Rule #20).
    FrgGuidanceCmd cmd = frg_gravity_turn_stage(nav);
    cmd.du_pitch += frg_gama_correction_stage(gama_, gama_state_, nav);
    return cmd;
  }
  case SixPhase::Terminal: {
    // v4 terminal glide-cruise (control_altitude + homing_phase): when a
    // glide is authored, the Terminal phase FIRST holds a cruise altitude
    // (gliding) until the range gate hands off to biased-PN, then blends
    // over blend_s. INACTIVE glide ⇒ this collapses to biased-PN
    // immediately (bit-identical, Rule #20).
    FrgGuidanceCmd cmd;
    const bool home = frg_glide_should_home(glide_, glide_state_, nav, target);
    if (glide_.active() && !home) {
      // Gliding: altitude-hold command (v4 ac_pitch = control_altitude).
      cmd = frg_glide_cruise_stage(glide_, nav, qbar_pa, terminal_falling_q);
      glide_state_.last_cruise_pitch = cmd.du_pitch; // v4 apc1
    } else {
      // Homing (or glide inactive): terminal biased-PN produces the
      // acceleration command (ac_pitch/ac_yaw in g).
      cmd = frg_pn_biased_stage(terminal_, pn_state_, nav, target, qbar_pa,
                                terminal_falling_q, &diagnostics_);
      // v4 cruise→PN blend over blend_s (t_sm) after the hand-off.
      if (glide_.active() && glide_state_.homing_entry_t.has_value() &&
          glide_.blend_s > jihad::Scalar{0}) {
        const jihad::Scalar dt = nav.t - *glide_state_.homing_entry_t;
        if (dt >= jihad::Scalar{0} && dt < glide_.blend_s) {
          const jihad::Scalar w = dt / glide_.blend_s; // 0→1
          cmd.du_pitch = w * cmd.du_pitch + (jihad::Scalar{1} - w) *
                                                glide_state_.last_cruise_pitch;
        }
      }
    }
    // Close the v4 acceleration (outer autopilot) loop by subtracting the
    // MEASURED filtered load factor (Azb/Ayb_filter) either way. Neutral
    // (gain = 0) ⇒ OPEN loop ⇒ cmd unchanged (Rule #20).
    const FrgAccelFeedback fb =
        continuous_filter
            ? recovered_feedback
            : frg_accel_feedback_stage(accel_fb_, accel_fb_state_, nav,
                                       control_bank_angle_rad);
    diagnostics_.accel_feedback_pitch_g = fb.pitch;
    diagnostics_.accel_feedback_yaw_g = fb.yaw;
    cmd.du_pitch += accel_fb_.pitch_command_sign * fb.pitch;
    cmd.du_yaw += accel_fb_.yaw_command_sign * fb.yaw;
    cmd.du_yaw = jihad::gnc::canonical_body_yaw_command(
        cmd.du_yaw, yaw_command_axis_convention);
    return cmd;
  }
  case SixPhase::Ballistic: {
    // Passive coast: no attitude command, but the optional Gama
    // correction still shapes the trajectory when authored (v4's gate
    // covers the ballistic leg). Neutral gama ⇒ {} (Rule #20).
    FrgGuidanceCmd cmd;
    cmd.du_pitch += frg_gama_correction_stage(gama_, gama_state_, nav);
    return cmd;
  }
  default:
    return {}; // passive coast ⇒ neutral
  }
}

} // namespace jihad::gnc_fused
