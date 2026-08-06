/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/gnc_fused/fused_guidance_gravity_turn.cpp — FRG midcourse law (v4 s_s
// 3/5 gravity-turn, GUIDANCE.cpp:899). See the header for provenance.

#include "jihad/gnc_fused/fused_guidance_gravity_turn.hpp"

#include "jihad/math/quaternion.hpp"

#include <cmath>

namespace jihad::gnc_fused {

FrgGuidanceCmd frg_gravity_turn_stage(
    const jihad::gnc::NavState& nav) noexcept {
    FrgGuidanceCmd cmd;

    const jihad::Scalar vn = nav.vel_ned(0);
    const jihad::Scalar ve = nav.vel_ned(1);
    const jihad::Scalar vd = nav.vel_ned(2);
    const jihad::Scalar v_horiz = std::sqrt(vn * vn + ve * ve);
    // Below a tiny airspeed the flow angles are undefined ⇒ neutral (Rule #12).
    if (v_horiz < jihad::Scalar{1.0}) return cmd;

    // Body attitude (θ pitch, ψ yaw) from the body→NED quaternion.
    const jihad::math::EulerRPY e =
        jihad::math::quaternion_to_euler(jihad::Vector4(nav.quat));
    const jihad::Scalar theta = e.pitch;
    const jihad::Scalar psi = e.yaw;

    // Flight-path angle γ (climb positive; NED down is +) and velocity heading.
    const jihad::Scalar gamma = std::atan2(-vd, v_horiz);
    const jihad::Scalar psi_v = std::atan2(ve, vn);

    // α = θ − γ (pitch plane), β = ψ − ψ_v (yaw plane). Drive both to zero:
    // du_pitch = −α, du_yaw = −β (v4 GUIDANCE.cpp:899).
    const jihad::Scalar alpha = theta - gamma;
    const jihad::Scalar beta = psi - psi_v;
    cmd.du_pitch = -alpha;
    cmd.du_yaw = -beta;
    return cmd;
}

}  // namespace jihad::gnc_fused
