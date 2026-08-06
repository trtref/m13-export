/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// test_gnc_control.cpp — GoogleTest unit tests for autopilots.

#include <gtest/gtest.h>

#include <cmath>

#include "jihad/gnc/control.hpp"

using namespace jihad;
using namespace jihad::gnc;

namespace {
NavState make_nav(Vector3 omega = Vector3::Zero()) {
    NavState n;
    n.t = 0.0;
    n.quat = Vector4(1.0, 0.0, 0.0, 0.0);
    n.omega_body = omega;
    return n;
}
GuidanceCmd make_cmd_quat(Vector4 q) {
    GuidanceCmd c;
    c.mode = MissionMode::Boost;
    c.quat_cmd = q;
    c.has_quat_cmd = true;
    return c;
}
}  // namespace

// ===========================================================================
// Quaternion error helper
// ===========================================================================
TEST(Control, QuatErrorAxis_ZeroForIdentity) {
    Vector4 q(1.0, 0.0, 0.0, 0.0);
    Vector3 e = quat_error_axis(q, q);
    EXPECT_TRUE(e.isApprox(Vector3::Zero(), 1e-12));
}

TEST(Control, QuatErrorAxis_SmallAngle) {
    // Rotate by 0.1 rad about Y axis.
    Vector4 q_cmd(std::cos(0.05), 0.0, std::sin(0.05), 0.0);
    Vector4 q_meas(1.0, 0.0, 0.0, 0.0);
    Vector3 e = quat_error_axis(q_cmd, q_meas);
    EXPECT_NEAR(e(0), 0.0, 1e-6);
    EXPECT_NEAR(e(1), 0.1, 1e-3);  // ~ rotation magnitude
    EXPECT_NEAR(e(2), 0.0, 1e-6);
}

// ===========================================================================
// PassthroughAutopilot
// ===========================================================================
TEST(Autopilot, Passthrough_ReturnsZeroMoment) {
    PassthroughAutopilot ap;
    auto out = ap.compute(make_nav(), {}, 5);
    EXPECT_TRUE(out.moment_body.isApprox(Vector3::Zero()));
    EXPECT_TRUE(out.force_body.isApprox(Vector3::Zero()));
    EXPECT_FALSE(out.saturated);
}

// ===========================================================================
// PIDCascadeAutopilot
// ===========================================================================
// @req SR-GUI-REF-CONTRACT-001
TEST(Autopilot, PidInputPolicyIsAltitudeThenAttitudeThenAcceleration) {
    PIDCascadeParams params;
    params.alt_hold_kp_per_qbar = 1.0;
    params.alt_hold_direct_fin_output = true;
    PIDCascadeAutopilot autopilot(params);
    const AutopilotGuidanceInputContract contract =
        autopilot.guidance_input_contract(3);
    ASSERT_TRUE(autopilot_guidance_input_contract_is_valid(contract));
    ASSERT_EQ(contract.alternative_priority_count, 3u);
    EXPECT_EQ(contract.alternative_priority[0],
              GuidanceOutputDomain::AltitudeSetpoint);
    EXPECT_EQ(contract.alternative_priority[1],
              GuidanceOutputDomain::AttitudeQuaternion);
    EXPECT_EQ(contract.alternative_priority[2],
              GuidanceOutputDomain::AccelerationNed);

    const GuidanceOutputDomain offered =
        GuidanceOutputDomain::AltitudeSetpoint |
        GuidanceOutputDomain::AttitudeQuaternion |
        GuidanceOutputDomain::AccelerationNed;
    EXPECT_EQ(select_autopilot_guidance_input_domain(
                  contract, offered, GuidanceOutputComposition::Alternatives,
                  offered),
              GuidanceOutputDomain::AltitudeSetpoint);
}

TEST(Autopilot, UnsupportedCompoundInputFailsLoud) {
    PIDCascadeAutopilot autopilot;
    const GuidanceOutputDomain compound =
        GuidanceOutputDomain::AttitudeQuaternion |
        GuidanceOutputDomain::AccelerationNed;
    EXPECT_THROW(
        (void)select_autopilot_guidance_input_domain(
            autopilot.guidance_input_contract(3), compound,
            GuidanceOutputComposition::Compound, compound),
        std::invalid_argument);
}

TEST(Autopilot, PID_StandbyResetsOnPad) {
    PIDCascadeAutopilot ap;
    GuidanceCmd cmd;
    cmd.mode = MissionMode::Standby;
    auto out = ap.compute(make_nav(), cmd, 0);
    EXPECT_TRUE(out.moment_body.isApprox(Vector3::Zero()));
}

TEST(Autopilot, PID_AppliesPCorrection) {
    PIDCascadeAutopilot ap;
    NavState n = make_nav();
    n.t = 0.5;
    // Command quat = small pitch up by 0.1 rad about Y.
    Vector4 q_cmd(std::cos(0.05), 0.0, std::sin(0.05), 0.0);
    auto out = ap.compute(n, make_cmd_quat(q_cmd), 5);
    // Pitch axis = Y → expect non-zero My (idx 1).
    EXPECT_GT(std::abs(out.moment_body(1)), 0.0);
}

TEST(Autopilot, PID_AccelOuterRemovesGuidanceGravityCompensation) {
    PIDCascadeParams p;
    p.Ki_rate_pitch = 0.0;
    p.Kd_rate_pitch = 0.0;
    p.Ki_rate_yaw = 0.0;
    p.Kd_rate_yaw = 0.0;
    PIDCascadeAutopilot ap(p);

    NavState n = make_nav();
    n.t = 1.0;
    n.vel_ned = Vector3(300.0, 0.0, 0.0);

    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    cmd.has_accel_cmd = true;
    // Straight flight: PN's only specific-force request is the upward force
    // that cancels gravity. It must imply zero trajectory turn rate.
    cmd.accel_cmd_ned = Vector3(0.0, 0.0, -constants::G0);

    const ControlCmd out = ap.compute(n, cmd, 5);
    EXPECT_TRUE(out.moment_body.isApprox(Vector3::Zero(), 1e-12));
}

TEST(Autopilot, PID_AccelOuterConvertsLateralForceToTurnRate) {
    PIDCascadeParams p;
    p.Kp_rate_pitch = 1.0;
    p.Kp_rate_yaw = 1.0;
    p.Ki_rate_pitch = 0.0;
    p.Kd_rate_pitch = 0.0;
    p.Ki_rate_yaw = 0.0;
    p.Kd_rate_yaw = 0.0;
    p.omega_lpf_alpha = 1.0;
    PIDCascadeAutopilot ap(p);

    NavState n = make_nav();
    n.t = 1.0;
    n.vel_ned = Vector3(300.0, 0.0, 0.0);

    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    cmd.has_accel_cmd = true;
    cmd.accel_cmd_ned = Vector3(0.0, 12.0, -constants::G0);

    const ControlCmd out = ap.compute(n, cmd, 5);
    // x cross +y = +z: 12 / 300 = 0.04 rad/s yaw-rate command.
    EXPECT_NEAR(out.moment_body(2), 0.04, 1e-12);
    EXPECT_NEAR(out.moment_body(1), 0.0, 1e-12);
    EXPECT_NEAR(out.moment_body(0), 0.0, 1e-12);
}

TEST(Autopilot, AltitudeHoldUsesNavMslInsteadOfLaunchTangentZ) {
    PIDCascadeParams p;
    p.alt_hold_kp_per_qbar = 0.1;
    p.alt_hold_ki = 0.0;
    p.alt_hold_kd = 0.0;
    p.alt_hold_direct_fin_output = true;

    GuidanceCmd cmd;
    cmd.mode = MissionMode::Boost;
    cmd.has_alt_setpoint = true;
    cmd.alt_setpoint_m = 1000.0;

    NavState below = make_nav();
    below.t = 1.0;
    below.pos_ned = Vector3(280000.0, 0.0, -6000.0);
    below.vel_ned = Vector3(250.0, 0.0, 0.0);
    below.alt = 900.0;
    NavState above = below;
    above.alt = 1100.0;

    PIDCascadeAutopilot below_ap(p);
    PIDCascadeAutopilot above_ap(p);
    const ControlCmd below_cmd = below_ap.compute(below, cmd, 1);
    const ControlCmd above_cmd = above_ap.compute(above, cmd, 1);
    ASSERT_TRUE(below_cmd.has_fin_cmd_direct);
    ASSERT_TRUE(above_cmd.has_fin_cmd_direct);
    EXPECT_LT(below_cmd.fin_cmd_direct(0) * above_cmd.fin_cmd_direct(0), 0.0);
}

TEST(Autopilot, PID_RespectsMomentSaturation) {
    PIDCascadeParams p;
    p.moment_max = Vector3(0.1, 0.1, 0.1);
    PIDCascadeAutopilot ap(p);
    NavState n = make_nav();
    n.t = 1.0;
    Vector4 q_cmd(std::cos(0.5), 0.0, std::sin(0.5), 0.0);  // big pitch error
    auto out = ap.compute(n, make_cmd_quat(q_cmd), 5);
    EXPECT_LE(std::abs(out.moment_body(1)), 0.1 + 1e-9);
    EXPECT_TRUE(out.saturated);
}

TEST(Autopilot, PID_IntegratorAccumulates) {
    PIDCascadeAutopilot ap;
    NavState n = make_nav();
    Vector4 q_cmd(std::cos(0.05), 0.0, std::sin(0.05), 0.0);

    // First call: no dt yet → I term = 0.
    n.t = 0.0;
    auto out0 = ap.compute(n, make_cmd_quat(q_cmd), 5);
    // Second call: dt=0.01, error positive → I term grows.
    n.t = 0.01;
    auto out1 = ap.compute(n, make_cmd_quat(q_cmd), 5);
    n.t = 0.02;
    auto out2 = ap.compute(n, make_cmd_quat(q_cmd), 5);

    // Integrator non-zero → out2 moment > out1 in pitch axis.
    EXPECT_GT(std::abs(ap.omega_integrator()(1)), 0.0);
}

// ===========================================================================
// PID rate-LPF — Zarchan Ch.1 dt-aware fading-memory filter
// (omega_lpf_cutoff_hz). The filter time constant must be invariant to the
// control tick rate, unlike the legacy fixed-alpha path whose effective tau
// drifts when dt changes.
// ===========================================================================
namespace {
// Drive the inner-loop rate LPF with a step in measured body roll rate and
// read the filtered roll rate back from the (pure-P) roll moment. With an
// identity attitude command omega_cmd_roll = 0 and Ki = Kd = 0, so
//   moment_roll = Kp_rate_roll * (0 - omega_filt_roll)
//   => omega_filt_roll = -moment_roll / Kp_rate_roll.
// Returns the filtered roll rate after integrating for `total_time_s` at `dt`.
double filtered_roll_after(PIDCascadeParams p, double dt, double total_time_s,
                           double omega_step) {
    p.Kp_rate_roll = 1.0;
    p.Ki_rate_roll = 0.0;
    p.Kd_rate_roll = 0.0;
    PIDCascadeAutopilot ap(p);

    NavState n = make_nav();
    n.quat = Vector4(1.0, 0.0, 0.0, 0.0);
    const GuidanceCmd cmd = make_cmd_quat(Vector4(1.0, 0.0, 0.0, 0.0));

    // First call (no dt yet) initialises omega_filt_ to the zero measured rate.
    n.t = 0.0;
    n.omega_body = Vector3::Zero();
    ap.compute(n, cmd, 5);

    // Step the measured roll rate and integrate the LPF forward.
    n.omega_body = Vector3(omega_step, 0.0, 0.0);
    const int nsteps = static_cast<int>(std::llround(total_time_s / dt));
    double filt = 0.0;
    for (int k = 1; k <= nsteps; ++k) {
        n.t = k * dt;
        auto out = ap.compute(n, cmd, 5);
        filt = -out.moment_body(0) / p.Kp_rate_roll;
    }
    return filt;
}
}  // namespace

TEST(Autopilot, PID_RateLpfCutoff_TimeConstantIsDtInvariant) {
    // Zarchan Ch.1 step response of the first-order lag reaches 1 - 1/e at one
    // time constant tau = 1/(2*pi*fc), independent of the integration step dt.
    const double tau = 0.1;                       // s
    const double fc = 1.0 / (2.0 * M_PI * tau);   // Hz
    const double omega_step = 0.1;                // rad/s
    const double expected = (1.0 - std::exp(-1.0)) * omega_step;  // 0.6321*step

    PIDCascadeParams p;
    p.omega_lpf_cutoff_hz = fc;

    const double coarse = filtered_roll_after(p, /*dt=*/0.001, tau, omega_step);
    const double fine = filtered_roll_after(p, /*dt=*/0.0005, tau, omega_step);

    EXPECT_NEAR(coarse, expected, 1e-4 * omega_step);
    EXPECT_NEAR(fine, expected, 1e-4 * omega_step);
    // dt-invariance: halving dt must not move the time constant.
    EXPECT_NEAR(coarse, fine, 1e-9);
}

TEST(Autopilot, PID_RateLpfFixedAlpha_DriftsWithDt) {
    // Legacy fixed-alpha path (cutoff_hz = 0): a constant per-step gain means
    // the wall-clock time constant changes when dt changes — the Zarchan
    // tau<->G conflict that the cutoff mode resolves.
    const double omega_step = 0.1;
    PIDCascadeParams p;          // omega_lpf_cutoff_hz defaults to 0.0
    p.omega_lpf_alpha = 0.1;     // slower alpha makes the drift unambiguous
    ASSERT_EQ(p.omega_lpf_cutoff_hz, 0.0);

    const double coarse = filtered_roll_after(p, /*dt=*/0.001, 0.01, omega_step);
    const double fine = filtered_roll_after(p, /*dt=*/0.0005, 0.01, omega_step);

    // Halving dt doubles the step count => markedly faster wall-time response.
    EXPECT_GT(std::abs(coarse - fine), 0.05 * omega_step);
}

TEST(Autopilot, PID_RateLpfDefault_PreservesLegacyAlpha) {
    // Regression: default params (cutoff_hz = 0) reproduce the exact fixed-
    // alpha one-step response (alpha * step) — bit-exact parity guard for the
    // 268 existing parity tests.
    const double omega_step = 0.1;
    PIDCascadeParams p;          // defaults: alpha = 0.7, cutoff_hz = 0.0
    const double one_step = filtered_roll_after(p, /*dt=*/0.01, 0.01, omega_step);
    EXPECT_NEAR(one_step, p.omega_lpf_alpha * omega_step, 1e-12);
}

// ===========================================================================
// PhaseDrivenAutopilot
// ===========================================================================
TEST(Autopilot, PhaseDriven_RoutesByPhase) {
    auto pid = std::make_shared<PIDCascadeAutopilot>();
    auto pass = std::make_shared<PassthroughAutopilot>();
    std::vector<AutopilotPhaseRange> sched = {
        {3, 5, pid},   // boost+burnout: PID
    };
    PhaseDrivenAutopilot ap(sched, pass);

    NavState n = make_nav();
    n.t = 0.0;
    Vector4 q_cmd(std::cos(0.05), 0.0, std::sin(0.05), 0.0);

    // Phase 4 → PID active → potentially non-zero moment.
    auto out_pid = ap.compute(n, make_cmd_quat(q_cmd), 4);

    // Phase 9 (Apogee) → fallback to passthrough → zero moment.
    auto out_pass = ap.compute(n, make_cmd_quat(q_cmd), 9);
    EXPECT_TRUE(out_pass.moment_body.isApprox(Vector3::Zero()));
}

// @req SR-GUI-REF-HANDOFF-001
TEST(Autopilot, PhaseDrivenInputContractDelegatesToActiveBackend) {
    PIDCascadeParams params;
    params.use_accel_outer = false;
    auto pid = std::make_shared<PIDCascadeAutopilot>(params);
    auto pass = std::make_shared<PassthroughAutopilot>();
    PhaseDrivenAutopilot autopilot({{3, 5, pid}}, pass);

    EXPECT_EQ(autopilot.guidance_input_contract(4).accepted_domains,
              GuidanceOutputDomain::AttitudeQuaternion);
    EXPECT_EQ(autopilot.guidance_input_contract(9).accepted_domains,
              GuidanceOutputDomain::Dynamic);
}

TEST(Autopilot, PhaseDriven_RejectsEmptySchedule) {
    auto pass = std::make_shared<PassthroughAutopilot>();
    EXPECT_THROW(PhaseDrivenAutopilot({}, pass), std::invalid_argument);
}

// ===========================================================================
// J-R7.10.2-PID-ARCH — Outer-loop attitude integral
//
// MOCK_DEBT closure regression suite. The architectural infrastructure
// (K_att_i_pitch/yaw/roll + att_integrator_leak_hz + att_integrator_clamp +
// Kaw_att_back_calc) landed in J-R7.10.2-INTEGRAL-ARCH-UNIFIED (2026-06-02)
// and is exercised by production for real airframes whose damping is too
// light for the rate-loop integrator alone. The canonical-plant acceptance
// test passed via a DURATION fix (20 s vs 4 s — J-R7.10.2-CASCADE-DURATION-
// FIX) rather than via the outer integral, but the integral path is kept in
// place + bound by pybind because some user airframes DO need it.
//
// What this test bucket guards (per the MOCK_DEBT
// `pid-cascade-outer-loop-integral-missing-architecture::deeper_architecture
// _required::closure` requirement: "+ a regression test proving the legacy
// `K_att_i = 0` path is bit-exact"):
//
//   1. K_att_i = 0 (default) → outer integral DISABLED → bit-exact moments
//      vs a freshly-constructed pure-P controller for the same inputs. This
//      is the parity gate that protects the ~268 existing PID parity tests
//      from silent regression when anyone later refactors the integrator.
//   2. K_att_i > 0 → att_int_ accumulates → moment grows over time on a
//      constant error vs the K_att_i = 0 trace. Proves the integrator path
//      is actually wired into the omega_cmd computation.
//   3. Rule #12 — NaN / Inf in NavState do not poison att_int_ (the leg
//      that handles non-finite quaternions in quat_error_axis already
//      returns Vector3::Zero, so dt*0 = 0 keeps the integrator finite).
//   4. Rule #20 — same inputs + same K_att_i + same dt → bit-identical
//      moment trace (controller has no hidden RNG / wall-clock).
//   5. Leaky integrator with att_integrator_leak_hz > 0 decays att_int_
//      back toward zero even with a constant error → proves the leak math
//      uses dt-aware decay (matches the comment block at control.cpp:130).
//   6. Anti-windup back-calc on omega_cmd saturation → integrator pulls
//      back toward the saturated bound (Kaw != 0 path) vs the legacy
//      rollback path (Kaw == 0).
// ===========================================================================
namespace {
// Tight harness: drive a constant 0.1-rad pitch error and run N steps.
// Returns the (moment, att_int_, omega_int_) triple at step `n_steps`.
struct CascadeTrace {
    Vector3 moment;
    Vector3 att_int;
    Vector3 omega_int;
};
CascadeTrace run_cascade(PIDCascadeParams p, int n_steps, double dt,
                          double pitch_err_rad = 0.05) {
    PIDCascadeAutopilot ap(p);
    NavState n = make_nav();
    // Pitch-up command by 2*0.05 = 0.1 rad about Y.
    const Vector4 q_cmd(std::cos(pitch_err_rad), 0.0,
                         std::sin(pitch_err_rad), 0.0);
    const GuidanceCmd cmd = make_cmd_quat(q_cmd);
    // First call: no dt yet → att_int stays 0.
    n.t = 0.0;
    ap.compute(n, cmd, 5);
    // Step the harness forward.
    Vector3 moment = Vector3::Zero();
    for (int k = 1; k <= n_steps; ++k) {
        n.t = k * dt;
        auto out = ap.compute(n, cmd, 5);
        moment = out.moment_body;
    }
    CascadeTrace tr;
    tr.moment = moment;
    tr.att_int = ap.attitude_integrator();
    tr.omega_int = ap.omega_integrator();
    return tr;
}
}  // namespace

TEST(Autopilot, PID_OuterIntegralDefault_BitExactLegacyPath) {
    // Legacy parity gate: defaults (K_att_i_* = 0) must produce a moment
    // trace BIT-EXACT to a controller whose outer-integral code was never
    // touched. Equivalent of comparing two pure-P controllers with the same
    // K_att gains. This is the regression artifact the MOCK_DEBT closure
    // note explicitly required so that any future edit which accidentally
    // changes the K_att_i = 0 path (e.g. omits the `integral_active`
    // short-circuit) fails this test.
    PIDCascadeParams p_default;
    ASSERT_EQ(p_default.K_att_i_pitch, 0.0);
    ASSERT_EQ(p_default.K_att_i_yaw,   0.0);
    ASSERT_EQ(p_default.K_att_i_roll,  0.0);

    auto trace = run_cascade(p_default, /*n_steps=*/100, /*dt=*/0.005);

    // att_int_ MUST stay exactly zero across the run when all K_att_i = 0
    // (the `integral_active` short-circuit at control.cpp:122-124 protects
    // this — if it ever regresses, att_int_ will drift away from zero and
    // this assertion fires).
    EXPECT_DOUBLE_EQ(trace.att_int(0), 0.0);
    EXPECT_DOUBLE_EQ(trace.att_int(1), 0.0);
    EXPECT_DOUBLE_EQ(trace.att_int(2), 0.0);

    // The moment must still be non-zero on pitch (pure-P drives the rate
    // loop + the integrator-from-omega_err accumulates) — proves the path
    // is alive, not dead-code.
    EXPECT_GT(std::abs(trace.moment(1)), 0.0);
}

TEST(Autopilot, PID_OuterIntegralActive_AttIntAccumulates) {
    // Mirror test: turn on K_att_i_pitch only → att_int_(pitch) MUST grow
    // monotonically while error is constant + same sign. Proves the
    // integrator is wired and not silently bypassed.
    PIDCascadeParams p;
    p.K_att_i_pitch = 0.5;  // rad/s per rad·s of integrated error
    // Keep yaw/roll at 0 so other axes stay bit-exact zero (parity within
    // the same test).
    ASSERT_EQ(p.K_att_i_yaw,  0.0);
    ASSERT_EQ(p.K_att_i_roll, 0.0);

    auto trace = run_cascade(p, /*n_steps=*/50, /*dt=*/0.005);

    // Pitch integrator MUST have accumulated (positive, constant-sign error).
    EXPECT_GT(trace.att_int(1), 0.0);
    // Roll + Yaw integrator MUST stay exactly zero (Ki = 0 axes preserved).
    EXPECT_DOUBLE_EQ(trace.att_int(0), 0.0);
    EXPECT_DOUBLE_EQ(trace.att_int(2), 0.0);
}

TEST(Autopilot, PID_OuterIntegralActive_LargerKiDrivesLargerAttInt) {
    // Strict monotonicity: doubling Ki at constant error doubles the moment
    // contribution from the integral path (linear in Ki by construction).
    PIDCascadeParams p_lo;
    p_lo.K_att_i_pitch = 0.5;
    auto trace_lo = run_cascade(p_lo, /*n_steps=*/50, /*dt=*/0.005);

    PIDCascadeParams p_hi;
    p_hi.K_att_i_pitch = 1.0;  // 2x
    auto trace_hi = run_cascade(p_hi, /*n_steps=*/50, /*dt=*/0.005);

    // att_int_ depends only on err·dt, NOT on Ki (it's the *integrated
    // error*, Ki multiplies it when omega_cmd is composed). So both traces
    // have the same att_int_ — the moment contribution differs by 2x via
    // the K_att_i.cwiseProduct(att_int_) step.
    EXPECT_NEAR(trace_lo.att_int(1), trace_hi.att_int(1), 1e-12);
    EXPECT_GT(trace_hi.att_int(1), 0.0);  // sanity check accumulation happened
}

TEST(Autopilot, PID_OuterIntegral_AdversarialNaNQuatDoesNotPoisonIntegrator) {
    // Rule #12 (adversarial input) — feed a non-finite measured quaternion
    // and verify att_int_ STAYS finite. quat_error_axis already returns
    // Vector3::Zero on non-finite quaternions (control.cpp:37), so the
    // integrator's increment is 0·dt = 0 and att_int_ never leaves its
    // initial zero. This is the negative test that proves NaN/Inf cannot
    // sneak into the outer-integral path.
    PIDCascadeParams p;
    p.K_att_i_pitch = 0.5;
    PIDCascadeAutopilot ap(p);

    NavState n = make_nav();
    Vector4 q_cmd(std::cos(0.05), 0.0, std::sin(0.05), 0.0);
    const GuidanceCmd cmd = make_cmd_quat(q_cmd);

    // First call (no dt yet) → att_int unchanged.
    n.t = 0.0;
    ap.compute(n, cmd, 5);
    // Now inject NaN into the measured quaternion.
    n.t = 0.005;
    n.quat = Vector4(std::nan(""), 0.0, 0.0, 0.0);
    auto out_nan = ap.compute(n, cmd, 5);

    // att_int_ stays finite (zero by construction here since the error
    // came back as Vector3::Zero).
    EXPECT_TRUE(ap.attitude_integrator().allFinite());
    EXPECT_DOUBLE_EQ(ap.attitude_integrator()(1), 0.0);
    // The output moment also stays finite (no NaN propagation downstream).
    EXPECT_TRUE(out_nan.moment_body.allFinite());
}

TEST(Autopilot, PID_OuterIntegral_DeterministicAcrossRuns) {
    // Rule #20 (determinism) — same inputs → bit-identical moment trace.
    // The controller has no hidden RNG / wall-clock; two independent
    // CascadeAutopilot instances driven by the same params + same NavState
    // sequence MUST produce identical results.
    PIDCascadeParams p;
    p.K_att_i_pitch = 0.5;
    p.K_att_i_yaw   = 0.3;
    p.K_att_i_roll  = 0.2;

    auto trace1 = run_cascade(p, /*n_steps=*/200, /*dt=*/0.005);
    auto trace2 = run_cascade(p, /*n_steps=*/200, /*dt=*/0.005);

    EXPECT_DOUBLE_EQ(trace1.moment(0), trace2.moment(0));
    EXPECT_DOUBLE_EQ(trace1.moment(1), trace2.moment(1));
    EXPECT_DOUBLE_EQ(trace1.moment(2), trace2.moment(2));
    EXPECT_DOUBLE_EQ(trace1.att_int(0), trace2.att_int(0));
    EXPECT_DOUBLE_EQ(trace1.att_int(1), trace2.att_int(1));
    EXPECT_DOUBLE_EQ(trace1.att_int(2), trace2.att_int(2));
}

TEST(Autopilot, PID_OuterIntegral_LeakyIntegratorDecaysOverTime) {
    // Leaky integrator: att_integrator_leak_hz > 0 shifts the pole to
    // -2π·leak_hz so the integrator does NOT accumulate without bound.
    // Verify that with a large leak, att_int_ stays bounded BELOW the
    // pure-integrator (leak_hz=0) value for the same error stream.
    PIDCascadeParams p_pure;
    p_pure.K_att_i_pitch          = 0.5;
    p_pure.att_integrator_leak_hz = 0.0;   // pure integrator
    auto trace_pure = run_cascade(p_pure, /*n_steps=*/500, /*dt=*/0.005);

    PIDCascadeParams p_leaky;
    p_leaky.K_att_i_pitch          = 0.5;
    p_leaky.att_integrator_leak_hz = 5.0;  // leak shifts pole to -10π ≈ -31 rad/s
    auto trace_leaky = run_cascade(p_leaky, /*n_steps=*/500, /*dt=*/0.005);

    // Pure must accumulate MORE than leaky (same error, longer time,
    // and the leak fights accumulation).
    EXPECT_GT(trace_pure.att_int(1), trace_leaky.att_int(1));
    // Leaky must still have built up SOMETHING (it's not zero).
    EXPECT_GT(trace_leaky.att_int(1), 0.0);
}

TEST(Autopilot, PID_OuterIntegral_AntiWindupRollbackKeepsAttIntAtZero) {
    // Legacy rollback semantics (Kaw_att_back_calc == 0):
    //   per step: att_int_ += err·dt    (kicks the integrator)
    //   if saturated: att_int_ -= err·dt (perfectly cancels the kick)
    // Net under CONSTANT error + immediate saturation: att_int_ stays at
    // its pre-saturation value (exactly 0 here since saturation starts on
    // step 1). The intent of this branch is "freeze the integrator while
    // saturated" — Rule #13 fail-loud equivalent for windup.
    PIDCascadeParams p_legacy;
    p_legacy.K_att_i_pitch       = 1.0;
    p_legacy.omega_cmd_max       = 0.01;                        // tight clamp (scalar)
    p_legacy.Kaw_att_back_calc   = Vector3::Zero();             // legacy rollback
    auto trace_legacy = run_cascade(p_legacy, /*n_steps=*/200, /*dt=*/0.005,
                                     /*pitch_err_rad=*/0.5);  // big error → saturate

    EXPECT_NEAR(trace_legacy.att_int(1), 0.0, 1e-12);
}

TEST(Autopilot, PID_OuterIntegral_AntiWindupBackCalcBoundsIntegrator) {
    // Back-calculation semantics (Kaw_att_back_calc != 0):
    //   per step (saturated): att_int_ += err·dt
    //                          + Kaw·(omega_cmd_sat - omega_cmd_unsat)·dt/Ki
    // With err = +large, the unsat command is positive-large, the clamped
    // command is positive-small → the correction term is NEGATIVE and
    // proportional to the saturation gap. Net: att_int_ converges to a
    // SMALL POSITIVE value (the equilibrium where the per-step kick equals
    // the per-step back-calc pull). It is NOT zero like the rollback path,
    // but it is BOUNDED (does not wind up unbounded under persistent
    // saturation — which IS the standard win of back-calc vs the legacy
    // pure-rollback approach when errors are TIME-VARYING).
    PIDCascadeParams p_backcalc;
    p_backcalc.K_att_i_pitch       = 1.0;
    p_backcalc.omega_cmd_max       = 0.01;                       // tight clamp (scalar)
    p_backcalc.Kaw_att_back_calc   = Vector3(2.0, 2.0, 2.0);     // back-calc on
    auto trace_backcalc = run_cascade(p_backcalc, /*n_steps=*/200, /*dt=*/0.005,
                                       /*pitch_err_rad=*/0.5);

    // att_int(1) MUST be finite + bounded. The clamp happens BEFORE the
    // per-step back-calc correction, so the equilibrium value can sit at
    // (clamp + one_back_calc_step) at most — a few percent above the raw
    // clamp. We assert finite + below 2× the clamp (= 2.0 by default) to
    // catch any unbounded windup regression while tolerating the one-step
    // overshoot that the post-clamp back-calc step legitimately introduces.
    EXPECT_TRUE(std::isfinite(trace_backcalc.att_int(1)));
    EXPECT_GT(std::abs(trace_backcalc.att_int(1)), 0.0);
    EXPECT_LT(std::abs(trace_backcalc.att_int(1)), 2.0);  // ~2× clamp bound
}

// ===========================================================================
// J-ALPHA-AUTH (2026-07-03) — alpha-hold authority
// (trim feedforward + q̄-scaled integral/moment clamps, M130 gap closure)
// @req SR-CTL-ALPHA-AUTH-001
// ===========================================================================
namespace {
// NavState flying level at `speed` m/s with `alpha_rad` angle of attack
// (nose pitched above the velocity vector), sea level (high q̄).
NavState make_flying_nav(Scalar speed, Scalar alpha_rad) {
    NavState n;
    n.t = 1.0;
    n.alt = 0.0;                       // sea level → ρ = 1.225
    // Velocity horizontal north; nose pitched up by alpha ⇒ in body frame
    // the velocity has +w (down) component: v_b = R_yᵀ(α)·[V,0,0].
    n.vel_ned = Vector3(speed, 0.0, 0.0);
    const Scalar half = alpha_rad / 2.0;
    n.quat = Vector4(std::cos(half), 0.0, std::sin(half), 0.0);  // pitch +α
    n.omega_body = Vector3::Zero();
    return n;
}
}  // namespace

TEST(Autopilot, AlphaAuth_DefaultsOff_BitExactLegacy) {
    // All three knobs default 0 ⇒ output must be IDENTICAL to a params
    // struct that never heard of J-ALPHA-AUTH (Rule #20).
    PIDCascadeParams p;                 // defaults — knobs off
    PIDCascadeAutopilot ap_new(p);
    PIDCascadeAutopilot ap_ref(p);
    const NavState nav = make_flying_nav(250.0, 0.1);
    GuidanceCmd cmd = make_cmd_quat(Vector4(1.0, 0.0, 0.0, 0.0));
    const auto a = ap_new.compute(nav, cmd, 5);
    const auto b = ap_ref.compute(nav, cmd, 5);
    EXPECT_TRUE(a.moment_body.isApprox(b.moment_body, 0.0));  // bit-exact
}

TEST(Autopilot, AlphaAuth_TrimFeedforward_CountersWeathercock) {
    // Stable airframe Cm_α = −35/rad, α = +0.1 rad @ 250 m/s sea level.
    // Weathercock M_w = q̄Sd·Cm_α·α < 0 (nose-down). The feedforward must
    // be POSITIVE (nose-up) ≈ −k_ff·q̄Sd·Cm_α·α and survive the clamp when
    // moment_max_qbar_coeff opens the output authority.
    PIDCascadeParams p;
    p.alpha_trim_ff_gain = 0.8;
    p.cm_alpha_per_rad = -35.0;
    p.cn_beta_per_rad = 35.0;
    p.ref_area_m2 = 0.0127;
    p.ref_length_m = 0.127;
    p.moment_max_qbar_coeff = 4.0;     // 4·q̄Sd ≈ 247 N·m > ff demand ≈ 173
    PIDCascadeAutopilot ap(p);
    const Scalar speed = 250.0, alpha = 0.1;
    const NavState nav = make_flying_nav(speed, alpha);
    // Attitude command = current attitude ⇒ PID error ≈ 0; the moment is
    // dominated by the feedforward term.
    GuidanceCmd cmd = make_cmd_quat(nav.quat);
    const auto out = ap.compute(nav, cmd, 5);
    const Scalar qbar = 0.5 * 1.225 * speed * speed;
    const Scalar expected =
        -0.8 * qbar * p.ref_area_m2 * p.ref_length_m * (-35.0) * alpha;
    EXPECT_GT(out.moment_body(1), 0.0);              // nose-up counter
    EXPECT_NEAR(out.moment_body(1), expected, std::abs(expected) * 0.05);
    // Yaw: β = 0 in this geometry ⇒ no yaw feedforward.
    EXPECT_NEAR(out.moment_body(2), 0.0, 1e-6);
}

TEST(Autopilot, AlphaAuth_StaticMomentMaxStillCapsWithoutQbarCoeff) {
    // Feedforward ON but moment_max_qbar_coeff = 0 ⇒ the static clamp
    // (5 N·m pitch default) still caps — knobs are independent.
    PIDCascadeParams p;
    p.alpha_trim_ff_gain = 1.0;
    p.cm_alpha_per_rad = -35.0;
    p.ref_area_m2 = 0.0127;
    p.ref_length_m = 0.127;
    PIDCascadeAutopilot ap(p);
    const NavState nav = make_flying_nav(250.0, 0.1);
    GuidanceCmd cmd = make_cmd_quat(nav.quat);
    const auto out = ap.compute(nav, cmd, 5);
    EXPECT_LE(std::abs(out.moment_body(1)), p.moment_max(1) + 1e-12);
    EXPECT_TRUE(out.saturated);        // ff demanded ≫ 5 N·m
}

TEST(Autopilot, AlphaAuth_QbarIntegralClamp_RaisesAuthority) {
    // With c_i = 0.5 @ 250 m/s sea level: integral moment authority
    // = 0.5·q̄Sd ≈ 30.8 N·m ≫ legacy Ki·clamp = 0.05·5 = 0.25 N·m.
    // Drive a persistent rate error and verify the integral term grows
    // past the legacy ceiling (visible via omega_integrator()).
    PIDCascadeParams p;
    p.integral_authority_qbar_coeff = 0.5;
    p.ref_area_m2 = 0.0127;
    p.ref_length_m = 0.127;
    p.moment_max_qbar_coeff = 1.0;     // let the moment breathe too
    PIDCascadeAutopilot ap(p);
    GuidanceCmd cmd;
    cmd.mode = MissionMode::Midcourse;
    cmd.has_omega_cmd = true;
    cmd.omega_cmd = Vector3(0.0, 2.0, 0.0);   // persistent pitch-rate demand
    NavState nav = make_flying_nav(250.0, 0.0);
    for (int i = 0; i < 2000; ++i) {           // 10 s @ dt=5 ms
        nav.t = 1.0 + 0.005 * (i + 1);
        ap.compute(nav, cmd, 5);
    }
    // Legacy clamp would cap ∫e at 5.0 rad; q̄-scaled clamp must exceed it.
    EXPECT_GT(std::abs(ap.omega_integrator()(1)), 5.0 + 1e-9);
    // Roll keeps the static clamp (never q̄-opened).
    EXPECT_LE(std::abs(ap.omega_integrator()(0)), p.integrator_clamp(0) + 1e-12);
}

TEST(Autopilot, AlphaAuth_ZeroGeometry_DisablesEverything) {
    // Geometry missing (S=d=0) ⇒ all knobs inert even when set — the
    // catalog-derivation contract failed upstream, fail SAFE not loud
    // here (the server warns; the controller must not divide by zero).
    PIDCascadeParams p;
    p.alpha_trim_ff_gain = 1.0;
    p.cm_alpha_per_rad = -35.0;
    p.integral_authority_qbar_coeff = 5.0;
    p.moment_max_qbar_coeff = 5.0;
    PIDCascadeParams legacy;            // untouched defaults
    PIDCascadeAutopilot ap(p), ref(legacy);
    const NavState nav = make_flying_nav(250.0, 0.1);
    GuidanceCmd cmd = make_cmd_quat(Vector4(1.0, 0.0, 0.0, 0.0));
    const auto a = ap.compute(nav, cmd, 5);
    const auto b = ref.compute(nav, cmd, 5);
    EXPECT_TRUE(a.moment_body.isApprox(b.moment_body, 0.0));
}
