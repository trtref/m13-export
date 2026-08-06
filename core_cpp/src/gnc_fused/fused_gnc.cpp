/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_gnc.cpp — Fused Reserve GNC (FRG) implementation.
//
// Phase A: 6-phase map + neutral (zero) direct-fin output. See
// PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §11.

#include "jihad/gnc_fused/fused_gnc.hpp"

#include "jihad/common/assert.hpp"
#include "jihad/common/types.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/gnc/allocation.hpp"         // inverse_mix, FinLayout
#include "jihad/gnc/scheduler_air_data.hpp" // derive_scheduler_air_data
#include "jihad/math/quaternion.hpp"

#include <algorithm>
#include <array>
#include <cmath>
namespace jihad::gnc_fused {

using jihad::gnc::GuidanceCmd;
using jihad::gnc::GuidanceExecutionContract;
using jihad::gnc::NavState;
using jihad::gnc::TargetState;

SixPhase to_six_phase(int flight_phase, const NavState &nav) noexcept {
  using FP = jihad::dynamics::FlightPhase;
  switch (static_cast<FP>(flight_phase)) {
  case FP::SafeOnPad:
  case FP::Preflight:
  case FP::Armed:
  case FP::Launch:
  case FP::PoweredAscent:
    // Boost1/Boost2 split by the active powered stage (NavState::
    // stage_index, 0-based, stamped by ClosedLoopRunner from the mass
    // model). Stage 0 ⇒ Boost1; stage ≥1 ⇒ Boost2 (the v4 s_s=2 page).
    // The pre-launch phases above are always stage 0, and a single-
    // stage vehicle never leaves stage 0 ⇒ Boost1 only, so the Boost2
    // page stays inert exactly as before (Rule #20 bit-exact). A ≥3-
    // stage vehicle reuses the Boost2 page for every upper stage (the
    // v4 6-phase model carries only two boost buckets).
    return nav.stage_index >= 1 ? SixPhase::Boost2 : SixPhase::Boost1;
  case FP::Burnout:
  case FP::CoastAscent:
  case FP::NearSpaceAscent:
    return SixPhase::MidcourseAsc;
  case FP::ExoatmCoast:
  case FP::Apogee:
  case FP::Midcourse:
    // v4 s_s 4 (ballistic, ascending) vs 5 (descending, low q): NED
    // vertical velocity down-positive, so vel_ned(2) > 0 ⇒ descending.
    return nav.vel_ned(2) > jihad::Scalar{0} ? SixPhase::DescentLowQ
                                             : SixPhase::Ballistic;
  case FP::Terminal:
  case FP::ImpactPrep:
  case FP::Impact:
    return SixPhase::Terminal;
  case FP::MissionComplete:
  case FP::SafeMode:
  default:
    return SixPhase::Ballistic;
  }
}

static jihad::gnc::MissionMode
mission_mode_for_phase(SixPhase phase) noexcept {
  switch (phase) {
  case SixPhase::Boost1:
  case SixPhase::Boost2:
    return jihad::gnc::MissionMode::Boost;
  case SixPhase::MidcourseAsc:
    return jihad::gnc::MissionMode::Midcourse;
  case SixPhase::Ballistic:
  case SixPhase::DescentLowQ:
    return jihad::gnc::MissionMode::Coast;
  case SixPhase::Terminal:
    return jihad::gnc::MissionMode::Terminal;
  }
  return jihad::gnc::MissionMode::Standby;
}

// v4 M_stage() clone (GUIDANCE.cpp:97) — the reserve core's OWN phase machine,
// used when the catalog authors FrgStageMachineConfig. Reads mission time + the
// plant's real q̄ + vertical velocity; MUTATES the sticky terminal latch.
SixPhase frg_m_stage(const NavState &nav, jihad::Scalar q_dynamic_pa,
                     const FrgStageMachineConfig &cfg,
                     FrgStageMachineState &state) noexcept {
  // (0) v4 `if (flg_stage) return 6;` — once a descending re-entry latched
  //     Terminal, the phase is sticky (never bounces back to a coast bucket).
  if (state.terminal_latched)
    return SixPhase::Terminal;

  const jihad::Scalar t = nav.t;
  // v4 `Vym` is UP-positive vertical velocity; NED vel_ned(2) is DOWN-positive
  // ⇒ ascending ⇔ vel_ned(2) < 0 ⇔ vert_up > 0.
  const jihad::Scalar vert_up = -nav.vel_ned(2);
  // Plant's real q̄, NaN/Inf-safe (Rule #12): a non-finite/negative q̄ reads as
  // 0 (thin air) so the machine degrades to the ballistic branch, never NaN.
  const jihad::Scalar q =
      (std::isfinite(q_dynamic_pa) && q_dynamic_pa > jihad::Scalar{0})
          ? q_dynamic_pa
          : jihad::Scalar{0};

  // (1) v4 s_s==1 — primary boost: before burn-1 end, or before guidance
  //     starts (v4 `t < t_burn1 || (sepflg==0 && guid_flg==0)`; guid_start_s
  //     ≤ 0 ⇒ that OR-branch is inert).
  if (t < cfg.t_boost1_end_s || t < cfg.guid_start_s)
    return SixPhase::Boost1;
  // (2) v4 s_s==2 — sustain / energy-management window (θ_p/ψ_p latch here).
  if (t < cfg.t_sustain_end_s)
    return SixPhase::Boost2;
  // (3) v4 s_s==3 — ascending coast, in the atmosphere.
  if (q > cfg.atmos_floor_qbar_pa && vert_up > jihad::Scalar{0}) {
    return SixPhase::MidcourseAsc;
  }
  // (6) v4 s_s==6 — descending re-entry into dense air ⇒ Terminal (LATCHED).
  if (vert_up < jihad::Scalar{0} && q > cfg.terminal_qbar_pa) {
    state.terminal_latched = true;
    return SixPhase::Terminal;
  }
  // (5) v4 s_s==5 — descending, low q (thin atmosphere).
  if (vert_up < jihad::Scalar{0} && q > cfg.atmos_floor_qbar_pa) {
    return SixPhase::DescentLowQ;
  }
  // (4) v4 s_s==4 — ballistic (near apogee, thin air).
  return SixPhase::Ballistic;
}

FusedGnc::FusedGnc(FusedReserveConfig cfg) : cfg_(std::move(cfg)) {
  // Every direct-fin control sign MUST be authored before construction.
  // FusedGnc bypasses the moment allocator, so a missing physical sign can
  // turn damping into positive feedback. Reject that before any command.
  JIHAD_ASSERT(cfg_.pitch_control_sign_boost.has_value());
  JIHAD_ASSERT(cfg_.pitch_control_sign_post_sep.has_value());
  JIHAD_ASSERT(cfg_.yaw_control_sign_boost.has_value());
  JIHAD_ASSERT(cfg_.yaw_control_sign_post_sep.has_value());
  JIHAD_ASSERT(cfg_.roll_control_sign_boost.has_value());
  JIHAD_ASSERT(cfg_.roll_control_sign_post_sep.has_value());
  // The fields remain public for aggregate-style configuration compatibility,
  // so the constructor is the authoritative boundary even when a C++ caller
  // bypasses the setter. Reuse the setter to reject 0/NaN/Inf and canonicalise
  // every accepted value to exactly +/-1 before the config reaches compute().
  cfg_.set_transverse_control_signs(
      *cfg_.pitch_control_sign_boost, *cfg_.pitch_control_sign_post_sep,
      *cfg_.yaw_control_sign_boost, *cfg_.yaw_control_sign_post_sep);
  cfg_.set_roll_control_sign(*cfg_.roll_control_sign_boost,
                             *cfg_.roll_control_sign_post_sep);
  // A causal profile is a closed state-machine policy. Accepting a partial
  // page set would let an omitted pressure regime inherit the historical
  // phase schedule and re-introduce the unsafe 1 Pa low-q behaviour.
  JIHAD_ASSERT(cfg_.control_profile.complete());
  if (cfg_.launch_frame_latitude_rad.has_value()) {
    control_.set_launch_frame_latitude(*cfg_.launch_frame_latitude_rad);
  }
  // Install the GENERATED boost reference (tetac/psic) into the guidance
  // stage so Boost 1/2 track it (v4 M_teta_command/M_psi_command).
  guidance_.set_boost_reference(cfg_.boost_ref);
  // Install the v4 velocity-loss trim (theta_p/psi_p) for the boost phase.
  guidance_.set_boost_velocity_trim(cfg_.boost_trim);
  // Install the biased-PN terminal params (v4 M_acc_pitch_command).
  guidance_.set_terminal_config(cfg_.terminal);
  // Install the v4 midcourse trajectory-shaping correction (Gama_correction).
  guidance_.set_gama_correction(cfg_.gama_correction);
  // Install the v4 Wx/Wy/Wz_filter body-rate EMA into the control stage.
  control_.set_rate_filter(cfg_.rate_filter);
  // Install the v4 roll-ANGLE PI loop (wings-level regulator, PILOT.CPP:898-
  // 906). INACTIVE by default (both PI gains 0) ⇒ rate-only roll (Rule #20).
  control_.set_roll_loop(cfg_.roll_loop);
  // Install the v4 Azb/Ayb accelerometer feedback (accel outer loop) into the
  // guidance stage (closed in the terminal command formation, as v4 does).
  guidance_.set_accel_feedback(cfg_.accel_feedback);
  // Install the v4 DEFAULT (psic_flg == 0) boost cross-track lateral law
  // (M_acc_yaw_command_0). INACTIVE by default (empty profile) ⇒ the boost
  // yaw keeps its bearing-angle closure (bit-identical, Rule #20).
  guidance_.set_lateral_deviation(cfg_.lateral_deviation);
  // Install the v4 control_altitude + homing_phase terminal glide-cruise.
  guidance_.set_glide_cruise(cfg_.glide_cruise);
  // Install the v4 departure-protection guard (PILOT.CPP:1035). The PER-PHASE
  // saturation pages are resolved + installed each tick in compute() (the
  // clamp depends on the live phase), not once here.
  control_.set_departure_protection(cfg_.departure_roll_rate_rad_s,
                                    cfg_.departure_roll_fin_rad);
}

namespace {

// Decode the catalog tri-state guard (0 = any, 1 = require false,
// 2 = require true). Any other value is treated as "any" so an unknown
// authoring value cannot silently invert a guard.
FrgTriState to_tri_state(int value) noexcept {
  if (value == static_cast<int>(FrgTriState::RequireFalse)) {
    return FrgTriState::RequireFalse;
  }
  if (value == static_cast<int>(FrgTriState::RequireTrue)) {
    return FrgTriState::RequireTrue;
  }
  return FrgTriState::Any;
}

}  // namespace

void FusedReserveConfig::set_launch_frame_latitude(
    jihad::Scalar latitude_rad) {
  constexpr jihad::Scalar kHalfPi =
      jihad::Scalar{1.57079632679489661923};
  JIHAD_ASSERT(std::isfinite(latitude_rad));
  JIHAD_ASSERT(latitude_rad >= -kHalfPi);
  JIHAD_ASSERT(latitude_rad <= kHalfPi);
  launch_frame_latitude_rad = latitude_rad;
}

void FusedReserveConfig::set_boost_reference(
    std::vector<jihad::Scalar> time_s, std::vector<jihad::Scalar> pitch_cmd_deg,
    std::vector<jihad::Scalar> bearing_cmd_deg) noexcept {
  boost_ref.time_s = std::move(time_s);
  boost_ref.pitch_cmd_deg = std::move(pitch_cmd_deg);
  boost_ref.bearing_cmd_deg = std::move(bearing_cmd_deg);
}

void FusedReserveConfig::set_boost_pre_table_hold(
    jihad::Scalar pitch_deg, jihad::Scalar bearing_deg) noexcept {
  const bool valid =
      std::isfinite(pitch_deg) && std::isfinite(bearing_deg) &&
      pitch_deg >= jihad::Scalar{-90} && pitch_deg <= jihad::Scalar{90} &&
      bearing_deg >= jihad::Scalar{-360} && bearing_deg <= jihad::Scalar{360};
  boost_ref.has_pre_table_hold = valid;
  boost_ref.pre_table_pitch_deg = valid ? pitch_deg : jihad::Scalar{0};
  boost_ref.pre_table_bearing_deg = valid ? bearing_deg : jihad::Scalar{0};
}

void FusedReserveConfig::set_roll_loop(
    jihad::Scalar k_p_qinv, jihad::Scalar k_i_qinv, jihad::Scalar q_floor_pa,
    jihad::Scalar angle_sat_bias_rad, jihad::Scalar angle_sat_slope_rad_per_pa,
    jihad::Scalar angle_sat_knee_qbar_pa, jihad::Scalar angle_sat_cap_rad,
    jihad::Scalar integ_limit_rad, jihad::Scalar integ_limit_lowq_rad,
    jihad::Scalar integ_lowq_qbar_pa) noexcept {
  // v4 roll-angle PI (PILOT.CPP:898-906). Both PI gains 0 ⇒ INACTIVE (rate-
  // only roll, bit-identical, Rule #20). Non-finite ⇒ neutralised (Rule #12).
  const auto safe = [](jihad::Scalar v) noexcept {
    return std::isfinite(v) ? v : jihad::Scalar{0};
  };
  roll_loop.k_p_qinv = safe(k_p_qinv);
  roll_loop.k_i_qinv = safe(k_i_qinv);
  // q_floor must stay strictly positive (÷ q̄ guard); default to 1 Pa.
  const jihad::Scalar qf = safe(q_floor_pa);
  roll_loop.q_floor_pa = (qf > jihad::Scalar{0}) ? qf : jihad::Scalar{1};
  roll_loop.angle_sat_bias_rad = safe(angle_sat_bias_rad);
  roll_loop.angle_sat_slope_rad_per_pa = safe(angle_sat_slope_rad_per_pa);
  roll_loop.angle_sat_knee_qbar_pa = safe(angle_sat_knee_qbar_pa);
  roll_loop.angle_sat_cap_rad = safe(angle_sat_cap_rad);
  roll_loop.integ_limit_rad = safe(integ_limit_rad);
  roll_loop.integ_limit_lowq_rad = safe(integ_limit_lowq_rad);
  roll_loop.integ_lowq_qbar_pa = safe(integ_lowq_qbar_pa);
}

void FusedReserveConfig::set_boost_velocity_trim(
    jihad::Scalar burnout_speed_mps, jihad::Scalar kv,
    jihad::Scalar lateral_ref_speed_mps, jihad::Scalar k_lateral,
    jihad::Scalar reference_pitch_deg, jihad::Scalar pitch_ramp_s,
    bool guided_mode, bool trajectory_raise_enabled) noexcept {
  boost_trim.burnout_speed_mps = burnout_speed_mps;
  boost_trim.kv = kv;
  boost_trim.lateral_ref_speed_mps = lateral_ref_speed_mps;
  boost_trim.k_lateral = k_lateral;
  boost_trim.reference_pitch_deg = reference_pitch_deg;
  // No engine fallback: an unauthored ramp means "apply the trim at once".
  boost_trim.pitch_ramp_s =
      (std::isfinite(pitch_ramp_s) && pitch_ramp_s > jihad::Scalar{0})
          ? pitch_ramp_s
          : jihad::Scalar{0};
  boost_trim.guided_mode = guided_mode;
  boost_trim.trajectory_raise_enabled = trajectory_raise_enabled;
}

void FusedReserveConfig::set_boost_trim_limits(
    bool has_theta_limit, jihad::Scalar theta_trim_min_deg,
    jihad::Scalar theta_trim_max_deg, bool has_psi_limit,
    jihad::Scalar psi_trim_limit_deg, jihad::Scalar psi_ramp_s,
    jihad::Scalar lateral_deadband, jihad::Scalar command_fade_in_start_s,
    jihad::Scalar command_fade_in_end_s) noexcept {
  const auto safe = [](jihad::Scalar v) {
    return std::isfinite(v) ? v : jihad::Scalar{0};
  };
  boost_trim.has_theta_limit =
      has_theta_limit && std::isfinite(theta_trim_min_deg) &&
      std::isfinite(theta_trim_max_deg) &&
      theta_trim_max_deg >= theta_trim_min_deg;
  boost_trim.theta_trim_min_deg = safe(theta_trim_min_deg);
  boost_trim.theta_trim_max_deg = safe(theta_trim_max_deg);
  boost_trim.has_psi_limit =
      has_psi_limit && std::isfinite(psi_trim_limit_deg) &&
      psi_trim_limit_deg >= jihad::Scalar{0};
  boost_trim.psi_trim_limit_deg = safe(psi_trim_limit_deg);
  boost_trim.psi_ramp_s = safe(psi_ramp_s);
  boost_trim.lateral_deadband = safe(lateral_deadband);
  boost_trim.command_fade_in_start_s = safe(command_fade_in_start_s);
  boost_trim.command_fade_in_end_s = safe(command_fade_in_end_s);
}

void FusedReserveConfig::add_boost_speed_bias_rule(
    bool has_reference_pitch_min, jihad::Scalar reference_pitch_min_deg,
    bool has_reference_pitch_max, jihad::Scalar reference_pitch_max_deg,
    int require_guided, jihad::Scalar bias_mps) {
  JIHAD_ASSERT(std::isfinite(bias_mps));
  FrgBoostSpeedBiasRule rule;
  rule.has_reference_pitch_min = has_reference_pitch_min;
  rule.reference_pitch_min_deg = reference_pitch_min_deg;
  rule.has_reference_pitch_max = has_reference_pitch_max;
  rule.reference_pitch_max_deg = reference_pitch_max_deg;
  rule.require_guided = to_tri_state(require_guided);
  rule.bias_mps = bias_mps;
  boost_trim.speed_bias.push_back(rule);
}

void FusedReserveConfig::set_boost_trim_shape_coefficient(
    std::vector<jihad::Scalar> coefficient_num,
    std::vector<jihad::Scalar> coefficient_den,
    jihad::Scalar coefficient_scale) {
  JIHAD_ASSERT(std::isfinite(coefficient_scale));
  boost_trim.shape.coefficient_num = std::move(coefficient_num);
  boost_trim.shape.coefficient_den = std::move(coefficient_den);
  boost_trim.shape.coefficient_scale = coefficient_scale;
}

void FusedReserveConfig::add_boost_trim_rule(
    int stage_index, bool has_value_min, jihad::Scalar value_min_deg,
    bool has_value_max, jihad::Scalar value_max_deg,
    bool has_reference_pitch_min, jihad::Scalar reference_pitch_min_deg,
    bool has_reference_pitch_max, jihad::Scalar reference_pitch_max_deg,
    int require_guided, int require_trajectory_raise, jihad::Scalar scale,
    bool use_coefficient, bool assign) {
  constexpr int kStageLimit = 8;
  JIHAD_ASSERT(stage_index >= -1 && stage_index < kStageLimit);
  JIHAD_ASSERT(std::isfinite(scale));
  FrgBoostTrimRule rule;
  rule.has_value_min = has_value_min;
  rule.value_min_deg = value_min_deg;
  rule.has_value_max = has_value_max;
  rule.value_max_deg = value_max_deg;
  rule.has_reference_pitch_min = has_reference_pitch_min;
  rule.reference_pitch_min_deg = reference_pitch_min_deg;
  rule.has_reference_pitch_max = has_reference_pitch_max;
  rule.reference_pitch_max_deg = reference_pitch_max_deg;
  rule.require_guided = to_tri_state(require_guided);
  rule.require_trajectory_raise = to_tri_state(require_trajectory_raise);
  rule.scale = scale;
  rule.use_coefficient = use_coefficient;
  rule.assign = assign;
  if (stage_index < 0) {
    boost_trim.post_ramp_rules.push_back(rule);
    return;
  }
  if (boost_trim.shape.stages.size() <=
      static_cast<std::size_t>(stage_index)) {
    boost_trim.shape.stages.resize(static_cast<std::size_t>(stage_index) + 1);
  }
  boost_trim.shape.stages[static_cast<std::size_t>(stage_index)].push_back(
      rule);
}

void FusedReserveConfig::set_stage_machine(
    jihad::Scalar t_boost1_end_s, jihad::Scalar t_sustain_end_s,
    jihad::Scalar terminal_qbar_pa, jihad::Scalar atmos_floor_qbar_pa,
    jihad::Scalar guid_start_s) noexcept {
  stage_machine.t_boost1_end_s = t_boost1_end_s;
  stage_machine.t_sustain_end_s = t_sustain_end_s;
  // Positive-only guards (Rule #12): a non-positive q̄ threshold or guidance
  // start keeps the field's default rather than poisoning the comparison.
  if (std::isfinite(terminal_qbar_pa) && terminal_qbar_pa > jihad::Scalar{0}) {
    stage_machine.terminal_qbar_pa = terminal_qbar_pa;
  }
  if (std::isfinite(atmos_floor_qbar_pa) &&
      atmos_floor_qbar_pa > jihad::Scalar{0}) {
    stage_machine.atmos_floor_qbar_pa = atmos_floor_qbar_pa;
  }
  if (std::isfinite(guid_start_s) && guid_start_s >= jihad::Scalar{0}) {
    stage_machine.guid_start_s = guid_start_s;
  }
}

void FusedReserveConfig::set_midcourse_entry_command_ramp(
    jihad::Scalar midcourse_entry_command_ramp_s) noexcept {
  stage_machine.midcourse_entry_command_ramp_s =
      (std::isfinite(midcourse_entry_command_ramp_s) &&
       midcourse_entry_command_ramp_s > jihad::Scalar{0})
          ? midcourse_entry_command_ramp_s
          : jihad::Scalar{0};
}

void FusedReserveConfig::set_stage_machine_causal_ordering(
    int pressure_sample_boundary, int actuator_phase_boundary) noexcept {
  stage_machine.pressure_sample_boundary =
      pressure_sample_boundary == static_cast<int>(
                                      jihad::gnc::DynamicPressureSampleBoundary::
                                          PreviousSchedulerTick)
          ? jihad::gnc::DynamicPressureSampleBoundary::PreviousSchedulerTick
          : jihad::gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick;
  stage_machine.actuator_phase_uses_previous_tick =
      actuator_phase_boundary == 1;
}

void FusedReserveConfig::set_terminal_config(
    jihad::Scalar N, jihad::Scalar impact_angle_deg, jihad::Scalar tau_pn_s,
    jihad::Scalar accel_limit_g) noexcept {
  terminal.N = N;
  terminal.impact_angle_deg = impact_angle_deg;
  terminal.tau_pn_s = tau_pn_s;
  terminal.accel_limit_g = accel_limit_g;
}

void FusedReserveConfig::set_terminal_pitch_law(
    int pitch_law, jihad::Scalar pitch_los_rate_scale,
    jihad::Scalar pitch_los_rate_gain,
    jihad::Scalar range_squared_floor_m2) {
  JIHAD_ASSERT(
      pitch_law == static_cast<int>(
                       FrgTerminalPitchLaw::BiasedProportionalNavigation) ||
      pitch_law ==
          static_cast<int>(FrgTerminalPitchLaw::LosRateAcceleration));
  JIHAD_ASSERT(std::isfinite(pitch_los_rate_scale) &&
               pitch_los_rate_scale >= jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(pitch_los_rate_gain) &&
               pitch_los_rate_gain >= jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(range_squared_floor_m2) &&
               range_squared_floor_m2 > jihad::Scalar{0});
  terminal.pitch_law = static_cast<FrgTerminalPitchLaw>(pitch_law);
  terminal.pitch_los_rate_scale = pitch_los_rate_scale;
  terminal.pitch_los_rate_gain = pitch_los_rate_gain;
  terminal.pitch_range_squared_floor_m2 = range_squared_floor_m2;
}

void FusedReserveConfig::set_terminal_engagement_ramp(
    jihad::Scalar engagement_ramp_s) noexcept {
  terminal.engagement_ramp_s = engagement_ramp_s;
}

void FusedReserveConfig::set_terminal_yaw_law(
    int yaw_law, jihad::Scalar yaw_los_rate_gain,
    jihad::Scalar yaw_command_sign, jihad::Scalar yaw_accel_limit_g,
    jihad::Scalar vertical_range_floor_m,
    jihad::Scalar horizontal_range_floor_m) {
  JIHAD_ASSERT(
      yaw_law == static_cast<int>(FrgTerminalYawLaw::ProportionalNavigation) ||
      yaw_law == static_cast<int>(FrgTerminalYawLaw::LosRate));
  JIHAD_ASSERT(std::isfinite(yaw_los_rate_gain) &&
               yaw_los_rate_gain >= jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(yaw_command_sign) &&
               yaw_command_sign != jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(yaw_accel_limit_g) &&
               yaw_accel_limit_g > jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(vertical_range_floor_m) &&
               vertical_range_floor_m > jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(horizontal_range_floor_m) &&
               horizontal_range_floor_m > jihad::Scalar{0});
  terminal.yaw_law = static_cast<FrgTerminalYawLaw>(yaw_law);
  terminal.yaw_los_rate_gain = yaw_los_rate_gain;
  terminal.yaw_command_sign = yaw_command_sign > jihad::Scalar{0}
                                  ? jihad::Scalar{1}
                                  : jihad::Scalar{-1};
  terminal.yaw_accel_limit_g = yaw_accel_limit_g;
  terminal.vertical_range_floor_m = vertical_range_floor_m;
  terminal.horizontal_range_floor_m = horizontal_range_floor_m;
}

void FusedReserveConfig::set_terminal_geometry_policy(
    int pitch_axis, int pitch_gate, int yaw_gate, int gravity_compensation) {
  JIHAD_ASSERT(
      pitch_axis ==
          static_cast<int>(FrgTerminalPitchAxis::UnsignedHorizontalMagnitude) ||
      pitch_axis == static_cast<int>(FrgTerminalPitchAxis::LaunchToTargetAxis));
  JIHAD_ASSERT(pitch_gate == static_cast<int>(FrgTerminalPitchGate::None) ||
               pitch_gate == static_cast<int>(
                                 FrgTerminalPitchGate::TargetAheadAndNotAbove) ||
               pitch_gate == static_cast<int>(
                                 FrgTerminalPitchGate::PositiveTargetAxisVelocity));
  JIHAD_ASSERT(yaw_gate == static_cast<int>(FrgTerminalYawGate::None) ||
               yaw_gate == static_cast<int>(
                               FrgTerminalYawGate::PositiveTargetAxisVelocity));
  JIHAD_ASSERT(
      gravity_compensation ==
          static_cast<int>(FrgTerminalGravityCompensation::FlightPathCosine) ||
      gravity_compensation ==
          static_cast<int>(
              FrgTerminalGravityCompensation::BodyAttitudeProjection));
  terminal.pitch_axis = static_cast<FrgTerminalPitchAxis>(pitch_axis);
  terminal.pitch_gate = static_cast<FrgTerminalPitchGate>(pitch_gate);
  terminal.yaw_gate = static_cast<FrgTerminalYawGate>(yaw_gate);
  terminal.gravity_compensation =
      static_cast<FrgTerminalGravityCompensation>(gravity_compensation);
}

void FusedReserveConfig::add_terminal_command_envelope_band(
    bool falling_q, jihad::Scalar q_min_pa, jihad::Scalar q_max_pa,
    std::vector<jihad::Scalar> bias_num, std::vector<jihad::Scalar> bias_den,
    std::vector<jihad::Scalar> pitch_num, std::vector<jihad::Scalar> pitch_den,
    std::vector<jihad::Scalar> yaw_num, std::vector<jihad::Scalar> yaw_den,
    jihad::Scalar q_floor_pa) {
  JIHAD_ASSERT(std::isfinite(q_min_pa) && q_min_pa >= jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(q_max_pa) && q_max_pa >= jihad::Scalar{0});
  JIHAD_ASSERT(!(q_max_pa > jihad::Scalar{0}) || q_max_pa > q_min_pa);
  JIHAD_ASSERT(std::isfinite(q_floor_pa) && q_floor_pa > jihad::Scalar{0});
  FrgTerminalCommandEnvelopeBand band;
  band.q_min_pa = q_min_pa;
  band.q_max_pa = q_max_pa;
  band.bias_limit_g = FrgQRational{std::move(bias_num), std::move(bias_den)};
  band.pitch_limit_g = FrgQRational{std::move(pitch_num), std::move(pitch_den)};
  band.yaw_limit_g = FrgQRational{std::move(yaw_num), std::move(yaw_den)};
  terminal.command_envelope.q_floor_pa = q_floor_pa;
  auto &bands = falling_q ? terminal.command_envelope.falling_q
                          : terminal.command_envelope.rising_q;
  bands.push_back(std::move(band));
}

void FusedReserveConfig::clear_terminal_command_envelope() noexcept {
  terminal.command_envelope.rising_q.clear();
  terminal.command_envelope.falling_q.clear();
}

void FusedReserveConfig::set_glide_cruise_shape(
    jihad::Scalar outer_scale, jihad::Scalar low_q_outer_scale,
    jihad::Scalar low_q_qbar_pa, int gravity_reference,
    bool gravity_normalized_by_g, jihad::Scalar post_clamp_scale) noexcept {
  if (std::isfinite(outer_scale) && outer_scale > jihad::Scalar{0}) {
    glide_cruise.outer_scale = outer_scale;
  }
  // Either bound non-positive ⇒ the low-q page stays disabled.
  if (std::isfinite(low_q_outer_scale) && std::isfinite(low_q_qbar_pa) &&
      low_q_outer_scale > jihad::Scalar{0} &&
      low_q_qbar_pa > jihad::Scalar{0}) {
    glide_cruise.low_q_outer_scale = low_q_outer_scale;
    glide_cruise.low_q_qbar_pa = low_q_qbar_pa;
  }
  glide_cruise.gravity_reference =
      gravity_reference == 1
          ? FrgGlideGravityReference::BodyAttitudeProjection
          : FrgGlideGravityReference::FlightPathCosine;
  glide_cruise.gravity_normalized_by_g = gravity_normalized_by_g;
  if (std::isfinite(post_clamp_scale) && post_clamp_scale > jihad::Scalar{0}) {
    glide_cruise.post_clamp_scale = post_clamp_scale;
  }
}

void FusedReserveConfig::add_glide_cruise_inner_limit_band(
    bool falling_q, jihad::Scalar q_min_pa, jihad::Scalar q_max_pa,
    std::vector<jihad::Scalar> limit_num, std::vector<jihad::Scalar> limit_den,
    jihad::Scalar q_floor_pa) {
  JIHAD_ASSERT(std::isfinite(q_min_pa) && q_min_pa >= jihad::Scalar{0});
  JIHAD_ASSERT(std::isfinite(q_max_pa) && q_max_pa >= jihad::Scalar{0});
  JIHAD_ASSERT(!(q_max_pa > jihad::Scalar{0}) || q_max_pa > q_min_pa);
  JIHAD_ASSERT(std::isfinite(q_floor_pa) && q_floor_pa > jihad::Scalar{0});
  FrgGlideCruiseLimitBand band;
  band.q_min_pa = q_min_pa;
  band.q_max_pa = q_max_pa;
  band.limit_g = FrgQRational{std::move(limit_num), std::move(limit_den)};
  glide_cruise.inner_limit.q_floor_pa = q_floor_pa;
  auto &bands = falling_q ? glide_cruise.inner_limit.falling_q
                          : glide_cruise.inner_limit.rising_q;
  bands.push_back(std::move(band));
}

void FusedReserveConfig::clear_glide_cruise_inner_limit() noexcept {
  glide_cruise.inner_limit.rising_q.clear();
  glide_cruise.inner_limit.falling_q.clear();
}

void FusedReserveConfig::set_gama_correction(jihad::Scalar L_x,
                                             jihad::Scalar L_y,
                                             jihad::Scalar L_v,
                                             jihad::Scalar L_gama,
                                             jihad::Scalar clamp_rad,
                                             jihad::Scalar ramp_s) noexcept {
  gama_correction.L_x = L_x;
  gama_correction.L_y = L_y;
  gama_correction.L_v = L_v;
  gama_correction.L_gama = L_gama;
  if (std::isfinite(clamp_rad) && clamp_rad > jihad::Scalar{0}) {
    gama_correction.clamp_rad = clamp_rad;
  }
  if (std::isfinite(ramp_s) && ramp_s >= jihad::Scalar{0}) {
    gama_correction.ramp_s = ramp_s;
  }
}

void FusedReserveConfig::set_gama_reference(
    std::vector<jihad::Scalar> time_s, std::vector<jihad::Scalar> downrange_m,
    std::vector<jihad::Scalar> altitude_m,
    std::vector<jihad::Scalar> speed_mps) noexcept {
  gama_correction.reference.time_s = std::move(time_s);
  gama_correction.reference.downrange_m = std::move(downrange_m);
  gama_correction.reference.altitude_m = std::move(altitude_m);
  gama_correction.reference.speed_mps = std::move(speed_mps);
}

void FusedReserveConfig::set_rate_filter(jihad::Scalar alpha_roll,
                                         jihad::Scalar alpha_pitch,
                                         jihad::Scalar alpha_yaw) noexcept {
  rate_filter.alpha_roll = alpha_roll;
  rate_filter.alpha_pitch = alpha_pitch;
  rate_filter.alpha_yaw = alpha_yaw;
}

void FusedReserveConfig::set_accel_feedback(jihad::Scalar alpha,
                                            jihad::Scalar gain) noexcept {
  accel_feedback.alpha = alpha;
  accel_feedback.gain = gain;
}

void FusedReserveConfig::set_lateral_deviation(
    std::vector<jihad::Scalar> time_s, std::vector<jihad::Scalar> pos_cmd_m,
    std::vector<jihad::Scalar> vel_cmd_mps, jihad::Scalar k_vz,
    jihad::Scalar firing_azimuth_rad, jihad::Scalar cross_track_sign) noexcept {
  lateral_deviation.time_s = std::move(time_s);
  lateral_deviation.pos_cmd_m = std::move(pos_cmd_m);
  lateral_deviation.vel_cmd_mps = std::move(vel_cmd_mps);
  // Rule #12: a non-finite / non-positive velocity weight ⇒ v4 default (20).
  lateral_deviation.k_vz = (std::isfinite(k_vz) && k_vz > jihad::Scalar{0})
                               ? k_vz
                               : jihad::Scalar{20.0};
  lateral_deviation.firing_azimuth_rad =
      std::isfinite(firing_azimuth_rad) ? firing_azimuth_rad : jihad::Scalar{0};
  // Sign calibration is strictly ±1; anything else (0, NaN) ⇒ +1 (Rule #12).
  lateral_deviation.cross_track_sign = (cross_track_sign < jihad::Scalar{0})
                                           ? jihad::Scalar{-1}
                                           : jihad::Scalar{1};
}

void FusedReserveConfig::set_glide_cruise(jihad::Scalar cruise_altitude_m,
                                          jihad::Scalar homing_range_m,
                                          jihad::Scalar k_alt,
                                          jihad::Scalar k_alt_rate,
                                          jihad::Scalar accel_limit_g,
                                          jihad::Scalar blend_s) noexcept {
  glide_cruise.cruise_altitude_m = cruise_altitude_m;
  glide_cruise.homing_range_m = homing_range_m;
  if (std::isfinite(k_alt) && k_alt > jihad::Scalar{0}) {
    glide_cruise.k_alt = k_alt;
  }
  if (std::isfinite(k_alt_rate) && k_alt_rate > jihad::Scalar{0}) {
    glide_cruise.k_alt_rate = k_alt_rate;
  }
  if (std::isfinite(accel_limit_g) && accel_limit_g > jihad::Scalar{0}) {
    glide_cruise.accel_limit_g = accel_limit_g;
  }
  if (std::isfinite(blend_s) && blend_s >= jihad::Scalar{0}) {
    glide_cruise.blend_s = blend_s;
  }
}

void FusedReserveConfig::set_glide_homing_gates(
    jihad::Scalar homing_range_scale,
    jihad::Scalar homing_range_max_tgo_s,
    jihad::Scalar traveled_range_gate_m,
    jihad::Scalar traveled_range_max_tgo_s,
    jihad::Scalar speed_gate_mps) noexcept {
  if (std::isfinite(homing_range_scale) &&
      homing_range_scale > jihad::Scalar{0}) {
    glide_cruise.homing_range_scale = homing_range_scale;
  }
  if (std::isfinite(homing_range_max_tgo_s) &&
      homing_range_max_tgo_s >= jihad::Scalar{0}) {
    glide_cruise.homing_range_max_tgo_s = homing_range_max_tgo_s;
  }
  if (std::isfinite(traveled_range_gate_m) &&
      traveled_range_gate_m >= jihad::Scalar{0}) {
    glide_cruise.traveled_range_gate_m = traveled_range_gate_m;
  }
  if (std::isfinite(traveled_range_max_tgo_s) &&
      traveled_range_max_tgo_s >= jihad::Scalar{0}) {
    glide_cruise.traveled_range_max_tgo_s = traveled_range_max_tgo_s;
  }
  if (std::isfinite(speed_gate_mps) && speed_gate_mps >= jihad::Scalar{0}) {
    glide_cruise.speed_gate_mps = speed_gate_mps;
  }
}

void FusedReserveConfig::set_phase_saturation(
    int phase, const FrgSaturationConfig &page) noexcept {
  if (phase < static_cast<int>(SixPhase::Boost1) ||
      phase > static_cast<int>(SixPhase::Terminal)) {
    return; // Rule #12: ignore out-of-range phase.
  }
  // A non-finite coefficient ⇒ 0 (that clamp stays disabled, Rule #12); the
  // page is sanitised field-by-field so a mis-authored NaN never reaches the
  // hot-path clamp. cmd_lowq_pitch_mult defaults to 1 (no shrink).
  auto safe = [](jihad::Scalar v) noexcept {
    return std::isfinite(v) ? v : jihad::Scalar{0};
  };
  FrgSaturationConfig s;
  s.cmd_pitch_bias_rad = safe(page.cmd_pitch_bias_rad);
  s.cmd_pitch_slope_rad_per_pa = safe(page.cmd_pitch_slope_rad_per_pa);
  s.cmd_yaw_bias_rad = safe(page.cmd_yaw_bias_rad);
  s.cmd_yaw_slope_rad_per_pa = safe(page.cmd_yaw_slope_rad_per_pa);
  s.cmd_lowq_qbar_pa = safe(page.cmd_lowq_qbar_pa);
  s.cmd_lowq_pitch_mult = std::isfinite(page.cmd_lowq_pitch_mult)
                              ? page.cmd_lowq_pitch_mult
                              : jihad::Scalar{1};
  s.integ_pitch_lowq_limit = safe(page.integ_pitch_lowq_limit);
  s.roll_sat_bias_rad = safe(page.roll_sat_bias_rad);
  s.roll_sat_slope_rad_per_pa = safe(page.roll_sat_slope_rad_per_pa);
  s.roll_sat_cap_rad = safe(page.roll_sat_cap_rad);
  s.integ_pitch_limit = safe(page.integ_pitch_limit);
  s.integ_yaw_limit = safe(page.integ_yaw_limit);
  s.integ_yaw_gain_reciprocal_numerator =
      safe(page.integ_yaw_gain_reciprocal_numerator);
  s.integ_yaw_gain_reciprocal_bias =
      safe(page.integ_yaw_gain_reciprocal_bias);
  s.integ_reset = page.integ_reset;
  saturation_schedule.page(static_cast<SixPhase>(phase)) = s;
}

void FusedReserveConfig::set_departure_protection(
    jihad::Scalar roll_rate_rad_s, jihad::Scalar roll_fin_rad) noexcept {
  auto safe = [](jihad::Scalar v) noexcept {
    return std::isfinite(v) ? v : jihad::Scalar{0};
  };
  departure_roll_rate_rad_s = safe(roll_rate_rad_s);
  departure_roll_fin_rad = safe(roll_fin_rad);
}

void FusedReserveConfig::set_phase_transition_blend(
    int phase, jihad::Scalar blend_s) noexcept {
  if (phase < static_cast<int>(SixPhase::Boost1) ||
      phase > static_cast<int>(SixPhase::Terminal)) {
    return; // Rule #12: ignore out-of-range phase.
  }
  schedule.page(static_cast<SixPhase>(phase)).transition_blend_s = blend_s;
}

void FusedReserveConfig::set_phase_gain_limit(int phase, int channel,
                                              jihad::Scalar max_abs) {
  JIHAD_ASSERT(phase >= static_cast<int>(SixPhase::Boost1) &&
               phase <= static_cast<int>(SixPhase::Terminal));
  JIHAD_ASSERT(channel >= 0 &&
               channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(max_abs) && max_abs > jihad::Scalar{0});
  schedule.page(static_cast<SixPhase>(phase))
      .gain_max_abs[static_cast<std::size_t>(channel)] = max_abs;
}

void FusedReserveConfig::set_phase_gains(int phase, jihad::Scalar k_att,
                                         jihad::Scalar k_rate,
                                         jihad::Scalar k_int,
                                         jihad::Scalar k_roll,
                                         jihad::Scalar q_floor_pa) noexcept {
  if (phase < static_cast<int>(SixPhase::Boost1) ||
      phase > static_cast<int>(SixPhase::Terminal)) {
    return; // Rule #12: ignore out-of-range phase.
  }
  FrgPhaseSchedule &page = schedule.page(static_cast<SixPhase>(phase));
  page.form = FrgGainForm::QNormScalar;
  page.base = FrgThreeLoopGains{k_att, k_rate, k_int, k_roll};
  if (std::isfinite(q_floor_pa) && q_floor_pa > jihad::Scalar{0}) {
    page.q_floor_pa = q_floor_pa;
  }
}

void FusedReserveConfig::set_phase_rational_gains(
    int phase, std::vector<jihad::Scalar> k_att_num,
    std::vector<jihad::Scalar> k_att_den, std::vector<jihad::Scalar> k_rate_num,
    std::vector<jihad::Scalar> k_rate_den, std::vector<jihad::Scalar> k_int_num,
    std::vector<jihad::Scalar> k_int_den, std::vector<jihad::Scalar> k_roll_num,
    std::vector<jihad::Scalar> k_roll_den, jihad::Scalar q_floor_pa) noexcept {
  if (phase < static_cast<int>(SixPhase::Boost1) ||
      phase > static_cast<int>(SixPhase::Terminal)) {
    return; // Rule #12: ignore out-of-range phase.
  }
  FrgPhaseSchedule &page = schedule.page(static_cast<SixPhase>(phase));
  page.form = FrgGainForm::QRational;
  page.rational.k_att =
      FrgQRational{std::move(k_att_num), std::move(k_att_den)};
  page.rational.k_rate =
      FrgQRational{std::move(k_rate_num), std::move(k_rate_den)};
  page.rational.k_int =
      FrgQRational{std::move(k_int_num), std::move(k_int_den)};
  page.rational.k_roll =
      FrgQRational{std::move(k_roll_num), std::move(k_roll_den)};
  if (std::isfinite(q_floor_pa) && q_floor_pa > jihad::Scalar{0}) {
    page.q_floor_pa = q_floor_pa;
  }
}

void FusedGnc::reset() {
  guidance_.reset();
  control_.reset();
  last_t_s_.reset();
  last_stage_index_.reset();
  stage_state_.reset(); // v4 flg_stage sticky-terminal latch (Rule #20)
  pressure_state_.reset();
  prev_phase_ = SixPhase::Boost1;
  phase_entry_t_.reset();
  prev_gains_ = FrgThreeLoopGains{};
  last_phase_ = SixPhase::Boost1;
  last_resolved_gains_ = FrgThreeLoopGains{};
  previous_edge_source_gains_ = FrgThreeLoopGains{};
  previous_edge_source_gains_valid_ = false;
  regime_entry_latched_gains_ = FrgThreeLoopGains{};
  regime_entry_latched_gains_enabled_.fill(false);
  last_guidance_cmd_ = FrgGuidanceCmd{};
  last_virtual_fins_ = FrgFinDeflections{};
  last_pressure_regime_ = FrgPressureRegime::Nominal;
  last_rate_axis_convention_ =
      jihad::gnc::TransverseRateAxisConvention::CanonicalBodyYPitchBodyZYaw;
  last_yaw_command_axis_convention_ =
      jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight;
  last_angular_rate_reference_ =
      FrgControlFrameConfig::AngularRateReference::LaunchFixedLocal;
  last_roll_attitude_reference_ =
      FrgControlFrameConfig::RollAttitudeReference::LaunchFixedLocal;
  last_pitch_rate_feedback_mode_ =
      FrgControlFrameConfig::PitchRateFeedbackMode::BodyRate;
  last_pitch_control_sign_ = jihad::Scalar{0};
  last_yaw_control_sign_ = jihad::Scalar{0};
  last_launch_gate_held_ = false;
  last_effective_qbar_pa_ = jihad::Scalar{0};
  previous_effective_qbar_pa_ = jihad::Scalar{0};
  has_previous_effective_qbar_pa_ = false;
  previous_control_pressure_pa_ = jihad::Scalar{0};
  has_previous_control_pressure_pa_ = false;
  last_guidance_qbar_pa_ = jihad::Scalar{0};
  last_guidance_qbar_available_ = false;
  last_guidance_qbar_boundary_ =
      jihad::gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick;
  last_actuator_phase_ = SixPhase::Boost1;
  has_last_actuator_phase_ = false;
  boost_alpha_guard_latched_ = false;
}

namespace {
jihad::Scalar checked_control_sign(jihad::Scalar sign) {
  // Rule #12 (adversarial) + Rule #13 (fail-loud): a non-finite or zero sign
  // is meaningless. JIHAD_ASSERT throws on host and traps on exception-free
  // flight builds, keeping the boundary fail-loud on both profiles.
  JIHAD_ASSERT(std::isfinite(sign));
  JIHAD_ASSERT(sign != jihad::Scalar{0});
  return (sign > jihad::Scalar{0}) ? jihad::Scalar{1} : jihad::Scalar{-1};
}
} // namespace

void FusedReserveConfig::set_transverse_control_signs(
    jihad::Scalar pitch_boost, jihad::Scalar pitch_post_sep,
    jihad::Scalar yaw_boost, jihad::Scalar yaw_post_sep) {
  pitch_control_sign_boost = checked_control_sign(pitch_boost);
  pitch_control_sign_post_sep = checked_control_sign(pitch_post_sep);
  yaw_control_sign_boost = checked_control_sign(yaw_boost);
  yaw_control_sign_post_sep = checked_control_sign(yaw_post_sep);
}

void FusedReserveConfig::set_roll_control_sign(jihad::Scalar boost,
                                               jihad::Scalar post_sep) {
  roll_control_sign_boost = checked_control_sign(boost);
  roll_control_sign_post_sep = checked_control_sign(post_sep);
}

void FusedReserveConfig::set_v4_bit_identical_control_signs() {
  set_transverse_control_signs(jihad::Scalar{1}, jihad::Scalar{1},
                               jihad::Scalar{1}, jihad::Scalar{1});
  set_roll_control_sign(jihad::Scalar{1}, jihad::Scalar{1});
}

void FusedReserveConfig::set_v4_bit_identical_roll_sign() {
  set_v4_bit_identical_control_signs();
}

namespace {

SixPhase checked_phase(int phase) {
  JIHAD_ASSERT(phase >= static_cast<int>(SixPhase::Boost1));
  JIHAD_ASSERT(phase <= static_cast<int>(SixPhase::Terminal));
  return static_cast<SixPhase>(phase);
}

FrgPressureRegime checked_regime(int regime) {
  JIHAD_ASSERT(regime >= static_cast<int>(FrgPressureRegime::Nominal));
  JIHAD_ASSERT(regime <= static_cast<int>(FrgPressureRegime::TerminalFallingQ));
  return static_cast<FrgPressureRegime>(regime);
}

jihad::Scalar gain_channel_value(const FrgThreeLoopGains &gains,
                                 FrgGainChannel channel) noexcept {
  switch (channel) {
  case FrgGainChannel::Att:
    return gains.k_att;
  case FrgGainChannel::Rate:
    return gains.k_rate;
  case FrgGainChannel::Integral:
    return gains.k_int;
  case FrgGainChannel::RollRate:
    return gains.k_roll;
  case FrgGainChannel::AttYaw:
    return gains.k_att_yaw;
  case FrgGainChannel::RateYaw:
    return gains.k_rate_yaw;
  case FrgGainChannel::IntegralYaw:
    return gains.k_int_yaw;
  case FrgGainChannel::InnerPitch:
    return gains.k_inner_pitch;
  case FrgGainChannel::InnerYaw:
    return gains.k_inner_yaw;
  case FrgGainChannel::RollAtt:
    return gains.k_roll_att;
  case FrgGainChannel::RollIntegral:
    return gains.k_roll_int;
  }
  return jihad::Scalar{0};
}

void set_gain_channel_value(FrgThreeLoopGains &gains, FrgGainChannel channel,
                            jihad::Scalar value) noexcept {
  switch (channel) {
  case FrgGainChannel::Att:
    gains.k_att = value;
    break;
  case FrgGainChannel::Rate:
    gains.k_rate = value;
    break;
  case FrgGainChannel::Integral:
    gains.k_int = value;
    break;
  case FrgGainChannel::RollRate:
    gains.k_roll = value;
    break;
  case FrgGainChannel::AttYaw:
    gains.k_att_yaw = value;
    gains.split_axes = true;
    break;
  case FrgGainChannel::RateYaw:
    gains.k_rate_yaw = value;
    gains.split_axes = true;
    break;
  case FrgGainChannel::IntegralYaw:
    gains.k_int_yaw = value;
    gains.split_axes = true;
    break;
  case FrgGainChannel::InnerPitch:
    gains.k_inner_pitch = value;
    break;
  case FrgGainChannel::InnerYaw:
    gains.k_inner_yaw = value;
    break;
  case FrgGainChannel::RollAtt:
    gains.k_roll_att = value;
    gains.scheduled_roll_loop = true;
    break;
  case FrgGainChannel::RollIntegral:
    gains.k_roll_int = value;
    gains.scheduled_roll_loop = true;
    break;
  }
}

} // namespace

void FusedReserveConfig::configure_causal_profile(
    jihad::Scalar launch_hold_time_s, jihad::Scalar launch_hold_downrange_m,
    int launch_distance_metric, bool blend_gains_from_neutral_on_release,
    jihad::Scalar q_floor_pa, jihad::Scalar boost1_q_floor_pa,
    jihad::Scalar boost_low_q_threshold_pa, int boost_falling_confirm_samples,
    int terminal_falling_confirm_samples) {
  JIHAD_ASSERT(std::isfinite(launch_hold_time_s));
  JIHAD_ASSERT(std::isfinite(launch_hold_downrange_m));
  JIHAD_ASSERT(
      launch_distance_metric >=
          static_cast<int>(FrgLaunchDistanceMetric::PlanarDistance) &&
      launch_distance_metric <=
          static_cast<int>(FrgLaunchDistanceMetric::FiringFrameLongitudinal));
  JIHAD_ASSERT(std::isfinite(q_floor_pa) && q_floor_pa > 0);
  JIHAD_ASSERT(std::isfinite(boost1_q_floor_pa) && boost1_q_floor_pa > 0);
  JIHAD_ASSERT(std::isfinite(boost_low_q_threshold_pa) &&
               boost_low_q_threshold_pa > 0);
  JIHAD_ASSERT(boost_falling_confirm_samples > 0 &&
               boost_falling_confirm_samples <= 65535);
  JIHAD_ASSERT(terminal_falling_confirm_samples > 0 &&
               terminal_falling_confirm_samples <= 65535);
  control_profile.enabled = true;
  control_profile.launch_gate.enabled = true;
  control_profile.launch_gate.max_hold_time_s = launch_hold_time_s;
  control_profile.launch_gate.max_hold_downrange_m = launch_hold_downrange_m;
  control_profile.launch_gate.distance_metric =
      static_cast<FrgLaunchDistanceMetric>(launch_distance_metric);
  control_profile.launch_gate.blend_gains_from_neutral_on_release =
      blend_gains_from_neutral_on_release;
  control_profile.pressure_tracking.enabled = true;
  control_profile.pressure_tracking.q_floor_pa = q_floor_pa;
  control_profile.pressure_tracking.boost1_q_floor_pa = boost1_q_floor_pa;
  control_profile.pressure_tracking.boost_low_q_threshold_pa =
      boost_low_q_threshold_pa;
  control_profile.pressure_tracking.boost_falling_confirm_samples =
      static_cast<std::uint16_t>(boost_falling_confirm_samples);
  control_profile.pressure_tracking.terminal_falling_confirm_samples =
      static_cast<std::uint16_t>(terminal_falling_confirm_samples);
}

void FusedReserveConfig::set_control_pressure_coordinate(int semantics) {
  JIHAD_ASSERT(
      semantics >= static_cast<int>(
                       FrgControlPressureCoordinate::PhysicalDynamicPressure) &&
      semantics <=
          static_cast<int>(
              FrgControlPressureCoordinate::RecoveredV4ControllerCoordinate));
  control_profile.pressure_tracking.coordinate =
      static_cast<FrgControlPressureCoordinate>(semantics);
}

void FusedReserveConfig::set_surface_mach_coordinate(
    int semantics, jihad::Scalar reference_speed_mps) {
  JIHAD_ASSERT(
      semantics >=
          static_cast<int>(FrgSurfaceMachCoordinate::PhysicalMach) &&
      semantics <=
          static_cast<int>(
              FrgSurfaceMachCoordinate::RecoveredV4FixedReferenceSpeed));
  // A zero or non-finite reference speed would divide the whole gain-surface
  // lookup by garbage, so it is rejected here rather than producing a silently
  // wrong table cell.
  JIHAD_ASSERT(std::isfinite(reference_speed_mps) &&
               reference_speed_mps > jihad::Scalar{0});
  control_profile.surface_mach_coordinate =
      static_cast<FrgSurfaceMachCoordinate>(semantics);
  control_profile.surface_mach_reference_speed_mps = reference_speed_mps;
}

void FusedReserveConfig::configure_output_allocation(
    jihad::Scalar channel_budget_rad, jihad::Scalar minimum_yaw_rad,
    jihad::Scalar minimum_pitch_rad, jihad::Scalar minimum_roll_rad,
    jihad::Scalar fin_limit_rad, jihad::Scalar terminal_fin_limit_rad,
    jihad::Scalar terminal_fin_limit_qbar_pa, bool zero_pitch_yaw_in_ballistic,
    bool boost_alpha_roll_guard_enabled,
    jihad::Scalar boost_alpha_guard_start_s,
    jihad::Scalar boost_alpha_guard_qbar_pa, jihad::Scalar boost_alpha_trip_rad,
    jihad::Scalar boost_alpha_roll_limit_rad) {
  const std::array<jihad::Scalar, 10> finite_values{
      {channel_budget_rad, minimum_yaw_rad, minimum_pitch_rad, minimum_roll_rad,
       fin_limit_rad, terminal_fin_limit_rad, terminal_fin_limit_qbar_pa,
       boost_alpha_guard_start_s, boost_alpha_guard_qbar_pa,
       boost_alpha_trip_rad}};
  for (const jihad::Scalar value : finite_values) {
    JIHAD_ASSERT(std::isfinite(value) && value >= jihad::Scalar{0});
  }
  JIHAD_ASSERT(std::isfinite(boost_alpha_roll_limit_rad) &&
               boost_alpha_roll_limit_rad >= jihad::Scalar{0});
  JIHAD_ASSERT(channel_budget_rad > jihad::Scalar{0});
  JIHAD_ASSERT(minimum_yaw_rad <= channel_budget_rad);
  JIHAD_ASSERT(minimum_pitch_rad <= channel_budget_rad);
  JIHAD_ASSERT(minimum_roll_rad <= channel_budget_rad);
  JIHAD_ASSERT(fin_limit_rad > jihad::Scalar{0});
  JIHAD_ASSERT(terminal_fin_limit_rad > jihad::Scalar{0});
  JIHAD_ASSERT(terminal_fin_limit_rad <= fin_limit_rad);
  if (boost_alpha_roll_guard_enabled) {
    JIHAD_ASSERT(boost_alpha_guard_qbar_pa > jihad::Scalar{0});
    JIHAD_ASSERT(boost_alpha_trip_rad > jihad::Scalar{0});
    JIHAD_ASSERT(boost_alpha_roll_limit_rad > jihad::Scalar{0});
  }
  auto &cfg = control_profile.output_allocation;
  cfg.enabled = true;
  cfg.channel_budget_rad = channel_budget_rad;
  cfg.minimum_yaw_rad = minimum_yaw_rad;
  cfg.minimum_pitch_rad = minimum_pitch_rad;
  cfg.minimum_roll_rad = minimum_roll_rad;
  cfg.fin_limit_rad = fin_limit_rad;
  cfg.terminal_fin_limit_rad = terminal_fin_limit_rad;
  cfg.terminal_fin_limit_qbar_pa = terminal_fin_limit_qbar_pa;
  cfg.zero_pitch_yaw_in_ballistic = zero_pitch_yaw_in_ballistic;
  cfg.boost_alpha_roll_guard_enabled = boost_alpha_roll_guard_enabled;
  cfg.boost_alpha_guard_start_s = boost_alpha_guard_start_s;
  cfg.boost_alpha_guard_qbar_pa = boost_alpha_guard_qbar_pa;
  cfg.boost_alpha_trip_rad = boost_alpha_trip_rad;
  cfg.boost_alpha_roll_limit_rad = boost_alpha_roll_limit_rad;
}

void FusedReserveConfig::set_regime_rational_gains(
    int phase, int regime, int band, std::vector<jihad::Scalar> k_att_num,
    std::vector<jihad::Scalar> k_att_den, std::vector<jihad::Scalar> k_rate_num,
    std::vector<jihad::Scalar> k_rate_den, std::vector<jihad::Scalar> k_int_num,
    std::vector<jihad::Scalar> k_int_den, std::vector<jihad::Scalar> k_roll_num,
    std::vector<jihad::Scalar> k_roll_den,
    std::vector<jihad::Scalar> k_att_yaw_num,
    std::vector<jihad::Scalar> k_att_yaw_den,
    std::vector<jihad::Scalar> k_rate_yaw_num,
    std::vector<jihad::Scalar> k_rate_yaw_den,
    std::vector<jihad::Scalar> k_int_yaw_num,
    std::vector<jihad::Scalar> k_int_yaw_den,
    std::vector<jihad::Scalar> k_inner_pitch_num,
    std::vector<jihad::Scalar> k_inner_pitch_den,
    std::vector<jihad::Scalar> k_inner_yaw_num,
    std::vector<jihad::Scalar> k_inner_yaw_den,
    std::vector<jihad::Scalar> k_roll_att_num,
    std::vector<jihad::Scalar> k_roll_att_den,
    std::vector<jihad::Scalar> k_roll_int_num,
    std::vector<jihad::Scalar> k_roll_int_den, jihad::Scalar q_floor_pa,
    jihad::Scalar q_min_pa, jihad::Scalar q_max_pa,
    jihad::Scalar transition_blend_s) {
  JIHAD_ASSERT(std::isfinite(q_floor_pa) && q_floor_pa > 0);
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(std::isfinite(q_min_pa) && q_min_pa >= 0);
  JIHAD_ASSERT(std::isfinite(q_max_pa) && q_max_pa >= 0);
  JIHAD_ASSERT(q_max_pa <= 0 || q_max_pa > q_min_pa);
  JIHAD_ASSERT(std::isfinite(transition_blend_s) && transition_blend_s >= 0);
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  page.enabled = true;
  page.q_min_pa = q_min_pa;
  page.q_max_pa = q_max_pa;
  page.schedule.form = FrgGainForm::QRational;
  page.schedule.q_floor_pa = q_floor_pa;
  page.schedule.transition_blend_s = transition_blend_s;
  page.schedule.rational.k_att = {std::move(k_att_num), std::move(k_att_den)};
  page.schedule.rational.k_rate = {std::move(k_rate_num),
                                   std::move(k_rate_den)};
  page.schedule.rational.k_int = {std::move(k_int_num), std::move(k_int_den)};
  page.schedule.rational.k_roll = {std::move(k_roll_num),
                                   std::move(k_roll_den)};
  page.schedule.rational.k_att_yaw = {std::move(k_att_yaw_num),
                                      std::move(k_att_yaw_den)};
  page.schedule.rational.k_rate_yaw = {std::move(k_rate_yaw_num),
                                       std::move(k_rate_yaw_den)};
  page.schedule.rational.k_int_yaw = {std::move(k_int_yaw_num),
                                      std::move(k_int_yaw_den)};
  page.schedule.rational.k_inner_pitch = {std::move(k_inner_pitch_num),
                                          std::move(k_inner_pitch_den)};
  page.schedule.rational.k_inner_yaw = {std::move(k_inner_yaw_num),
                                        std::move(k_inner_yaw_den)};
  page.schedule.rational.k_roll_att = {std::move(k_roll_att_num),
                                       std::move(k_roll_att_den)};
  page.schedule.rational.k_roll_int = {std::move(k_roll_int_num),
                                       std::move(k_roll_int_den)};
}

void FusedReserveConfig::set_regime_gain_surface(
    int phase, int regime, int band, int channel,
    std::vector<jihad::Scalar> mach_axis,
    std::vector<jihad::Scalar> altitude_axis_m,
    std::vector<jihad::Scalar> values, jihad::Scalar output_scale) {
  constexpr std::size_t kAxisLimit = 16;
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(channel >= 0 &&
               channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(mach_axis.size() >= 2 && mach_axis.size() <= kAxisLimit);
  JIHAD_ASSERT(altitude_axis_m.size() >= 2 &&
               altitude_axis_m.size() <= kAxisLimit);
  JIHAD_ASSERT(values.size() == mach_axis.size() * altitude_axis_m.size());
  JIHAD_ASSERT(std::isfinite(output_scale) && output_scale != jihad::Scalar{0});
  const auto finite_increasing = [](const std::vector<jihad::Scalar> &axis) {
    for (std::size_t index = 0; index < axis.size(); ++index) {
      if (!std::isfinite(axis[index]))
        return false;
      if (index > 0 && !(axis[index] > axis[index - 1])) {
        return false;
      }
    }
    return true;
  };
  JIHAD_ASSERT(finite_increasing(mach_axis));
  JIHAD_ASSERT(finite_increasing(altitude_axis_m));
  JIHAD_ASSERT(
      std::all_of(values.begin(), values.end(),
                  [](jihad::Scalar value) { return std::isfinite(value); }));
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  FrgGainSurface2D &surface =
      page.gain_surfaces[static_cast<std::size_t>(channel)];
  surface.enabled = true;
  surface.output_scale = output_scale;
  surface.mach_axis = std::move(mach_axis);
  surface.altitude_axis_m = std::move(altitude_axis_m);
  surface.values = std::move(values);
}

void FusedReserveConfig::set_regime_gain_limit(int phase, int regime, int band,
                                               int channel,
                                               jihad::Scalar max_abs) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(channel >= 0 &&
               channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(max_abs) && max_abs > jihad::Scalar{0});
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  page.schedule.gain_max_abs[static_cast<std::size_t>(channel)] = max_abs;
}

void FusedReserveConfig::set_regime_transition_from_gain(int phase, int regime,
                                                         int band, int channel,
                                                         jihad::Scalar value) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(channel >= 0 &&
               channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(value));
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  JIHAD_ASSERT(
      !page.schedule.regime_entry_latched_scale_enabled
           [static_cast<std::size_t>(channel)]);
  JIHAD_ASSERT(
      !page.schedule.transition_previous_edge_source_enabled
           [static_cast<std::size_t>(channel)]);
  const auto typed_channel = static_cast<FrgGainChannel>(channel);
  set_gain_channel_value(page.schedule.transition_from_explicit, typed_channel,
                         value);
  page.schedule
      .transition_from_explicit_enabled[static_cast<std::size_t>(channel)] =
      true;
}

void FusedReserveConfig::set_regime_transition_blend_max_fraction(
    int phase, int regime, int band, int channel,
    jihad::Scalar max_fraction) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(channel >= 0 &&
               channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(max_fraction) &&
               max_fraction > jihad::Scalar{0} &&
               max_fraction <= jihad::Scalar{1});
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  const auto index = static_cast<std::size_t>(channel);
  JIHAD_ASSERT(!page.schedule.regime_entry_latched_scale_enabled[index]);
  page.schedule.transition_blend_max_fraction[index] = max_fraction;
  page.schedule.transition_blend_max_fraction_enabled[index] = true;
}

void FusedReserveConfig::set_regime_transition_from_previous_edge_source(
    int phase, int regime, int band, int destination_channel,
    int source_channel, jihad::Scalar scale) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(destination_channel >= 0 &&
               destination_channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(source_channel >= 0 &&
               source_channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(scale));
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  JIHAD_ASSERT(page.schedule.transition_blend_s > jihad::Scalar{0});
  const auto index = static_cast<std::size_t>(destination_channel);
  JIHAD_ASSERT(!page.schedule.transition_from_explicit_enabled[index]);
  JIHAD_ASSERT(!page.schedule.regime_entry_latched_scale_enabled[index]);
  page.schedule.transition_previous_edge_source_channel[index] =
      static_cast<FrgGainChannel>(source_channel);
  page.schedule.transition_previous_edge_source_scale[index] = scale;
  page.schedule.transition_previous_edge_source_enabled[index] = true;
}

void FusedReserveConfig::set_regime_transition_time_origin(
    int phase, int regime, int band, int origin) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(
      origin >= static_cast<int>(FrgTransitionTimeOrigin::RegimeEntry));
  JIHAD_ASSERT(origin <= static_cast<int>(
                              FrgTransitionTimeOrigin::PreviousSampleBoundary));
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  page.schedule.transition_time_origin =
      static_cast<FrgTransitionTimeOrigin>(origin);
}

void FusedReserveConfig::set_regime_entry_latched_gain_scale(
    int phase, int regime, int band, int channel, jihad::Scalar scale) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(channel >= 0 &&
               channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(scale));
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  const auto index = static_cast<std::size_t>(channel);
  JIHAD_ASSERT(!page.schedule.transition_from_explicit_enabled[index]);
  JIHAD_ASSERT(
      !page.schedule.transition_previous_edge_source_enabled[index]);
  JIHAD_ASSERT(!page.schedule.transition_blend_max_fraction_enabled[index]);
  page.schedule.regime_entry_latched_scale[index] = scale;
  page.schedule.regime_entry_latched_source_channel[index] =
      static_cast<FrgGainChannel>(channel);
  page.schedule.regime_entry_latched_scale_enabled[index] = true;
}

void FusedReserveConfig::set_regime_entry_latched_gain_source(
    int phase, int regime, int band, int destination_channel,
    int source_channel, jihad::Scalar scale, bool retain_previous_snapshot) {
  JIHAD_ASSERT(band >= 0 && band < static_cast<int>(kFrgRegimeBandCount));
  JIHAD_ASSERT(destination_channel >= 0 &&
               destination_channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(source_channel >= 0 &&
               source_channel < static_cast<int>(kFrgGainChannelCount));
  JIHAD_ASSERT(std::isfinite(scale));
  FrgRegimeGainPage &page = control_profile.regime_gains.page(
      checked_phase(phase), checked_regime(regime),
      static_cast<std::size_t>(band));
  JIHAD_ASSERT(page.enabled);
  const auto index = static_cast<std::size_t>(destination_channel);
  JIHAD_ASSERT(!page.schedule.transition_from_explicit_enabled[index]);
  JIHAD_ASSERT(
      !page.schedule.transition_previous_edge_source_enabled[index]);
  JIHAD_ASSERT(!page.schedule.transition_blend_max_fraction_enabled[index]);
  page.schedule.regime_entry_latched_scale[index] = scale;
  page.schedule.regime_entry_latched_source_channel[index] =
      static_cast<FrgGainChannel>(source_channel);
  page.schedule.regime_entry_latched_scale_enabled[index] = true;
  page.schedule.regime_entry_latched_retain[index] = retain_previous_snapshot;
}

void FusedReserveConfig::set_profile_phase_rate_filter(
    int phase, int kind, jihad::Scalar alpha_roll, jihad::Scalar alpha_pitch,
    jihad::Scalar alpha_yaw, jihad::Scalar lead_state_feedback,
    jihad::Scalar lead_output_prev, jihad::Scalar lead_output_raw,
    int initial_state) {
  JIHAD_ASSERT(kind >= static_cast<int>(FrgRateFilterKind::Ema));
  JIHAD_ASSERT(kind <= static_cast<int>(FrgRateFilterKind::LeadSecondOrder));
  JIHAD_ASSERT(initial_state >=
               static_cast<int>(FrgRateFilterInitialState::FirstSample));
  JIHAD_ASSERT(initial_state <=
               static_cast<int>(FrgRateFilterInitialState::ZeroState));
  FrgRateFilterConfig &cfg =
      control_profile.rate_filters.page(checked_phase(phase));
  cfg.alpha_roll = alpha_roll;
  cfg.alpha_pitch = alpha_pitch;
  cfg.alpha_yaw = alpha_yaw;
  cfg.kind = static_cast<FrgRateFilterKind>(kind);
  cfg.lead_state_feedback = lead_state_feedback;
  cfg.lead_output_prev = lead_output_prev;
  cfg.lead_output_raw = lead_output_raw;
  cfg.initial_state = static_cast<FrgRateFilterInitialState>(initial_state);
}

void FusedReserveConfig::set_profile_phase_frame(int phase,
                                                 int rate_axis_convention,
                                                 bool rotate_rates_by_bank,
                                                 bool rotate_output_by_bank) {
  JIHAD_ASSERT(rate_axis_convention >=
               static_cast<int>(jihad::gnc::TransverseRateAxisConvention::
                                    CanonicalBodyYPitchBodyZYaw));
  JIHAD_ASSERT(rate_axis_convention <=
               static_cast<int>(jihad::gnc::TransverseRateAxisConvention::
                                    LegacyArrayZPitchArrayYYaw));
  FrgControlFrameConfig &cfg =
      control_profile.frames.page(checked_phase(phase));
  cfg.rate_axis_convention =
      static_cast<jihad::gnc::TransverseRateAxisConvention>(
          rate_axis_convention);
  cfg.rotate_rates_by_bank = rotate_rates_by_bank;
  cfg.rotate_output_by_bank = rotate_output_by_bank;
}

void FusedReserveConfig::set_profile_phase_yaw_command_axis_convention(
    int phase, int yaw_command_axis_convention) {
  JIHAD_ASSERT(
      yaw_command_axis_convention >=
      static_cast<int>(
          jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight));
  JIHAD_ASSERT(
      yaw_command_axis_convention <=
      static_cast<int>(
          jihad::gnc::YawCommandAxisConvention::LegacyFurPositiveYawLeft));
  control_profile.frames.page(checked_phase(phase))
      .yaw_command_axis_convention =
      static_cast<jihad::gnc::YawCommandAxisConvention>(
          yaw_command_axis_convention);
}

void FusedReserveConfig::set_profile_phase_angular_rate_reference(
    int phase, int reference) {
  JIHAD_ASSERT(
      reference >=
      static_cast<int>(
          FrgControlFrameConfig::AngularRateReference::LaunchFixedLocal));
  JIHAD_ASSERT(
      reference <=
      static_cast<int>(
          FrgControlFrameConfig::AngularRateReference::BodyRelativeInertial));
  control_profile.frames.page(checked_phase(phase)).angular_rate_reference =
      static_cast<FrgControlFrameConfig::AngularRateReference>(reference);
}

void FusedReserveConfig::set_profile_phase_roll_attitude_reference(
    int phase, int reference) {
  JIHAD_ASSERT(
      reference >=
      static_cast<int>(
          FrgControlFrameConfig::RollAttitudeReference::LaunchFixedLocal));
  JIHAD_ASSERT(
      reference <=
      static_cast<int>(
          FrgControlFrameConfig::RollAttitudeReference::LaunchInertial));
  control_profile.frames.page(checked_phase(phase)).roll_attitude_reference =
      static_cast<FrgControlFrameConfig::RollAttitudeReference>(reference);
}

void FusedReserveConfig::set_profile_phase_pitch_rate_feedback(int phase,
                                                               int mode) {
  JIHAD_ASSERT(
      mode >=
      static_cast<int>(FrgControlFrameConfig::PitchRateFeedbackMode::BodyRate));
  JIHAD_ASSERT(mode <=
               static_cast<int>(FrgControlFrameConfig::PitchRateFeedbackMode::
                                    AlphaDotGravityCompensated));
  control_profile.frames.page(checked_phase(phase)).pitch_rate_feedback =
      static_cast<FrgControlFrameConfig::PitchRateFeedbackMode>(mode);
}

void FusedReserveConfig::set_profile_phase_inner_rate_integrator(
    int phase, bool enabled, jihad::Scalar pitch_limit_bias_rad,
    jihad::Scalar pitch_limit_slope_rad_per_pa,
    jihad::Scalar yaw_limit_bias_rad,
    jihad::Scalar yaw_limit_slope_rad_per_pa, bool pitch_enabled,
    bool yaw_enabled) {
  JIHAD_ASSERT(std::isfinite(pitch_limit_bias_rad) &&
               pitch_limit_bias_rad >= 0);
  JIHAD_ASSERT(std::isfinite(pitch_limit_slope_rad_per_pa) &&
               pitch_limit_slope_rad_per_pa >= 0);
  JIHAD_ASSERT(std::isfinite(yaw_limit_bias_rad) && yaw_limit_bias_rad >= 0);
  JIHAD_ASSERT(std::isfinite(yaw_limit_slope_rad_per_pa) &&
               yaw_limit_slope_rad_per_pa >= 0);
  FrgInnerRateIntegratorConfig &cfg =
      control_profile.inner_rate_integrators.page(checked_phase(phase));
  cfg.enabled = enabled;
  cfg.pitch_enabled = pitch_enabled;
  cfg.yaw_enabled = yaw_enabled;
  cfg.pitch_limit_bias_rad = pitch_limit_bias_rad;
  cfg.pitch_limit_slope_rad_per_pa = pitch_limit_slope_rad_per_pa;
  cfg.yaw_limit_bias_rad = yaw_limit_bias_rad;
  cfg.yaw_limit_slope_rad_per_pa = yaw_limit_slope_rad_per_pa;
}

void FusedReserveConfig::set_profile_phase_roll_loop(
    int phase, jihad::Scalar k_p_qinv, jihad::Scalar k_i_qinv,
    jihad::Scalar q_floor_pa, jihad::Scalar angle_sat_bias_rad,
    jihad::Scalar angle_sat_slope_rad_per_pa,
    jihad::Scalar angle_sat_knee_qbar_pa, jihad::Scalar angle_sat_cap_rad,
    jihad::Scalar integ_limit_rad, jihad::Scalar integ_limit_lowq_rad,
    jihad::Scalar integ_lowq_qbar_pa) {
  FusedReserveConfig tmp;
  tmp.set_roll_loop(k_p_qinv, k_i_qinv, q_floor_pa, angle_sat_bias_rad,
                    angle_sat_slope_rad_per_pa, angle_sat_knee_qbar_pa,
                    angle_sat_cap_rad, integ_limit_rad, integ_limit_lowq_rad,
                    integ_lowq_qbar_pa);
  control_profile.roll_loops.page(checked_phase(phase)) = tmp.roll_loop;
}

void FusedReserveConfig::set_profile_phase_accel_feedback(
    int phase, jihad::Scalar alpha, jihad::Scalar gain, bool rotate_by_bank,
    jihad::Scalar pitch_command_sign, jihad::Scalar yaw_command_sign,
    int output_semantics, jihad::Scalar normalization_gravity_mps2) {
  JIHAD_ASSERT(std::isfinite(alpha) && alpha > 0 && alpha <= 1);
  JIHAD_ASSERT(std::isfinite(gain) && gain >= 0);
  JIHAD_ASSERT(std::isfinite(pitch_command_sign) && pitch_command_sign != 0);
  JIHAD_ASSERT(std::isfinite(yaw_command_sign) && yaw_command_sign != 0);
  JIHAD_ASSERT(output_semantics >= 0 && output_semantics <= 2);
  JIHAD_ASSERT(std::isfinite(normalization_gravity_mps2) &&
               normalization_gravity_mps2 > 0);
  FrgAccelFeedbackConfig &cfg =
      control_profile.accel_feedback.page(checked_phase(phase));
  cfg.alpha = alpha;
  cfg.gain = gain;
  cfg.normalization_gravity_mps2 = normalization_gravity_mps2;
  cfg.rotate_by_bank = rotate_by_bank;
  cfg.pitch_command_sign =
      pitch_command_sign > 0 ? jihad::Scalar{1} : jihad::Scalar{-1};
  cfg.yaw_command_sign =
      yaw_command_sign > 0 ? jihad::Scalar{1} : jihad::Scalar{-1};
  cfg.output_semantics =
      static_cast<FrgAccelFeedbackOutputSemantics>(output_semantics);
}

GuidanceCmd FusedGnc::compute(const NavState &nav,
                              const std::optional<TargetState> &target,
                              int flight_phase) {
  // Air-data chokepoint (Rule #108 plant q̄) — derived FIRST because the v4
  // stage machine keys its s_s==2/3/5/6 boundaries off the real q̄.
  const jihad::gnc::SchedulerAirData air =
      jihad::gnc::derive_scheduler_air_data_at_boundary(
          nav,
          jihad::gnc::DynamicPressureSampleBoundary::
              CurrentSchedulerTick);
  const bool causal_profile = cfg_.control_profile.active();
  const jihad::Scalar control_pressure_pa =
      causal_profile ? frg_control_pressure_coordinate_pa(
                           cfg_.control_profile.pressure_tracking, nav,
                           air.altitude_m, air.q_dynamic_pa)
                     : air.q_dynamic_pa;
  const bool use_previous_pressure =
      cfg_.stage_machine.pressure_sample_boundary ==
      jihad::gnc::DynamicPressureSampleBoundary::PreviousSchedulerTick;
  const jihad::Scalar stage_pressure_pa =
      use_previous_pressure && has_previous_control_pressure_pa_
          ? previous_control_pressure_pa_
          : control_pressure_pa;

  // Phase bucket. When the catalog authors the v4 stage-machine thresholds the
  // reserve core computes SixPhase from its OWN M_stage() clone (matching v4
  // independently of the primary FlightPhase estimator — the dissimilar-
  // redundancy contract, and what lets the s_s==2 sustain window be reached on
  // a single-powered-stage airframe). INACTIVE ⇒ fall back to the primary
  // FlightPhase mapping exactly as before (bit-identical, Rule #20).
  const SixPhase phase = cfg_.stage_machine.active()
                             ? frg_m_stage(nav, stage_pressure_pa,
                                           cfg_.stage_machine, stage_state_)
                             : to_six_phase(flight_phase, nav);
  previous_control_pressure_pa_ = control_pressure_pa;
  has_previous_control_pressure_pa_ = true;
  SixPhase actuator_phase = phase;
  if (cfg_.stage_machine.actuator_phase_uses_previous_tick &&
      has_last_actuator_phase_) {
    actuator_phase = last_actuator_phase_;
  }
  last_actuator_phase_ = phase;
  has_last_actuator_phase_ = true;
  const bool physical_separation =
      last_stage_index_.has_value() && nav.stage_index > *last_stage_index_;
  last_stage_index_ = nav.stage_index;

  // Integral dt from consecutive nav times (Rule #20 caller-owned state;
  // Rule #12: a first tick or non-finite/backward step yields dt = 0 so the
  // integrator does not jump).
  jihad::Scalar dt_s = jihad::Scalar{0};
  if (last_t_s_.has_value()) {
    const jihad::Scalar d = nav.t - *last_t_s_;
    if (std::isfinite(d) && d > jihad::Scalar{0})
      dt_s = d;
  }
  last_t_s_ = nav.t;

  const bool launch_gate_was_held = last_launch_gate_held_;
  const FrgPressureRegime previous_pressure_regime = last_pressure_regime_;
  const FrgPressureRegime pressure_regime =
      causal_profile
          ? frg_update_pressure_regime(cfg_.control_profile.launch_gate,
                                       cfg_.control_profile.pressure_tracking,
                                       pressure_state_, phase, nav,
                                       control_pressure_pa)
          : FrgPressureRegime::Nominal;
  const jihad::Scalar effective_qbar =
      causal_profile
          ? frg_effective_qbar(cfg_.control_profile.pressure_tracking, phase,
                               control_pressure_pa)
          : air.q_dynamic_pa;
  last_pressure_regime_ = pressure_regime;
  last_rate_axis_convention_ =
      causal_profile
          ? cfg_.control_profile.frames.page(phase).rate_axis_convention
          : jihad::gnc::TransverseRateAxisConvention::
                CanonicalBodyYPitchBodyZYaw;
  last_yaw_command_axis_convention_ =
      causal_profile
          ? cfg_.control_profile.frames.page(phase).yaw_command_axis_convention
          : jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight;
  last_angular_rate_reference_ =
      causal_profile
          ? cfg_.control_profile.frames.page(phase).angular_rate_reference
          : FrgControlFrameConfig::AngularRateReference::LaunchFixedLocal;
  last_roll_attitude_reference_ =
      causal_profile
          ? cfg_.control_profile.frames.page(phase).roll_attitude_reference
          : FrgControlFrameConfig::RollAttitudeReference::LaunchFixedLocal;
  last_pitch_rate_feedback_mode_ =
      causal_profile
          ? cfg_.control_profile.frames.page(phase).pitch_rate_feedback
          : FrgControlFrameConfig::PitchRateFeedbackMode::BodyRate;
  last_launch_gate_held_ = pressure_regime == FrgPressureRegime::LaunchHold;
  const bool launch_gate_released =
      launch_gate_was_held && !last_launch_gate_held_;
  const jihad::Scalar prior_effective_qbar = previous_effective_qbar_pa_;
  const bool prior_effective_qbar_available = has_previous_effective_qbar_pa_;
  if (use_previous_pressure && prior_effective_qbar_available) {
    last_guidance_qbar_pa_ = prior_effective_qbar;
    last_guidance_qbar_boundary_ =
        jihad::gnc::DynamicPressureSampleBoundary::PreviousSchedulerTick;
  } else {
    last_guidance_qbar_pa_ = effective_qbar;
    last_guidance_qbar_boundary_ =
        jihad::gnc::DynamicPressureSampleBoundary::CurrentSchedulerTick;
  }
  last_guidance_qbar_available_ = true;
  previous_effective_qbar_pa_ = effective_qbar;
  has_previous_effective_qbar_pa_ = true;
  last_effective_qbar_pa_ = effective_qbar;

  // v4 launch arming gate. Inputs are navigation time/position only; no
  // simulator plant-truth channel crosses into the flight law (Rule #112).
  // Every held tick clears all controller/guidance state and commands neutral
  // direct fins, so release begins from a deterministic clean state.
  if (last_launch_gate_held_) {
    guidance_.reset();
    control_.reset();
    last_phase_ = phase;
    last_resolved_gains_ = FrgThreeLoopGains{};
    last_guidance_cmd_ = FrgGuidanceCmd{};
    last_virtual_fins_ = FrgFinDeflections{};
    GuidanceCmd held;
    held.fin_cmd_direct = jihad::gnc::StoredVec4::Zero();
    held.has_fin_cmd_direct = true;
    return held;
  }

  // [2] q-normalised gains for this phase + flight condition (from the
  // catalog-populated schedule; EMPTY page ⇒ zeros). Shares the primary
  // system's air-data chokepoint (Rule #108).
  const FrgRegimeGainPage *active_regime_page = nullptr;
  if (causal_profile) {
    active_regime_page = cfg_.control_profile.regime_gains.select(
        phase, pressure_regime, effective_qbar);
  }
  FrgThreeLoopGains gains;
  // Gain SURFACES are indexed by (mach, altitude). The Mach axis may be
  // authored in the recovered v4 coordinate (Vm_t / fixed reference speed)
  // rather than physical Mach; see FrgSurfaceMachCoordinate. Resolving the
  // wrong coordinate reads a different table cell, silently.
  const jihad::Scalar surface_mach =
      cfg_.control_profile.surface_mach_coordinate ==
              FrgSurfaceMachCoordinate::RecoveredV4FixedReferenceSpeed &&
          cfg_.control_profile.surface_mach_reference_speed_mps >
              jihad::Scalar{0}
          ? nav.vel_ned.norm() /
                cfg_.control_profile.surface_mach_reference_speed_mps
          : air.mach;
  JIHAD_ASSERT(std::isfinite(surface_mach));
  if (causal_profile) {
    // Constructor completeness makes this invariant permanent because the
    // copied configuration is immutable after construction.
    JIHAD_ASSERT(active_regime_page != nullptr);
    gains =
        active_regime_page->resolve(surface_mach, air.altitude_m, effective_qbar);
  } else {
    gains = cfg_.schedule.at(phase, surface_mach, air.altitude_m, effective_qbar);
  }

  // Phase-transition blending (v4 k_ramp, PILOT.CPP:420/580/645/700):
  // When the phase changes, blend from the previous gains to the new page's
  // gains over transition_blend_s seconds. This prevents a gain
  // discontinuity that would cause transient departure (Rule #104).
  const bool pressure_regime_changed =
      causal_profile && pressure_regime != previous_pressure_regime;
  const bool had_phase_entry = phase_entry_t_.has_value();
  const SixPhase old_phase = prev_phase_;
  if (phase != prev_phase_ || pressure_regime_changed) {
    // Preserve the source that fed the immediately preceding causal edge
    // before `prev_gains_` is replaced by the current edge's source.
    // This is intentionally a raw snapshot; the active destination q-band
    // selects its own source channel and scale below.
    if (had_phase_entry) {
      previous_edge_source_gains_ = prev_gains_;
      previous_edge_source_gains_valid_ = true;
    }
    // On the very first call phase_entry_t_ is empty — there is no
    // meaningful previous state to blend FROM, so set prev = current
    // (effectively skipping the blend for the initial transition).
    // Launch release and a q/phase transition are different events. The
    // vehicle profile decides whether release blends from neutral; Raj v4
    // applies the selected low-q page immediately and reserves k_ramp for
    // later pressure/phase edges (PILOT.CPP:420/580/645/700).
    if (launch_gate_released &&
        cfg_.control_profile.launch_gate.blend_gains_from_neutral_on_release) {
      prev_gains_ = FrgThreeLoopGains{};
    } else if (had_phase_entry) {
      prev_gains_ = last_resolved_gains_;
    } else {
      prev_gains_ = gains;
    }

    // Some source laws do not continuously recompute every destination-page
    // gain.  They capture the last resolved value at the causal regime edge,
    // scale it, and hold it until the next edge (Raj PILOT.CPP K_*00/K_*11).
    // Capture before last_resolved_gains_ is replaced by this tick's page.
    // A page may instead RETAIN an earlier snapshot (see
    // `regime_entry_latched_retain`), so the previous capture is preserved
    // here rather than cleared unconditionally.
    const FrgThreeLoopGains previous_latched = regime_entry_latched_gains_;
    const auto previous_latched_enabled = regime_entry_latched_gains_enabled_;
    regime_entry_latched_gains_ = FrgThreeLoopGains{};
    regime_entry_latched_gains_enabled_.fill(false);
    if (causal_profile && had_phase_entry && active_regime_page != nullptr) {
      for (std::size_t index = 0; index < kFrgGainChannelCount; ++index) {
        if (!active_regime_page->schedule
                 .regime_entry_latched_scale_enabled[index]) {
          continue;
        }
        const auto channel = static_cast<FrgGainChannel>(index);
        const auto source_channel = active_regime_page->schedule
                                        .regime_entry_latched_source_channel[
                                            index];
        // Store the captured source UNSCALED. Raj holds one snapshot and then
        // re-scales it by a q-dependent factor inside the regime
        // (PILOT.CPP:317 captures `K_p_integ_acc11 = K_p_integ_acc`, then
        // PILOT.CPP:470-472 applies *2.905 above q_v4 25 and *1.205 below).
        // Freezing the PRODUCT here would pin whichever band happened to be
        // active at the edge and could not express that step at all.
        const bool retain =
            active_regime_page->schedule.regime_entry_latched_retain[index] &&
            previous_latched_enabled[index];
        const jihad::Scalar captured =
            retain ? gain_channel_value(previous_latched, channel)
                   : gain_channel_value(last_resolved_gains_, source_channel);
        JIHAD_ASSERT(std::isfinite(captured));
        set_gain_channel_value(regime_entry_latched_gains_, channel, captured);
        regime_entry_latched_gains_enabled_[index] = true;
      }
    }
    const bool previous_sample_transition_origin =
        active_regime_page != nullptr && dt_s > jihad::Scalar{0} &&
        active_regime_page->schedule.transition_time_origin ==
            FrgTransitionTimeOrigin::PreviousSampleBoundary;
    phase_entry_t_ =
        previous_sample_transition_origin ? nav.t - dt_s : nav.t;
    prev_phase_ = phase;
  }
  // A latched channel is the destination page's resolved value for the whole
  // regime.  Re-applying it after q/Mach evaluation prevents a later tick from
  // silently converting the contract back into a continuously scheduled gain.
  // The SNAPSHOT is frozen at the regime edge but the SCALE is taken from the
  // band active on THIS tick, so a q-stepped factor over a held snapshot is
  // reproduced exactly (Raj PILOT.CPP:470-472). Every shipped configuration
  // either has one band or repeats the same scale across its bands, so this is
  // behaviour-preserving for them.
  for (std::size_t index = 0; index < kFrgGainChannelCount; ++index) {
    if (active_regime_page == nullptr ||
        !active_regime_page->schedule
             .regime_entry_latched_scale_enabled[index]) {
      // The band the vehicle drifted into does not latch this channel: leave
      // the continuously scheduled value rather than inventing a scale.
      continue;
    }
    const auto channel = static_cast<FrgGainChannel>(index);
    const auto source_channel = active_regime_page->schedule
                                    .regime_entry_latched_source_channel[index];
    // A later q-band inside the same pressure regime may start consuming the
    // snapshot taken at the regime edge even when the entry band did not latch
    // this destination channel. M397's K_*11 laws do exactly that after max-q.
    const bool have_typed_latch = regime_entry_latched_gains_enabled_[index];
    if (!have_typed_latch && !previous_edge_source_gains_valid_) {
      continue; // cold-start probe: keep the authored q-page value
    }
    const jihad::Scalar source =
        have_typed_latch
            ? gain_channel_value(regime_entry_latched_gains_, channel)
            : gain_channel_value(previous_edge_source_gains_, source_channel);
    const jihad::Scalar scaled =
        source * active_regime_page->schedule
                     .regime_entry_latched_scale[index];
    JIHAD_ASSERT(std::isfinite(scaled));
    set_gain_channel_value(gains, channel, scaled);
  }
  const bool left_boost =
      (old_phase == SixPhase::Boost1 || old_phase == SixPhase::Boost2) &&
      (phase != SixPhase::Boost1 && phase != SixPhase::Boost2);
  // With an authored stage machine, a phase boundary and physical separation
  // are independent clocks; reset on the actual stage-index edge (v4
  // sepflg). The phase-edge fallback is retained only for old configurations
  // that do not own a stage machine.
  if ((physical_separation ||
       (had_phase_entry && !cfg_.stage_machine.active() && left_boost)) &&
      cfg_.saturation_schedule.active()) {
    control_.reset_integrators();
  }
  const jihad::Scalar blend_s =
      active_regime_page != nullptr
          ? active_regime_page->schedule.transition_blend_s
          : cfg_.schedule.page(phase).transition_blend_s;
  if (blend_s > jihad::Scalar{0} && phase_entry_t_.has_value()) {
    const jihad::Scalar elapsed = nav.t - *phase_entry_t_;
    const bool has_fraction_cap =
        active_regime_page != nullptr &&
        std::any_of(active_regime_page->schedule
                        .transition_blend_max_fraction_enabled.begin(),
                    active_regime_page->schedule
                        .transition_blend_max_fraction_enabled.end(),
                    [](bool enabled) { return enabled; });
    // A capped partial blend remains active after blend_s because its source
    // law intentionally stops short of the destination expression.  An
    // uncapped transition retains the existing finite-duration fast path.
    if (elapsed < blend_s || has_fraction_cap) {
      const jihad::Scalar normalized_alpha = std::clamp(
          elapsed / blend_s, jihad::Scalar{0}, jihad::Scalar{1});
      const bool has_explicit_entry =
          active_regime_page != nullptr &&
          std::any_of(active_regime_page->schedule
                          .transition_from_explicit_enabled.begin(),
                      active_regime_page->schedule
                          .transition_from_explicit_enabled.end(),
                      [](bool enabled) { return enabled; });
      const bool has_latched_entry =
          std::any_of(regime_entry_latched_gains_enabled_.begin(),
                      regime_entry_latched_gains_enabled_.end(),
                      [](bool enabled) { return enabled; });
      const bool has_previous_edge_source_contract =
          active_regime_page != nullptr &&
          std::any_of(
              active_regime_page->schedule
                  .transition_previous_edge_source_enabled.begin(),
              active_regime_page->schedule
                  .transition_previous_edge_source_enabled.end(),
              [](bool enabled) { return enabled; });
      // A cold/hot-start probe may begin directly in a destination phase
      // without executing its preceding causal edge. As with the historical
      // generic transition, there is then no meaningful `from` state: apply
      // the destination page immediately. Once one real edge has executed,
      // the typed preceding-edge source is mandatory and deterministic.
      const bool has_previous_edge_source =
          has_previous_edge_source_contract &&
          previous_edge_source_gains_valid_;
      FrgThreeLoopGains blended =
          (has_explicit_entry || has_latched_entry || has_fraction_cap ||
           has_previous_edge_source)
              ? gains
              : FrgThreeLoopGains{};
      for (std::size_t index = 0; index < kFrgGainChannelCount; ++index) {
        const auto channel = static_cast<FrgGainChannel>(index);
        if (regime_entry_latched_gains_enabled_[index]) {
          continue;
        }
        const bool explicit_channel =
            has_explicit_entry && active_regime_page->schedule
                                      .transition_from_explicit_enabled[index];
        const bool fraction_channel =
            has_fraction_cap &&
            active_regime_page->schedule
                .transition_blend_max_fraction_enabled[index];
        const bool previous_edge_source_channel =
            has_previous_edge_source &&
            active_regime_page->schedule
                .transition_previous_edge_source_enabled[index];
        if (has_explicit_entry || has_fraction_cap ||
            has_previous_edge_source) {
          if (!explicit_channel && !fraction_channel &&
              !previous_edge_source_channel) {
            continue;
          }
          jihad::Scalar from = gain_channel_value(prev_gains_, channel);
          if (explicit_channel) {
            from = gain_channel_value(
                active_regime_page->schedule.transition_from_explicit,
                channel);
          } else if (previous_edge_source_channel) {
            const auto source_channel =
                active_regime_page->schedule
                    .transition_previous_edge_source_channel[index];
            from = gain_channel_value(previous_edge_source_gains_,
                                      source_channel) *
                   active_regime_page->schedule
                       .transition_previous_edge_source_scale[index];
            JIHAD_ASSERT(std::isfinite(from));
          }
          const jihad::Scalar to = gain_channel_value(gains, channel);
          const jihad::Scalar max_fraction = fraction_channel
              ? active_regime_page->schedule
                    .transition_blend_max_fraction[index]
              : jihad::Scalar{1};
          const jihad::Scalar alpha = normalized_alpha * max_fraction;
          set_gain_channel_value(blended, channel, from + (to - from) * alpha);
        } else {
          // Latched channels enter immediately and remain held; only the
          // destination page's other channels participate in the generic
          // transition blend.
          const jihad::Scalar from = gain_channel_value(prev_gains_, channel);
          const jihad::Scalar to = gain_channel_value(gains, channel);
          set_gain_channel_value(
              blended, channel,
              from + (to - from) * normalized_alpha);
        }
      }
      blended.split_axes =
          gains.split_axes || (!has_explicit_entry && prev_gains_.split_axes) ||
          (has_explicit_entry &&
           active_regime_page->schedule.transition_from_explicit.split_axes);
      blended.scheduled_roll_loop =
          gains.scheduled_roll_loop ||
          (!has_explicit_entry && prev_gains_.scheduled_roll_loop) ||
          (has_explicit_entry &&
           active_regime_page->schedule.transition_from_explicit
               .scheduled_roll_loop);
      gains = blended;
    }
  }
  // The destination page owns the active envelope. Blending is another
  // resolved-gain source, so enforce the same post-evaluation limit after
  // interpolation as well (otherwise a larger previous page could cross the
  // destination limit during a phase/regime transition).
  if (active_regime_page != nullptr) {
    active_regime_page->schedule.apply_gain_limits(gains);
  } else {
    cfg_.schedule.page(phase).apply_gain_limits(gains);
  }
  last_resolved_gains_ = gains;

  // [1] guidance stage → command errors (EMPTY now ⇒ zeros). q̄ (Rule #108
  // plant air-data) schedules the boost cross-track lateral gain + limit.
  if (causal_profile) {
    control_.set_rate_filter(cfg_.control_profile.rate_filters.page(phase));
    control_.set_roll_loop(cfg_.control_profile.roll_loops.page(phase));
    control_.set_frame(cfg_.control_profile.frames.page(phase));
    const FrgInnerRateIntegratorConfig inner =
        frg_resolve_inner_rate_integrator(
            cfg_.control_profile.inner_rate_integrators.page(phase), phase,
            pressure_state_.boost_peak_latched);
    control_.set_inner_rate_integrator(inner);
    // Record what the ACTIVE page actually gated, not what the catalog asks
    // for globally: Boost-1 pitch also follows the live pressure-peak latch.
    last_inner_rate_pitch_enabled_ = inner.enabled && inner.pitch_enabled;
    last_inner_rate_yaw_enabled_ = inner.enabled && inner.yaw_enabled;
    guidance_.set_accel_feedback(
        cfg_.control_profile.accel_feedback.page(phase));
  }
  const jihad::Scalar control_bank_angle_rad =
      control_.control_bank_angle_rad(nav);
  NavState guidance_nav = nav;
  // Preserve a single navigation epoch while making Raj's executed
  // Guidance[n] -> PilotGain[n] pressure ordering explicit. Only the recovered
  // lateral law selects this q[n-1] boundary; terminal guidance and every
  // controller/scheduler continue to consume effective_qbar=q[n].
  guidance_nav.previous_q_dynamic_pa = last_guidance_qbar_pa_;
  guidance_nav.has_previous_q_dynamic_pa =
      last_guidance_qbar_available_;
  if (causal_profile &&
      (phase == SixPhase::Boost1 || phase == SixPhase::Boost2)) {
    // Raj's boost Guidance() evaluates tetam/psim from mi2b in the inertial
    // launch basis.  The modern navigation state remains body->launch-fixed;
    // only the measurement presented to the source-compatible boost guidance
    // law is reconstructed here.  This is part of the FRG Raj-style law, not a
    // rocket catalog option.
    guidance_nav.quat = jihad::gnc::StoredVec4(
        control_.launch_inertial_attitude_quaternion(nav));
  }
  FrgGuidanceCmd cmd = guidance_.stage(
      phase, guidance_nav, target, effective_qbar,
      pressure_regime == FrgPressureRegime::TerminalFallingQ,
      causal_profile
          ? cfg_.control_profile.frames.page(phase).yaw_command_axis_convention
          : jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight,
      launch_gate_released, control_bank_angle_rad);
  // v4 GUIDANCE.cpp:899-911 does not apply the s_s==3 gravity-turn command
  // instantaneously.  It ramps du_pitch/du_yaw from zero over the first two
  // seconds after the Boost2→MidcourseAsc boundary.  This is a typed stage-
  // machine contract, not a plant/mission integrator change; phase 5 keeps full
  // gravity-turn authority exactly as v4 does.
  if (phase == SixPhase::MidcourseAsc &&
      cfg_.stage_machine.midcourse_entry_command_ramp_s > jihad::Scalar{0} &&
      phase_entry_t_.has_value()) {
    const jihad::Scalar elapsed = nav.t - *phase_entry_t_;
    const jihad::Scalar ramp =
        std::clamp(elapsed / cfg_.stage_machine.midcourse_entry_command_ramp_s,
                   jihad::Scalar{0}, jihad::Scalar{1});
    cmd.du_pitch *= ramp;
    cmd.du_yaw *= ramp;
  }
  last_guidance_cmd_ = cmd;

  // Install the v4 PER-PHASE saturation page for the LIVE phase (v4 per-s_s
  // clamps, PILOT.CPP:985-1010). An empty page ⇒ un-clamped (bit-identical,
  // Rule #20). This is what makes the clamp PHASE-dependent: boost tracks
  // mult·Teta_sat, coast holds ±5° with zeroed integrators, terminal uses the
  // 2·q̄ yaw clamp.
  control_.set_saturation(cfg_.saturation_schedule.page(phase));

  // [3] control stage → virtual fin deflections (EMPTY gains ⇒ zeros). q̄
  // feeds the v4 command/roll saturation schedule (Rule #108 plant air-data).
  const FrgFinDeflections fins =
      control_.compute(cmd, nav, gains, dt_s, effective_qbar);
  last_phase_ = phase;
  FrgFinDeflections output_fins = fins;
  if (causal_profile &&
      cfg_.control_profile.frames.page(phase).rotate_output_by_bank) {
    const auto body_output = jihad::gnc::roll_stabilized_to_body_transverse(
        fins.delta_pitch, fins.delta_yaw,
        control_.last_control_bank_angle_rad());
    output_fins.delta_pitch = body_output.pitch_rad_s;
    output_fins.delta_yaw = body_output.yaw_rad_s;
  }
  output_fins = frg_shape_virtual_output(
      cfg_.control_profile.output_allocation, phase,
      pressure_state_.boost_peak_latched, nav, effective_qbar,
      boost_alpha_guard_latched_, output_fins);
  last_virtual_fins_ = output_fins;

  // [3b] Apply the ACTIVE stage's physical pitch/yaw effectiveness sign.
  // This replaces the old fin-location-only guess. The loader derives this
  // sign from the exact Cmd(δ) table and the plant's canard correction, so
  // logical positive pitch/yaw output always produces positive body moment.
  const bool post_separation = nav.stage_index > 0;
  const jihad::Scalar pitch_sign =
      post_separation ? cfg_.pitch_control_sign_post_sep.value()
                      : cfg_.pitch_control_sign_boost.value();
  const jihad::Scalar yaw_sign =
      post_separation ? cfg_.yaw_control_sign_post_sep.value()
                      : cfg_.yaw_control_sign_boost.value();
  last_pitch_control_sign_ = pitch_sign;
  last_yaw_control_sign_ = yaw_sign;
  const jihad::gnc::VirtualFins vf{pitch_sign * output_fins.delta_pitch,
                                   yaw_sign * output_fins.delta_yaw,
                                   output_fins.delta_roll};

  // J-FRG-ROLL-SIGN — apply the vehicle's per-stage roll-control sign
  // (sign(Cll_δ)) to the roll command before the geometric inverse_mix. v4's
  // mix assumes +Cll_δ. On a vehicle whose effective physical Cll_δ is
  // negative, the roll loop is positive feedback unless the command is
  // flipped here — the direct-fin analogue of the allocator dividing by
  // Cll_δ (allocation.cpp). The sign comes from the same catalog semantics
  // consumed by the plant; it is not inferred from fin location. Roll is
  // position-independent, so this is keyed off the STAGE (boost/post-sep),
  // NOT any pitch/yaw location transform (Cmd/Cnd are already signed).
  const jihad::Scalar roll_sign = post_separation
                                      ? cfg_.roll_control_sign_post_sep.value()
                                      : cfg_.roll_control_sign_boost.value();

  // Merge: virtual fins → 4 physical fins written DIRECTLY. The runner sees
  // has_fin_cmd_direct and bypasses the separated autopilot + allocator
  // (J-M130-DIRECT-FIN, closed_loop_runner.cpp). With every value empty the
  // deflections are zero ⇒ neutral fins ⇒ the primary path stays
  // bit-identical when this mode is off (Rule #20).
  GuidanceCmd c;
  // The reserve law owns a six-phase machine that is intentionally
  // independent of the generic plant FlightPhaseManager. Publish the active
  // mode with the direct-fin command so downstream phase-dependent actuator
  // dynamics use the controller's causal boundary. Raj switches its servo
  // FIFO tap at s_s==6, not at the generic 5 km terminal-altitude gate.
  c.mode = mission_mode_for_phase(actuator_phase);
  c.fin_cmd_direct = frg_limit_physical_fins(
      cfg_.control_profile.output_allocation, phase, effective_qbar,
      jihad::gnc::inverse_mix(vf.delta_pitch, vf.delta_yaw,
                              roll_sign * vf.delta_roll,
                              jihad::gnc::FinLayout::X));
  c.has_fin_cmd_direct = true;
  return c;
}

jihad::gnc::GuidanceDiagnostics
FusedGnc::diagnostics_snapshot() const noexcept {
  jihad::gnc::GuidanceDiagnostics out;
  out.has_frg_reference_tracking = true;
  out.frg_phase = static_cast<int>(last_phase_);
  const FrgReferenceTrackingDiagnostics &ref = guidance_.diagnostics();
  out.frg_has_attitude_reference = ref.has_attitude_reference;
  out.frg_attitude_lower_index = ref.attitude_lower_index;
  out.frg_attitude_upper_index = ref.attitude_upper_index;
  out.frg_attitude_alpha = ref.attitude_alpha;
  out.frg_pitch_table_rad = ref.pitch_table_rad;
  out.frg_bearing_table_rad = ref.bearing_table_rad;
  out.frg_pitch_trim_rad = ref.pitch_trim_rad;
  out.frg_bearing_trim_rad = ref.bearing_trim_rad;
  out.frg_pitch_effective_cmd_rad = ref.pitch_effective_cmd_rad;
  out.frg_bearing_effective_cmd_rad = ref.bearing_effective_cmd_rad;
  out.frg_pitch_measured_rad = ref.pitch_measured_rad;
  out.frg_bearing_measured_rad = ref.bearing_measured_rad;
  out.frg_pitch_error_raw_rad = ref.pitch_error_raw_rad;
  out.frg_pitch_error_applied_rad = ref.pitch_error_applied_rad;
  out.frg_bearing_error_rad = ref.bearing_error_rad;
  out.frg_has_lateral_reference = ref.has_lateral_reference;
  out.frg_lateral_lower_index = ref.lateral_lower_index;
  out.frg_lateral_upper_index = ref.lateral_upper_index;
  out.frg_lateral_alpha = ref.lateral_alpha;
  out.frg_lateral_pos_cmd_m = ref.lateral_pos_cmd_m;
  out.frg_lateral_vel_cmd_mps = ref.lateral_vel_cmd_mps;
  out.frg_lateral_pos_measured_m = ref.lateral_pos_measured_m;
  out.frg_lateral_vel_measured_mps = ref.lateral_vel_measured_mps;
  out.frg_lateral_pos_error_m = ref.lateral_pos_error_m;
  out.frg_lateral_vel_error_mps = ref.lateral_vel_error_mps;
  out.frg_lateral_vel_error_weighted_m = ref.lateral_vel_error_weighted_m;
  out.frg_lateral_gain = ref.lateral_gain;
  out.frg_lateral_limit_g = ref.lateral_limit_g;
  out.frg_lateral_accel_cmd_g = ref.lateral_accel_cmd_g;
  out.frg_accel_feedback_pitch_g = ref.accel_feedback_pitch_g;
  out.frg_accel_feedback_yaw_g = ref.accel_feedback_yaw_g;
  out.frg_terminal_yaw_law = ref.terminal_yaw_law;
  out.frg_terminal_bias_limit_g = ref.terminal_bias_limit_g;
  out.frg_terminal_pitch_limit_g = ref.terminal_pitch_limit_g;
  out.frg_terminal_yaw_limit_g = ref.terminal_yaw_limit_g;
  out.frg_terminal_pitch_gate_blocked = ref.terminal_pitch_gate_blocked;
  out.frg_terminal_yaw_gate_blocked = ref.terminal_yaw_gate_blocked;
  out.frg_terminal_signed_downrange_m = ref.terminal_signed_downrange_m;
  out.frg_terminal_forward_velocity_mps = ref.terminal_forward_velocity_mps;
  out.frg_launch_gate_held = last_launch_gate_held_;
  out.frg_pressure_regime = static_cast<int>(last_pressure_regime_);
  out.frg_pressure_coordinate_semantics =
      static_cast<int>(cfg_.control_profile.pressure_tracking.coordinate);
  out.frg_surface_mach_coordinate =
      static_cast<int>(cfg_.control_profile.surface_mach_coordinate);
  out.frg_inner_rate_pitch_enabled = last_inner_rate_pitch_enabled_;
  out.frg_inner_rate_yaw_enabled = last_inner_rate_yaw_enabled_;
  out.frg_rate_axis_convention = static_cast<int>(last_rate_axis_convention_);
  out.frg_yaw_command_axis_convention =
      static_cast<std::int32_t>(last_yaw_command_axis_convention_);
  out.frg_angular_rate_reference =
      static_cast<int>(last_angular_rate_reference_);
  out.frg_roll_attitude_reference =
      static_cast<int>(last_roll_attitude_reference_);
  out.frg_control_bank_angle_rad = control_.last_control_bank_angle_rad();
  out.frg_pitch_rate_feedback_mode =
      static_cast<int>(last_pitch_rate_feedback_mode_);
  out.frg_accel_feedback_output_semantics =
      cfg_.control_profile.active()
          ? static_cast<int>(
                cfg_.control_profile.accel_feedback.page(last_phase_)
                    .output_semantics)
          : 0;
  out.frg_pitch_control_sign = last_pitch_control_sign_;
  out.frg_yaw_control_sign = last_yaw_control_sign_;
  out.frg_effective_qbar_pa = last_effective_qbar_pa_;
  out.frg_guidance_qbar_pa = last_guidance_qbar_pa_;
  out.frg_has_guidance_qbar_sample =
      ref.has_lateral_reference && last_guidance_qbar_available_;
  out.frg_guidance_qbar_sample_boundary =
      static_cast<int>(last_guidance_qbar_boundary_);
  out.frg_boost_peak_latched = pressure_state_.boost_peak_latched;
  out.frg_terminal_falling_latched = pressure_state_.terminal_falling_latched;
  out.frg_control_input_cmd = jihad::gnc::StoredVec3(
      last_guidance_cmd_.du_pitch, last_guidance_cmd_.du_yaw,
      last_guidance_cmd_.du_roll);
  out.frg_active_gains = jihad::gnc::StoredVec4(
      last_resolved_gains_.k_att, last_resolved_gains_.k_rate,
      last_resolved_gains_.k_int, last_resolved_gains_.k_roll);
  static_assert(kFrgGainChannelCount == 11,
                "frg_active_gains_all is laid out in FrgGainChannel order");
  out.frg_active_gains_all = {
      last_resolved_gains_.k_att,       last_resolved_gains_.k_rate,
      last_resolved_gains_.k_int,       last_resolved_gains_.k_roll,
      last_resolved_gains_.k_att_yaw,   last_resolved_gains_.k_rate_yaw,
      last_resolved_gains_.k_int_yaw,   last_resolved_gains_.k_inner_pitch,
      last_resolved_gains_.k_inner_yaw, last_resolved_gains_.k_roll_att,
      last_resolved_gains_.k_roll_int};
  out.frg_virtual_fin_cmd = jihad::gnc::StoredVec3(
      last_virtual_fins_.delta_pitch, last_virtual_fins_.delta_yaw,
      last_virtual_fins_.delta_roll);
  const FrgPitchControlDiagnostics &pitch = control_.pitch_diagnostics();
  out.frg_pitch_command_applied_rad = pitch.command_applied_rad;
  out.frg_pitch_integrand_applied_rad = pitch.integrand_applied_rad;
  out.frg_pitch_rate_filter_body_z_rad_s = pitch.rate_filter_body_z_rad_s;
  out.frg_pitch_rate_feedback_rad_s = pitch.rate_feedback_rad_s;
  out.frg_pitch_outer_integrator_rad = pitch.outer_integrator_rad;
  out.frg_pitch_attitude_term_rad = pitch.attitude_term_rad;
  out.frg_pitch_rate_term_rad = pitch.rate_term_rad;
  out.frg_pitch_inner_integrator_term_rad = pitch.inner_integrator_term_rad;
  out.frg_pitch_output_pre_rotation_rad = pitch.output_pre_rotation_rad;
  out.frg_pitch_equation_sum_rad = pitch.equation_sum_rad;
  out.frg_pitch_equation_residual_rad = pitch.equation_residual_rad;
  out.frg_pitch_command_limit_rad = pitch.command_limit_rad;
  const FrgYawControlDiagnostics &yaw = control_.yaw_diagnostics();
  out.frg_yaw_command_applied_rad = yaw.command_applied_rad;
  out.frg_yaw_integrand_applied_rad = yaw.integrand_applied_rad;
  out.frg_yaw_rate_filter_body_y_rad_s = yaw.rate_filter_body_y_rad_s;
  out.frg_yaw_rate_feedback_rad_s = yaw.rate_feedback_rad_s;
  out.frg_yaw_gain_att = yaw.gain_att;
  out.frg_yaw_gain_rate = yaw.gain_rate;
  out.frg_yaw_gain_int = yaw.gain_int;
  out.frg_yaw_outer_integrator_rad = yaw.outer_integrator_rad;
  out.frg_yaw_attitude_term_rad = yaw.attitude_term_rad;
  out.frg_yaw_rate_term_rad = yaw.rate_term_rad;
  out.frg_yaw_inner_integrator_term_rad = yaw.inner_integrator_term_rad;
  out.frg_yaw_output_pre_rotation_rad = yaw.output_pre_rotation_rad;
  out.frg_yaw_equation_sum_rad = yaw.equation_sum_rad;
  out.frg_yaw_equation_residual_rad = yaw.equation_residual_rad;
  out.frg_yaw_command_limit_rad = yaw.command_limit_rad;
  return out;
}

GuidanceExecutionContract FusedGnc::execution_contract() const noexcept {
  // Single DirectFin authority: the fused core owns the fins outright, like
  // v4's PILOT. Launch reference epoch + full-state pre-activation so the
  // core evolves its (future) internal state from t = 0, matching v4 where
  // the control loop runs the whole flight.
  return {jihad::gnc::GuidanceReferenceEpoch::Launch,
          jihad::gnc::GuidancePreactivationPolicy::FullStateEvolution,
          jihad::gnc::GuidanceResetPolicy::MissionStart,
          jihad::gnc::GuidanceOutputDomain::DirectFin,
          jihad::gnc::GuidanceInputNavigation,
          jihad::gnc::GuidanceOutputComposition::Single,
          jihad::gnc::GuidanceOutputDomain::DirectFin};
}

} // namespace jihad::gnc_fused
