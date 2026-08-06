/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_control.cpp — FRG independent three-loop autopilot.
//
// Clones the v4 PILOT three-loop structure (PILOT.CPP:982-983):
//   out_integ += k_int · du · dt                          (integral, outer)
//   delec0    = out_integ + k_att · du − k_rate · ω_body  (PI − rate feedback)
// The gains passed in are already PHYSICAL (the schedule divided its
// q-invariant factors by q̄). EMPTY gains (all zero) ⇒ zero deflections. Does
// NOT reuse the primary ThreeLoopAutopilot (moment output; different tuning) —
// deliberate dissimilar redundancy (plan §5).

#include "jihad/gnc_fused/fused_control.hpp"

#include "jihad/common/assert.hpp"
#include "jihad/math/gravity.hpp"
#include "jihad/math/geodesy.hpp"
#include "jihad/math/quaternion.hpp"

namespace jihad::gnc_fused {

namespace {
// Symmetric clamp to ±lim (lim assumed > 0). v4 limit(x, +lim, −lim).
jihad::Scalar clampv(jihad::Scalar x, jihad::Scalar lim) noexcept {
  if (x > lim)
    return lim;
  if (x < -lim)
    return -lim;
  return x;
}
} // namespace

jihad::Scalar FrgThreeLoop::control_bank_angle_rad(
    const jihad::gnc::NavState &nav) noexcept {
  if (!launch_frame_earth_rate_initialized_) {
    const jihad::Scalar launch_latitude_rad =
        launch_frame_latitude_rad_.value_or(nav.lat);
    launch_frame_earth_rate_ned_rad_s_ =
        jihad::gnc::StoredVec3(
            jihad::math::earth_rotation_rate_ned(launch_latitude_rad));
    launch_frame_earth_rate_initialized_ = true;
  }
  jihad::Vector4 attitude = jihad::Vector4(nav.quat);
  if (frame_.roll_attitude_reference ==
      FrgControlFrameConfig::RollAttitudeReference::LaunchInertial) {
    attitude = launch_inertial_attitude_quaternion(nav);
  }
  last_control_bank_angle_rad_ =
      jihad::math::quaternion_to_euler(attitude).roll;
  return last_control_bank_angle_rad_;
}

jihad::Vector4 FrgThreeLoop::launch_inertial_attitude_quaternion(
    const jihad::gnc::NavState &nav) noexcept {
  if (!launch_frame_earth_rate_initialized_) {
    const jihad::Scalar launch_latitude_rad =
        launch_frame_latitude_rad_.value_or(nav.lat);
    launch_frame_earth_rate_ned_rad_s_ =
        jihad::gnc::StoredVec3(
            jihad::math::earth_rotation_rate_ned(launch_latitude_rad));
    launch_frame_earth_rate_initialized_ = true;
  }
  // NavState::quat is body->launch-fixed NED. The launch-fixed basis rotates
  // relative to the inertial launch basis by omega_earth*t, so composing that
  // deterministic frame rotation with the accepted navigation quaternion
  // recovers Raj's body->Zi attitude. No simulator-truth channel crosses into
  // GNC (Rule #112).
  const jihad::Scalar elapsed_s =
      std::isfinite(nav.t) && nav.t > jihad::Scalar{0} ? nav.t
                                                      : jihad::Scalar{0};
  const jihad::Vector4 launch_fixed_to_inertial =
      jihad::math::quaternion_exp(
          jihad::Vector3(launch_frame_earth_rate_ned_rad_s_) * elapsed_s);
  return jihad::math::quaternion_multiply(launch_fixed_to_inertial,
                                          jihad::Vector4(nav.quat));
}

FrgFinDeflections FrgThreeLoop::compute(const FrgGuidanceCmd &cmd,
                                        const jihad::gnc::NavState &nav,
                                        const FrgThreeLoopGains &gains,
                                        jihad::Scalar dt_s,
                                        jihad::Scalar q_dynamic_pa) noexcept {
  last_pitch_diagnostics_ = FrgPitchControlDiagnostics{};
  last_yaw_diagnostics_ = FrgYawControlDiagnostics{};
  last_pitch_diagnostics_.guidance_raw_rad = cmd.du_pitch;
  last_yaw_diagnostics_.guidance_raw_rad = cmd.du_yaw;
  const jihad::Scalar control_bank_rad = control_bank_angle_rad(nav);

  // Frame conversion proven from the two executed source contracts:
  //   modern: omega_body = body relative to launch-fixed NED
  //   Raj:    Wb         = body relative to inertial space
  // Therefore omega_inertial = omega_relative + C_ned_to_body*omega_earth.
  // Apply it before the recovered Wx/Wy/Wz filter, exactly where Raj reads Wb.
  // The default branch is a literal copy of nav.omega_body and remains
  // bit-identical for the primary/default modern reference semantics.
  jihad::gnc::StoredVec3 rate_input_body_rad_s = nav.omega_body;
  if (frame_.angular_rate_reference ==
      FrgControlFrameConfig::AngularRateReference::BodyRelativeInertial) {
    const jihad::Matrix3 body_to_launch_ned =
        jihad::math::quaternion_to_rotation_matrix(jihad::Vector4(nav.quat));
    rate_input_body_rad_s += jihad::gnc::StoredVec3(
        body_to_launch_ned.transpose() *
        jihad::Vector3(launch_frame_earth_rate_ned_rad_s_));
  }
  // Body rates: omega_body = [roll-X, pitch-Y, yaw-Z] (rad/s). Use the
  // shared semantic accessors so an array index cannot silently redefine an
  // axis in this independent controller.
  jihad::Scalar roll_rate =
      jihad::gnc::body_roll_rate_rad_s(rate_input_body_rad_s);
  jihad::Scalar body_y_rate =
      jihad::gnc::body_pitch_rate_rad_s(rate_input_body_rad_s);
  jihad::Scalar body_z_rate =
      jihad::gnc::body_yaw_rate_rad_s(rate_input_body_rad_s);

  // v4 Wx/Wy/Wz_filter — first-order EMA low-pass on the measured body rates
  // BEFORE the rate-feedback term (PILOT.CPP:805-807). INACTIVE by default
  // (all alpha = 1 ⇒ passthrough) ⇒ this whole block is SKIPPED and the raw
  // rates feed back exactly as before (Rule #20 bit-identical when off). When
  // the operator opts in (catalog frg_guidance.rate_filter / frg_params), each
  // axis is smoothed: filtered = a·raw + (1−a)·prev, seeded to the first raw
  // sample by default. Raj selects ZeroState because its launch gate returns
  // before updating the zero-valued Wx/Wy/Wz_filter globals
  // (PILOT.CPP:772-815). Caller-owned state (Rule #20).
  if (rate_filter_.active()) {
    if (!filt_init_) {
      const bool zero_state =
          rate_filter_.initial_state == FrgRateFilterInitialState::ZeroState;
      wx_filt_ = zero_state ? jihad::Scalar{0} : roll_rate;
      // For an EMA these are filtered outputs. For the legacy lead
      // network they are the x_state[k-1] memories.
      wy_filt_ =
          zero_state || rate_filter_.kind == FrgRateFilterKind::LeadSecondOrder
              ? jihad::Scalar{0}
              : body_y_rate;
      wz_filt_ =
          zero_state || rate_filter_.kind == FrgRateFilterKind::LeadSecondOrder
              ? jihad::Scalar{0}
              : body_z_rate;
      filt_init_ = true;
    }
    if (rate_filter_.kind == FrgRateFilterKind::LeadSecondOrder) {
      const jihad::Scalar old_y = wy_filt_;
      const jihad::Scalar old_z = wz_filt_;
      body_y_rate = rate_filter_.lead_output_prev * old_y +
                    rate_filter_.lead_output_raw * body_y_rate;
      body_z_rate = rate_filter_.lead_output_prev * old_z +
                    rate_filter_.lead_output_raw * body_z_rate;
      wy_filt_ = rate_filter_.lead_state_feedback * old_y +
                 jihad::gnc::body_pitch_rate_rad_s(rate_input_body_rad_s);
      wz_filt_ = rate_filter_.lead_state_feedback * old_z +
                 jihad::gnc::body_yaw_rate_rad_s(rate_input_body_rad_s);
      const jihad::Scalar ar =
          FrgRateFilterConfig::eff(rate_filter_.alpha_roll);
      wx_filt_ = ar * roll_rate + (jihad::Scalar{1} - ar) * wx_filt_;
      roll_rate = wx_filt_;
    } else {
      const jihad::Scalar ar =
          FrgRateFilterConfig::eff(rate_filter_.alpha_roll);
      const jihad::Scalar ap =
          FrgRateFilterConfig::eff(rate_filter_.alpha_pitch);
      const jihad::Scalar ay = FrgRateFilterConfig::eff(rate_filter_.alpha_yaw);
      wx_filt_ = ar * roll_rate + (jihad::Scalar{1} - ar) * wx_filt_;
      wy_filt_ = ap * body_y_rate + (jihad::Scalar{1} - ap) * wy_filt_;
      wz_filt_ = ay * body_z_rate + (jihad::Scalar{1} - ay) * wz_filt_;
      roll_rate = wx_filt_;
      body_y_rate = wy_filt_;
      body_z_rate = wz_filt_;
    }
  }

  // Axis/frame contract. Modern physics is pitch=body-Y, yaw=body-Z.
  // The alternate branch is an explicit legacy-array replay convention.
  const jihad::gnc::StoredVec3 filtered_body_rates(roll_rate, body_y_rate,
                                                   body_z_rate);
  last_pitch_diagnostics_.rate_filter_body_z_rad_s = body_z_rate;
  last_yaw_diagnostics_.rate_filter_body_y_rad_s = body_y_rate;
  const auto transverse = jihad::gnc::transverse_body_rates_rad_s(
      filtered_body_rates, frame_.rate_axis_convention);
  jihad::Scalar pitch_rate = transverse.pitch_rad_s;
  jihad::Scalar yaw_rate = transverse.yaw_rad_s;
  if (frame_.rotate_rates_by_bank) {
    const auto stabilized = jihad::gnc::body_to_roll_stabilized_transverse(
        pitch_rate, yaw_rate, control_bank_rad);
    pitch_rate = stabilized.pitch_rad_s;
    yaw_rate = stabilized.yaw_rad_s;
  }
  if (frame_.pitch_rate_feedback ==
      FrgControlFrameConfig::PitchRateFeedbackMode::
          AlphaDotGravityCompensated) {
    // Raj v4 PILOT.CPP s_s 3/5: alpha_dot = wzr +
    // mag_g*cos(tetam)/max(Vm_t, 2). Derive both gravity and speed from
    // accepted navigation state, never simulator truth (Rule #112).
    const jihad::Scalar body_pitch =
        jihad::math::quaternion_to_euler(jihad::Vector4(nav.quat)).pitch;
    const jihad::Scalar speed =
        std::max(jihad::Vector3(nav.vel_ned).norm(), jihad::Scalar{2});
    const jihad::Scalar gravity =
        jihad::math::gravity_somigliana(nav.lat, nav.alt, jihad::Scalar{1})
            .norm();
    pitch_rate += gravity * std::cos(body_pitch) / speed;
  }

  // v4 PER-PHASE command saturation (PILOT.CPP:985-1010): clamp the guidance
  // command BEFORE the integral+proportional loop so neither the integrator
  // nor the proportional term is driven past the airframe's q̄-dependent
  // control authority. Pitch and yaw carry SEPARATE per-phase limits (v4
  // Teta_sat vs Psi_sat, and terminal du_pitch_limit vs 2·q̄); the pitch limit
  // shrinks in the low-q̄ boost regime (v4 0.1·Teta_sat). INACTIVE (limit ≤ 0)
  // ⇒ raw command (bit-identical, Rule #20). q_dynamic_pa is the plant's real
  // q̄ (Rule #108), so the clamp tracks true dynamic pressure, not v4's
  // non-ISA q (declared divergence, Rule #109).
  jihad::Scalar du_pitch = cmd.du_pitch;
  jihad::Scalar du_yaw = cmd.du_yaw;
  const jihad::Scalar pitch_lim = saturation_.pitch_limit(q_dynamic_pa);
  if (pitch_lim > jihad::Scalar{0})
    du_pitch = clampv(du_pitch, pitch_lim);
  last_pitch_diagnostics_.command_applied_rad = du_pitch;
  last_pitch_diagnostics_.integrand_applied_rad = du_pitch;
  last_pitch_diagnostics_.command_limit_rad = pitch_lim;
  const jihad::Scalar yaw_lim = saturation_.yaw_limit(q_dynamic_pa);
  if (yaw_lim > jihad::Scalar{0})
    du_yaw = clampv(du_yaw, yaw_lim);
  last_yaw_diagnostics_.command_applied_rad = du_yaw;
  last_yaw_diagnostics_.integrand_applied_rad = du_yaw;
  last_yaw_diagnostics_.command_limit_rad = yaw_lim;

  // v4 coast integrator hold (s_s 3/5: `out_integ_pitch = 0; out_integ_wz =
  // 0;` EVERY tick, PILOT.CPP:1000): in a HoldZero phase the outer integrators
  // are zeroed at the START of the tick, so the integral term is effectively
  // disabled while coasting (the single-step accumulate below re-seeds from
  // 0). Free phases (boost/terminal) skip this ⇒ bit-identical (Rule #20).
  if (saturation_.integ_reset == FrgIntegratorReset::HoldZero) {
    out_integ_pitch_ = jihad::Scalar{0};
    out_integ_yaw_ = jihad::Scalar{0};
    out_integ_rate_pitch_ = jihad::Scalar{0};
    out_integ_rate_yaw_ = jihad::Scalar{0};
  }

  // Outer integral (v4 out_integ_pitch/out_integ_yaw) over the SATURATED
  // command. EMPTY gains ⇒ no accumulation. dt_s is 0 on the first tick.
  out_integ_pitch_ += gains.k_int * du_pitch * dt_s;
  out_integ_yaw_ += gains.yaw_int() * du_yaw * dt_s;
  // v4 PER-PHASE integrator anti-windup (out_integ limits, PILOT.CPP:1003):
  // clamp the accumulator so a saturated command cannot wind it up. The pitch
  // limit uses the tighter low-q̄ value inside the boost low-q̄ regime (v4
  // 0.05). INACTIVE (limit ≤ 0) ⇒ un-clamped (bit-identical, Rule #20).
  const jihad::Scalar integ_pitch_lim =
      saturation_.pitch_integ_limit(q_dynamic_pa);
  if (integ_pitch_lim > jihad::Scalar{0}) {
    out_integ_pitch_ = clampv(out_integ_pitch_, integ_pitch_lim);
  }
  const jihad::Scalar integ_yaw_lim =
      saturation_.yaw_integ_limit(gains.yaw_int());
  if (integ_yaw_lim > jihad::Scalar{0}) {
    out_integ_yaw_ = clampv(out_integ_yaw_, integ_yaw_lim);
  }

  FrgFinDeflections f;
  // PI − rate feedback → virtual fin deflection (v4 delec0/delrc0).
  if (inner_rate_integrator_.enabled) {
    if (inner_rate_integrator_.pitch_enabled) {
      out_integ_rate_pitch_ += gains.k_inner_pitch * pitch_rate * dt_s;
    } else {
      // v4 does not merely skip the accumulation where the branch is absent,
      // it holds the accumulator at zero (PILOT.CPP:1007 `out_integ_wz = 0.`).
      out_integ_rate_pitch_ = jihad::Scalar{0};
    }
    if (inner_rate_integrator_.yaw_enabled) {
      out_integ_rate_yaw_ += gains.k_inner_yaw * yaw_rate * dt_s;
    } else {
      out_integ_rate_yaw_ = jihad::Scalar{0};
    }
    const jihad::Scalar pitch_limit =
        inner_rate_integrator_.pitch_limit(q_dynamic_pa);
    const jihad::Scalar yaw_limit =
        inner_rate_integrator_.yaw_limit(q_dynamic_pa);
    if (pitch_limit > jihad::Scalar{0}) {
      out_integ_rate_pitch_ = clampv(out_integ_rate_pitch_, pitch_limit);
    }
    if (yaw_limit > jihad::Scalar{0}) {
      out_integ_rate_yaw_ = clampv(out_integ_rate_yaw_, yaw_limit);
    }
  } else {
    out_integ_rate_pitch_ = jihad::Scalar{0};
    out_integ_rate_yaw_ = jihad::Scalar{0};
  }
  f.delta_pitch = out_integ_pitch_ + gains.k_att * du_pitch -
                  gains.k_rate * pitch_rate - out_integ_rate_pitch_;
  last_pitch_diagnostics_.rate_feedback_rad_s = pitch_rate;
  last_pitch_diagnostics_.gain_att = gains.k_att;
  last_pitch_diagnostics_.gain_rate = gains.k_rate;
  last_pitch_diagnostics_.gain_int = gains.k_int;
  last_pitch_diagnostics_.outer_integrator_rad = out_integ_pitch_;
  last_pitch_diagnostics_.attitude_term_rad = gains.k_att * du_pitch;
  last_pitch_diagnostics_.rate_term_rad = gains.k_rate * pitch_rate;
  last_pitch_diagnostics_.inner_integrator_term_rad =
      out_integ_rate_pitch_;
  last_pitch_diagnostics_.equation_sum_rad =
      out_integ_pitch_ + last_pitch_diagnostics_.attitude_term_rad -
      last_pitch_diagnostics_.rate_term_rad - out_integ_rate_pitch_;
  last_pitch_diagnostics_.output_pre_rotation_rad = f.delta_pitch;
  last_pitch_diagnostics_.equation_residual_rad =
      f.delta_pitch - last_pitch_diagnostics_.equation_sum_rad;
  f.delta_yaw = out_integ_yaw_ + gains.yaw_att() * du_yaw -
                gains.yaw_rate() * yaw_rate - out_integ_rate_yaw_;
  last_yaw_diagnostics_.rate_feedback_rad_s = yaw_rate;
  last_yaw_diagnostics_.gain_att = gains.yaw_att();
  last_yaw_diagnostics_.gain_rate = gains.yaw_rate();
  last_yaw_diagnostics_.gain_int = gains.yaw_int();
  last_yaw_diagnostics_.outer_integrator_rad = out_integ_yaw_;
  last_yaw_diagnostics_.attitude_term_rad = gains.yaw_att() * du_yaw;
  last_yaw_diagnostics_.rate_term_rad = gains.yaw_rate() * yaw_rate;
  last_yaw_diagnostics_.inner_integrator_term_rad = out_integ_rate_yaw_;
  last_yaw_diagnostics_.equation_sum_rad =
      out_integ_yaw_ + last_yaw_diagnostics_.attitude_term_rad -
      last_yaw_diagnostics_.rate_term_rad - out_integ_rate_yaw_;
  last_yaw_diagnostics_.output_pre_rotation_rad = f.delta_yaw;
  last_yaw_diagnostics_.equation_residual_rad =
      f.delta_yaw - last_yaw_diagnostics_.equation_sum_rad;
  // Roll channel — RATE damping. v4 feeds the roll rate back through K_w_roll
  // (PILOT.CPP:1017 wx_compensate = K_w_roll·Wx_filter; PILOT.CPP:1019
  // delac = −du_compensate1 − wx_compensate). FRG's single k_roll gain IS
  // that q-normalised roll-RATE gain (catalog frg_gain_schedule / frg_params,
  // e.g. 0.064/q̄), so the roll fin OPPOSES the measured body roll rate to
  // stabilise it (negative feedback ⇒ damping). Pure rate feedback is
  // stateless — no integrator. EMPTY gain (k_roll = 0) ⇒ delta_roll = 0 ⇒
  // bit-identical when off (Rule #20). This CONSUMES k_roll, which was
  // authored end-to-end (UI → wire → loader → schedule) yet dropped here —
  // the F111 accepted-dead-data leak this closes.
  f.delta_roll = -gains.k_roll * roll_rate;

  // v4 roll-ANGLE PI loop (PILOT.CPP:898-906) — the WINGS-LEVEL regulator.
  // v4's roll channel is NOT just rate damping: it also closes a PI loop on
  // the roll ANGLE so a banked airframe is driven back to φ = 0 (the
  // `du_compensate1 = out_integ_roll + K_p·du_roll` term, subtracted from the
  // fin at line 906). The commanded roll is 0 (wings level), so the error IS
  // the measured bank angle φ, extracted from the body→NED quaternion via the
  // shared Euler helper (Rule #23). INACTIVE by default (both PI gains 0) ⇒
  // this whole block is skipped and the roll channel is rate-only, exactly as
  // before (bit-identical, Rule #20). When the operator opts in, the fin gains
  // a proportional-plus-integral restoring term.
  const bool roll_angle_loop_active =
      roll_loop_.active() || gains.scheduled_roll_loop;
  if (roll_angle_loop_active) {
    const jihad::Scalar phi = control_bank_rad;
    const jihad::Scalar k_roll_i = gains.scheduled_roll_loop
                                       ? gains.k_roll_int
                                       : roll_loop_.k_i(q_dynamic_pa);
    const jihad::Scalar k_roll_p = gains.scheduled_roll_loop
                                       ? gains.k_roll_att
                                       : roll_loop_.k_p(q_dynamic_pa);
    // (v4 l.900) integrate the RAW angle error BEFORE the Roll_sat clamp,
    // exactly as v4 accumulates du_roll before line 901. dt_s = 0 on the
    // first tick (caller-owned state, Rule #20).
    out_integ_roll_ += k_roll_i * phi * dt_s;
    // (v4 l.902-903) integrator anti-windup so a persistent bank cannot wind
    // the integral past the airframe's authority. ≤ 0 ⇒ un-clamped.
    const jihad::Scalar integ_lim = roll_loop_.integ_limit(q_dynamic_pa);
    if (integ_lim > jihad::Scalar{0}) {
      out_integ_roll_ = clampv(out_integ_roll_, integ_lim);
    }
    // (v4 l.901) clamp the ANGLE error to ±Roll_sat for the PROPORTIONAL
    // term — the SEMANTIC CORRECTION (Rule #15): v4 clamps the roll ANGLE,
    // not the fin. ≤ 0 ⇒ no angle clamp.
    jihad::Scalar phi_p = phi;
    const jihad::Scalar asat = roll_loop_.angle_sat(q_dynamic_pa);
    if (asat > jihad::Scalar{0})
      phi_p = clampv(phi_p, asat);
    // (v4 l.905-906) fin += −(Ki·∫φ + Kp·φ_clamped). Negative feedback ⇒
    // the roll fin OPPOSES the bank and restores wings-level (φ → 0). Adds
    // to the rate-damping term already in delta_roll (v4 sums both).
    f.delta_roll += -(out_integ_roll_ + k_roll_p * phi_p);
  }
  // v4 roll saturation (Roll_sat, PILOT.CPP:797) as a legacy FIN clamp. This
  // is RETAINED only for the rate-only path (roll loop INACTIVE) as a coarse
  // output limiter, bit-identical to the pre-loop behaviour (Rule #20). When
  // the roll loop is ACTIVE, the v4-faithful Roll_sat is applied to the ANGLE
  // error inside the loop above, so we do NOT double-clamp the fin here.
  if (!roll_angle_loop_active) {
    const jihad::Scalar roll_lim = saturation_.roll_limit(q_dynamic_pa);
    if (roll_lim > jihad::Scalar{0}) {
      f.delta_roll = clampv(f.delta_roll, roll_lim);
    }
  }

  // v4 departure protection (PILOT.CPP:1035): when the (filtered) roll rate
  // AND the roll fin command both exceed their trips, the airframe has
  // departed — zero the integrators and command NEUTRAL fins so a tumbling
  // body does not keep driving the actuators. Both thresholds must be > 0 to
  // arm ⇒ OFF by default (bit-identical, Rule #20). The Ballistic phase is
  // auto-excluded (it commands no roll fin ⇒ |δ_roll| below the trip),
  // matching v4's explicit `s_s != 4`. Uses the same roll_rate the loop fed
  // back (post rate-filter), exactly as v4 tests |Wx_filter|.
  if (departure_roll_rate_ > jihad::Scalar{0} &&
      departure_roll_fin_ > jihad::Scalar{0} &&
      std::fabs(roll_rate) > departure_roll_rate_ &&
      std::fabs(f.delta_roll) > departure_roll_fin_) {
    out_integ_pitch_ = jihad::Scalar{0};
    out_integ_yaw_ = jihad::Scalar{0};
    out_integ_rate_pitch_ = jihad::Scalar{0};
    out_integ_rate_yaw_ = jihad::Scalar{0};
    f.delta_pitch = jihad::Scalar{0};
    f.delta_yaw = jihad::Scalar{0};
    f.delta_roll = jihad::Scalar{0};
    last_pitch_diagnostics_.output_pre_rotation_rad = f.delta_pitch;
    last_pitch_diagnostics_.equation_residual_rad =
        f.delta_pitch - last_pitch_diagnostics_.equation_sum_rad;
    last_yaw_diagnostics_.output_pre_rotation_rad = f.delta_yaw;
    last_yaw_diagnostics_.equation_residual_rad =
        f.delta_yaw - last_yaw_diagnostics_.equation_sum_rad;
  }
  return f;
}

void FrgThreeLoop::set_launch_frame_latitude(jihad::Scalar latitude_rad) {
  constexpr jihad::Scalar kHalfPi =
      jihad::Scalar{1.57079632679489661923};
  JIHAD_ASSERT(std::isfinite(latitude_rad));
  JIHAD_ASSERT(latitude_rad >= -kHalfPi);
  JIHAD_ASSERT(latitude_rad <= kHalfPi);
  launch_frame_latitude_rad_ = latitude_rad;
  launch_frame_earth_rate_ned_rad_s_ = jihad::gnc::StoredVec3(
      jihad::math::earth_rotation_rate_ned(latitude_rad));
  launch_frame_earth_rate_initialized_ = true;
}

void FrgThreeLoop::reset_integrators() noexcept {
  // v4 out_integ_pitch/yaw/roll resets (launch/separation/coast). Keeps the
  // rate-filter memory (v4's resets zero the integrators, not Wx/Wy/Wz_filter).
  // v4 zeros out_integ_roll in the sepflg one-shot too (PILOT.CPP:895).
  out_integ_pitch_ = jihad::Scalar{0};
  out_integ_yaw_ = jihad::Scalar{0};
  out_integ_roll_ = jihad::Scalar{0};
  out_integ_rate_pitch_ = jihad::Scalar{0};
  out_integ_rate_yaw_ = jihad::Scalar{0};
}

void FrgThreeLoop::reset() noexcept {
  out_integ_pitch_ = jihad::Scalar{0};
  out_integ_yaw_ = jihad::Scalar{0};
  out_integ_roll_ = jihad::Scalar{0};
  out_integ_rate_pitch_ = jihad::Scalar{0};
  out_integ_rate_yaw_ = jihad::Scalar{0};
  wx_filt_ = jihad::Scalar{0};
  wy_filt_ = jihad::Scalar{0};
  wz_filt_ = jihad::Scalar{0};
  filt_init_ = false;
  launch_frame_earth_rate_ned_rad_s_.setZero();
  launch_frame_earth_rate_initialized_ = false;
  last_control_bank_angle_rad_ = jihad::Scalar{0};
  last_pitch_diagnostics_ = FrgPitchControlDiagnostics{};
  last_yaw_diagnostics_ = FrgYawControlDiagnostics{};
}

} // namespace jihad::gnc_fused
