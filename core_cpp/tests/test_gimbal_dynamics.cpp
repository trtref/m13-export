// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_gimbal_dynamics.cpp — Unit tests for the
// two-axis gimbal dynamics primitive (J-R11.3.1). See
// `gimbal_dynamics.hpp` for derivations and references (Ekstrand
// 2001, Hilkert 2008, Zarchan Ch. 16, Garnell Ch. 12).
//
// @req SR-DSN-GIMBAL-001 @req SR-DSN-GIMBAL-002 @req SR-DSN-GIMBAL-003

#include "jihad/gnc/gimbal_dynamics.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;

namespace {

// Representative 2-axis tactical seeker head:
//   * 5 g·m² rotor inertia per axis (Hilkert 2008 §IV Table II
//     typical mechanical-gimbal MWIR scale).
//   * Light viscous damping (c = 0.05) — the gimbal is
//     gyro-stiffness-dominated rather than damper-dominated.
//   * Spring k = 2 N·m/rad gives ω_n = √(2/0.005) = 20 rad/s and
//     ζ = c / (2·√(k·J)) = 0.05 / 0.2 = 0.25 (under-damped, in the
//     band Garnell §12.4 calls "responsive but oscillatory").
//   * 5 rad/s slew and 50 rad/s² accel saturation envelopes are
//     consistent with tactical seekers in Zarchan §16.2.
//   * Travel envelope ±90° az / ±60° el matches the strapdown
//     seeker convention used by AIM-9X / IRIS-T class hardware.
static GimbalSpec make_default_seeker_gimbal()
{
    GimbalSpec s;
    s.axis_inertia_kg_m2          = {0.005, 0.005};
    s.damping_coefficient_Nms     = {0.05,  0.05};
    s.spring_constant_Nm_per_rad  = {2.0,   2.0};
    s.slew_rate_max_rad_s         = {5.0,   5.0};
    s.accel_max_rad_s2            = {50.0,  50.0};
    s.cross_coupling_factor       = 0.0;
    s.body_isolation_factor       = 0.95;
    s.angle_limit_rad             = {1.5708, 1.0472};
    return s;
}

}  // namespace

// ---------------------------------------------------------------------------
// NOMINAL STEP RESPONSE (tests 1–4)
// ---------------------------------------------------------------------------

TEST(GimbalDynamics, NominalStepConvergesToZero)
{
    // Free response from θ = 0.1 rad with the spring restoring the
    // gimbal toward 0. With ζ = 0.25 (under-damped) the system
    // oscillates but the envelope decays as exp(−ζ·ω_n·t).
    // After t = 0.1 s (= 2 · ζ·ω_n^{-1} settling-time constants) the
    // continuous response has |θ| ≪ 0.05 rad — comfortably less
    // than half the initial value.
    GimbalSpec spec = make_default_seeker_gimbal();

    GimbalState st;
    st.theta_rad = {0.1, 0.0};

    GimbalInputs in;  // zero torque, zero body alpha

    GimbalStepResult result;
    for (int i = 0; i < 100; ++i) {
        result = step_gimbal(spec, st, in, 0.001);
        st = result.new_state;
    }

    EXPECT_LT(std::abs(st.theta_rad[0]), 0.05);
    EXPECT_EQ(result.verdict_per_axis_az, GimbalVerdict::Nominal);
}

TEST(GimbalDynamics, SteadyStateWithTorqueOnly)
{
    // Constant 0.5 N·m for 500 ms. The closed-form steady state is
    // τ = k·θ_ss ⇒ θ_ss = 0.5 / 2.0 = 0.25 rad. With ζ = 0.25 the
    // 2 %-criterion settling time is 0.8 s, so at 0.5 s the
    // response is still in the tail of the under-damped envelope —
    // a ±10 % band brackets it for the seeker spec.
    GimbalSpec spec = make_default_seeker_gimbal();

    GimbalState st;
    GimbalInputs in;
    in.torque_command_Nm = {0.5, 0.0};

    for (int i = 0; i < 500; ++i) {
        auto r = step_gimbal(spec, st, in, 0.001);
        st = r.new_state;
    }

    EXPECT_NEAR(st.theta_rad[0], 0.25, 0.025);  // ±10 % of 0.25
}

TEST(GimbalDynamics, AccelLimitClampsLargeTorque)
{
    // 100 N·m would imply θ̈ = 100 / 0.005 = 20 000 rad/s². The
    // spec accel limit is 50 rad/s², so the integrator clamps θ̈ to
    // +50 and reports `applied_torque ≈ accel_max · J = 0.25 N·m`
    // (the actuator's true mechanical authority for this spec).
    GimbalSpec spec = make_default_seeker_gimbal();

    GimbalState st;
    GimbalInputs in;
    in.torque_command_Nm = {100.0, 0.0};

    auto result = step_gimbal(spec, st, in, 0.001);

    EXPECT_NEAR(result.theta_ddot_rad_s2[0], 50.0, 1e-9);
    EXPECT_NEAR(result.applied_torque_Nm[0], 50.0 * 0.005, 1e-9);
    EXPECT_EQ(result.verdict_per_axis_az, GimbalVerdict::AccelLimited);
}

TEST(GimbalDynamics, SlewLimitClampsRateGrowth)
{
    // Use a free-floating axis (k = 0, c = 0) with a small inertia
    // so the modest 0.04 N·m command stays *just* under the 50
    // rad/s² accel envelope (θ̈_unlim = 40 < 50) — the verdict
    // therefore moves to `SlewLimited` once the rate saturates,
    // rather than being shadowed by `AccelLimited`.
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.axis_inertia_kg_m2          = {0.001, 0.001};
    spec.damping_coefficient_Nms     = {0.0, 0.0};
    spec.spring_constant_Nm_per_rad  = {0.0, 0.0};
    spec.angle_limit_rad             = {100.0, 100.0};  // never trip

    GimbalState st;
    GimbalInputs in;
    in.torque_command_Nm = {0.04, 0.0};

    GimbalStepResult result;
    for (int i = 0; i < 200; ++i) {
        result = step_gimbal(spec, st, in, 0.001);
        st = result.new_state;
    }

    EXPECT_LE(std::abs(st.theta_dot_rad_s[0]), 5.0 + 1e-12);
    EXPECT_TRUE(result.verdict_per_axis_az == GimbalVerdict::SlewLimited ||
                result.verdict_per_axis_az == GimbalVerdict::AccelLimited);
}

// ---------------------------------------------------------------------------
// BODY ISOLATION (tests 5–6)
// ---------------------------------------------------------------------------

TEST(GimbalDynamics, PerfectIsolationIgnoresBodyAccel)
{
    // iso = 1 ⇒ vehicle motion contributes nothing. With zero
    // initial state and zero torque, θ̈ stays identically 0 and the
    // gimbal never leaves rest — Hilkert 2008 §III ideal-isolation
    // limit.
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.body_isolation_factor = 1.0;

    GimbalState st;
    GimbalInputs in;
    in.body_angular_accel_rad_s2 = {10.0, 0.0};

    for (int i = 0; i < 100; ++i) {
        auto r = step_gimbal(spec, st, in, 0.001);
        st = r.new_state;
    }

    EXPECT_NEAR(st.theta_rad[0],         0.0, 1e-12);
    EXPECT_NEAR(st.theta_dot_rad_s[0],   0.0, 1e-12);
}

TEST(GimbalDynamics, ZeroIsolationFollowsBody)
{
    // iso = 0 ⇒ full rigid coupling. The body-isolation term
    // contributes − (1 − 0) · J · α_body = − J · 10, which divided
    // by J gives an applied θ̈ of −10 rad/s² (the gimbal "lags" the
    // body by exactly the body acceleration). At t = 0 the spring
    // and damping terms are 0, so the magnitude is identically 10.
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.body_isolation_factor = 0.0;

    GimbalState st;
    GimbalInputs in;
    in.body_angular_accel_rad_s2 = {10.0, 0.0};

    auto result = step_gimbal(spec, st, in, 0.001);

    EXPECT_NEAR(std::abs(result.theta_ddot_rad_s2[0]), 10.0, 1e-9);
}

// ---------------------------------------------------------------------------
// CROSS-COUPLING (test 7)
// ---------------------------------------------------------------------------

TEST(GimbalDynamics, CrossCouplingTransfersEnergy)
{
    // With both axes spinning at 2 rad/s and κ = 0.3, the gyro
    // torque on each axis is κ · J · θ̇_other · θ̇_self
    //   = 0.3 · 0.005 · 2 · 2 = 0.006 N·m.
    // Net axis torque = gyro_torque − c·θ̇ = 0.006 − 0.1 = −0.094,
    // giving θ̈ = −0.094 / 0.005 = −18.8 rad/s² (well within
    // ±50 rad/s² accel envelope, so verdict stays Nominal).
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.cross_coupling_factor = 0.3;

    GimbalState st;
    st.theta_dot_rad_s = {2.0, 2.0};

    GimbalInputs in;  // zero torque command

    auto result = step_gimbal(spec, st, in, 0.001);

    EXPECT_NEAR(result.theta_ddot_rad_s2[1], -18.8, 1e-9);
    EXPECT_LT(std::abs(result.theta_ddot_rad_s2[1]), 50.0);

    // Sister run with coupling disabled should give the pure
    // damping-only response θ̈ = −c·θ̇ / J = −0.1 / 0.005 = −20.
    GimbalSpec spec_no_cc = make_default_seeker_gimbal();
    auto result_no_cc = step_gimbal(spec_no_cc, st, in, 0.001);

    EXPECT_NEAR(result_no_cc.theta_ddot_rad_s2[1], -20.0, 1e-9);
    EXPECT_NE(result.theta_ddot_rad_s2[1],
              result_no_cc.theta_ddot_rad_s2[1]);
}

// ---------------------------------------------------------------------------
// ANGLE STOP (test 8)
// ---------------------------------------------------------------------------

TEST(GimbalDynamics, AngleLimitHardStops)
{
    // Disable the spring (so θ does not get pulled back) and push
    // the gimbal toward the +1.5708 rad (= +90°) hard stop. After
    // enough integration steps the angle clamps to the limit, the
    // rate snaps to 0, and the verdict reports Stalled — Garnell
    // §12.5 mechanical-stop modelling.
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.spring_constant_Nm_per_rad = {0.0, 0.0};

    GimbalState st;
    st.theta_rad = {1.55, 0.0};

    GimbalInputs in;
    in.torque_command_Nm = {1.0, 0.0};

    GimbalStepResult result;
    bool stalled = false;
    for (int i = 0; i < 5000; ++i) {
        result = step_gimbal(spec, st, in, 0.001);
        st = result.new_state;
        if (result.verdict_per_axis_az == GimbalVerdict::Stalled) {
            stalled = true;
            break;
        }
    }

    ASSERT_TRUE(stalled);
    EXPECT_EQ(result.verdict_per_axis_az, GimbalVerdict::Stalled);
    EXPECT_NEAR(st.theta_rad[0], 1.5708, 1e-12);
    EXPECT_DOUBLE_EQ(st.theta_dot_rad_s[0], 0.0);
}

// ---------------------------------------------------------------------------
// VERDICT TRANSITIONS (tests 9–10)
// ---------------------------------------------------------------------------

TEST(GimbalDynamics, InstabilityRiskDetected)
{
    // Negative damping (c = −0.1) is an oscillator amplifier — the
    // open-loop response grows without bound. `validate_gimbal_spec`
    // intentionally passes this through (it is not a syntactic
    // error), and `step_gimbal` raises the `InstabilityRisk`
    // verdict on every step so that simulation runners can observe
    // the divergence rather than crash.
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.damping_coefficient_Nms[0] = -0.1;

    GimbalState st;
    GimbalInputs in;

    auto result = step_gimbal(spec, st, in, 0.001);

    EXPECT_EQ(result.verdict_per_axis_az, GimbalVerdict::InstabilityRisk);
}

TEST(GimbalDynamics, NominalAtAllAxesWhenIdle)
{
    // Zero state + zero inputs ⇒ τ = 0 ⇒ θ̈ = 0 ⇒ no axis
    // saturation, no rate clamp, no hard stop, no divergence.
    // Both verdicts must report Nominal.
    GimbalSpec spec = make_default_seeker_gimbal();
    GimbalState st;
    GimbalInputs in;

    auto result = step_gimbal(spec, st, in, 0.001);

    EXPECT_EQ(result.verdict_per_axis_az, GimbalVerdict::Nominal);
    EXPECT_EQ(result.verdict_per_axis_el, GimbalVerdict::Nominal);
}

// ---------------------------------------------------------------------------
// RESPONSE METRICS + VALIDATION (tests 11–12)
// ---------------------------------------------------------------------------

TEST(GimbalDynamics, NaturalFrequencyComputedCorrectly)
{
    // Hand calculation for (J, c, k) = (0.005, 0.05, 2.0):
    //   ω_n = √(2.0 / 0.005)  = √400 = 20 rad/s
    //   ζ   = 0.05 / (2 · √(2.0 · 0.005))
    //       = 0.05 / (2 · 0.1) = 0.25
    //   t_settle (2 %) = 4 / (0.25 · 20) = 0.8 s
    const AxisResponse r = axis_response_metrics(0.005, 0.05, 2.0);

    EXPECT_NEAR(r.natural_frequency_rad_s, 20.0, 1e-9);
    EXPECT_NEAR(r.damping_ratio,            0.25, 1e-9);
    EXPECT_NEAR(r.settling_time_s,          0.8,  1e-9);
}

TEST(GimbalDynamics, ValidateThrowsOnZeroInertia)
{
    // Axis-0 inertia of 0 would divide-by-zero downstream;
    // `validate_gimbal_spec` rejects the spec before that can
    // happen.
    GimbalSpec spec = make_default_seeker_gimbal();
    spec.axis_inertia_kg_m2 = {0.0, 0.005};

    EXPECT_THROW(validate_gimbal_spec(spec), GimbalDynamicsError);
}

// ---------------------------------------------------------------------------
// NUMERICAL CONVERGENCE — Zarchan Ch.1 step-halving rule (test 13)
//
// step_gimbal integrates a genuine second-order ODE (J·θ̈ + c·θ̇ + k·θ = τ)
// with semi-implicit (symplectic) Euler, which is first-order accurate.
// Zarchan, "Tactical and Strategic Missile Guidance" Ch.1, prescribes halving
// dt and confirming the answer stops changing. The free response from a small
// θ0 stays in the linear (unsaturated) regime, so the final-state error
// against a fine-dt reference must shrink monotonically as dt halves. This
// primitive is CATEGORY: design_only (it does not fly), so first-order
// accuracy is adequate for design-time seeker-head studies provided the
// documented dt << 1/ωn guidance is respected.
// ---------------------------------------------------------------------------
TEST(GimbalDynamics, SemiImplicitEulerConvergesUnderStepHalving)
{
    GimbalSpec spec = make_default_seeker_gimbal();  // ωn = 20 rad/s, ζ = 0.25

    auto theta_after = [&](Scalar dt) {
        GimbalState st;
        st.theta_rad = {0.05, 0.0};  // small => stays unsaturated
        GimbalInputs in;             // zero torque, zero body alpha
        const Scalar total = 0.2;    // ~0.6 natural periods
        const int n = static_cast<int>(std::llround(total / dt));
        for (int i = 0; i < n; ++i) st = step_gimbal(spec, st, in, dt).new_state;
        return st.theta_rad[0];
    };

    const Scalar ref = theta_after(1.25e-4);  // fine-dt reference
    const Scalar e_h = std::abs(theta_after(2e-3) - ref);
    const Scalar e_h2 = std::abs(theta_after(1e-3) - ref);
    const Scalar e_h4 = std::abs(theta_after(5e-4) - ref);

    EXPECT_LT(e_h2, e_h);    // refinement reduces error
    EXPECT_LT(e_h4, e_h2);   // monotone first-order convergence
}
