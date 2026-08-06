// SPDX-License-Identifier: Apache-2.0
//
// test_alt_hold_control_parity.cpp — J-CTRL-ALT-HOLD interface-contract parity
// (Rule #30 + Rule #59 + Rule #15) between the two consumers of the shared
// altitude-hold PID core (altitude_hold_pid.hpp):
//
//   (A) the guidance-embedded path — BoostAltHoldGuidance::compute with
//       direct_fin_output=true (the legacy M130 direct-fin autopilot), and
//   (B) the relocated control-layer path — PIDCascadeAutopilot::compute with
//       alt_hold_direct_fin_output=true, driven by a GuidanceCmd that carries
//       only the target altitude (has_alt_setpoint / alt_setpoint_m).
//
// The contract this pins: for the SAME nav sequence + the SAME gains + the
// SAME hold altitude, both paths must emit BIT-IDENTICAL ControlCmd/GuidanceCmd
// fin_cmd_direct. This is what makes the relocation REAL (the control-layer
// alt-hold is reachable + exercised, not dead code) and guards against future
// drift in how each side DERIVES the shared helper's arguments (q̄ unit,
// pitch-rate source, altitude error, gain mapping) — a Rule #15 integration
// guard, because the shared helper alone cannot see a divergence in its
// callers' plumbing.
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/types.hpp"

namespace {

using jihad::Scalar;
using jihad::gnc::BoostAltHoldConfig;
using jihad::gnc::BoostAltHoldGuidance;
using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::MissionMode;
using jihad::gnc::NavState;
using jihad::gnc::PIDCascadeAutopilot;
using jihad::gnc::PIDCascadeParams;
using jihad::gnc::StoredVec3;

// Non-default, Qabthah1-flavoured gains so the parity check exercises the full
// P + I + D + inner-rate-damp path (all four contributions non-zero), not just
// the trivial all-zeros default.
constexpr Scalar kHoldAltM = 200.0;
constexpr Scalar kKpPerQbar = 0.20;
constexpr Scalar kKi = 0.034;
constexpr Scalar kKd = 0.10;
constexpr Scalar kErrNormScale = 1.8;
constexpr Scalar kIntegralClamp = 1.5;
constexpr Scalar kPTermClampRad = 0.15;
constexpr Scalar kDTermClampRad = 0.3;
constexpr Scalar kRateDamp = 0.05;
constexpr Scalar kRateFilterBeta = 0.7;
constexpr Scalar kCmdLimitRad = 0.087;

BoostAltHoldGuidance make_guidance() {
    BoostAltHoldConfig cfg;
    cfg.hold_altitude_m = kHoldAltM;
    cfg.kp_per_qbar_kgf = kKpPerQbar;
    cfg.ki = kKi;
    cfg.kd = kKd;
    cfg.err_norm_scale = kErrNormScale;
    cfg.integral_clamp = kIntegralClamp;
    cfg.p_term_clamp_rad = kPTermClampRad;
    cfg.d_term_clamp_rad = kDTermClampRad;
    cfg.k_rate_damp_rad_per_radps = kRateDamp;
    cfg.rate_filter_beta = kRateFilterBeta;
    cfg.cmd_limit_rad = kCmdLimitRad;
    cfg.direct_fin_output = true;
    return BoostAltHoldGuidance(cfg);
}

PIDCascadeAutopilot make_control() {
    PIDCascadeParams p;
    p.alt_hold_kp_per_qbar = kKpPerQbar;
    p.alt_hold_ki = kKi;
    p.alt_hold_kd = kKd;
    p.alt_hold_err_norm_scale = kErrNormScale;
    p.alt_hold_integral_clamp = kIntegralClamp;
    p.alt_hold_p_term_clamp_rad = kPTermClampRad;
    p.alt_hold_d_term_clamp_rad = kDTermClampRad;
    p.alt_hold_k_rate_damp = kRateDamp;
    p.alt_hold_rate_filter_beta = kRateFilterBeta;
    p.alt_hold_cmd_limit_rad = kCmdLimitRad;
    p.alt_hold_direct_fin_output = true;
    return PIDCascadeAutopilot(p);
}

// A nav state that varies altitude (around / below the hold band), airspeed,
// and pitch rate so P, I, D and the inner rate-damp term all move.
NavState tick_nav(int i) {
    NavState nav;
    nav.t = 0.5 + 0.02 * static_cast<Scalar>(i);
    const Scalar alt = kHoldAltM + 30.0 * std::sin(0.30 * i) - 0.5 * i;
    nav.pos_ned = StoredVec3(0.0, 0.0, -alt);
    const Scalar speed = 250.0 + 5.0 * static_cast<Scalar>(i);
    nav.vel_ned = StoredVec3(speed, 0.0, 0.0);
    nav.quat = jihad::gnc::StoredVec4(1.0, 0.0, 0.0, 0.0);
    nav.omega_body = StoredVec3(0.0, 0.10 * std::sin(0.50 * i), 0.0);
    nav.alt = alt;
    return nav;
}

// ---------------------------------------------------------------------------
// The two paths must emit bit-identical fin_cmd_direct over a full sequence.
// ---------------------------------------------------------------------------
TEST(AltHoldControlParity, GuidanceAndControlDirectFinAreBitIdentical) {
    BoostAltHoldGuidance guidance = make_guidance();
    PIDCascadeAutopilot control = make_control();

    for (int i = 0; i < 64; ++i) {
        const NavState nav = tick_nav(i);

        const GuidanceCmd g = guidance.compute(nav, std::nullopt, /*phase=*/1);

        GuidanceCmd cmd;
        cmd.mode = MissionMode::Boost;
        cmd.has_alt_setpoint = true;
        cmd.alt_setpoint_m = kHoldAltM;
        const ControlCmd c = control.compute(nav, cmd, /*phase=*/1);

        ASSERT_TRUE(g.has_fin_cmd_direct) << "tick " << i;
        ASSERT_TRUE(c.has_fin_cmd_direct) << "tick " << i;
        for (int k = 0; k < 4; ++k) {
            EXPECT_EQ(g.fin_cmd_direct(k), c.fin_cmd_direct(k))
                << "tick " << i << " fin component " << k;
        }
    }
}

// ---------------------------------------------------------------------------
// The control-layer loop is inert (bit-identical to the pre-relocation path)
// unless BOTH the guidance setpoint AND the opt-in gain are present.
// ---------------------------------------------------------------------------
TEST(AltHoldControlParity, ControlLoopInertWithoutSetpointOrGain) {
    // Gains present, but no altitude setpoint ⇒ no direct-fin output.
    {
        PIDCascadeAutopilot control = make_control();
        const NavState nav = tick_nav(3);
        GuidanceCmd cmd;
        cmd.mode = MissionMode::Boost;  // no has_alt_setpoint
        const ControlCmd c = control.compute(nav, cmd, /*phase=*/1);
        EXPECT_FALSE(c.has_fin_cmd_direct);
    }
    // Setpoint present, but default (zero) gains ⇒ no direct-fin output.
    {
        PIDCascadeAutopilot control{PIDCascadeParams{}};  // kp == 0
        const NavState nav = tick_nav(3);
        GuidanceCmd cmd;
        cmd.mode = MissionMode::Boost;
        cmd.has_alt_setpoint = true;
        cmd.alt_setpoint_m = kHoldAltM;
        const ControlCmd c = control.compute(nav, cmd, /*phase=*/1);
        EXPECT_FALSE(c.has_fin_cmd_direct);
    }
}

}  // namespace
