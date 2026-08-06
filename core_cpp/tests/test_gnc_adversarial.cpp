// SPDX-License-Identifier: Apache-2.0
// test_gnc_adversarial.cpp — Rule #12 (J-R7.6.3) adversarial-input fixture
// for GNC hot-path algorithms: LQR, LMPC, SMC, H∞, PN/OPN, Allocation.
//
// Complements test_nav_adversarial.cpp (J-R7.6.1) which covers the four
// navigation filters. This file covers the remaining DAL ≥ B algorithms
// that live in core_cpp/src/gnc/ and were fixed in J-R7.6.2 (LDLT
// replacement) + hardened by the interface contracts (J-R7.18.1-5).
//
// Each test injects algorithm-specific adversarial inputs and asserts
// that the output remains finite and bounded — no NaN propagation,
// no unbounded gain, no crash.
//
// @req SR-GNC-ROBUST-001 (all GNC hot-path code survives adversarial input)
//
// CATEGORY: flight_optional

#include <gtest/gtest.h>

#include <Eigen/Core>
#include <cmath>
#include <cstdint>
#include <limits>
#include <vector>

#include "jihad/gnc/control.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/allocation.hpp"
#include "jihad/gnc/factor_graph_smoother.hpp"
#include "jihad/gnc/mht_tracker.hpp"

namespace jgnc = jihad::gnc;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Matrix3;

namespace {

constexpr Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
constexpr Scalar kInf = std::numeric_limits<Scalar>::infinity();

jgnc::NavState make_nominal_nav() {
    jgnc::NavState s{};
    s.pos_ned = Vector3(0, 0, -1000);
    s.vel_ned = Vector3(300, 0, 0);
    s.quat = Vector4(1, 0, 0, 0);
    s.omega_body = Vector3::Zero();
    s.accel_body = Vector3(0, 0, -9.81);
    s.t = 1.0;
    return s;
}

jgnc::NavState make_nan_nav() {
    auto s = make_nominal_nav();
    s.pos_ned(0) = kNaN;
    return s;
}

jgnc::NavState make_inf_nav() {
    auto s = make_nominal_nav();
    s.vel_ned(0) = kInf;
    return s;
}

jgnc::GuidanceCmd make_nominal_cmd() {
    jgnc::GuidanceCmd c{};
    c.accel_cmd_ned = Vector3(0, 0, -20);
    c.has_accel_cmd = true;
    c.mode = jgnc::MissionMode::Boost;
    return c;
}

jgnc::GuidanceCmd make_nan_cmd() {
    auto c = make_nominal_cmd();
    c.accel_cmd_ned(0) = kNaN;
    return c;
}

bool output_finite(const jgnc::ControlCmd& cmd) {
    return cmd.moment_body.allFinite() &&
           std::isfinite(cmd.moment_body.norm());
}

jgnc::TargetState make_target_at(const Vector3& pos, const Vector3& vel) {
    jgnc::TargetState t{};
    t.pos_ned_launch = pos;
    t.has_pos_ned_launch = true;
    t.vel_ned = vel;
    t.moving = vel.norm() > 0.1;
    return t;
}

}  // namespace

// ===========================================================================
// LQR — degenerate DARE + NaN state
// ===========================================================================

TEST(LqrAdversarial, NaNStateProducesFiniteOutput) {
    auto p = jgnc::LqrControllerParams::make_default();
    jgnc::LqrController ctrl(p);
    auto cmd = ctrl.compute(make_nan_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd)) << "NaN nav must not propagate to moment";
}

TEST(LqrAdversarial, InfStateProducesFiniteOutput) {
    auto p = jgnc::LqrControllerParams::make_default();
    jgnc::LqrController ctrl(p);
    auto cmd = ctrl.compute(make_inf_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd)) << "Inf nav must not propagate to moment";
}

TEST(LqrAdversarial, NaNCommandProducesFiniteOutput) {
    auto p = jgnc::LqrControllerParams::make_default();
    jgnc::LqrController ctrl(p);
    auto cmd = ctrl.compute(make_nominal_nav(), make_nan_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd)) << "NaN guidance cmd must not propagate";
}

// ===========================================================================
// Linear MPC — NaN state + infeasible-ish
// ===========================================================================

TEST(LmpcAdversarial, NaNStateProducesFiniteOutput) {
    auto p = jgnc::LinearMpcParams::make_default();
    jgnc::LinearMpcController ctrl(p);
    auto cmd = ctrl.compute(make_nan_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

TEST(LmpcAdversarial, InfStateProducesFiniteOutput) {
    auto p = jgnc::LinearMpcParams::make_default();
    jgnc::LinearMpcController ctrl(p);
    auto cmd = ctrl.compute(make_inf_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

TEST(LmpcAdversarial, NaNCommandProducesFiniteOutput) {
    auto p = jgnc::LinearMpcParams::make_default();
    jgnc::LinearMpcController ctrl(p);
    auto cmd = ctrl.compute(make_nominal_nav(), make_nan_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

// ===========================================================================
// Sliding-Mode Controller — NaN/Inf input
// ===========================================================================

TEST(SmcAdversarial, NaNStateProducesFiniteOutput) {
    auto p = jgnc::SlidingModeControllerParams::make_default();
    jgnc::SlidingModeController ctrl(p);
    auto cmd = ctrl.compute(make_nan_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

TEST(SmcAdversarial, InfStateProducesFiniteOutput) {
    auto p = jgnc::SlidingModeControllerParams::make_default();
    jgnc::SlidingModeController ctrl(p);
    auto cmd = ctrl.compute(make_inf_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

// ===========================================================================
// H-infinity Controller — NaN/Inf input
// ===========================================================================

TEST(HInfAdversarial, NaNStateProducesFiniteOutput) {
    auto p = jgnc::HInfControllerParams::make_lqg_default();
    jgnc::HInfController ctrl(p);
    auto cmd = ctrl.compute(make_nan_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

TEST(HInfAdversarial, InfStateProducesFiniteOutput) {
    auto p = jgnc::HInfControllerParams::make_lqg_default();
    jgnc::HInfController ctrl(p);
    auto cmd = ctrl.compute(make_inf_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

// ===========================================================================
// INDI — singular G + NaN input
// ===========================================================================

TEST(IndiAdversarial, NaNStateProducesFiniteOutput) {
    jgnc::IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Identity();
    jgnc::IndiAutopilot ctrl(p);
    auto cmd = ctrl.compute(make_nan_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd));
}

TEST(IndiAdversarial, SingularGUseDampedPinv) {
    jgnc::IndiAutopilotParams p;
    p.control_effectiveness = Matrix3::Zero();
    p.throw_on_singular_g = false;
    jgnc::IndiAutopilot ctrl(p);
    auto cmd = ctrl.compute(make_nominal_nav(), make_nominal_cmd(), 0);
    EXPECT_TRUE(output_finite(cmd))
        << "singular G with damped pinv must still produce finite output";
}

// ===========================================================================
// PN Guidance — near-zero range (geometric singularity)
// ===========================================================================

TEST(PnAdversarial, ZeroRangeDoesNotExplode) {
    jgnc::PNConfig cfg;
    jgnc::ProportionalNavigationGuidance pn(cfg);
    auto nav = make_nominal_nav();
    auto tgt = make_target_at(nav.pos_ned, Vector3(0, 50, 0));
    auto cmd = pn.compute(nav, std::optional<jgnc::TargetState>(tgt), 0);
    EXPECT_TRUE(cmd.accel_cmd_ned.allFinite())
        << "zero range must not produce NaN accel command";
}

TEST(PnAdversarial, ZeroClosingSpeedDoesNotExplode) {
    jgnc::PNConfig cfg;
    jgnc::ProportionalNavigationGuidance pn(cfg);
    auto nav = make_nominal_nav();
    auto tgt = make_target_at(
        nav.pos_ned + Vector3(1000, 0, 0),
        nav.vel_ned);
    auto cmd = pn.compute(nav, std::optional<jgnc::TargetState>(tgt), 0);
    EXPECT_TRUE(cmd.accel_cmd_ned.allFinite())
        << "zero closing speed must not produce NaN";
}

TEST(PnAdversarial, NaNTargetDoesNotPropagate) {
    jgnc::PNConfig cfg;
    jgnc::ProportionalNavigationGuidance pn(cfg);
    auto nav = make_nominal_nav();
    auto tgt = make_target_at(Vector3(kNaN, 0, 0), Vector3::Zero());
    auto cmd = pn.compute(nav, std::optional<jgnc::TargetState>(tgt), 0);
    EXPECT_TRUE(cmd.accel_cmd_ned.allFinite() ||
                cmd.accel_cmd_ned.isZero())
        << "NaN target must not propagate to accel command";
}

// ===========================================================================
// Optimal PN — t_go floor + near-zero range
// ===========================================================================

TEST(OptimalPnAdversarial, ZeroRangeDoesNotExplode) {
    jgnc::OptimalPnConfig cfg;
    jgnc::OptimalPnGuidance opn(cfg);
    auto nav = make_nominal_nav();
    auto tgt = make_target_at(nav.pos_ned, Vector3(0, 50, 0));
    auto cmd = opn.compute(nav, std::optional<jgnc::TargetState>(tgt), 0);
    EXPECT_TRUE(cmd.accel_cmd_ned.allFinite())
        << "zero range must trigger accept_radius guard, not NaN";
}

TEST(OptimalPnAdversarial, TGoFloorPreventsBlowup) {
    jgnc::OptimalPnConfig cfg;
    cfg.t_go_min = 0.05;
    jgnc::OptimalPnGuidance opn(cfg);
    auto nav = make_nominal_nav();
    auto tgt = make_target_at(
        nav.pos_ned + Vector3(1, 0, 0),
        Vector3(-500, 0, 0));
    auto cmd = opn.compute(nav, std::optional<jgnc::TargetState>(tgt), 0);
    EXPECT_TRUE(cmd.accel_cmd_ned.allFinite())
        << "very small t_go must be floored, not blow up N'/t_go²";
}

// ===========================================================================
// Allocation — NaN moment input
// ===========================================================================

TEST(AllocationAdversarial, FinAllocatorNaNMomentBounded) {
    jgnc::FinAllocatorParams fp;
    jgnc::FinAllocator alloc(fp);
    jgnc::ControlCmd cmd{};
    cmd.moment_body = Vector3(kNaN, 0, 10);
    auto result = alloc.allocate(cmd, make_nominal_nav());
    EXPECT_TRUE(result.fin_deflections.allFinite())
        << "NaN moment must not propagate to fin deflections";
}

TEST(AllocationAdversarial, FinAllocatorInfMomentSaturates) {
    jgnc::FinAllocatorParams fp;
    jgnc::FinAllocator alloc(fp);
    jgnc::ControlCmd cmd{};
    cmd.moment_body = Vector3(kInf, 0, 0);
    auto result = alloc.allocate(cmd, make_nominal_nav());
    EXPECT_TRUE(result.fin_deflections.allFinite())
        << "Inf moment must saturate, not propagate";
}

// ===========================================================================
// Adversarial burst — 50 alternating bad/good through PID controller
// ===========================================================================

TEST(ControllerAdversarial, BurstOfNaNDoesNotCorruptPid) {
    jgnc::PIDCascadeAutopilot pid;
    auto good_nav = make_nominal_nav();
    auto good_cmd = make_nominal_cmd();

    for (int i = 0; i < 50; ++i) {
        if (i % 3 == 0) {
            pid.compute(make_nan_nav(), good_cmd, 0);
        } else {
            auto out = pid.compute(good_nav, good_cmd, 0);
            EXPECT_TRUE(output_finite(out))
                << "PID must recover after NaN burst at tick " << i;
        }
        good_nav.t += 0.01;
    }
}

// ===========================================================================
// FactorGraphSmoother — Rule #12 adversarial fixture.
//
// Every add_*_factor() validates the measurement (allFinite) and the
// information matrix (square, finite, symmetric, PSD) at the add gate; a
// malformed factor is dropped (++numeric_rejections_) so it can never enter the
// normal equations H = Σ JᵀΩJ. These tests inject the canonical adversarial
// patterns and assert: (a) the factor is rejected + counted, (b) optimize()
// leaves every keyframe state + marginal covariance finite even when malformed
// factors were submitted alongside valid ones.
// ===========================================================================

TEST(FactorGraphAdversarial, RejectsNonFiniteGpsPosition) {
    jgnc::FactorGraphSmoother s;
    s.set_num_keyframes(1);
    const int r0 = s.numeric_rejections();
    s.add_gps_factor(0, Vector3(kNaN, 0.0, 0.0), Matrix3::Identity());
    EXPECT_GT(s.numeric_rejections(), r0)
        << "NaN measurement must be dropped at the add gate (Rule #12)";
}

TEST(FactorGraphAdversarial, RejectsNonPsdInformation) {
    jgnc::FactorGraphSmoother s;
    s.set_num_keyframes(1);
    Matrix3 bad = Matrix3::Identity();
    bad(2, 2) = -5.0;  // a negative eigenvalue ⇒ information is not PSD
    const int r0 = s.numeric_rejections();
    s.add_gps_factor(0, Vector3::Zero(), bad);
    EXPECT_GT(s.numeric_rejections(), r0)
        << "non-PSD information is the inverse-covariance R-floor analogue";
}

TEST(FactorGraphAdversarial, RejectsNaNInformation) {
    jgnc::FactorGraphSmoother s;
    s.set_num_keyframes(1);
    Matrix3 bad = Matrix3::Identity();
    bad(0, 0) = kNaN;  // allFinite() must be checked BEFORE the symmetry test
    const int r0 = s.numeric_rejections();
    s.add_gps_factor(0, Vector3::Zero(), bad);
    EXPECT_GT(s.numeric_rejections(), r0);
}

TEST(FactorGraphAdversarial, RejectsNonFinitePrior) {
    jgnc::FactorGraphSmoother s;
    s.set_num_keyframes(1);
    Eigen::VectorXd prior = Eigen::VectorXd::Zero(15);
    prior(0) = kInf;
    const Eigen::MatrixXd info = Eigen::MatrixXd::Identity(15, 15);
    const int r0 = s.numeric_rejections();
    s.add_prior(0, prior, info);
    EXPECT_GT(s.numeric_rejections(), r0);
}

TEST(FactorGraphAdversarial, RejectsNaNBaro) {
    jgnc::FactorGraphSmoother s;
    s.set_num_keyframes(1);
    const int r0 = s.numeric_rejections();
    s.add_baro_factor(0, kNaN, 1.0);
    EXPECT_GT(s.numeric_rejections(), r0);
}

TEST(FactorGraphAdversarial, OptimizeStaysFiniteWithMalformedFactorsDropped) {
    jgnc::FactorGraphSmoother s;
    s.set_num_keyframes(2);
    const Eigen::VectorXd prior = Eigen::VectorXd::Zero(15);
    const Eigen::MatrixXd info15 = Eigen::MatrixXd::Identity(15, 15);
    s.add_prior(0, prior, info15);
    s.add_gps_factor(0, Vector3(1.0, 2.0, 3.0), Matrix3::Identity());
    s.add_gps_factor(1, Vector3(1.1, 2.1, 3.1), Matrix3::Identity());
    s.add_constant_velocity_factor(0, 1, Eigen::MatrixXd::Identity(15, 15));

    // Inject malformed factors — all must be dropped, none may corrupt H.
    s.add_gps_factor(0, Vector3(kNaN, 0.0, 0.0), Matrix3::Identity());
    Matrix3 nonpsd = Matrix3::Identity();
    nonpsd(1, 1) = -3.0;
    s.add_gps_factor(1, Vector3::Zero(), nonpsd);

    EXPECT_GE(s.numeric_rejections(), 2)
        << "both malformed factors must be dropped";
    const bool ok = s.optimize();
    (void)ok;  // convergence not asserted; finiteness is the Rule #12 invariant
    for (const auto& kf : s.keyframes()) {
        EXPECT_TRUE(kf.state.allFinite())
            << "keyframe state must stay finite despite malformed factors";
        EXPECT_TRUE(kf.marginal_cov.allFinite());
    }
}

// ===========================================================================
// MultipleHypothesisTracker — Rule #12 adversarial fixture.
//
// step() drops any measurement whose position or covariance is non-finite
// before it can reach the gate / Kalman update (++rejected_measurements_), and
// compute_gate_terms()/kf_update_() floor the measurement covariance + check
// the LDLT info()/PSD before consuming the solve. These tests assert: (a)
// poisoned returns are counted + discarded, (b) every surviving track state +
// covariance stays finite, (c) a zero (finite) covariance is floored rather
// than rejected, and (d) the tracker keeps working through an adversarial
// burst.
// ===========================================================================
namespace {

jgnc::MhtMeasurement mht_meas(const Vector3& pos, const Matrix3& cov) {
    jgnc::MhtMeasurement z;
    z.pos = pos;
    z.covariance = cov;
    return z;
}

bool mht_tracks_finite(const jgnc::MultipleHypothesisTracker& mht) {
    for (const auto& tr : mht.best_hypothesis().tracks) {
        if (!tr.state.allFinite() || !tr.covariance.allFinite()) return false;
    }
    return true;
}

}  // namespace

TEST(MhtAdversarial, DropsNonFiniteMeasurement) {
    jgnc::MultipleHypothesisTracker mht;
    const int64_t r0 = mht.rejected_measurements();
    std::vector<jgnc::MhtMeasurement> meas{
        mht_meas(Vector3(kNaN, 0.0, 0.0), Matrix3::Identity())};
    mht.step(1.0, meas);
    EXPECT_GT(mht.rejected_measurements(), r0)
        << "non-finite position must be dropped at the step() gate (Rule #12)";
    EXPECT_TRUE(mht_tracks_finite(mht));
}

TEST(MhtAdversarial, DropsInfCovarianceMeasurement) {
    jgnc::MultipleHypothesisTracker mht;
    const int64_t r0 = mht.rejected_measurements();
    Matrix3 cov = Matrix3::Identity();
    cov(1, 1) = kInf;
    std::vector<jgnc::MhtMeasurement> meas{mht_meas(Vector3::Zero(), cov)};
    mht.step(1.0, meas);
    EXPECT_GT(mht.rejected_measurements(), r0);
    EXPECT_TRUE(mht_tracks_finite(mht));
}

TEST(MhtAdversarial, ZeroCovarianceFlooredNotPoisoned) {
    jgnc::MultipleHypothesisTracker mht;
    // A zero covariance is finite ⇒ floored (kMeasCovFloor), NOT rejected.
    const int64_t r0 = mht.rejected_measurements();
    std::vector<jgnc::MhtMeasurement> meas{
        mht_meas(Vector3(10.0, 20.0, 30.0), Matrix3::Zero())};
    mht.step(1.0, meas);
    EXPECT_EQ(mht.rejected_measurements(), r0)
        << "a finite (zero) covariance is floored, not counted as a rejection";
    EXPECT_TRUE(mht_tracks_finite(mht));
}

TEST(MhtAdversarial, SurvivesAdversarialBurstAndStillTracks) {
    jgnc::MultipleHypothesisTracker mht;
    const int64_t r0 = mht.rejected_measurements();
    Scalar t = 0.0;
    for (int i = 0; i < 30; ++i) {
        t += 0.1;
        std::vector<jgnc::MhtMeasurement> meas;
        // A clean target marching along +N at constant velocity.
        meas.push_back(
            mht_meas(Vector3(static_cast<Scalar>(i), 0.0, 0.0),
                     Matrix3::Identity()));
        if (i % 3 == 0) {
            meas.push_back(
                mht_meas(Vector3(kNaN, kInf, 0.0), Matrix3::Identity()));
        }
        mht.step(t, meas);
        EXPECT_TRUE(mht_tracks_finite(mht))
            << "all track state must stay finite during the burst (i=" << i
            << ")";
    }
    EXPECT_GT(mht.rejected_measurements(), r0)
        << "poisoned returns in the burst must be counted as rejected";
}

// ===========================================================================
// OptimalPN — Rule #12 finite-geometry guard.
//
// The IEEE-754 accept/closing gates inside OPN short-circuit on NaN
// (`NaN < x == false`), so a non-finite target/own-state geometry would slip
// past them and reach `accel_cmd_ned`. The entry guard rejects to Standby so no
// NaN acceleration is ever commanded. PN already guards this; OPN now matches.
// ===========================================================================

// Phase ≥ 5 is required to reach the homing path (flight_phase < 5 short-
// circuits to Boost before the target is even resolved).
constexpr int kOpnHomingPhase = 10;

TEST(OptimalPnAdversarial, NaNTargetYieldsStandbyNoNaNAccel) {
    jgnc::OptimalPnGuidance opn;
    jgnc::TargetState tgt = make_target_at(Vector3(kNaN, 1000.0, -1000.0),
                                           Vector3(50.0, 0.0, 0.0));
    auto c = opn.compute(make_nominal_nav(), tgt, kOpnHomingPhase);
    EXPECT_EQ(c.mode, jgnc::MissionMode::Standby)
        << "a non-finite target geometry must reject to Standby";
    if (c.has_accel_cmd) {
        EXPECT_TRUE(c.accel_cmd_ned.allFinite())
            << "NaN target must not propagate to the OPN accel command";
    }
}

TEST(OptimalPnAdversarial, InfOwnVelocityYieldsStandby) {
    jgnc::OptimalPnGuidance opn;
    jgnc::TargetState tgt = make_target_at(Vector3(3000.0, 0.0, -1000.0),
                                           Vector3(50.0, 0.0, 0.0));
    auto c = opn.compute(make_inf_nav(), tgt, kOpnHomingPhase);  // own vel_ned(0)=+Inf
    EXPECT_EQ(c.mode, jgnc::MissionMode::Standby);
    if (c.has_accel_cmd) {
        EXPECT_TRUE(c.accel_cmd_ned.allFinite());
    }
}

TEST(OptimalPnAdversarial, ValidEngagementStillCommands) {
    // Regression: the finite guard must NOT reject a valid closing engagement
    // (target ahead in +N, missile closing at 300 m/s, homing phase).
    jgnc::OptimalPnGuidance opn;
    jgnc::TargetState tgt = make_target_at(Vector3(3000.0, 200.0, -1000.0),
                                           Vector3(80.0, 0.0, 0.0));
    auto c = opn.compute(make_nominal_nav(), tgt, kOpnHomingPhase);
    EXPECT_TRUE(c.has_accel_cmd)
        << "a valid finite closing engagement must still produce a command";
    EXPECT_TRUE(c.accel_cmd_ned.allFinite());
    EXPECT_NE(c.mode, jgnc::MissionMode::Standby)
        << "the finite guard must not reject a valid engagement";
}
