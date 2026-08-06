// SPDX-License-Identifier: Apache-2.0
// test_acceptance_metrics.cpp — Rule #17 acceptance-metric computation.
//
// Three layers:
//   1. extract_step_metrics() validated against an ANALYTIC 2nd-order step
//      response (known overshoot Mp = exp(-πζ/√(1-ζ²)), known settling) — the
//      extractor is exact independent of any airframe.
//   2. compute_jackson_published_benchmark() reads the frozen Eq. 19 / Fig. 6
//      CSV and reproduces Jackson's published response + margins (Rule #19).
//   3. compute_three_loop_acceptance() validates the separate synthetic
//      canonical plant without presenting it as Jackson's Mach-3 example.

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <vector>

#include "jihad/design/acceptance_metrics.hpp"
#include "jihad/design/hinf_weights.hpp"        // logspace
#include "jihad/design/stability_analyzer.hpp"  // analytic gain/phase margin
#include "jihad/gnc/control.hpp"                 // AutopilotBackend, PID, quat_error_axis
#include "jihad/gnc/lqr_controller.hpp"
#include "scalar_baseline_csv.hpp"

namespace jd = jihad::design;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

constexpr Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();

// Unit-step response of a canonical 2nd-order system at damping ζ, freq ωn.
//   y(t) = 1 - e^{-ζωn t}(cos ωd t + ζ/√(1-ζ²) · sin ωd t),  ωd = ωn√(1-ζ²)
std::vector<Scalar> second_order_step(Scalar zeta, Scalar wn, Scalar dt,
                                      Scalar dur, std::vector<Scalar>& t_out) {
    const Scalar wd = wn * std::sqrt(1.0 - zeta * zeta);
    std::vector<Scalar> y;
    t_out.clear();
    const int n = static_cast<int>(dur / dt);
    for (int i = 0; i <= n; ++i) {
        const Scalar t = i * dt;
        const Scalar env = std::exp(-zeta * wn * t);
        const Scalar val =
            1.0 - env * (std::cos(wd * t) +
                         (zeta / std::sqrt(1.0 - zeta * zeta)) * std::sin(wd * t));
        t_out.push_back(t);
        y.push_back(val);
    }
    return y;
}

}  // namespace

// ===========================================================================
// Layer 2 — Jackson's ACTUAL published Eq. 19 benchmark.
// ===========================================================================
TEST(JacksonPublishedBenchmark, MatchesFrozenEq19Fixture) {
    const auto baseline = jihad::test::load_scalar_baseline(
        "three_loop_autopilot/three_loop_mach3_alpha10.csv");
    const auto value = [&](const char* metric) {
        return jihad::test::require_baseline_metric(baseline, metric).value;
    };

    jd::JacksonPitchAccelerationCase p;
    p.mach = value("mach");
    p.alpha_deg = value("alpha_deg");
    p.az_numerator_gain = value("az_numerator_gain");
    p.az_zero_rad_s = value("az_zero_rad_s");
    p.airframe_pole_decay_rad_s = value("airframe_pole_decay_rad_s");
    p.airframe_pole_imag_rad_s = value("airframe_pole_imag_rad_s");
    p.q_numerator_gain = value("q_numerator_gain");
    p.q_zero_rad_s = value("q_zero_rad_s");
    p.actuator_wn_rad_s = value("actuator_wn_rad_s");
    p.actuator_zeta = value("actuator_zeta");
    p.kdc = value("Kdc");
    p.ka = value("Ka");
    p.ki = value("Ki");
    p.kr = value("Kr");
    ASSERT_DOUBLE_EQ(value("step_command"), 1.0)
        << "the published example is a unit step, not a 10-g command";

    const auto m = jd::compute_jackson_published_benchmark(p);
    EXPECT_NEAR(m.time_constant_s, value("time_constant_s"), 0.05);
    EXPECT_GT(m.overshoot_pct_of_steady_state, 0.0);
    EXPECT_LE(m.overshoot_pct_of_steady_state, 5.0)
        << "Jackson describes the overshoot as only a few percent";
    EXPECT_LE(std::abs(1.0 - m.steady_state_response) * 100.0, 3.0);
    EXPECT_LT(m.minimum_response, 0.0)
        << "Fig. 14 requires the initial tail-control response to be negative";
    EXPECT_NEAR(m.gain_margin_db, value("gain_margin_db"), 0.2);
    EXPECT_NEAR(m.phase_margin_deg, value("phase_margin_deg"), 1.0);
}

TEST(JacksonPublishedBenchmark, RejectsMalformedPublishedCase) {
    jd::JacksonPitchAccelerationCase p;
    p.actuator_wn_rad_s = 0.0;
    EXPECT_THROW(jd::compute_jackson_published_benchmark(p), jd::AcceptanceError);
    p = {};
    p.ka = kNaN;
    EXPECT_THROW(jd::compute_jackson_published_benchmark(p), jd::AcceptanceError);
    p = {};
    EXPECT_THROW(jd::compute_jackson_published_benchmark(p, 1.0, 0.1),
                 jd::AcceptanceError);
}

// ===========================================================================
// Layer 1 — extractor vs analytic 2nd-order.
// ===========================================================================
TEST(AcceptanceExtractor, OvershootMatchesAnalytic) {
    // ζ=0.5 ⇒ Mp = exp(-π·0.5/√0.75)·100 ≈ 16.30%.
    const Scalar zeta = 0.5, wn = 10.0;
    std::vector<Scalar> t;
    auto y = second_order_step(zeta, wn, 1e-4, 6.0, t);
    auto m = jd::extract_step_metrics(t, y, {}, /*command=*/1.0);

    const Scalar mp =
        std::exp(-M_PI * zeta / std::sqrt(1.0 - zeta * zeta)) * 100.0;
    EXPECT_NEAR(m.overshoot_pct, mp, 0.5) << "analytic Mp = " << mp;
    EXPECT_NEAR(m.steady_state_error_pct, 0.0, 0.5);  // converges to command
    EXPECT_GT(m.rise_time_s, 0.0);
    EXPECT_LT(m.rise_time_s, 0.5);
    // settling within ±2% — 4/(ζωn) = 4/5 = 0.8 s textbook estimate.
    EXPECT_GT(m.settling_time_s, 0.4);
    EXPECT_LT(m.settling_time_s, 1.5);
}

TEST(AcceptanceExtractor, OverdampedNoOvershoot) {
    // ζ=1.0 path via two real poles ≈ critically damped: use ζ=0.99.
    const Scalar zeta = 0.99, wn = 8.0;
    std::vector<Scalar> t;
    auto y = second_order_step(zeta, wn, 1e-4, 8.0, t);
    auto m = jd::extract_step_metrics(t, y, {}, 1.0);
    EXPECT_LT(m.overshoot_pct, 1.0);  // essentially no overshoot
    EXPECT_NEAR(m.steady_state_error_pct, 0.0, 0.5);
}

TEST(AcceptanceExtractor, CrossCouplingFromSeries) {
    std::vector<Scalar> t;
    auto y = second_order_step(0.6, 12.0, 1e-3, 4.0, t);
    std::vector<Scalar> cross(t.size(), 0.0);
    cross[10] = 0.07;  // 7% transient on the uncommanded axis
    auto m = jd::extract_step_metrics(t, y, cross, 1.0);
    EXPECT_NEAR(m.cross_coupling_pct, 7.0, 0.01);
}

TEST(AcceptanceExtractor, RejectsMalformedInput) {
    std::vector<Scalar> t = {0.0, 1.0, 2.0};  // < 4 samples
    std::vector<Scalar> y = {0.0, 0.5, 1.0};
    EXPECT_THROW(jd::extract_step_metrics(t, y, {}, 1.0), jd::AcceptanceError);

    std::vector<Scalar> t4 = {0.0, 1.0, 2.0, 3.0};
    std::vector<Scalar> y4 = {0.0, 0.5, 0.9, 1.0};
    EXPECT_THROW(jd::extract_step_metrics(t4, y4, {}, 0.0), jd::AcceptanceError);  // zero cmd
    EXPECT_THROW(jd::extract_step_metrics(t4, y4, {}, kNaN), jd::AcceptanceError);  // NaN cmd
}

// ===========================================================================
// Layer 3 — repository-internal synthetic three-loop acceptance model.
// ===========================================================================
TEST(AcceptanceThreeLoop, ProducesFiniteEightMetrics) {
    jd::AcceptanceAirframe af{};
    jd::ThreeLoopGains g{};
    auto m = jd::compute_three_loop_acceptance(af, g, /*command_g=*/10.0);

    // Diagnostic dump (visible with --gtest output) — used while tuning.
    std::printf(
        "[acceptance] rise=%.3f settle=%.3f OS=%.2f SSerr=%.2f xcoup=%.2f "
        "GM=%.2f PM=%.2f lag=%.2f\n",
        m.rise_time_s, m.settling_time_s, m.overshoot_pct,
        m.steady_state_error_pct, m.cross_coupling_pct, m.gain_margin_db,
        m.phase_margin_deg, m.command_to_motion_lag_ms);

    EXPECT_TRUE(std::isfinite(m.rise_time_s) && m.rise_time_s > 0.0);
    EXPECT_TRUE(std::isfinite(m.settling_time_s) && m.settling_time_s > 0.0);
    EXPECT_TRUE(std::isfinite(m.overshoot_pct) && m.overshoot_pct >= 0.0);
    EXPECT_TRUE(std::isfinite(m.steady_state_error_pct));
    EXPECT_TRUE(std::isfinite(m.gain_margin_db));
    EXPECT_TRUE(std::isfinite(m.phase_margin_deg));
    EXPECT_TRUE(std::isfinite(m.command_to_motion_lag_ms));
}

TEST(AcceptanceThreeLoop, SyntheticReferenceDtHalvingConverges) {
    jd::AcceptanceAirframe af{};
    jd::ThreeLoopGains g{};
    const auto coarse = jd::compute_three_loop_acceptance(
        af, g, /*command_g=*/10.0, /*dt_s=*/0.001, /*duration_s=*/4.0);
    const auto fine = jd::compute_three_loop_acceptance(
        af, g, /*command_g=*/10.0, /*dt_s=*/0.0005, /*duration_s=*/4.0);

    EXPECT_NEAR(coarse.rise_time_s, fine.rise_time_s, 0.002);
    EXPECT_NEAR(coarse.settling_time_s, fine.settling_time_s, 0.005);
    EXPECT_NEAR(coarse.overshoot_pct, fine.overshoot_pct, 0.2);
    EXPECT_NEAR(coarse.steady_state_error_pct, fine.steady_state_error_pct, 0.1);
    EXPECT_NEAR(coarse.gain_margin_db, fine.gain_margin_db, 1e-12);
    EXPECT_NEAR(coarse.phase_margin_deg, fine.phase_margin_deg, 1e-12);
    EXPECT_NEAR(coarse.command_to_motion_lag_ms,
                fine.command_to_motion_lag_ms, 1.0);
}

TEST(AcceptanceThreeLoop, RejectsBadParams) {
    jd::AcceptanceAirframe af{};
    jd::ThreeLoopGains g{};
    EXPECT_THROW(jd::compute_three_loop_acceptance(af, g, 0.0), jd::AcceptanceError);
    EXPECT_THROW(jd::compute_three_loop_acceptance(af, g, 10.0, -1.0), jd::AcceptanceError);
    g.actuator_tau_s = 0.0;
    EXPECT_THROW(jd::compute_three_loop_acceptance(af, g, 10.0), jd::AcceptanceError);
}

// ===========================================================================
// Layer 3 — generic black-box harness (the 6 attitude + 1 angular-accel
// controllers). The harness runs the REAL controller; here we validate its
// GM/PM machinery against an ANALYTIC loop, then exercise real controllers.
// ===========================================================================

namespace {

// Pure PD pitch controller as an AutopilotBackend — used to validate the
// black-box GM/PM sweep against the analytic open loop
//   L(s) = (Kp + Kd·s) / (I·s·(s − m_q))
// computed by jihad::design::gain_margin / phase_margin.
class TestPdPitch : public jihad::gnc::AutopilotBackend {
   public:
    TestPdPitch(Scalar kp, Scalar kd) : kp_(kp), kd_(kd) {}
    jihad::gnc::ControlCmd compute(const jihad::gnc::NavState& nav,
                                   const jihad::gnc::GuidanceCmd& cmd,
                                   int) override {
        Vector3 err = Vector3::Zero();
        if (cmd.has_quat_cmd) {
            err = jihad::gnc::quat_error_axis(Vector4(cmd.quat_cmd),
                                              Vector4(nav.quat));
        }
        jihad::gnc::ControlCmd c;
        c.moment_body = jihad::gnc::StoredVec3(
            0.0, kp_ * err(1) - kd_ * nav.omega_body(1), 0.0);
        return c;
    }
    const char* name() const noexcept override { return "test-pd"; }

   private:
    Scalar kp_, kd_;
};

// A controller that poisons its output with NaN (Rule #12 adversarial).
class TestNanPitch : public jihad::gnc::AutopilotBackend {
   public:
    jihad::gnc::ControlCmd compute(const jihad::gnc::NavState&,
                                   const jihad::gnc::GuidanceCmd&, int) override {
        jihad::gnc::ControlCmd c;
        c.moment_body = jihad::gnc::StoredVec3(
            0.0, std::numeric_limits<Scalar>::quiet_NaN(), 0.0);
        return c;
    }
    const char* name() const noexcept override { return "test-nan"; }
};

}  // namespace

TEST(GenericAcceptance, PdMarginsMatchAnalytic) {
    const Scalar I = 1.0, mq = -0.5, Kp = 20.0, Kd = 8.0;
    jd::AcceptancePitchPlant plant{I, mq};
    TestPdPitch pd(Kp, Kd);

    const auto m = jd::compute_generic_acceptance(
        pd, jd::AcceptanceCommandKind::Attitude, plant, /*command=*/0.1);

    // Analytic open loop L = (Kp + Kd·s)/(I·s·(s − m_q)) in controllable form.
    Eigen::MatrixXd A(2, 2), B(2, 1), C(1, 2), D(1, 1);
    A << 0.0, 1.0, 0.0, mq;
    B << 0.0, 1.0;
    C << Kp / I, Kd / I;
    D << 0.0;
    const Eigen::VectorXd grid = jd::logspace(0.05, 2000.0, 4000);
    const auto pm = jd::phase_margin(A, B, C, D, grid);

    ASSERT_TRUE(pm.found) << "analytic PD loop must have a gain crossover";
    EXPECT_NEAR(m.phase_margin_deg, pm.phase_margin_deg, 8.0)
        << "black-box PM=" << m.phase_margin_deg
        << " vs analytic PM=" << pm.phase_margin_deg;

    // PD lead keeps phase above −180° ⇒ no gain margin crossover ⇒ sentinel.
    EXPECT_GE(m.gain_margin_db, 6.0);

    // Step response of a stable PD loop: rises, low SS error.
    EXPECT_GT(m.rise_time_s, 0.0);
    EXPECT_LT(m.steady_state_error_pct, 5.0);
    EXPECT_LT(m.cross_coupling_pct, 1e-9);  // single pitch axis
}

TEST(GenericAcceptance, RealPidProducesFiniteEightMetrics) {
    jihad::gnc::PIDCascadeAutopilot pid{jihad::gnc::PIDCascadeParams{}};
    jd::AcceptancePitchPlant plant{};
    const auto m = jd::compute_generic_acceptance(
        pid, jd::AcceptanceCommandKind::Attitude, plant, /*command=*/0.1);

    EXPECT_TRUE(std::isfinite(m.rise_time_s));
    EXPECT_TRUE(std::isfinite(m.settling_time_s));
    EXPECT_TRUE(std::isfinite(m.overshoot_pct) && m.overshoot_pct >= 0.0);
    EXPECT_TRUE(std::isfinite(m.steady_state_error_pct));
    EXPECT_TRUE(std::isfinite(m.gain_margin_db));
    EXPECT_TRUE(std::isfinite(m.phase_margin_deg));
    EXPECT_TRUE(std::isfinite(m.command_to_motion_lag_ms));
}

TEST(GenericAcceptance, StepOnlyReturnsFiniteTimeDomainMetrics) {
    jihad::gnc::PIDCascadeAutopilot step_pid{
        jihad::gnc::PIDCascadeParams{}};
    jd::AcceptancePitchPlant plant{};

    const auto step = jd::compute_generic_step_response(
        step_pid, jd::AcceptanceCommandKind::Attitude, plant,
        /*command=*/0.1, /*dt=*/0.002, /*duration=*/1.0);

    EXPECT_TRUE(std::isfinite(step.rise_time_s));
    EXPECT_TRUE(std::isfinite(step.settling_time_s));
    EXPECT_TRUE(std::isfinite(step.overshoot_pct));
    EXPECT_TRUE(std::isfinite(step.steady_state_error_pct));
    EXPECT_TRUE(std::isfinite(step.cross_coupling_pct));
    EXPECT_TRUE(std::isfinite(step.command_to_motion_lag_ms));
    EXPECT_GE(step.overshoot_pct, 0.0);
    EXPECT_GE(step.cross_coupling_pct, 0.0);
}

TEST(GenericAcceptance, RealLqrProducesFiniteEightMetrics) {
    jihad::gnc::LqrController lqr{
        jihad::gnc::LqrControllerParams::make_default(0.01)};
    jd::AcceptancePitchPlant plant{};
    const auto m = jd::compute_generic_acceptance(
        lqr, jd::AcceptanceCommandKind::Attitude, plant, /*command=*/0.1);

    EXPECT_TRUE(std::isfinite(m.rise_time_s) && m.rise_time_s >= 0.0);
    EXPECT_TRUE(std::isfinite(m.gain_margin_db));
    EXPECT_TRUE(std::isfinite(m.phase_margin_deg));
    EXPECT_TRUE(std::isfinite(m.steady_state_error_pct));
}

TEST(GenericAcceptance, AdversarialNanControllerStaysFinite) {
    TestNanPitch bad;
    jd::AcceptancePitchPlant plant{};
    // Rule #12: a NaN-poisoning controller must NOT yield non-finite metrics.
    const auto m = jd::compute_generic_acceptance(
        bad, jd::AcceptanceCommandKind::Attitude, plant, /*command=*/0.1);
    EXPECT_TRUE(std::isfinite(m.rise_time_s));
    EXPECT_TRUE(std::isfinite(m.gain_margin_db));
    EXPECT_TRUE(std::isfinite(m.phase_margin_deg));
    EXPECT_TRUE(std::isfinite(m.steady_state_error_pct));
}

TEST(GenericAcceptance, RejectsNormalAccelAndBadParams) {
    TestPdPitch pd(20.0, 8.0);
    jd::AcceptancePitchPlant plant{};
    // NormalAccel is the accel-autopilot kind — reject (use three-loop path).
    EXPECT_THROW(jd::compute_generic_acceptance(
                     pd, jd::AcceptanceCommandKind::NormalAccel, plant, 0.1),
                 jd::AcceptanceError);
    // bad command / dt / plant.
    EXPECT_THROW(jd::compute_generic_acceptance(
                     pd, jd::AcceptanceCommandKind::Attitude, plant, 0.0),
                 jd::AcceptanceError);
    jd::AcceptancePitchPlant bad_plant{/*inertia=*/0.0, -0.5};
    EXPECT_THROW(jd::compute_generic_acceptance(
                     pd, jd::AcceptanceCommandKind::Attitude, bad_plant, 0.1),
                 jd::AcceptanceError);
}
