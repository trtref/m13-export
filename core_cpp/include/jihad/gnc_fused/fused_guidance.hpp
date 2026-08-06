/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance.hpp — FRG independent guidance stage.
//
// FRG's OWN guidance laws — INDEPENDENT clones of v4 Guidance()
// (sim/simulator_rajeh_v4/GUIDANCE.cpp). This does NOT reuse the primary
// system's GuidanceLaw implementations (PnBiasedGuidance,
// ProportionalNavigationGuidance, PitchProgramGuidance, ...) — the operator's
// explicit choice: the reserve core carries its own guidance types so it can be
// discarded without touching the primary system, even at the cost of some
// duplication (MOCK_DEBT::frg-deliberate-dissimilar-redundancy, Rule #23
// override).
//
// Per-phase laws, each in its OWN translation unit (Rule #22/#24 — one law per
// file, mirroring the primary system where impact_angle_guidance.cpp /
// optimal_pn_guidance.cpp / ... are separate):
//   Boost 1/2                → fused_guidance_boost      (M_teta/M_psi
//   tracking) MidcourseAsc/DescentLowQ → fused_guidance_gravity_turn (−α / −β)
//   Terminal                 → fused_guidance_pn_biased
//                              (LOS_estimate2 vertical +
//                               M_acc_yaw_command2 horizontal)
//
// See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §4.

#pragma once

#include "jihad/gnc/body_axis_convention.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_guidance_accel_feedback.hpp"
#include "jihad/gnc_fused/fused_guidance_boost.hpp"
#include "jihad/gnc_fused/fused_guidance_cmd.hpp"
#include "jihad/gnc_fused/fused_guidance_gama_correction.hpp"
#include "jihad/gnc_fused/fused_guidance_glide_cruise.hpp"
#include "jihad/gnc_fused/fused_guidance_gravity_turn.hpp"
#include "jihad/gnc_fused/fused_guidance_lateral_deviation.hpp"
#include "jihad/gnc_fused/fused_guidance_pn_biased.hpp"
#include "jihad/gnc_fused/fused_phase_map.hpp"

#include <optional>
#include <utility>

namespace jihad::gnc_fused {

// ---------------------------------------------------------------------------
// FrgGuidance — the per-phase guidance dispatcher (clone of v4 Guidance()'s
// s_s switch). Owns the per-law config (the generated boost reference + the
// terminal biased-PN config) and the caller-owned bias-integrator state. Each
// law is a free function in its own translation unit; this class only routes
// the current phase to the matching law and holds the deterministic state
// (Rule #20 — reset() clears the bias integrator, never a hidden static).
// ---------------------------------------------------------------------------
class FrgGuidance {
public:
  // Install the GENERATED boost reference (tetac/psic tables). EMPTY ⇒ boost
  // is a zero command (Rule #20 neutral).
  void set_boost_reference(FrgBoostReference ref) noexcept {
    boost_ = std::move(ref);
  }

  // Install the terminal vertical biased-path and independent horizontal-law
  // parameters. Raj selects v4 LOS_estimate2 + M_acc_yaw_command2; the
  // generic default remains proportional-navigation compatible.
  // EMPTY (N ≤ 0) ⇒ terminal is a zero command (neutral).
  void set_terminal_config(FrgTerminalConfig cfg) noexcept {
    terminal_ = std::move(cfg);
  }

  // Install the v4 velocity-loss trim (theta_p/psi_p). Neutral by default
  // (burnout_speed_mps = 0, lateral_ref = 0) ⇒ pure table tracking (Rule #20).
  void set_boost_velocity_trim(FrgBoostVelocityTrim trim) noexcept {
    trim_ = trim;
  }

  // Install the v4 midcourse trajectory-shaping correction (Gama_correction).
  // Neutral by default (L_gama ≤ 0 or empty reference) ⇒ Δγ = 0 (Rule #20).
  void set_gama_correction(FrgGamaCorrectionConfig gama) noexcept {
    gama_ = std::move(gama);
  }

  // Install the v4 accelerometer feedback (Azb/Ayb_filter) — the acceleration
  // (outer) loop of the three-loop autopilot, closed in the TERMINAL phase.
  // Neutral by default (gain = 0) ⇒ OPEN loop ⇒ du unchanged (Rule #20).
  void set_accel_feedback(FrgAccelFeedbackConfig cfg) noexcept {
    accel_fb_ = cfg;
  }

  // Install the v4 DEFAULT (psic_flg == 0) boost cross-track lateral law
  // (M_acc_yaw_command_0). When a cross-track profile is authored, the boost
  // yaw command is REPLACED by −ayc + Azb_filter (the acceleration closure of
  // the commanded z_c/vz_c profile) instead of the bearing-angle error
  // (psic − psim). INACTIVE by default (empty profile) ⇒ the boost law keeps
  // its bearing-angle closure (bit-identical, Rule #20).
  void set_lateral_deviation(FrgLateralDeviationConfig cfg) noexcept {
    lateral_dev_ = std::move(cfg);
  }

  // Install the v4 terminal glide-cruise (control_altitude + homing_phase):
  // makes the Terminal phase GLIDING (altitude-hold until a range gate hands
  // off to biased-PN). INACTIVE by default (cruise_altitude_m ≤ 0 or
  // homing_range_m ≤ 0) ⇒ Terminal is biased-PN immediately (Rule #20).
  void set_glide_cruise(FrgGlideCruiseConfig cfg) noexcept { glide_ = cfg; }

  // Route the current phase to its law:
  //   Boost 1/2               → frg_boost_stage       (track generated tables)
  //   MidcourseAsc/DescentLowQ → frg_gravity_turn_stage (−α / −β) + Δγ trim
  //   Terminal                → frg_pn_biased_stage   (biased PN; mutates
  //   state) Ballistic               → passive coast + Δγ trim (gama correction
  //   only)
  // The coast phases (MidcourseAsc/Ballistic/DescentLowQ) add the optional
  // Gama_correction Δγ to du_pitch (neutral ⇒ no change). `qbar_pa` is the
  // current plant q̄ (Rule #108 choke point). The recovered boost cross-track
  // law deliberately selects `nav.previous_q_dynamic_pa` instead, reproducing
  // Raj's Guidance[n]→PilotGain[n] order without shifting position, velocity,
  // Mach or terminal guidance off tick n. It is only read when the lateral
  // profile is active, so it defaults to 0 for non-boost test callers. MUTATES the
  // biased-PN bias integrator + the gama ramp/vm_dot state. Under the typed
  // recovered-previous-boundary policy the accel-feedback filter advances on
  // every released phase boundary, matching Raj's Guidance→AutoPilot order;
  // current-boundary profiles retain phase-local updates ⇒ non-const.
  FrgGuidanceCmd
  stage(SixPhase phase, const jihad::gnc::NavState &nav,
        const std::optional<jihad::gnc::TargetState> &target,
        jihad::Scalar qbar_pa = jihad::Scalar{0},
        bool terminal_falling_q = false,
        jihad::gnc::YawCommandAxisConvention yaw_command_axis_convention =
            jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight,
        bool skip_latched_accel_sample = false,
        jihad::Scalar control_bank_angle_rad = jihad::Scalar{0}) noexcept;

  const FrgReferenceTrackingDiagnostics &diagnostics() const noexcept {
    return diagnostics_;
  }

  // Clear the biased-PN bias integrator + boost velocity-trim latch + gama
  // ramp/vm_dot state (config survives). Rule #20.
  void reset() noexcept {
    pn_state_.reset();
    boost_state_.reset();
    gama_state_.reset();
    accel_fb_state_ = FrgAccelFeedbackState{};
    glide_state_.reset();
    diagnostics_ = FrgReferenceTrackingDiagnostics{};
  }

private:
  FrgBoostReference boost_;    // generated tetac/psic tables (boost)
  FrgBoostVelocityTrim trim_;  // v4 theta_p/psi_p velocity-loss trim (boost)
  FrgBoostState boost_state_;  // v4 flg_vc/t_vc/psip_flg/t_psi0 (caller-owned)
  FrgTerminalConfig terminal_; // biased-PN params (terminal)
  FrgPnBiasedState pn_state_;  // v4 Bref1/b_int1/b1/kkk1/t_old1 (caller-owned)
  FrgGamaCorrectionConfig gama_;    // v4 Gama_correction gains/ref (midcourse)
  FrgGamaState gama_state_;         // v4 vm_t/t_ramp_gama (caller-owned)
  FrgAccelFeedbackConfig accel_fb_; // v4 Azb/Ayb accel-loop params (terminal)
  FrgAccelFeedbackState accel_fb_state_;  // v4 Azb/Ayb_filter (caller-owned)
  FrgLateralDeviationConfig lateral_dev_; // v4 M_acc_yaw_command_0 (boost yaw)
  FrgGlideCruiseConfig glide_; // v4 control_altitude + homing gate (terminal)
  FrgGlideCruiseState glide_state_; // v4 homing_phase/tt/apc1 (caller-owned)
  FrgReferenceTrackingDiagnostics diagnostics_;
};

} // namespace jihad::gnc_fused
