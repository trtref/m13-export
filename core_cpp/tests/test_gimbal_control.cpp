// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_gimbal_control.cpp — Unit tests for the PI
// controller wrapping `GimbalDynamics` (J-R11.3.2). See
// `gimbal_control.hpp` for the algorithm derivation and references
// (Hilkert 2008 §III, Garnell §12.3, Zarchan §16.3, Bohn & Atherton
// 1995 conditional integration).
//
// @req SR-DSN-GIMBAL-CTRL-001

#include "jihad/gnc/gimbal_control.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

constexpr Scalar PI = 3.14159265358979323846;

// Default tactical-seeker mechanical gimbal — copied from
// `test_gimbal_dynamics.cpp` for cross-test consistency. ω_n = 20
// rad/s, ζ = 0.25 (under-damped) on each axis with 5 rad/s slew /
// 50 rad/s² accel / ±90° az / ±60° el envelopes.
GimbalSpec make_seeker_gimbal()
{
    GimbalSpec s;
    s.axis_inertia_kg_m2         = {0.005, 0.005};
    s.damping_coefficient_Nms    = {0.05,  0.05};
    s.spring_constant_Nm_per_rad = {2.0,   2.0};
    s.slew_rate_max_rad_s        = {5.0,   5.0};
    s.accel_max_rad_s2           = {50.0,  50.0};
    s.cross_coupling_factor      = 0.0;
    s.body_isolation_factor      = 0.95;
    s.angle_limit_rad            = {PI / 2.0, PI / 3.0};
    return s;
}

GimbalControlSpec make_default_control_spec()
{
    GimbalControlSpec s;
    s.kp_az = 100.0;
    s.ki_az = 30.0;
    s.kp_el = 100.0;
    s.ki_el = 30.0;
    s.integrator_clamp = 0.5;
    s.dynamics = make_seeker_gimbal();
    return s;
}

}  // namespace

// ---------------------------------------------------------------------------
// TRACKING / SLEWING VERDICT (tests 1–2)
// ---------------------------------------------------------------------------

TEST(GimbalControl, StepWithZeroErrorReturnsTracking)
{
    // Target = current angle (0, 0) ⇒ err ≈ 0 ⇒ no integrator
    // motion ⇒ dynamics step does nothing ⇒ verdict Tracking.
    const GimbalControlSpec spec = make_default_control_spec();
    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 0.0;
    in.target_el_rad = 0.0;
    in.dt_s = 0.005;

    const auto r = step_gimbal_control(spec, st, in);

    EXPECT_EQ(r.verdict, GimbalControlVerdict::Tracking);
    EXPECT_NEAR(r.error_az_rad, 0.0, 1e-12);
    EXPECT_NEAR(r.error_el_rad, 0.0, 1e-12);
}

TEST(GimbalControl, StepWithLargeErrorReturnsSlewing)
{
    // Target = 30° az, current = 0 ⇒ |err| = 0.52 rad ≫ 1°
    // tracking threshold ⇒ verdict promoted from Tracking to
    // Slewing. (The dynamics verdict can still be Nominal — the
    // controller is healthy, it just hasn't arrived yet.)
    const GimbalControlSpec spec = make_default_control_spec();
    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 30.0 * PI / 180.0;
    in.target_el_rad = 0.0;
    in.dt_s = 0.005;

    const auto r = step_gimbal_control(spec, st, in);

    EXPECT_TRUE(r.verdict == GimbalControlVerdict::Slewing ||
                r.verdict == GimbalControlVerdict::Saturated);
    EXPECT_GT(std::fabs(r.error_az_rad), 1.0 * PI / 180.0);
}

// ---------------------------------------------------------------------------
// INTEGRATOR DYNAMICS (tests 3–5)
// ---------------------------------------------------------------------------

TEST(GimbalControl, IntegratorAccumulatesErrorOverTime)
{
    // Drive a sustained positive error every step. The integrator
    // should build up monotonically (until it hits the clamp).
    // Use a SMALL non-zero target (1 rad) and tiny gains so the
    // angle barely moves and the err stays close to its initial
    // value for the duration of the test.
    GimbalControlSpec spec = make_default_control_spec();
    // Disable spring so the angle doesn't get pulled back to 0
    // (we want a clean constant-err scenario to inspect the
    // integral accumulation, with no spring overshoot).
    spec.dynamics.spring_constant_Nm_per_rad = {0.0, 0.0};
    // Tight clamp so the test triggers it cleanly.
    spec.integrator_clamp = 0.01;
    spec.kp_az = 0.0;  // pure-integrator probe (P removed)
    spec.ki_az = 1.0;

    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 1.0;  // big target so err stays positive
    in.dt_s = 0.001;

    Scalar last_integrator = 0.0;
    for (int i = 0; i < 5; ++i) {
        const auto r = step_gimbal_control(spec, st, in);
        (void)r;
        EXPECT_GT(st.integrator_az, last_integrator - 1e-12);
        last_integrator = st.integrator_az;
    }
    // After 5 steps with dt=0.001 and err ≈ 1.0, the integrator
    // should be ~0.005 (5 · 0.001 · 1.0), well below the 0.01
    // clamp, so it should have accumulated without saturating.
    // Tolerance 1e-6 accommodates the tiny drift in err caused
    // by the gimbal angle moving by O(1e-5) rad over 5 steps
    // under the residual Ki torque (= integrator · ki).
    EXPECT_NEAR(st.integrator_az, 0.005, 1e-6);

    // Run ~100 more steps until the integrator saturates at the
    // clamp value. The clamp is reached around step 10
    // (10 · 0.001 · ~1.0 = 0.01); the remaining steps are no-ops
    // because the clamp arrests further growth.
    for (int i = 0; i < 100; ++i) {
        step_gimbal_control(spec, st, in);
    }
    EXPECT_NEAR(st.integrator_az, 0.01, 1e-9);
}

TEST(GimbalControl, AntiWindupFreezesIntegratorOnSaturation)
{
    // Pin the controller into the SlewLimited regime — the
    // anti-windup gate must freeze the integrator on the next
    // step. Setup, carefully chosen so the dynamics produces
    // SlewLimited (NOT AccelLimited):
    //   * Tiny slew rate (0.1 rad/s) ⇒ even a modest torque
    //     immediately saturates the rate clamp.
    //   * Generous accel envelope (1000 rad/s²) ⇒ the torque
    //     does NOT trip the accel limit; the slew verdict is
    //     not shadowed by AccelLimited per the gimbal_dynamics
    //     priority order.
    //   * Modest Kp (=1) so τ_cmd ≈ 1 N·m on the first step
    //     with err = 1 — well below the 5 N·m accel cap
    //     (=accel_max·J = 1000·0.005), but easily above the
    //     0.05 N·m slew-trip threshold (=slew_max·J/dt =
    //     0.1·0.005/0.01).
    //   * Tiny damping/spring so the dynamics state is
    //     dominated by the saturation behaviour, not by the
    //     restoring torque.
    GimbalControlSpec spec = make_default_control_spec();
    spec.dynamics.slew_rate_max_rad_s = {0.1, 0.1};
    spec.dynamics.accel_max_rad_s2    = {1000.0, 1000.0};
    spec.dynamics.spring_constant_Nm_per_rad = {0.0, 0.0};
    spec.dynamics.damping_coefficient_Nms    = {0.0, 0.0};
    spec.kp_az = 1.0;
    spec.ki_az = 1.0;

    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 1.0;
    in.dt_s = 0.01;

    // First step — integrator accumulates from 0, dynamics
    // saturates rate cleanly (SlewLimited, not AccelLimited).
    const auto r1 = step_gimbal_control(spec, st, in);
    const Scalar integrator_after_step1 = st.integrator_az;
    EXPECT_EQ(r1.dynamics_result.verdict_per_axis_az,
              GimbalVerdict::SlewLimited);
    EXPECT_GT(integrator_after_step1, 0.0);

    // Second step — cached verdict is SlewLimited ⇒ integrator
    // freezes ⇒ no growth even though err is still positive.
    step_gimbal_control(spec, st, in);
    EXPECT_NEAR(st.integrator_az, integrator_after_step1, 1e-12);
}

TEST(GimbalControl, IntegratorClampToleratesExtremeError)
{
    // Huge target step (50 rad). The integrator MUST stay within
    // ±integrator_clamp on EVERY step, regardless of the closed-
    // loop oscillation the huge step induces. Test invariant: the
    // clamp is not breached at any step. The exact final value
    // depends on the closed-loop trajectory and is not asserted
    // (the integrator can land anywhere inside [-clamp, +clamp]
    // depending on the oscillation phase at the last step).
    GimbalControlSpec spec = make_default_control_spec();
    spec.integrator_clamp = 0.5;
    // Reasonable saturation envelopes — we don't want spurious
    // anti-windup freezing to take precedence; we want the
    // clamp itself to be the active mechanism whenever the
    // controller is unsaturated. Keep the angle envelope wide
    // so the dynamics doesn't trip Stalled at 50 rad command.
    spec.dynamics.slew_rate_max_rad_s = {1e9, 1e9};
    spec.dynamics.accel_max_rad_s2    = {1e9, 1e9};
    spec.dynamics.angle_limit_rad     = {100.0, 100.0};

    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 50.0;
    in.dt_s = 0.001;

    for (int i = 0; i < 100; ++i) {
        step_gimbal_control(spec, st, in);
        // The invariant — clamp never breached. This is the
        // contract the symmetric clamp guarantees and the only
        // assertion the test makes about the integrator value.
        EXPECT_LE(std::fabs(st.integrator_az),
                  spec.integrator_clamp + 1e-12);
    }
    // Sanity: WITHOUT the clamp, the integrator would have grown
    // to ~ 100 · 0.001 · 50 = 5.0 even with zero gimbal motion;
    // the trajectory above demonstrates it stays bounded.
}

// ---------------------------------------------------------------------------
// VERDICT CASCADE (test 6)
// ---------------------------------------------------------------------------

TEST(GimbalControl, VerdictCascadeSelectsWorstOfTwoAxes)
{
    // AZ runs free (nominal), EL is starved of slew so it saturates.
    // Cascade must report Saturated, not Tracking/Slewing.
    GimbalControlSpec spec = make_default_control_spec();
    // EL slew very tight ⇒ EL saturates on any torque command.
    spec.dynamics.slew_rate_max_rad_s[1] = 0.1;
    spec.dynamics.accel_max_rad_s2[1]    = 1000.0;
    spec.dynamics.spring_constant_Nm_per_rad = {0.0, 0.0};
    spec.dynamics.damping_coefficient_Nms    = {0.0, 0.0};

    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 0.0;             // AZ already on target
    in.target_el_rad = 1.0;             // EL big error ⇒ saturate
    in.dt_s = 0.01;

    const auto r = step_gimbal_control(spec, st, in);

    // AZ axis should stay Nominal (Tracking once cascaded).
    EXPECT_EQ(r.dynamics_result.verdict_per_axis_az, GimbalVerdict::Nominal);
    // EL axis should report SlewLimited (or AccelLimited at worst).
    EXPECT_TRUE(r.dynamics_result.verdict_per_axis_el == GimbalVerdict::SlewLimited ||
                r.dynamics_result.verdict_per_axis_el == GimbalVerdict::AccelLimited);
    // Cascade picks the worse (Saturated > Tracking).
    EXPECT_EQ(r.verdict, GimbalControlVerdict::Saturated);
}

// ---------------------------------------------------------------------------
// LOS → AZ/EL CONVERSION (tests 7–9)
// ---------------------------------------------------------------------------

TEST(GimbalControl, LosUnitToAzElForFrontReturnsZero)
{
    // LOS = (1, 0, 0) ⇒ pure forward ⇒ az = 0, el = 0.
    const AzEl ae = los_unit_to_az_el(1.0, 0.0, 0.0);
    EXPECT_NEAR(ae.az_rad, 0.0, 1e-12);
    EXPECT_NEAR(ae.el_rad, 0.0, 1e-12);
}

TEST(GimbalControl, LosUnitToAzElForRightReturnsAz90)
{
    // LOS = (0, 1, 0) ⇒ pure right (+Y) ⇒ az = +π/2, el = 0.
    const AzEl ae = los_unit_to_az_el(0.0, 1.0, 0.0);
    EXPECT_NEAR(ae.az_rad, PI / 2.0, 1e-12);
    EXPECT_NEAR(ae.el_rad, 0.0, 1e-12);
}

TEST(GimbalControl, LosUnitToAzElForDownReturnsElNegative90)
{
    // LOS = (0, 0, 1) ⇒ straight down (+Z body) ⇒ el = −π/2
    // (negative because positive elevation lifts the nose, while
    // +Z body points DOWN per `seeker_model::in_fov` convention).
    const AzEl ae = los_unit_to_az_el(0.0, 0.0, 1.0);
    EXPECT_NEAR(ae.az_rad, 0.0, 1e-12);
    EXPECT_NEAR(ae.el_rad, -PI / 2.0, 1e-12);

    // Sanity: LOS = (0, 0, −1) ⇒ straight up ⇒ el = +π/2.
    const AzEl up = los_unit_to_az_el(0.0, 0.0, -1.0);
    EXPECT_NEAR(up.el_rad, +PI / 2.0, 1e-12);
}

// ---------------------------------------------------------------------------
// DETERMINISM (test 10)
// ---------------------------------------------------------------------------

TEST(GimbalControl, DeterministicAcrossRuns)
{
    // Two runs with identical (spec, state, inputs) must produce
    // bit-identical outputs. This is the parity-safety guarantee
    // that `-ffp-contract=off` underwrites.
    const GimbalControlSpec spec = make_default_control_spec();
    GimbalControlState st_a = make_default_control_state();
    GimbalControlState st_b = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 0.2;
    in.target_el_rad = -0.1;
    in.dt_s = 0.005;

    // Run 200 steps on each; compare every field.
    for (int i = 0; i < 200; ++i) {
        const auto ra = step_gimbal_control(spec, st_a, in);
        const auto rb = step_gimbal_control(spec, st_b, in);
        ASSERT_DOUBLE_EQ(ra.error_az_rad,                rb.error_az_rad);
        ASSERT_DOUBLE_EQ(ra.error_el_rad,                rb.error_el_rad);
        ASSERT_DOUBLE_EQ(ra.tau_cmd_az,                  rb.tau_cmd_az);
        ASSERT_DOUBLE_EQ(ra.tau_cmd_el,                  rb.tau_cmd_el);
        ASSERT_DOUBLE_EQ(ra.dynamics_result.new_state.theta_rad[0],
                         rb.dynamics_result.new_state.theta_rad[0]);
        ASSERT_DOUBLE_EQ(ra.dynamics_result.new_state.theta_rad[1],
                         rb.dynamics_result.new_state.theta_rad[1]);
        ASSERT_DOUBLE_EQ(st_a.integrator_az, st_b.integrator_az);
        ASSERT_DOUBLE_EQ(st_a.integrator_el, st_b.integrator_el);
    }
}

// ---------------------------------------------------------------------------
// CLOSED-LOOP CONVERGENCE (test 11)
// ---------------------------------------------------------------------------

TEST(GimbalControl, TrackingConvergesToStaticTarget)
{
    // Linear-regime convergence test. The default PI gains
    // (Kp=100, Ki=30) with the under-damped seeker spec
    // (ω_n=20 rad/s, ζ=0.25, J=5e−3, c=5e−2, k=2) yield a
    // closed-loop dominant pole around −0.294 rad/s — the
    // Ki/(k+Kp) integrator-pole approximation. After 3000 steps
    // × 5 ms = 15 s the residual error decays to ~ 1.2 % of the
    // initial command.
    //
    // The target (0.001 rad ≈ 0.06°) is chosen well below the
    // saturation threshold (Kp·err = 0.1 N·m, θ̈ = 20 rad/s² <
    // 50 rad/s² accel_max) so the linear analysis applies. The
    // saturation-dominated regime is exercised separately in
    // `AntiWindupFreezesIntegratorOnSaturation`. Tolerance 5e−5
    // gives a 100× margin over the predicted 6e−7 rad residual.
    const GimbalControlSpec spec = make_default_control_spec();
    GimbalControlState st = make_default_control_state();
    GimbalControlInputs in;
    in.target_az_rad = 0.001;
    in.target_el_rad = 0.0;
    in.dt_s = 0.005;          // 200 Hz

    GimbalControlResult r;
    for (int i = 0; i < 3000; ++i) {
        r = step_gimbal_control(spec, st, in);
    }

    EXPECT_LT(std::fabs(r.error_az_rad), 5.0e-5);
    EXPECT_LT(std::fabs(st.dynamics.theta_rad[0] - 0.001), 5.0e-5);
    EXPECT_EQ(r.verdict, GimbalControlVerdict::Tracking);
}

// ---------------------------------------------------------------------------
// FREE-FUNCTION HELPERS (bonus)
// ---------------------------------------------------------------------------

TEST(GimbalControl, MakeDefaultStateIsZeroed)
{
    // Every field on the default state should be its zero / Nominal
    // counterpart. This is a smoke check that callers can use
    // `make_default_control_state()` as a clean baseline.
    const auto st = make_default_control_state();
    EXPECT_DOUBLE_EQ(st.integrator_az, 0.0);
    EXPECT_DOUBLE_EQ(st.integrator_el, 0.0);
    EXPECT_DOUBLE_EQ(st.last_cmd_az_rad, 0.0);
    EXPECT_DOUBLE_EQ(st.last_cmd_el_rad, 0.0);
    EXPECT_DOUBLE_EQ(st.dynamics.theta_rad[0], 0.0);
    EXPECT_DOUBLE_EQ(st.dynamics.theta_rad[1], 0.0);
    EXPECT_DOUBLE_EQ(st.dynamics.theta_dot_rad_s[0], 0.0);
    EXPECT_DOUBLE_EQ(st.dynamics.theta_dot_rad_s[1], 0.0);
    EXPECT_EQ(st.last_verdict_az, GimbalVerdict::Nominal);
    EXPECT_EQ(st.last_verdict_el, GimbalVerdict::Nominal);
}
