// SPDX-License-Identifier: Apache-2.0
// test_nav_imm.cpp — IMM correctness (port parity + algorithmic invariants).
// @req SR-NAV-005 @req SR-PER-005

#include <gtest/gtest.h>

#include <cmath>
#include <limits>

#include "jihad/nav/ekf_state.hpp"
#include "jihad/nav/ekf15.hpp"
#include "jihad/nav/imm.hpp"

namespace jnav = jihad::nav;
using jihad::Vector3;
using jihad::Vector4;
using jihad::Scalar;

// ---------------------------------------------------------------------------
// Test helpers.
// ---------------------------------------------------------------------------
namespace {

// Build a NavStateInternal at rest at (px, py, pz).
jnav::NavStateInternal stationary_state(Scalar px, Scalar py, Scalar pz) {
    jnav::NavStateInternal s;
    s.pos_ned = Vector3(px, py, pz);
    s.vel_ned = Vector3::Zero();
    s.quat_body_to_ned = Vector4(1, 0, 0, 0);
    return s;
}

// 2-mode transition matrix with given stickiness s (probability of staying).
Eigen::MatrixXd Pi_2x2(Scalar s_boost, Scalar s_glide) {
    Eigen::MatrixXd Pi(2, 2);
    Pi(0, 0) = s_boost;        Pi(0, 1) = 1.0 - s_boost;
    Pi(1, 0) = 1.0 - s_glide;  Pi(1, 1) = s_glide;
    return Pi;
}

// Sum of all mode probabilities — should be 1.0 after every cycle.
Scalar sum_probs(const jnav::Imm& imm) {
    Scalar s = 0.0;
    for (int i = 0; i < imm.num_modes(); ++i) {
        s += imm.mode_probability(i);
    }
    return s;
}

// Quaternion norm helper.
Scalar quat_norm(const Vector4& q) { return q.norm(); }

}  // namespace

// ===========================================================================
// 1. Construction + uniform prior after add_mode
// ===========================================================================
TEST(Imm, AddModeAssignsUniformPrior) {
    jnav::Imm imm;
    EXPECT_EQ(imm.num_modes(), 0);

    const auto P0 = jnav::Ekf15::default_initial_covariance();

    imm.add_mode("BOOST", 1, stationary_state(0, 0, 0), P0);
    ASSERT_EQ(imm.num_modes(), 1);
    EXPECT_DOUBLE_EQ(imm.mode_probability(0), 1.0);

    imm.add_mode("GLIDE", 2, stationary_state(0, 0, 0), P0);
    ASSERT_EQ(imm.num_modes(), 2);
    EXPECT_DOUBLE_EQ(imm.mode_probability(0), 0.5);
    EXPECT_DOUBLE_EQ(imm.mode_probability(1), 0.5);

    imm.add_mode("TERMINAL", 3, stationary_state(0, 0, 0), P0);
    ASSERT_EQ(imm.num_modes(), 3);
    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(imm.mode_probability(i), 1.0 / 3.0, 1e-12);
    }
}

// ===========================================================================
// 2. Transition matrix dimension validation
// ===========================================================================
TEST(Imm, SetTransitionMatrixIgnoresWrongDimensions) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();
    imm.add_mode("A", 1, stationary_state(0, 0, 0), P0);
    imm.add_mode("B", 2, stationary_state(0, 0, 0), P0);

    // Default = identity 2×2.
    const auto Pi_default = imm.transition_matrix();
    ASSERT_EQ(Pi_default.rows(), 2);
    ASSERT_EQ(Pi_default.cols(), 2);
    EXPECT_DOUBLE_EQ(Pi_default(0, 0), 1.0);
    EXPECT_DOUBLE_EQ(Pi_default(1, 1), 1.0);

    // Wrong size 3×3 → silently ignored.
    Eigen::MatrixXd bad = Eigen::MatrixXd::Identity(3, 3);
    imm.set_transition_matrix(bad);
    EXPECT_DOUBLE_EQ(imm.transition_matrix()(0, 0), 1.0);
    EXPECT_EQ(imm.transition_matrix().rows(), 2);

    // Correct size accepted.
    Eigen::MatrixXd good = Pi_2x2(0.95, 0.99);
    imm.set_transition_matrix(good);
    EXPECT_DOUBLE_EQ(imm.transition_matrix()(0, 0), 0.95);
    // 1.0 - 0.95 in double is 0.05000000000000004 (FP rep), not exact 0.05.
    EXPECT_NEAR(imm.transition_matrix()(0, 1), 0.05, 1e-12);
}

// ===========================================================================
// 3. Predict propagates every mode's filter
// ===========================================================================
TEST(Imm, PredictAdvancesAllFilters) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();
    // Both modes start at rest at the origin.
    imm.add_mode("BOOST", 1, stationary_state(0, 0, 0), P0);
    imm.add_mode("GLIDE", 2, stationary_state(0, 0, 0), P0);

    // Apply the same accelerometer reading (specific force = +g downward in
    // body frame  →  body-frame [0,0,+g] when at rest) repeatedly.
    jnav::ImuSample imu;
    imu.dt = 0.01;
    imu.gyro_rad_s = Vector3::Zero();
    // Specific force for a body at rest in NED z-down is -g (the reaction
    // force is opposite to gravity). Matches test_nav_mhe.cpp.
    imu.accel_m_s2 = Vector3(0, 0, -9.80665);

    const Scalar t_initial_0 = imm.mode(0)->filter->state().t;
    const Scalar t_initial_1 = imm.mode(1)->filter->state().t;

    for (int k = 0; k < 50; ++k) imm.predict(imu);

    EXPECT_NEAR(imm.mode(0)->filter->state().t - t_initial_0, 50 * 0.01, 1e-9);
    EXPECT_NEAR(imm.mode(1)->filter->state().t - t_initial_1, 50 * 0.01, 1e-9);

    // For a stationary IMU sample, state stays near origin (drift bounded).
    EXPECT_LT(imm.mode(0)->filter->state().pos_ned.norm(), 1.0);
    EXPECT_LT(imm.mode(1)->filter->state().pos_ned.norm(), 1.0);
}

// ===========================================================================
// 4. Interaction preserves quaternion normalization
// ===========================================================================
TEST(Imm, InteractKeepsQuaternionsUnitNorm) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();

    // Mode A: identity quaternion.
    jnav::NavStateInternal sA = stationary_state(0, 0, 0);
    sA.quat_body_to_ned = Vector4(1, 0, 0, 0);

    // Mode B: rotated 30° about +Z. q = [cos(15°), 0, 0, sin(15°)].
    jnav::NavStateInternal sB = stationary_state(0, 0, 0);
    sB.quat_body_to_ned = Vector4(std::cos(15.0 * jihad::constants::PI / 180.0),
                                  0.0, 0.0,
                                  std::sin(15.0 * jihad::constants::PI / 180.0));

    imm.add_mode("A", 1, sA, P0);
    imm.add_mode("B", 2, sB, P0);

    // Use a transition matrix with strong cross-talk — encourages mixing.
    imm.set_transition_matrix(Pi_2x2(0.6, 0.6));

    imm.interact();
    EXPECT_TRUE(imm.diagnostics().interacted_this_cycle);

    for (int i = 0; i < imm.num_modes(); ++i) {
        const Vector4 q = imm.mode(i)->filter->state().quat_body_to_ned;
        EXPECT_NEAR(quat_norm(q), 1.0, 1e-9);
    }

    // The combined quaternion is also unit-norm.
    const auto combined = imm.combined_state();
    EXPECT_NEAR(combined.quat_body_to_ned.norm(), 1.0, 1e-9);
}

// ===========================================================================
// 5. Likelihood prefers the model whose state matches the GPS measurement
// ===========================================================================
TEST(Imm, LikelihoodPreferringModelMatchingGps) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();

    // Mode A is "near the GPS" (40 m east of origin).
    // Mode B is "far from the GPS" (origin).
    imm.add_mode("NEAR", 1, stationary_state(40.0, 0.0, 0.0), P0);
    imm.add_mode("FAR",  2, stationary_state(0.0,  0.0, 0.0), P0);

    // Identity Π — no transition pressure; only likelihood drives the update.
    Eigen::MatrixXd Pi = Eigen::MatrixXd::Identity(2, 2);
    imm.set_transition_matrix(Pi);

    // GPS measurement says "we are at 40 m east".
    jnav::GpsMeas meas;
    meas.pos_ned       = Vector3(40.0, 0.0, 0.0);
    meas.vel_ned       = Vector3::Zero();
    meas.pos_sigma_m   = 2.0;
    meas.vel_sigma_m_s = 0.5;
    meas.has_velocity  = true;

    // Disable EKF innovation gating (otherwise FAR's huge innovation may be
    // rejected before the likelihood is computed — but we want the
    // likelihood-update path itself to demote it).
    imm.update_gps(meas);

    EXPECT_GT(imm.mode_probability(0), imm.mode_probability(1));
    EXPECT_NEAR(sum_probs(imm), 1.0, 1e-9);
}

// ===========================================================================
// 6. Probabilities always sum to 1 after update_gps
// ===========================================================================
TEST(Imm, ProbabilitiesSumToOneAfterEveryUpdate) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();

    imm.add_mode("M0", 0, stationary_state(0,  0, 0), P0);
    imm.add_mode("M1", 1, stationary_state(10, 0, 0), P0);
    imm.add_mode("M2", 2, stationary_state(20, 0, 0), P0);
    imm.set_transition_matrix(Eigen::MatrixXd::Identity(3, 3) * 0.9 +
                              Eigen::MatrixXd::Constant(3, 3, 0.0333));

    jnav::ImuSample imu;
    imu.dt = 0.01;
    imu.accel_m_s2 = Vector3(0, 0, -9.80665);  // stationary specific force

    jnav::GpsMeas meas;
    meas.pos_sigma_m = 2.0;
    meas.vel_sigma_m_s = 0.5;
    meas.has_velocity  = true;

    for (int k = 0; k < 30; ++k) {
        meas.pos_ned = Vector3(0.5 * static_cast<Scalar>(k), 0, 0);
        meas.vel_ned = Vector3::Zero();
        imm.predict(imu);
        imm.update_gps(meas);
        EXPECT_NEAR(sum_probs(imm), 1.0, 1e-9) << "after update " << k;
    }
}

// ===========================================================================
// 7. Repeated GPS updates concentrate probability on the matching mode
// ===========================================================================
TEST(Imm, RepeatedUpdatesConcentrateOnMatchingMode) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();

    imm.add_mode("AT_50",  1, stationary_state(50.0, 0, 0), P0);
    imm.add_mode("AT_0",   2, stationary_state( 0.0, 0, 0), P0);
    imm.add_mode("AT_n50", 3, stationary_state(-50.0,0, 0), P0);
    // Identity transitions = no smoothing.
    imm.set_transition_matrix(Eigen::MatrixXd::Identity(3, 3));

    jnav::ImuSample imu;
    imu.dt = 0.01;
    imu.accel_m_s2 = Vector3(0, 0, -9.80665);  // stationary specific force

    jnav::GpsMeas meas;
    meas.pos_ned       = Vector3(50.0, 0, 0);
    meas.vel_ned       = Vector3::Zero();
    meas.pos_sigma_m   = 2.0;
    meas.vel_sigma_m_s = 0.5;
    meas.has_velocity  = true;

    for (int k = 0; k < 20; ++k) {
        imm.predict(imu);
        imm.update_gps(meas);
    }

    EXPECT_EQ(imm.most_likely_index(), 0);
    EXPECT_GT(imm.mode_probability(0), 0.6);
    EXPECT_NEAR(sum_probs(imm), 1.0, 1e-9);
}

// ===========================================================================
// 8. Combined state interpolates between modes by probability
// ===========================================================================
TEST(Imm, CombinedStateIsProbabilityWeighted) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();

    imm.add_mode("LOW",  1, stationary_state( 0.0, 0, 0), P0);
    imm.add_mode("HIGH", 2, stationary_state(100.0, 0, 0), P0);

    // Force probabilities: 0.25 / 0.75.
    imm.set_mode_probability(0, 0.25);
    imm.set_mode_probability(1, 0.75);
    imm.normalize_probabilities();
    ASSERT_NEAR(imm.mode_probability(0), 0.25, 1e-12);
    ASSERT_NEAR(imm.mode_probability(1), 0.75, 1e-12);

    const auto combined = imm.combined_state();
    EXPECT_NEAR(combined.pos_ned(0), 75.0, 1e-9);  // 0.25·0 + 0.75·100
    EXPECT_NEAR(combined.pos_ned(1),  0.0, 1e-9);
    EXPECT_NEAR(combined.pos_ned(2),  0.0, 1e-9);
    EXPECT_NEAR(combined.quat_body_to_ned.norm(), 1.0, 1e-12);
}

// ===========================================================================
// 9. set_mode_probability + normalize clamps to [0,1] and renormalizes
// ===========================================================================
TEST(Imm, NormalizeClampsAndRenormalizes) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();
    imm.add_mode("A", 1, stationary_state(0, 0, 0), P0);
    imm.add_mode("B", 2, stationary_state(0, 0, 0), P0);

    // Set raw values that don't sum to 1; one negative (will be clamped to 0
    // by `set_mode_probability`).
    imm.set_mode_probability(0, 2.0);   // → clamped to 1.0
    imm.set_mode_probability(1, -0.5);  // → clamped to 0.0
    imm.normalize_probabilities();

    EXPECT_DOUBLE_EQ(imm.mode_probability(0), 1.0);
    EXPECT_DOUBLE_EQ(imm.mode_probability(1), 0.0);
    EXPECT_NEAR(sum_probs(imm), 1.0, 1e-12);
}

// ===========================================================================
// 10. Most-likely index/phase tag matches the dominant mode
// ===========================================================================
TEST(Imm, MostLikelyAccessorsTrackTheDominantMode) {
    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();

    imm.add_mode("BOOST_STG1", 11, stationary_state(0, 0, 0), P0);
    imm.add_mode("BOOST_STG2", 22, stationary_state(0, 0, 0), P0);
    imm.add_mode("GLIDE",      33, stationary_state(0, 0, 0), P0);

    // Force mode 1 (STG2) to be the dominant one.
    imm.set_mode_probability(0, 0.10);
    imm.set_mode_probability(1, 0.70);
    imm.set_mode_probability(2, 0.20);
    imm.normalize_probabilities();

    EXPECT_EQ(imm.most_likely_index(), 1);
    EXPECT_EQ(imm.most_likely_phase_tag(), 22);

    // Out-of-range queries are safe.
    EXPECT_DOUBLE_EQ(imm.mode_probability(-1), 0.0);
    EXPECT_DOUBLE_EQ(imm.mode_probability(99), 0.0);
    EXPECT_EQ(imm.mode(-1), nullptr);
    EXPECT_EQ(imm.mode(99), nullptr);
}

// ===========================================================================
// 11. Rule #12 — adversarial GPS sigma cannot poison the mode probabilities
// ===========================================================================
//
// compute_likelihoods_ builds its own R = diag(σ_p², σ_v²) for the per-mode
// innovation covariance S = H·P·Hᵀ + R. The fix routes every variance through
// is_valid_sigma() + r_floor() (the same guard the four state filters use), so
// a malformed sensor packet can never make S singular and propagate NaN into
// the posterior normalisation. This guard locks the contract for σ ∈
// {0, NaN, Inf, <0, sub-floor}: probabilities stay finite, sum to 1, and the
// combined state never goes NaN.
TEST(Imm, AdversarialGpsSigmaKeepsProbabilitiesFinite) {
    const Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
    const Scalar kInf = std::numeric_limits<Scalar>::infinity();

    auto run_with_sigma = [](Scalar pos_sigma, Scalar vel_sigma) {
        jnav::Imm imm;
        const auto P0 = jnav::Ekf15::default_initial_covariance();
        imm.add_mode("NEAR", 1, stationary_state(40.0, 0.0, 0.0), P0);
        imm.add_mode("FAR",  2, stationary_state(0.0,  0.0, 0.0), P0);
        imm.set_transition_matrix(Eigen::MatrixXd::Identity(2, 2));

        jnav::GpsMeas meas;
        meas.pos_ned       = Vector3(40.0, 0.0, 0.0);
        meas.vel_ned       = Vector3::Zero();
        meas.pos_sigma_m   = pos_sigma;
        meas.vel_sigma_m_s = vel_sigma;
        meas.has_velocity  = true;

        imm.update_gps(meas);

        Scalar s = 0.0;
        for (int i = 0; i < imm.num_modes(); ++i) {
            const Scalar p = imm.mode_probability(i);
            EXPECT_TRUE(std::isfinite(p)) << "prob[" << i << "] not finite";
            s += p;
        }
        EXPECT_NEAR(s, 1.0, 1e-9);

        const auto c = imm.combined_state();
        EXPECT_TRUE(c.pos_ned.allFinite());
        EXPECT_TRUE(c.vel_ned.allFinite());
        EXPECT_TRUE(c.quat_body_to_ned.allFinite());
    };

    run_with_sigma(0.0, 0.0);     // zero sigma
    run_with_sigma(kNaN, kNaN);   // NaN sigma
    run_with_sigma(kInf, kInf);   // Inf sigma
    run_with_sigma(-1.0, -1.0);   // negative sigma
    run_with_sigma(1e-9, 1e-9);   // sub-floor sigma (σ² = 1e-18 < kRFloor)
}

// ===========================================================================
// 12. Rule #12 regression — Inf sigma falls back to the default, not to a
//     min-likelihood tie (red→green: pre-fix `> 0.0` let Inf through, so every
//     mode hit log_L = -clip and the posterior stayed at the uniform prior).
// ===========================================================================
TEST(Imm, InfiniteGpsSigmaFallsBackToDefaultNotMinLikelihood) {
    const Scalar kInf = std::numeric_limits<Scalar>::infinity();

    jnav::Imm imm;
    const auto P0 = jnav::Ekf15::default_initial_covariance();
    imm.add_mode("NEAR", 1, stationary_state(40.0, 0.0, 0.0), P0);
    imm.add_mode("FAR",  2, stationary_state(0.0,  0.0, 0.0), P0);
    imm.set_transition_matrix(Eigen::MatrixXd::Identity(2, 2));

    jnav::GpsMeas meas;
    meas.pos_ned       = Vector3(40.0, 0.0, 0.0);
    meas.vel_ned       = Vector3::Zero();
    meas.pos_sigma_m   = kInf;   // malformed: pre-fix → both modes min-likelihood
    meas.vel_sigma_m_s = kInf;
    meas.has_velocity  = true;

    imm.update_gps(meas);

    // With the default-sigma fallback the NEAR mode (matching the GPS fix) is
    // strictly preferred — exactly like the well-posed case in test #5.
    EXPECT_GT(imm.mode_probability(0), imm.mode_probability(1));
    EXPECT_NEAR(sum_probs(imm), 1.0, 1e-9);
}
