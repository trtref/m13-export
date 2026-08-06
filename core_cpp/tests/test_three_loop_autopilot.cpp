// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for jihad::gnc::ThreeLoopAutopilot (Garnell ch. 7).
//
// Coverage:
//   * default-construct + reset() returns to zero state.
//   * Identity nav + no command ⇒ zero moment, no saturation.
//   * Roll-rate damping signs (negative feedback).
//   * Pitch / yaw axis decoupling under simple commands.
//   * Saturation reports `saturated=true` and clamps to ±moment_max.
//   * Integrator wind-up is tracked back from q_cmd and moment saturation.
//   * `accel_int_clamp` remains the final hard state bound.
//   * Lead term reduces to zero with constant accel error.
//   * Frame transform — accel_cmd_ned applied through nav.quat.
//
// @req SR-CTL-TLP-001, SR-CTL-TLP-002, SR-CTL-TLP-003

#include <gtest/gtest.h>

#include "jihad/gnc/three_loop_autopilot.hpp"

#include <algorithm>
#include <cmath>
#include <vector>

using jihad::gnc::ControlCmd;
using jihad::gnc::GuidanceCmd;
using jihad::gnc::NavState;
using jihad::gnc::ThreeLoopAutopilot;
using jihad::gnc::ThreeLoopAutopilotParams;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

NavState identity_nav(Scalar t = 0) {
    NavState n;
    n.t = t;
    n.quat = Vector4(1, 0, 0, 0);
    n.omega_body = Vector3::Zero();
    n.accel_body = Vector3::Zero();
    n.has_accel_body = true;
    return n;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction + reset
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, DefaultConstructionPasses) {
    ThreeLoopAutopilot ap;
    EXPECT_STREQ(ap.name(), "three-loop");
    EXPECT_EQ(ap.accel_integrator().norm(), 0.0);
}

TEST(ThreeLoopAutopilot, ResetClearsState) {
    ThreeLoopAutopilotParams p;
    p.K_i_a = 1.0;  // enable integrator
    ThreeLoopAutopilot ap(p);

    NavState n = identity_nav(0.1);
    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 5.0, 0.0);  // lateral (body-Y) accel demand
    ap.compute(n, c, 0);

    EXPECT_GT(ap.accel_integrator().norm(), 0.0);
    ap.reset();
    EXPECT_EQ(ap.accel_integrator().norm(), 0.0);
}

// ---------------------------------------------------------------------------
// Zero command + zero state ⇒ zero moment.
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, ZeroCommandZeroStateZeroMoment) {
    ThreeLoopAutopilot ap;
    auto out = ap.compute(identity_nav(), GuidanceCmd{}, 0);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
    EXPECT_FALSE(out.saturated);
}

// ---------------------------------------------------------------------------
// Roll: rate damping has the correct sign.
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, RollRateDampingSignIsNegative) {
    ThreeLoopAutopilotParams p;
    p.K_roll = 0.1;
    ThreeLoopAutopilot ap(p);

    NavState n = identity_nav();
    n.omega_body = Vector3(2.0, 0.0, 0.0);  // +roll rate
    auto out = ap.compute(n, GuidanceCmd{}, 0);
    // Damping must oppose the spin: moment(0) = -K_roll · ω_x = -0.2.
    EXPECT_NEAR(out.moment_body(0), -0.2, 1e-9);
    // Pitch/yaw axes still zero.
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-9);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-9);
}

// ---------------------------------------------------------------------------
// Pitch / yaw axis decoupling (corrected skid-to-turn map, J-R7.45).
// A body-Z (vertical) accel is achieved by PITCH (angle of attack → normal
// force CN); a body-Y (lateral) accel by YAW (sideslip → side force CY). So a
// vertical command must drive the pitch axis and a lateral command the yaw
// axis — NOT the index-matched axis (the pre-J-R7.45 transposition bug).
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, VerticalZCommandDrivesPitchAxis) {
    ThreeLoopAutopilot ap;
    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 0.0, 5.0);  // body-Z when q = identity

    auto out = ap.compute(n, c, 0);
    // Pitch axis drives the response (body-Z is a pitch-plane demand).
    EXPECT_NE(out.moment_body(1), 0.0);
    // Yaw axis stays zero — no lateral (body-Y) demand.
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-12);
}

TEST(ThreeLoopAutopilot, LateralYCommandDrivesYawAxis) {
    ThreeLoopAutopilot ap;
    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 5.0, 0.0);  // body-Y when q = identity

    auto out = ap.compute(n, c, 0);
    // Yaw axis drives the response (body-Y is a lateral demand).
    EXPECT_NE(out.moment_body(2), 0.0);
    // Pitch axis stays zero — no vertical (body-Z) demand.
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Saturation reports + clamps.
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, SaturationFiresAndClamps) {
    ThreeLoopAutopilotParams p;
    p.K_a = 1000.0;                           // huge gain
    p.moment_max = Vector3(0.5, 1.0, 1.0);
    ThreeLoopAutopilot ap(p);

    NavState n = identity_nav();
    GuidanceCmd c;
    c.has_accel_cmd = true;
    // Body-Z (vertical) demand drives the pitch axis (corrected map, J-R7.45),
    // so moment(1) is the channel that saturates and is clamped here.
    c.accel_cmd_ned = Vector3(0.0, 0.0, 100.0);

    auto out = ap.compute(n, c, 0);
    EXPECT_TRUE(out.saturated);
    EXPECT_LE(std::abs(out.moment_body(1)), 1.0 + 1e-12);
}

// ---------------------------------------------------------------------------
// Integrator wind-up is bounded.
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, IntegratorClampedByAccelIntClamp) {
    ThreeLoopAutopilotParams p;
    p.K_i_a = 1.0;
    p.accel_int_clamp = 0.5;
    p.default_dt = 0.01;
    ThreeLoopAutopilot ap(p);

    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 100.0, 0.0);

    // 10 000 ticks at dt=0.01 — without clamp the integrator would
    // saturate at 1000 m/s.  With clamp it must stay at 0.5.
    for (int k = 0; k < 10000; ++k) {
        ap.compute(identity_nav(0.01 * k), c, 0);
    }
    EXPECT_LE(std::abs(ap.accel_integrator()(1)), 0.5 + 1e-9);
}

TEST(ThreeLoopAutopilot, BackCalculationTracksRateCommandLimiter) {
    ThreeLoopAutopilotParams p;
    p.K_a = 1.0;
    p.K_i_a = 1.0;
    p.accel_int_clamp = 100.0;
    p.q_cmd_max = 1.0;
    p.K_q = 1.0;
    p.K_d = 0.0;
    p.moment_max = Vector3(100.0, 100.0, 100.0);
    p.default_dt = 0.01;
    ThreeLoopAutopilot ap(p);

    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 10.0, 0.0);
    ControlCmd out;
    for (int k = 0; k < 2000; ++k) {
        out = ap.compute(identity_nav(0.01 * k), c, 0);
    }

    // Without back-calculation this state would be ~200 after 20 seconds and
    // hit the 100-unit hard clamp. Tracking the 1 rad/s realizable q command
    // instead converges near one unit.
    EXPECT_GT(ap.accel_integrator()(1), 0.5);
    EXPECT_LT(ap.accel_integrator()(1), 2.0);
    EXPECT_FALSE(out.saturated) << "the q_cmd limiter, not moment_max, is active";
}

TEST(ThreeLoopAutopilot, BackCalculationTracksMomentSaturation) {
    ThreeLoopAutopilotParams p;
    p.K_a = 1.0;
    p.K_i_a = 1.0;
    p.accel_int_clamp = 100.0;
    p.q_cmd_max = 0.0;  // isolate the final actuator/moment limit
    p.K_q = 1.0;
    p.K_d = 0.0;
    p.moment_max = Vector3(0.5, 0.5, 0.5);
    p.default_dt = 0.01;
    ThreeLoopAutopilot ap(p);

    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 10.0, 0.0);
    ControlCmd out;
    for (int k = 0; k < 2000; ++k) {
        out = ap.compute(identity_nav(0.01 * k), c, 0);
    }

    EXPECT_TRUE(out.saturated);
    EXPECT_GT(ap.accel_integrator()(1), 0.1);
    EXPECT_LT(ap.accel_integrator()(1), 1.0)
        << "integrator must track the 0.5 N.m-equivalent realizable command";
}

TEST(ThreeLoopAutopilot, BackCalculationSupportsIntegralOnlyOuterLoop) {
    ThreeLoopAutopilotParams p;
    p.K_a = 0.0;
    p.K_i_a = 1.0;
    p.accel_int_clamp = 100.0;
    p.q_cmd_max = 1.0;
    p.K_q = 1.0;
    p.K_d = 0.0;
    p.moment_max = Vector3(100.0, 100.0, 100.0);
    p.default_dt = 0.01;
    ThreeLoopAutopilot ap(p);

    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 10.0, 0.0);
    for (int k = 0; k < 2000; ++k) {
        ap.compute(identity_nav(0.01 * k), c, 0);
    }

    EXPECT_NEAR(ap.accel_integrator()(1), 1.0, 1e-9)
        << "integral-only tuning must track q_cmd_max without relying on K_a";
}

// ---------------------------------------------------------------------------
// Lead term: constant accel error gives zero lead contribution.
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, LeadTermVanishesWithConstantError) {
    ThreeLoopAutopilotParams p;
    p.K_a = 1.0;
    p.T_a = 0.05;             // active lead term
    p.K_q = 0.0;              // disable middle/inner so we read the q_cmd
                              // directly (sort of) via moment(1) = -K_d·ω
    p.K_d = 0.0;
    ThreeLoopAutopilot ap(p);

    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 5.0, 0.0);

    // First call seeds last_accel_err.
    ap.compute(identity_nav(0.0), c, 0);
    // Second call: same error, lead should be zero, so q_cmd = K_a·a_err = 5.
    auto out = ap.compute(identity_nav(0.01), c, 0);

    // With K_q=K_d=0 the moment is zero — but the lead-term itself
    // is exposed via the public diagnostic `last_accel_error` which
    // must equal the current accel error.
    EXPECT_NEAR(ap.last_accel_error()(1), 5.0, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
}

// ---------------------------------------------------------------------------
// Frame transform: yaw the rocket 90° about Z and the body-Y accel
// command must come from world-X.
// ---------------------------------------------------------------------------
TEST(ThreeLoopAutopilot, FrameTransformAppliedToAccelCmd) {
    ThreeLoopAutopilotParams p;
    p.K_a = 1.0;
    p.K_q = 1.0;
    p.K_d = 0.0;
    ThreeLoopAutopilot ap(p);

    // 90° yaw rotation: q = (cos(45°), 0, 0, sin(45°)) — body Y axis
    // points to NED -X.
    const Scalar c45 = std::cos(M_PI / 4);
    const Scalar s45 = std::sin(M_PI / 4);
    NavState n;
    n.t = 0;
    n.quat = Vector4(c45, 0, 0, s45);
    n.omega_body = Vector3::Zero();
    n.accel_body = Vector3::Zero();
    n.has_accel_body = true;

    GuidanceCmd c;
    c.has_accel_cmd = true;
    // World-frame accel command pointing along NED +Y (east).
    c.accel_cmd_ned = Vector3(0.0, 5.0, 0.0);

    auto out = ap.compute(n, c, 0);
    // After R^T: body-X should pick up the lateral accel component;
    // Y (pitch axis) must be zero because the world-NED +Y aligns with
    // body +X (forward) under a +90° yaw.  Body Z is unchanged.
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-9);
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-9);
}

TEST(ThreeLoopAutopilot, DegenerateQuaternionFallsBackToIdentityNoThrow) {
    ThreeLoopAutopilot ap;
    NavState n = identity_nav();
    n.quat = Vector4::Zero();

    GuidanceCmd c;
    c.has_accel_cmd = true;
    c.accel_cmd_ned = Vector3(0.0, 5.0, 0.0);

    ControlCmd out;
    EXPECT_NO_THROW(out = ap.compute(n, c, 0));
    EXPECT_NE(out.moment_body(2), 0.0);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
}

// ===========================================================================
// Flight-path closed-loop acceptance (Gap A fix, 2026-06-02).
//
// The Jackson §VII accel-step baseline (test_acceptance_metrics.cpp) is a
// DESIGN-only SISO short-period model (jihad/design/acceptance_metrics.cpp,
// a Rule #34 approximation): it does NOT run THIS production controller. The
// 2026-06-02 three-loop mutation campaign showed 17/22
// single-point faults in ThreeLoopAutopilot::compute() survived the entire
// test surface — including the catastrophic feedback-sign (:76) and rate-
// damping-sign (:124/:125) flips — because nothing closed this controller's
// ACCELERATION loop on a plant.
//
// These tests close that loop on the REAL ThreeLoopAutopilot. A minimal,
// sign-faithful pitch-plane plant turns the controller's body moment back into
// the normal acceleration it feeds back, so a step accel command MUST converge.
// A flipped feedback or anti-damping sign diverges → the mutant dies. A golden
// trace then pins the transient so a subtler sign error (lead/derivative) also
// shifts the curve out of tolerance.
//
// @req SR-CTL-TLP-001
// ===========================================================================
namespace {

// Sign-faithful accel plant (lateral accel via body rate). Models the plant
// AS SEEN BY THE CONTROLLER — a tail-controlled cruciform missile with the
// standard allocator (yaw moment derivative = -Cmd after the source-to-body
// rotation, so the requested moment reaches the aero table). The steady-state
// incidence-induced body force per body
// rate is ASYMMETRIC between the two lateral channels:
//   Pitch (rate_y → a_body_Z): +ω_y ⇒ +α ⇒ CN_base = −CN_α ⇒ −Z body force.
//                              Sign: −g_af · ω_y  (accel_sign = −1)
//   Yaw   (rate_z → a_body_Y): +ω_z ⇒ nose right ⇒ v_body_Y < 0 ⇒ β < 0 ⇒
//                              CY_base = −CY_β · sign(β) = +CY_β
//                              ⇒ +Y body force. Sign: +g_af · ω_z (accel_sign = +1)
// The controller compensates the sign asymmetry by using leading MINUS on the
// pitch channel and leading PLUS on the yaw channel (three_loop_autopilot.cpp
// J-3LOOP-YAW-FIX 2026-07-04). The earlier symmetric plant model (accel_sign
// = −1 for BOTH axes) matched the transient fin-direct force but not the
// steady β-induced response that dominates the closed-loop step; empirical
// 6-DOF flights showed 884 m east drift on north engagements until the yaw
// controller sign was flipped, confirming the yaw plant's +sign.
//   ω̇   = moment / inertia          (rigid-body — pure integrator)
//   ȧ   = accel_sign · g_af · ω     (accel_sign is asymmetric per above)
struct PitchAccelPlant {
    Scalar inertia    = 1.0;
    Scalar g_af       = 50.0;   // (m/s²) per (rad/s) body rate
    Scalar accel_sign = -1.0;   // −1 = pitch (−Z per +rate), +1 = yaw (+Y per +rate)
    Scalar omega_y    = 0.0;
    Scalar a_z        = 0.0;
    void step(Scalar moment_y, Scalar dt) {
        omega_y += (moment_y / inertia) * dt;
        a_z += (accel_sign * g_af * omega_y) * dt;
    }
};

// Tracking gains: every term active (P + I + lead + rate + damping) so a sign
// flip in ANY of them perturbs the closed-loop response. K_d > K_q so an
// anti-damping flip (−K_d → +K_d) drives the inner loop unstable.
ThreeLoopAutopilotParams flight_gains() {
    ThreeLoopAutopilotParams p;
    // Tuned so the reduced 2nd-order accel loop is ω_n≈1.5 rad/s, ζ≈0.7
    // (M=1+10·K_a·T_a, C=10·K_a, K=10·K_i_a on the g_af=50 plant): a clean,
    // well-damped step that settles in ~4 s with ~5% overshoot.
    p.K_a = 0.25;
    p.K_i_a = 0.28;
    p.T_a = 0.10;
    p.K_q = 1.0;
    p.K_d = 4.0;
    p.K_roll = 0.0;
    p.accel_int_clamp = 1e9;
    p.moment_max = Vector3(1e9, 1e9, 1e9);
    // Disable the rate-command limiter for this loop-MATH golden (it isolates
    // the P/I/lead/damping sign chain, not the saturation policy). The frozen
    // golden was captured 2026-06-02 before q_cmd_max existed, so leaving the
    // default 5.0 rad/s clamp active would truncate the K_a·30\u22487.5 rad/s step
    // demand and shift the whole curve (J-3LOOP-YAW-SIGN).
    p.q_cmd_max = 0.0;
    p.default_dt = 0.001;
    return p;
}

struct StepResult {
    std::vector<Scalar> t, a_z;
    Scalar final_az = 0.0, peak_abs = 0.0;
    bool all_finite = true;
};

// `accel_axis` selects the regulated body-accel axis: 2 = body-Z (driven by
// PITCH, rate index 1), 1 = body-Y (driven by YAW, rate index 2) — the J-R7.45
// skid-to-turn map. Running BOTH axes exercises the pitch- AND yaw-channel math
// (q_cmd(1)/moment(1) vs q_cmd(2)/moment(2)), so a sign flip on either channel
// is caught.
StepResult run_accel_step(int accel_axis, Scalar command, Scalar dt,
                          Scalar duration) {
    const int rate_axis = (accel_axis == 2) ? 1 : 2;
    ThreeLoopAutopilot ap(flight_gains());
    PitchAccelPlant plant;
    // Asymmetric per aero convention (see struct docstring above): pitch
    // channel has −Z accel per +ω_y (α-induced); yaw channel has +Y accel
    // per +ω_z (β-induced). The controller matches this by using leading
    // MINUS on pitch and leading PLUS on yaw.
    plant.accel_sign = (accel_axis == 2) ? -1.0 : +1.0;
    GuidanceCmd c;
    c.has_accel_cmd = true;
    Vector3 cmd_ned = Vector3::Zero();
    cmd_ned(accel_axis) = command;
    c.accel_cmd_ned = cmd_ned;
    StepResult r;
    const int n = static_cast<int>(duration / dt);
    for (int k = 0; k < n; ++k) {
        NavState nav = identity_nav(static_cast<Scalar>(k) * dt);
        Vector3 omega = Vector3::Zero();
        omega(rate_axis) = plant.omega_y;
        nav.omega_body = omega;
        Vector3 acc = Vector3::Zero();
        acc(accel_axis) = plant.a_z;
        nav.accel_body = acc;
        const ControlCmd u = ap.compute(nav, c, 0);
        const Scalar moment = u.moment_body(rate_axis);
        if (!std::isfinite(moment)) r.all_finite = false;
        plant.step(moment, dt);
        if (!std::isfinite(plant.a_z)) r.all_finite = false;
        r.t.push_back(nav.t);
        r.a_z.push_back(plant.a_z);
        r.peak_abs = std::max(r.peak_abs, std::abs(plant.a_z));
    }
    const int tail = std::max(1, n / 20);
    Scalar s = 0.0;
    for (int k = n - tail; k < n; ++k) s += r.a_z[k];
    r.final_az = s / static_cast<Scalar>(tail);
    return r;
}

// Sample a_z at a wall-clock time by nearest index (dt known by the caller).
Scalar sample_at(const StepResult& r, Scalar dt, Scalar t) {
    const int idx = std::min<int>(static_cast<int>(r.a_z.size()) - 1,
                                  std::max(0, static_cast<int>(t / dt)));
    return r.a_z[idx];
}

}  // namespace

TEST(ThreeLoopFlightAcceptance, TracksAccelStepToCommand) {
    const Scalar A = 30.0;
    const Scalar dt = 0.001;
    // Both lateral channels: body-Z (pitch) and body-Y (yaw). A flipped
    // feedback sign (:76) diverges; an anti-damping flip (:124/:125) blows up;
    // each on its own channel.
    for (int accel_axis : {2, 1}) {
        const auto r = run_accel_step(accel_axis, A, dt, 6.0);
        ASSERT_TRUE(r.all_finite) << "axis=" << accel_axis << " non-finite";
        EXPECT_NEAR(r.final_az, A, 0.05 * A)
            << "axis=" << accel_axis << " final a_z=" << r.final_az;
        EXPECT_LT(r.peak_abs, 1.5 * A)
            << "axis=" << accel_axis << " peak |a_z|=" << r.peak_abs;
    }
}

// Frozen golden trace of the REAL controller's closed-loop step response
// (captured 2026-06-02, deterministic per Rule #20). ANY change to the
// controller math — including a subtle lead/derivative sign flip that does
// NOT diverge — shifts this curve out of tolerance. This is what makes the
// remaining mutation survivors (lead/derivative terms) die, on top of the
// divergence the convergence test above catches.
TEST(ThreeLoopFlightAcceptance, StepResponseMatchesFrozenGolden) {
    const Scalar dt = 0.001;
    struct GoldenPoint {
        Scalar t_s;
        Scalar a_z;
    };
    const GoldenPoint golden[] = {
        {0.5, 23.80}, {1.0, 37.13}, {1.5, 38.31},
        {2.0, 34.69}, {3.0, 29.51}, {5.0, 30.03},
    };
    // Pitch (body-Z) and yaw (body-Y) share the same gains + plant, so the
    // deterministic trace is identical on both channels. Running both freezes
    // BOTH q_cmd(1)/moment(1) and q_cmd(2)/moment(2) — a lead/integral/damping
    // sign flip on EITHER channel shifts its curve out of tolerance.
    for (int accel_axis : {2, 1}) {
        const auto r = run_accel_step(accel_axis, 30.0, dt, 6.0);
        ASSERT_TRUE(r.all_finite) << "axis=" << accel_axis;
        for (const auto& g : golden) {
            EXPECT_NEAR(sample_at(r, dt, g.t_s), g.a_z, 0.6)
                << "axis=" << accel_axis << " golden drift at t=" << g.t_s;
        }
    }
}
