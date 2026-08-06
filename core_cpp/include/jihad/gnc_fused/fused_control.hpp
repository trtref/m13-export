/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_control.hpp — FRG independent three-loop autopilot.
//
// FRG's OWN control law — an INDEPENDENT clone of v4 PILOT (PILOT.CPP:762).
// This does NOT reuse the primary system's ThreeLoopAutopilot: v4's PILOT
// outputs FIN deflections directly (delec0/delrc0), while the primary
// ThreeLoopAutopilot outputs a body MOMENT (→ allocator), has different tuning
// conventions, and carries the Rule #104 ballistic→PN handoff instability. The
// two are DIFFERENT controllers; reusing the primary one would neither match v4
// nor preserve the reserve core's independence.
//
// Structure (v4 PILOT, PILOT.CPP:982-983):
//   out_integ += k_int · du · dt                          (integral, outer)
//   delec0    = out_integ + k_att · du − k_rate · ω_body  (PI − rate feedback)
//   delac0    = − k_roll · ω_roll                         (roll-rate damping)
// where `du` is the guidance command error and ω_body the measured body rate.
// The roll channel is v4's K_w_roll rate feedback (PILOT.CPP:1017-1019): the
// single k_roll gain is a q-normalised roll-RATE gain, so the roll fin opposes
// the measured body roll rate. Pure rate feedback ⇒ no roll integrator.
// Outputs VIRTUAL fin deflections (pitch/yaw/roll); the caller applies the
// signed Cmd/Cnd-derived control direction and inverse_mixes to 4 physical fins.
//
// EMPTY gains (all k* = 0) ⇒ zero output ⇒ neutral fins. The integrator
// state is caller-owned (Rule #20 determinism).
//
// See PLANS/FUSED_RESERVE_GNC/00_FUSED_RESERVE_GNC_PLAN.md §5.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/body_axis_convention.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/gnc_fused/fused_gain_schedule.hpp"
#include "jihad/gnc_fused/fused_guidance.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <optional>

namespace jihad::gnc_fused {

enum class FrgRateFilterKind : std::uint8_t {
  Ema = 0,
  Passthrough = 1,
  LeadSecondOrder = 2,
};

enum class FrgRateFilterInitialState : std::uint8_t {
  // Generic modern default: avoid a start-up transient.
  FirstSample = 0,
  // Raj: the launch gate returns before filtering, leaving its global
  // Wx/Wy/Wz_filter memories at zero for the first active tick.
  ZeroState = 1,
};

// ---------------------------------------------------------------------------
// FrgRateFilterConfig — first-order EMA (low-pass) on the measured body rates
// BEFORE the three-loop rate-feedback term, cloning v4's Wx/Wy/Wz_filter
// (PILOT.CPP:805-807). Each alpha is the EMA weight on the fresh sample:
//   filtered = a·raw + (1 − a)·prev
// a = 1 ⇒ PASSTHROUGH (no filtering) ⇒ bit-identical to raw rate feedback
// (default, Rule #20). a ∈ (0,1) ⇒ smoothing (smaller a = heavier low-pass).
// Invalid/degenerate (NaN, ≤0, ≥1) ⇒ treated as passthrough (fail-safe,
// Rule #12) so a mis-authored value never freezes or blows up the loop.
//
// A standalone config remains a single filter for backward compatibility.
// FrgCausalControlProfile schedules one config per phase and can select the
// 2nd-order terminal lead network (PILOT.CPP:822-826), so the qualified profile
// does not inherit the former single-EMA limitation.
// ---------------------------------------------------------------------------
struct FrgRateFilterConfig {
  jihad::Scalar alpha_roll = 1;  // v4 Wx_filter weight (roll rate)
  jihad::Scalar alpha_pitch = 1; // v4 Wy_filter weight (pitch rate)
  jihad::Scalar alpha_yaw = 1;   // v4 Wz_filter weight (yaw rate)
  FrgRateFilterKind kind = FrgRateFilterKind::Ema;
  // y[k] = output_prev*x_state[k-1] + output_raw*x[k]
  // x_state[k] = state_feedback*x_state[k-1] + x[k]
  jihad::Scalar lead_state_feedback = 0;
  jihad::Scalar lead_output_prev = 0;
  jihad::Scalar lead_output_raw = 1;
  FrgRateFilterInitialState initial_state =
      FrgRateFilterInitialState::FirstSample;

  // Effective (clamped) weight: only a finite value strictly in (0,1) filters;
  // everything else is passthrough (1).
  static jihad::Scalar eff(jihad::Scalar a) noexcept {
    return (std::isfinite(a) && a > jihad::Scalar{0} && a < jihad::Scalar{1})
               ? a
               : jihad::Scalar{1};
  }
  // Active iff any axis actually smooths (eff < 1). ALL passthrough ⇒ the
  // control law skips the filter block entirely (bit-identical, Rule #20).
  bool active() const noexcept {
    if (kind == FrgRateFilterKind::Passthrough)
      return false;
    if (kind == FrgRateFilterKind::LeadSecondOrder)
      return true;
    return eff(alpha_roll) < jihad::Scalar{1} ||
           eff(alpha_pitch) < jihad::Scalar{1} ||
           eff(alpha_yaw) < jihad::Scalar{1};
  }
};

struct FrgControlFrameConfig {
  enum class AngularRateReference : std::uint8_t {
    // Modern state contract: body angular velocity relative to the
    // launch-fixed local frame in which the body quaternion is expressed.
    LaunchFixedLocal = 0,
    // Raj source contract: Wb is body angular velocity relative to inertial
    // space. The controller reconstructs it from the accepted navigation
    // state by adding the launch-frame Earth rate projected into body axes.
    BodyRelativeInertial = 1,
  };

  enum class PitchRateFeedbackMode : std::uint8_t {
    BodyRate = 0,
    AlphaDotGravityCompensated = 1,
  };

  enum class RollAttitudeReference : std::uint8_t {
    // Generic modern state contract: bank is read directly from the
    // body->launch-fixed-local navigation quaternion.
    LaunchFixedLocal = 0,
    // Source-deck contract: bank is measured against the inertial launch
    // basis. Reconstruct it by advancing the launch-fixed basis with the
    // accepted launch-frame Earth rate and navigation elapsed time.
    LaunchInertial = 1,
  };

  // Physical axes are canonical by default. A legacy storage interpretation
  // is a typed, explicit opt-in for replay only; it is never inferred.
  jihad::gnc::TransverseRateAxisConvention rate_axis_convention =
      jihad::gnc::TransverseRateAxisConvention::CanonicalBodyYPitchBodyZYaw;
  // Convention of the guidance-law yaw command before it enters the
  // canonical modern control path. This belongs to the frame contract, not
  // to the accelerometer filter: it remains meaningful even when feedback
  // is disabled.
  jihad::gnc::YawCommandAxisConvention yaw_command_axis_convention =
      jihad::gnc::YawCommandAxisConvention::CanonicalFrdPositiveYawRight;
  AngularRateReference angular_rate_reference =
      AngularRateReference::LaunchFixedLocal;
  RollAttitudeReference roll_attitude_reference =
      RollAttitudeReference::LaunchFixedLocal;
  // v4 s_s 3/5 feeds back alpha_dot = pitch_rate +
  // |g|*cos(body_pitch)/max(|V|, 2 m/s), not raw pitch rate. BodyRate keeps
  // the generic/legacy FRG behavior bit-identical unless explicitly authored.
  PitchRateFeedbackMode pitch_rate_feedback = PitchRateFeedbackMode::BodyRate;
  bool rotate_rates_by_bank = false;
  bool rotate_output_by_bank = false;
};

struct FrgInnerRateIntegratorConfig {
  bool enabled = false;
  // v4 gates the two inner-rate integrators with DIFFERENT, independent
  // conditions, so a single `enabled` cannot reproduce it:
  //   yaw   (PILOT.CPP:929-945): `pik_q==1 && s_s<3` OR `s_s==6`, else forced 0
  //   pitch (PILOT.CPP:965-988): Boost-1 only after `pik_q`, Boost-2 always.
  // The causal-profile resolver applies the Boost-1 peak latch before this
  // page reaches FrgThreeLoop. These flags retain per-axis phase ownership.
  // Both default true so an existing single-flag configuration is unchanged.
  bool pitch_enabled = true;
  bool yaw_enabled = true;
  jihad::Scalar pitch_limit_bias_rad = 0;
  jihad::Scalar pitch_limit_slope_rad_per_pa = 0;
  jihad::Scalar yaw_limit_bias_rad = 0;
  jihad::Scalar yaw_limit_slope_rad_per_pa = 0;

  jihad::Scalar pitch_limit(jihad::Scalar q_pa) const noexcept {
    return std::max(jihad::Scalar{0}, pitch_limit_bias_rad +
                                          pitch_limit_slope_rad_per_pa *
                                              std::max(q_pa, jihad::Scalar{0}));
  }
  jihad::Scalar yaw_limit(jihad::Scalar q_pa) const noexcept {
    return std::max(jihad::Scalar{0},
                    yaw_limit_bias_rad + yaw_limit_slope_rad_per_pa *
                                             std::max(q_pa, jihad::Scalar{0}));
  }
};

// ---------------------------------------------------------------------------
// FrgRollLoopConfig — the v4 roll-ANGLE PI loop (PILOT.CPP:898-906), the
// wings-level attitude regulator missing from FRG's rate-only roll channel.
// v4's roll channel is:
//   du_roll = phim;                              // roll ANGLE error (cmd = 0)
//   out_integ_roll += K_i · du_roll · Ts;        // integrate RAW angle (l.900)
//   du_roll = limit(du_roll, ±Roll_sat);         // clamp ANGLE error (l.901)
//   out_integ_roll = limit(±0.01 lowq / ±0.02);  // anti-windup (l.902-903)
//   du_compensate1 = out_integ_roll + K_p · du_roll;          // PI (l.905)
//   delac = −du_compensate1 − K_w_roll·Wx_filter;            // fin (l.906)
// FRG already carries the LAST term (−k_roll·ω_roll, rate damping). This config
// adds the PI-on-angle so a banked airframe is driven back to wings-level
// (φ → 0), not just rate-damped (which leaves any static bank in place).
//
// Gains are authored Q-INVARIANT (k = K · q_design), exactly like the three-
// loop schedule, so the loop divides by max(q̄, q_floor) to recover physical
// authority ∝ q̄ (v4 K = base/q, PILOT.CPP:658). BOTH k_p_qinv AND k_i_qinv = 0
// ⇒ loop INACTIVE ⇒ the roll channel is rate-only, bit-identical to the current
// behaviour (Rule #20).
//
// SEMANTIC CORRECTION (Rule #15): v4's Roll_sat clamps the roll ANGLE ERROR
// (line 901, feeding only the proportional term), NOT the fin. FRG previously
// mis-applied its per-phase roll_sat as a FIN clamp. When this loop is ACTIVE,
// the v4-faithful angle-error clamp lives HERE (angle_sat) and the legacy fin
// clamp is bypassed (no double-clamp); when INACTIVE, the legacy fin clamp is
// retained unchanged (bit-identical).
//
// A standalone config remains one q-normalised pair for backward compatibility.
// FrgCausalControlProfile supplies a distinct config per phase and may replace
// K_p/K_i with pressure-regime rational gains. The Roll_sat slope is authored
// against the plant's real q̄ in Pa (Rule #108 air-data chokepoint).
// ---------------------------------------------------------------------------
struct FrgRollLoopConfig {
  // v4 K_p_integ_roll / K_i_integ_roll, authored Q-INVARIANT (÷ q̄ at runtime).
  jihad::Scalar k_p_qinv = 0; // roll-angle proportional (base K_p · q_design)
  jihad::Scalar k_i_qinv = 0; // roll-angle integral (base K_i · q_design)
  jihad::Scalar q_floor_pa = 1; // q̄ floor for the ÷ q̄ (avoid /0; v4 low-speed)
  // v4 Roll_sat ANGLE-error clamp (PILOT.CPP:798-799), authored in real Pa:
  //   q̄ < knee ⇒ bias + slope·q̄ ; q̄ ≥ knee ⇒ cap.
  jihad::Scalar angle_sat_bias_rad = 0;         // v4 3·0.1396 = 0.4188
  jihad::Scalar angle_sat_slope_rad_per_pa = 0; // v4 3·0.03499·1e-4 = 1.0497e-5
  jihad::Scalar angle_sat_knee_qbar_pa =
      0; // v4 q<15 ⇒ 150000 Pa; ≤0 ⇒ no cap-hold
  jihad::Scalar angle_sat_cap_rad = 0; // v4 3·0.6632 = 1.9896
  // v4 integrator anti-windup (PILOT.CPP:902-903): ±0.02 normal, ±0.01 low-q̄.
  jihad::Scalar integ_limit_rad = 0;      // ≤0 ⇒ no anti-windup clamp
  jihad::Scalar integ_limit_lowq_rad = 0; // optional tighter low-q̄ limit
  jihad::Scalar integ_lowq_qbar_pa = 0; // q̄ below which the tight limit applies

  // Active iff either PI gain is set. Both 0 ⇒ rate-only roll (Rule #20).
  bool active() const noexcept {
    return k_p_qinv > jihad::Scalar{0} || k_i_qinv > jihad::Scalar{0};
  }
  // q̄ clamped finite non-negative (Rule #12 NaN/Inf-safe).
  static jihad::Scalar safe_q(jihad::Scalar q_pa) noexcept {
    return (std::isfinite(q_pa) && q_pa > jihad::Scalar{0}) ? q_pa
                                                            : jihad::Scalar{0};
  }
  // Physical PI gains at this q̄ (v4 K = base/q, clamped to q_floor).
  jihad::Scalar k_p(jihad::Scalar q_pa) const noexcept {
    const jihad::Scalar qf =
        (q_floor_pa > jihad::Scalar{0}) ? q_floor_pa : jihad::Scalar{1};
    const jihad::Scalar q = safe_q(q_pa);
    return k_p_qinv / ((q > qf) ? q : qf);
  }
  jihad::Scalar k_i(jihad::Scalar q_pa) const noexcept {
    const jihad::Scalar qf =
        (q_floor_pa > jihad::Scalar{0}) ? q_floor_pa : jihad::Scalar{1};
    const jihad::Scalar q = safe_q(q_pa);
    return k_i_qinv / ((q > qf) ? q : qf);
  }
  // v4 Roll_sat angle-error clamp at this q̄ (≤ 0 ⇒ no clamp). Below the knee:
  // linear ramp; at/above: hold the cap (v4 PILOT.CPP:798-799).
  jihad::Scalar angle_sat(jihad::Scalar q_pa) const noexcept {
    if (angle_sat_bias_rad <= jihad::Scalar{0} &&
        angle_sat_slope_rad_per_pa <= jihad::Scalar{0} &&
        angle_sat_cap_rad <= jihad::Scalar{0}) {
      return jihad::Scalar{0}; // no clamp authored
    }
    const jihad::Scalar q = safe_q(q_pa);
    if (angle_sat_knee_qbar_pa > jihad::Scalar{0} &&
        q >= angle_sat_knee_qbar_pa) {
      return angle_sat_cap_rad;
    }
    jihad::Scalar lim = angle_sat_bias_rad + angle_sat_slope_rad_per_pa * q;
    if (angle_sat_cap_rad > jihad::Scalar{0} && lim > angle_sat_cap_rad) {
      lim = angle_sat_cap_rad;
    }
    return lim;
  }
  // v4 integrator anti-windup limit at this q̄ (≤ 0 ⇒ no clamp). The tighter
  // low-q̄ limit applies below integ_lowq_qbar_pa (v4 gates this on Boost1;
  // this port uses a q̄-only gate — declared simplification).
  jihad::Scalar integ_limit(jihad::Scalar q_pa) const noexcept {
    if (integ_limit_lowq_rad > jihad::Scalar{0} &&
        integ_lowq_qbar_pa > jihad::Scalar{0} &&
        safe_q(q_pa) < integ_lowq_qbar_pa) {
      return integ_limit_lowq_rad;
    }
    return integ_limit_rad;
  }
};

// ---------------------------------------------------------------------------
// FrgIntegratorReset — per-phase outer-integrator reset behaviour, cloning v4's
// per-s_s integrator handling in AutoPilot (PILOT.CPP:884/1000):
//   * Free     → integrate normally (v4 boost s_s 1/2, terminal s_s 6).
//   * HoldZero → zero out_integ_pitch/yaw at the START of every tick in this
//                phase (v4 coast s_s 3/5: `out_integ_pitch = 0; out_integ_wz =
//                0;` before the single-step integrate ⇒ the integral is
//                effectively disabled while coasting). The one-shot separation
//                reset is driven by the FusedGnc on the boost→post-boost
//                transition (v4 oi_flg), NOT by this mode.
// ---------------------------------------------------------------------------
enum class FrgIntegratorReset : std::uint8_t {
  Free = 0,     // integrate normally
  HoldZero = 1, // zero integrators every tick (v4 coast)
};

// ---------------------------------------------------------------------------
// FrgSaturationConfig — ONE PHASE's command/roll saturation + integrator anti-
// windup + integrator-reset mode, cloning v4 PILOT's PER-s_s clamps
// (PILOT.CPP:985-1010). CONTROL-loop HYGIENE, not guidance. This is a single
// page of the six-page FrgSaturationSchedule; the FusedGnc resolves the page
// for the live phase and installs it each tick.
//
//   Pitch command clamp : |du_pitch| ≤ cmd_pitch_bias + cmd_pitch_slope·q̄
//                         (v4 boost mult·Teta_sat, coast ±5° fixed, terminal
//                         du_pitch_limit). ≤ 0 ⇒ no pitch clamp.
//   Yaw command clamp   : |du_yaw| ≤ cmd_yaw_bias + cmd_yaw_slope·q̄
//                         (v4 boost Psi_sat, coast ±5°, terminal 2·q̄). ≤ 0 ⇒
//                         off.
//   Low-q̄ boost refine  : below cmd_lowq_qbar_pa (v4 q<10 ⇒ q̄≈1e5 Pa), the
//   pitch
//                         clamp is multiplied by cmd_lowq_pitch_mult (v4 0.1)
//                         and the pitch anti-windup uses integ_pitch_lowq_limit
//                         (v4 0.05). threshold ≤ 0 ⇒ no low-q regime.
//   Roll saturation     : |δ_roll| ≤ roll_sat_bias + roll_sat_slope·q̄, capped
//                         at roll_sat_cap (v4 Roll_sat). ≤ 0 ⇒ off.
//   Anti-windup         : |out_integ_{pitch,yaw}| ≤ integ_{pitch,yaw}_limit
//                         (v4 per-phase: pitch 0.15/0.14/0.35, yaw 0.0835). ≤0
//                         ⇒ off.
//   Integrator reset    : Free (integrate) or HoldZero (coast zeroing).
//
// A limit ≤ 0 DISABLES that clamp. An empty (all-zero, Free) page ⇒ INACTIVE ⇒
// bit-identical to the un-clamped loop (Rule #20).
//
// HONESTY (Rule #34/#36/#108): v4's q is a NON-ISA scaled dynamic pressure
// (q_v4 ≈ q̄_Pa·1e-4, PILOT.CPP:159 DynPress). The slope coefficients here are
// authored against the PLANT's real q̄ in Pa (the Rule #108 air-data
// chokepoint), so the raj catalog seeds the ISA-converted v4 values — the clamp
// is NOT bit-exact v4 at altitude (v4's density model differs from ISA). Rule
// #108 MANDATES reading the plant's true q̄, so bit-exact-v4-at-altitude is
// INTENTIONALLY NOT a goal; the residual divergence is a measured, declared
// difference (APPROXIMATION_REGISTRY::frg-saturation-qbar-v4-vs-isa, Rule
// #109).
// ---------------------------------------------------------------------------
struct FrgSaturationConfig {
  // Pitch command clamp (v4 mult·Teta_sat / ±5° / du_pitch_limit).
  jihad::Scalar cmd_pitch_bias_rad = 0;
  jihad::Scalar cmd_pitch_slope_rad_per_pa = 0;
  // Yaw command clamp (v4 Psi_sat / ±5° / 2·q̄).
  jihad::Scalar cmd_yaw_bias_rad = 0;
  jihad::Scalar cmd_yaw_slope_rad_per_pa = 0;
  // Low-q̄ boost refinement (v4 q<10 && !pik_q ⇒ 0.1·Teta_sat + integ 0.05).
  jihad::Scalar cmd_lowq_qbar_pa = 0;    // threshold; ≤0 ⇒ no low-q regime
  jihad::Scalar cmd_lowq_pitch_mult = 1; // v4 0.1 (pitch clamp shrink)
  jihad::Scalar integ_pitch_lowq_limit =
      0; // v4 0.05; ≤0 ⇒ use integ_pitch_limit
  // Roll saturation (v4 Roll_sat), capped.
  jihad::Scalar roll_sat_bias_rad = 0;
  jihad::Scalar roll_sat_slope_rad_per_pa = 0;
  jihad::Scalar roll_sat_cap_rad = 0; // ≤0 ⇒ uncapped
  // Integrator anti-windup (v4 out_integ limits).
  jihad::Scalar integ_pitch_limit = 0; // ≤0 ⇒ no clamp
  jihad::Scalar integ_yaw_limit = 0;   // ≤0 ⇒ no clamp
  // Optional source-exact yaw limit: numerator / (k_int_yaw + bias).
  // When numerator <= 0 the fixed integ_yaw_limit above remains authoritative.
  jihad::Scalar integ_yaw_gain_reciprocal_numerator = 0;
  jihad::Scalar integ_yaw_gain_reciprocal_bias = 0;
  // Per-phase outer-integrator reset behaviour (v4 coast HoldZero).
  FrgIntegratorReset integ_reset = FrgIntegratorReset::Free;

  // Active iff any clamp is set OR the phase holds its integrators at zero.
  bool active() const noexcept {
    return cmd_pitch_bias_rad > jihad::Scalar{0} ||
           cmd_pitch_slope_rad_per_pa > jihad::Scalar{0} ||
           cmd_yaw_bias_rad > jihad::Scalar{0} ||
           cmd_yaw_slope_rad_per_pa > jihad::Scalar{0} ||
           roll_sat_bias_rad > jihad::Scalar{0} ||
           roll_sat_slope_rad_per_pa > jihad::Scalar{0} ||
           integ_pitch_limit > jihad::Scalar{0} ||
           integ_yaw_limit > jihad::Scalar{0} ||
           integ_yaw_gain_reciprocal_numerator > jihad::Scalar{0} ||
           integ_reset == FrgIntegratorReset::HoldZero;
  }
  // True when the live q̄ is inside the (optional) low-q̄ boost regime.
  bool in_lowq(jihad::Scalar q_pa) const noexcept {
    return cmd_lowq_qbar_pa > jihad::Scalar{0} && std::isfinite(q_pa) &&
           q_pa < cmd_lowq_qbar_pa;
  }
  // q̄ clamped to a finite non-negative value (Rule #12 NaN/Inf-safe).
  static jihad::Scalar safe_q(jihad::Scalar q_pa) noexcept {
    return (std::isfinite(q_pa) && q_pa > jihad::Scalar{0}) ? q_pa
                                                            : jihad::Scalar{0};
  }
  // Pitch command clamp at this q̄ (≤ 0 ⇒ no pitch clamp). In the low-q̄ boost
  // regime the linear clamp is shrunk by cmd_lowq_pitch_mult (v4 0.1·Teta_sat).
  jihad::Scalar pitch_limit(jihad::Scalar q_pa) const noexcept {
    const jihad::Scalar q = safe_q(q_pa);
    jihad::Scalar lim = cmd_pitch_bias_rad + cmd_pitch_slope_rad_per_pa * q;
    if (in_lowq(q_pa))
      lim *= cmd_lowq_pitch_mult;
    return lim;
  }
  // Yaw command clamp at this q̄ (≤ 0 ⇒ no yaw clamp).
  jihad::Scalar yaw_limit(jihad::Scalar q_pa) const noexcept {
    const jihad::Scalar q = safe_q(q_pa);
    return cmd_yaw_bias_rad + cmd_yaw_slope_rad_per_pa * q;
  }
  // Pitch integrator anti-windup limit at this q̄ (low-q̄ regime uses the
  // tighter integ_pitch_lowq_limit when set; ≤ 0 ⇒ no clamp).
  jihad::Scalar pitch_integ_limit(jihad::Scalar q_pa) const noexcept {
    if (in_lowq(q_pa) && integ_pitch_lowq_limit > jihad::Scalar{0}) {
      return integ_pitch_lowq_limit;
    }
    return integ_pitch_limit;
  }
  // Yaw anti-windup limit evaluated against the active scheduled integral
  // gain. M397 PILOT.CPP uses 0.3/(K_i_integ_acc + 0.0001) every tick.
  jihad::Scalar yaw_integ_limit(jihad::Scalar k_int_yaw) const noexcept {
    if (integ_yaw_gain_reciprocal_numerator > jihad::Scalar{0} &&
        std::isfinite(k_int_yaw)) {
      const jihad::Scalar denominator =
          k_int_yaw + integ_yaw_gain_reciprocal_bias;
      if (denominator > jihad::Scalar{0} && std::isfinite(denominator)) {
        return integ_yaw_gain_reciprocal_numerator / denominator;
      }
    }
    return integ_yaw_limit;
  }
  // Roll clamp at this q̄ (≤ 0 ⇒ no roll clamp), capped at roll_sat_cap_rad.
  jihad::Scalar roll_limit(jihad::Scalar q_pa) const noexcept {
    const jihad::Scalar q = safe_q(q_pa);
    jihad::Scalar lim = roll_sat_bias_rad + roll_sat_slope_rad_per_pa * q;
    if (roll_sat_cap_rad > jihad::Scalar{0} && lim > roll_sat_cap_rad) {
      lim = roll_sat_cap_rad;
    }
    return lim;
  }
};

// ---------------------------------------------------------------------------
// FrgSaturationSchedule — the six-page saturation notebook, one FrgSaturation
// config per SixPhase, mirroring FrgGainSchedule (Rule #23). Index by SixPhase
// (1..6); index 0 is unused padding. An all-default schedule is INACTIVE ⇒ the
// loop is un-clamped and never held/reset (bit-identical, Rule #20).
// ---------------------------------------------------------------------------
class FrgSaturationSchedule {
public:
  FrgSaturationConfig &page(SixPhase p) noexcept {
    return pages_[static_cast<std::size_t>(p)];
  }
  const FrgSaturationConfig &page(SixPhase p) const noexcept {
    return pages_[static_cast<std::size_t>(p)];
  }
  // Active iff ANY phase page is active (any clamp or a HoldZero phase).
  bool active() const noexcept {
    for (const auto &pg : pages_) {
      if (pg.active())
        return true;
    }
    return false;
  }

private:
  std::array<FrgSaturationConfig, 7> pages_{}; // [1..6] used, [0] unused
};

// ---------------------------------------------------------------------------
// FrgFinDeflections — virtual (pitch/yaw/roll) fin deflections (rad), v4's
// delec0/delrc0 before the roll rotation + inverse_mix.
// ---------------------------------------------------------------------------
struct FrgFinDeflections {
  jihad::Scalar delta_pitch = 0; // delec0
  jihad::Scalar delta_yaw = 0;   // delrc0
  jihad::Scalar delta_roll = 0;  // delac0 (v4 aileron; roll-rate damping)
};

// Equation-level observability for source-to-source causal comparison.  These
// are measurements of the values already consumed by FrgThreeLoop; they do
// not feed the law and therefore cannot change control behaviour.
struct FrgPitchControlDiagnostics {
  jihad::Scalar guidance_raw_rad = 0;
  jihad::Scalar command_applied_rad = 0;
  jihad::Scalar integrand_applied_rad = 0;
  jihad::Scalar rate_filter_body_z_rad_s = 0;
  jihad::Scalar rate_feedback_rad_s = 0;
  jihad::Scalar gain_att = 0;
  jihad::Scalar gain_rate = 0;
  jihad::Scalar gain_int = 0;
  jihad::Scalar outer_integrator_rad = 0;
  jihad::Scalar attitude_term_rad = 0;
  jihad::Scalar rate_term_rad = 0;
  jihad::Scalar inner_integrator_term_rad = 0;
  jihad::Scalar output_pre_rotation_rad = 0;
  jihad::Scalar equation_sum_rad = 0;
  jihad::Scalar equation_residual_rad = 0;
  jihad::Scalar command_limit_rad = 0;
};

// Yaw counterpart of FrgPitchControlDiagnostics.  Keep the axis-specific
// names at the wire boundary: Raj's source equation uses Wy/wyr for yaw while
// the canonical modern body convention uses body-Z.  Capturing both the
// filtered source channel and the post-frame rate prevents either convention
// from being inferred from an array index during causal comparison.
struct FrgYawControlDiagnostics {
  jihad::Scalar guidance_raw_rad = 0;
  jihad::Scalar command_applied_rad = 0;
  jihad::Scalar integrand_applied_rad = 0;
  jihad::Scalar rate_filter_body_y_rad_s = 0;
  jihad::Scalar rate_feedback_rad_s = 0;
  jihad::Scalar gain_att = 0;
  jihad::Scalar gain_rate = 0;
  jihad::Scalar gain_int = 0;
  jihad::Scalar outer_integrator_rad = 0;
  jihad::Scalar attitude_term_rad = 0;
  jihad::Scalar rate_term_rad = 0;
  jihad::Scalar inner_integrator_term_rad = 0;
  jihad::Scalar output_pre_rotation_rad = 0;
  jihad::Scalar equation_sum_rad = 0;
  jihad::Scalar equation_residual_rad = 0;
  jihad::Scalar command_limit_rad = 0;
};

// ---------------------------------------------------------------------------
// FrgThreeLoop — the v4 PILOT three-loop, cloned. Owns its integrator state.
// ---------------------------------------------------------------------------
class FrgThreeLoop {
public:
  // Compute virtual fin deflections from the guidance command + measured body
  // rates + the resolved (q-normalised) gains. `dt_s` advances the integral;
  // `q_dynamic_pa` is the PLANT's real dynamic pressure (Rule #108 chokepoint)
  // for the v4 command/roll saturation schedule (0 or inactive config ⇒ no
  // clamp). EMPTY gains ⇒ {0,0,0}.
  FrgFinDeflections compute(const FrgGuidanceCmd &cmd,
                            const jihad::gnc::NavState &nav,
                            const FrgThreeLoopGains &gains, jihad::Scalar dt_s,
                            jihad::Scalar q_dynamic_pa = 0) noexcept;

  // Resolve the bank angle under the installed typed frame contract. All FRG
  // bank consumers (rate rotation, roll PI, acceleration feedback and output
  // rotation) must use this one value so the controller cannot mix an
  // inertial rate with a launch-fixed attitude.
  [[nodiscard]] jihad::Scalar
  control_bank_angle_rad(const jihad::gnc::NavState &nav) noexcept;
  [[nodiscard]] jihad::Scalar last_control_bank_angle_rad() const noexcept {
    return last_control_bank_angle_rad_;
  }

  // Reconstruct Raj's body->launch-inertial attitude from the accepted
  // navigation quaternion.  This is not a catalog knob: Raj's boost Guidance()
  // measured tetam/psim from mi2b in the inertial launch basis, while modern
  // NavState::quat is body->launch-fixed-local.  FRG source-compatible boost
  // guidance consumes this attitude; the plant and navigation state remain
  // unchanged.
  [[nodiscard]] jihad::Vector4
  launch_inertial_attitude_quaternion(
      const jihad::gnc::NavState &nav) noexcept;

  // Reset the integrators (mission start / phase reset).
  void reset() noexcept;

  // Zero ONLY the outer integrators (v4 out_integ_pitch/yaw resets at
  // launch/separation/coast, PILOT.CPP:775/884/1000) — keeps the rate-filter
  // memory. Called by the FusedGnc on a phase transition when the saturation
  // config enables phase resets.
  void reset_integrators() noexcept;

  // Install the body-rate EMA filter (v4 Wx/Wy/Wz_filter). Passthrough by
  // default ⇒ raw rate feedback (Rule #20 bit-identical when off).
  void set_rate_filter(const FrgRateFilterConfig &f) noexcept {
    if (f.kind != rate_filter_.kind) {
      wx_filt_ = jihad::Scalar{0};
      wy_filt_ = jihad::Scalar{0};
      wz_filt_ = jihad::Scalar{0};
      filt_init_ = false;
    }
    rate_filter_ = f;
  }

  // Install the PER-PHASE command/roll saturation + integrator anti-windup
  // page for the LIVE phase. The FusedGnc resolves the FrgSaturationSchedule
  // page each tick and installs it here before compute(); FrgThreeLoop applies
  // whatever page it currently holds. INACTIVE (empty page) ⇒ the loop is
  // un-clamped (Rule #20 bit-identical).
  void set_saturation(const FrgSaturationConfig &s) noexcept {
    saturation_ = s;
  }

  // Install the v4 roll-ANGLE PI loop (PILOT.CPP:898-906). INACTIVE by
  // default (both PI gains 0) ⇒ the roll channel is rate-only, bit-identical
  // to the current behaviour (Rule #20). The causal profile installs the
  // live phase page before every compute.
  void set_roll_loop(const FrgRollLoopConfig &r) noexcept { roll_loop_ = r; }

  void set_frame(const FrgControlFrameConfig &f) noexcept { frame_ = f; }

  // Bind the launch-frame latitude that defines the constant Earth-rate
  // vector in launch-fixed NED.  Raj's Wb is inertial body rate and its
  // source initializes it from Latl before integration; using NavState's
  // default latitude (0 rad) silently substitutes an equatorial Earth rate.
  void set_launch_frame_latitude(jihad::Scalar latitude_rad);
  [[nodiscard]] bool has_launch_frame_latitude() const noexcept {
    return launch_frame_latitude_rad_.has_value();
  }
  [[nodiscard]] jihad::Scalar launch_frame_latitude_rad() const noexcept {
    return launch_frame_latitude_rad_.value_or(jihad::Scalar{0});
  }

  void
  set_inner_rate_integrator(const FrgInnerRateIntegratorConfig &cfg) noexcept {
    inner_rate_integrator_ = cfg;
  }

  // Install the v4 departure-protection guard (PILOT.CPP:1035): when the
  // measured roll rate exceeds `roll_rate_rad_s` AND the roll fin command
  // exceeds `roll_fin_rad`, the loop has departed — zero the integrators and
  // command neutral fins. Either threshold ≤ 0 ⇒ guard OFF (bit-identical,
  // Rule #20). v4: |Wx_filter| > 90°/s && |delac| > 14°. The Ballistic phase
  // is auto-excluded because it commands no roll fin (|δ_roll| ≈ 0 ⇒ no
  // trigger), matching v4's `s_s != 4`.
  void set_departure_protection(jihad::Scalar roll_rate_rad_s,
                                jihad::Scalar roll_fin_rad) noexcept {
    departure_roll_rate_ = roll_rate_rad_s;
    departure_roll_fin_ = roll_fin_rad;
  }

  const FrgPitchControlDiagnostics &pitch_diagnostics() const noexcept {
    return last_pitch_diagnostics_;
  }

  const FrgYawControlDiagnostics &yaw_diagnostics() const noexcept {
    return last_yaw_diagnostics_;
  }

private:
  jihad::Scalar out_integ_pitch_ = 0;      // v4 out_integ_pitch
  jihad::Scalar out_integ_yaw_ = 0;        // v4 out_integ_yaw
  jihad::Scalar out_integ_roll_ = 0;       // v4 out_integ_roll (roll-angle PI)
  jihad::Scalar out_integ_rate_pitch_ = 0; // v4 out_integ_wz
  jihad::Scalar out_integ_rate_yaw_ = 0;   // v4 out_integ_wy

  // v4 Wx/Wy/Wz_filter state (caller-owned, Rule #20). The typed
  // initial_state contract chooses generic first-sample seeding or the
  // recovered Raj zero-valued launch state.
  FrgRateFilterConfig rate_filter_{};
  jihad::Scalar wx_filt_ = 0; // filtered roll rate
  jihad::Scalar wy_filt_ = 0; // filtered pitch rate
  jihad::Scalar wz_filt_ = 0; // filtered yaw rate
  bool filt_init_ = false;
  // The modern attitude state is body->launch-fixed NED, so the launch-frame
  // Earth rate is constant in NED and is captured from the first accepted
  // navigation latitude. It is state owned by this controller and reset at
  // mission reset (Rule #20); no simulator truth crosses the GNC boundary.
  jihad::gnc::StoredVec3 launch_frame_earth_rate_ned_rad_s_ =
      jihad::gnc::StoredVec3::Zero();
  bool launch_frame_earth_rate_initialized_ = false;
  std::optional<jihad::Scalar> launch_frame_latitude_rad_;
  jihad::Scalar last_control_bank_angle_rad_ = 0;
  FrgControlFrameConfig frame_{};
  FrgInnerRateIntegratorConfig inner_rate_integrator_{};

  // v4 command/roll saturation + integrator anti-windup for the LIVE phase
  // (installed each tick by the FusedGnc; INACTIVE default ⇒ un-clamped).
  FrgSaturationConfig saturation_{};

  // v4 roll-ANGLE PI loop (installed once by the FusedGnc). INACTIVE default
  // (both PI gains 0) ⇒ rate-only roll channel (bit-identical, Rule #20).
  FrgRollLoopConfig roll_loop_{};

  // v4 departure-protection thresholds (PILOT.CPP:1035). Either ≤ 0 ⇒ OFF.
  jihad::Scalar departure_roll_rate_ = 0; // |roll rate| trip (rad/s)
  jihad::Scalar departure_roll_fin_ = 0;  // |roll fin| trip (rad)
  FrgPitchControlDiagnostics last_pitch_diagnostics_{};
  FrgYawControlDiagnostics last_yaw_diagnostics_{};
};

} // namespace jihad::gnc_fused
