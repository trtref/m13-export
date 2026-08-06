/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_accel_feedback.cpp — FRG acceleration (outer)
// loop of the three-loop autopilot (v4 Azb/Ayb_filter clone). See the header
// for provenance. The standalone config ships neutral; a causal vehicle profile
// explicitly authors bank rotation, phase activation, and command signs.

#include "jihad/gnc_fused/fused_guidance_accel_feedback.hpp"

#include "jihad/gnc/body_axis_convention.hpp"
#include "jihad/math/quaternion.hpp"

#include <cmath>

namespace jihad::gnc_fused {

namespace {
constexpr jihad::Scalar kStandardGravityMps2 = jihad::Scalar{9.80665};
} // namespace

FrgAccelFeedback
frg_accel_feedback_stage(const FrgAccelFeedbackConfig &cfg,
                         FrgAccelFeedbackState &st,
                         const jihad::gnc::NavState &nav) noexcept {
  return frg_accel_feedback_stage(
      cfg, st, nav,
      jihad::math::quaternion_to_euler(jihad::Vector4(nav.quat)).roll);
}

FrgAccelFeedback
frg_accel_feedback_stage(const FrgAccelFeedbackConfig &cfg,
                         FrgAccelFeedbackState &st,
                         const jihad::gnc::NavState &nav,
                         jihad::Scalar control_bank_angle_rad) noexcept {
  // Generic OPEN loop remains bit-identical. Raj's recovered ordering is a
  // continuously running AutoPilot filter even in phases whose feedback gain
  // is zero; preserving that memory is required for the next active phase.
  const bool recovered_previous =
      cfg.output_semantics ==
      FrgAccelFeedbackOutputSemantics::RecoveredPreviousBoundary;
  const bool latched_previous_plant =
      cfg.output_semantics ==
      FrgAccelFeedbackOutputSemantics::LatchedPreviousPlantBoundary;
  const bool track_continuously = recovered_previous || latched_previous_plant;
  if ((!cfg.active() && !track_continuously) || !nav.has_accel_body)
    return {};

  // Guard alpha into (0, 1]; invalid (≤0, >1, NaN) ⇒ raw (Rule #12 fail-safe).
  jihad::Scalar a = cfg.alpha;
  if (!std::isfinite(a) || a <= jihad::Scalar{0} || a > jihad::Scalar{1}) {
    a = jihad::Scalar{1};
  }

  // Load factor (g) from the sensed specific force (body frame, z-down). At
  // trimmed level flight accel_body(2) = −g ⇒ n_pitch = +1 g, which matches
  // ac_pitch's +1 g gravity-compensated command ⇒ du_pitch = 0 when tracked.
  // The neutral standalone path assumes a roll-stabilised airframe. A causal
  // profile enables the exact φ rotation below (PILOT.CPP:851-853).
  const jihad::Scalar normalization_gravity =
      std::isfinite(cfg.normalization_gravity_mps2) &&
              cfg.normalization_gravity_mps2 > jihad::Scalar{0}
          ? cfg.normalization_gravity_mps2
          : kStandardGravityMps2;
  jihad::Scalar n_pitch =
      -nav.accel_body(2) / normalization_gravity; // pitch plane
  jihad::Scalar n_yaw =
      nav.accel_body(1) / normalization_gravity; // yaw plane
  if (cfg.rotate_by_bank) {
    // Rotate SEMANTIC modern channels, not legacy array indices:
    // modern pitch load = -body-Z/g, modern yaw load = body-Y/g.
    // Raj's legacy axes stored those same physical channels as Ay/Az;
    // copying its indices directly swaps pitch/yaw at phi=0 and closes
    // both acceleration loops around the wrong plant outputs.
    const auto stabilized =
        jihad::gnc::body_to_roll_stabilized_transverse(
            n_pitch, n_yaw, control_bank_angle_rad);
    n_pitch = stabilized.pitch_rad_s;
    n_yaw = stabilized.yaw_rad_s;
  }

  // Raj's source call order is Guidance() then AutoPilot(): Guidance consumes
  // the filter left by the PREVIOUS boundary, and AutoPilot updates it with
  // the current accelerometer sample afterwards.  Generic modern control
  // historically consumed the just-updated value.  Select this timing with a
  // typed contract rather than a rocket-name branch.
  const FrgAccelFeedback previous{
      cfg.gain * st.n_pitch_filter,
      cfg.gain * st.n_yaw_filter,
  };

  // First-order EMA (v4 (a + 3·prev)/4 ⇒ α = 0.25). NaN/Inf spike ⇒ HOLD the
  // filter (Rule #12 — never poison the memory with a bad sample).
  if (std::isfinite(n_pitch)) {
    st.n_pitch_filter =
        a * n_pitch + (jihad::Scalar{1} - a) * st.n_pitch_filter;
  }
  if (std::isfinite(n_yaw)) {
    st.n_yaw_filter = a * n_yaw + (jihad::Scalar{1} - a) * st.n_yaw_filter;
  }

  if (recovered_previous) {
    return previous;
  }
  // Negative feedback: caller does du_pitch −= pitch, du_yaw −= yaw.
  return {cfg.gain * st.n_pitch_filter, cfg.gain * st.n_yaw_filter};
}

} // namespace jihad::gnc_fused
