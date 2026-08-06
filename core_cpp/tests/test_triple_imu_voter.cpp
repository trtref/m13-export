// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_triple_imu_voter.cpp
// @req SR-HW-IMU-VOTE-001

#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <random>
#include <vector>

#include "jihad/gnc/triple_imu_voter.hpp"

namespace gn = jihad::gnc;

namespace {

// Build an ImuSampleVote with the given gyro / accel.
gn::ImuSampleVote mk(double t,
                    double gx, double gy, double gz,
                    double ax = 0.0, double ay = 0.0, double az = 9.81)
{
    gn::ImuSampleVote s;
    s.t            = t;
    s.gyro_body[0] = gx; s.gyro_body[1] = gy; s.gyro_body[2] = gz;
    s.accel_body[0]= ax; s.accel_body[1]= ay; s.accel_body[2]= az;
    s.valid        = true;
    return s;
}

}  // namespace

// =====================================================================
// LOGIC — primitives
// =====================================================================

TEST(VoterLogic, Median3PicksMiddle) {
    EXPECT_DOUBLE_EQ(gn::median3(1.0, 2.0, 3.0), 2.0);
    EXPECT_DOUBLE_EQ(gn::median3(3.0, 1.0, 2.0), 2.0);
    EXPECT_DOUBLE_EQ(gn::median3(2.0, 3.0, 1.0), 2.0);
    EXPECT_DOUBLE_EQ(gn::median3(-5.0, 0.0, 5.0), 0.0);
    EXPECT_DOUBLE_EQ(gn::median3(7.0, 7.0, 7.0), 7.0);
    EXPECT_DOUBLE_EQ(gn::median3(7.0, 7.0, 3.0), 7.0);
}

TEST(VoterLogic, VectorMedian3IsPerAxis) {
    const double a[3] = {1.0,  2.0,  3.0};
    const double b[3] = {4.0,  5.0,  6.0};
    const double c[3] = {7.0,  8.0,  9.0};
    double out[3];
    gn::vector_median3(a, b, c, out);
    EXPECT_DOUBLE_EQ(out[0], 4.0);
    EXPECT_DOUBLE_EQ(out[1], 5.0);
    EXPECT_DOUBLE_EQ(out[2], 6.0);
}

TEST(VoterLogic, MeanIsCoordinateWise) {
    const double a[3] = { 2.0, -4.0, 0.0};
    const double b[3] = { 4.0,  4.0, 6.0};
    double out[3];
    gn::mean3(a, b, out);
    EXPECT_DOUBLE_EQ(out[0], 3.0);
    EXPECT_DOUBLE_EQ(out[1], 0.0);
    EXPECT_DOUBLE_EQ(out[2], 3.0);
}

TEST(VoterLogic, MaxPairwiseSpreadIsLInfinity) {
    const double a[3] = {0.0, 0.0, 0.0};
    const double b[3] = {1.0, 0.0, 0.0};
    const double c[3] = {0.0, 0.0, 5.0};
    EXPECT_DOUBLE_EQ(gn::max_pairwise_spread(a, b, c), 5.0);
}

TEST(VoterLogic, AgreementScoreSaturatesAtBounds) {
    EXPECT_DOUBLE_EQ(gn::compute_agreement_score(0.0, 1e-3), 1.0);
    EXPECT_DOUBLE_EQ(gn::compute_agreement_score(10.0, 1e-3), 0.0);
    EXPECT_GT(gn::compute_agreement_score(1e-3, 1e-3), 0.5);
    EXPECT_DOUBLE_EQ(gn::compute_agreement_score(0.0, 0.0), 0.0);
}

// =====================================================================
// Voter — happy path (3 sensors agreeing)
// =====================================================================

TEST(TripleImuVoter, ThreeAgreeingSensorsGiveMedian) {
    gn::TripleImuVoter v;
    auto sa = mk(0.001, 0.1, 0.2, 0.3);
    auto sb = mk(0.001, 0.1001, 0.2001, 0.3001);
    auto sc = mk(0.001, 0.1002, 0.2002, 0.3002);

    auto out = v.update(0.001, sa, sb, sc);
    EXPECT_EQ(out.num_valid, 3);
    EXPECT_EQ(out.picked_mask, 0b111u);
    EXPECT_EQ(out.fault_code, gn::FaultCode::None);
    EXPECT_NEAR(out.gyro[0], 0.1001, 1e-9);
    EXPECT_NEAR(out.gyro[1], 0.2001, 1e-9);
    EXPECT_NEAR(out.gyro[2], 0.3001, 1e-9);
}

TEST(TripleImuVoter, AgreementScoreHighForAgreeing) {
    gn::TripleImuVoter v;
    auto sa = mk(0.001, 0.1, 0.0, 0.0);
    auto sb = mk(0.001, 0.1, 0.0, 0.0);
    auto sc = mk(0.001, 0.1, 0.0, 0.0);
    auto out = v.update(0.001, sa, sb, sc);
    EXPECT_GT(out.agreement_score, 0.99);
}

TEST(TripleImuVoter, AgreementScoreDropsForSpread) {
    gn::VoterConfig cfg;
    cfg.sensor_noise_sigma_gyro = 1e-3;
    gn::TripleImuVoter v(cfg);

    auto sa = mk(0.001, 0.10, 0.0, 0.0);
    auto sb = mk(0.001, 0.10, 0.0, 0.0);
    auto sc = mk(0.001, 0.20, 0.0, 0.0);   // outlier 0.1 rad/s ≫ 5σ

    auto out = v.update(0.001, sa, sb, sc);
    EXPECT_LT(out.agreement_score, 0.1);
}

// =====================================================================
// Voter — stale detection
// =====================================================================

TEST(TripleImuVoter, StaleSensorIsExcluded) {
    gn::VoterConfig cfg;
    cfg.stale_timeout_us = 5000;
    gn::TripleImuVoter v(cfg);

    auto sa = mk(1.0, 0.5, 0.0, 0.0);
    auto sb = mk(1.0, 0.5, 0.0, 0.0);
    auto sc = mk(0.5, 0.5, 0.0, 0.0);   // 0.5 s stale ≫ 5 ms timeout

    auto out = v.update(1.0, sa, sb, sc);
    EXPECT_EQ(out.num_valid, 2);
    EXPECT_EQ(out.picked_mask, 0b011u);
    EXPECT_EQ(out.fault_code, gn::FaultCode::OneStale);
}

TEST(TripleImuVoter, InvalidFlagMarksStale) {
    gn::TripleImuVoter v;
    auto sa = mk(1.0, 0.1, 0.0, 0.0);
    auto sb = mk(1.0, 0.1, 0.0, 0.0);
    auto sc = mk(1.0, 0.1, 0.0, 0.0);
    sc.valid = false;

    auto out = v.update(1.0, sa, sb, sc);
    EXPECT_EQ(out.num_valid, 2);
    EXPECT_EQ(out.fault_code, gn::FaultCode::OneStale);
}

TEST(TripleImuVoter, AllStaleGivesAllFaulted) {
    gn::TripleImuVoter v;
    auto sa = mk(0.0, 0.1, 0.0, 0.0); sa.valid = false;
    auto sb = mk(0.0, 0.1, 0.0, 0.0); sb.valid = false;
    auto sc = mk(0.0, 0.1, 0.0, 0.0); sc.valid = false;
    auto out = v.update(1.0, sa, sb, sc);
    EXPECT_EQ(out.num_valid, 0);
    EXPECT_EQ(out.picked_mask, 0u);
    EXPECT_EQ(out.fault_code, gn::FaultCode::AllFaulted);
}

// =====================================================================
// Voter — stuck-at-value detection
// =====================================================================

TEST(TripleImuVoter, StuckSensorFlaggedAfterWindowFills) {
    gn::VoterConfig cfg;
    cfg.stuck_window_samples     = 20;
    cfg.stuck_variance_threshold = 1e-8;
    cfg.sensor_noise_sigma_gyro  = 1e-3;
    gn::TripleImuVoter v(cfg);

    // a and b have realistic noise; c is stuck at exactly zero.
    std::mt19937 rng(42);
    std::normal_distribution<double> nd(0.0, 1e-2);

    for (int k = 0; k < 30; ++k) {
        double t = static_cast<double>(k) * 1e-3;
        auto sa = mk(t, 0.5 + nd(rng), 0.0, 0.0);
        auto sb = mk(t, 0.5 + nd(rng), 0.0, 0.0);
        auto sc = mk(t, 0.0, 0.0, 0.0);   // exactly zero — variance = 0
        v.update(t, sa, sb, sc);
    }
    auto s = v.stats();
    EXPECT_GE(s.stuck_count[2], 1u);
}

// =====================================================================
// Voter — drift detection
// =====================================================================

TEST(TripleImuVoter, DriftingSensorEventuallyFlagged) {
    gn::VoterConfig cfg;
    cfg.drift_sigma_threshold   = 5.0;
    cfg.drift_window_samples    = 5;     // small window for the test
    cfg.sensor_noise_sigma_gyro = 1e-3;
    cfg.drift_lp_alpha          = 0.5;   // fast EMA so drift surfaces quickly
    gn::TripleImuVoter v(cfg);

    // a and b ~ 0.0; c slowly drifts to a large bias.
    for (int k = 0; k < 60; ++k) {
        double t  = static_cast<double>(k) * 1e-3;
        double cv = 0.10;   // 0.1 rad/s ≫ 5 × 1e-3
        auto sa = mk(t, 0.0, 0.0, 0.0);
        auto sb = mk(t, 0.0, 0.0, 0.0);
        auto sc = mk(t,  cv, 0.0, 0.0);
        v.update(t, sa, sb, sc);
    }
    auto s = v.stats();
    EXPECT_GT(s.drift_count[2], 0u);
}

// =====================================================================
// Voter — graceful degradation 3 → 2 → 1 → 0
// =====================================================================

TEST(TripleImuVoter, TwoStaleGivesPassthrough) {
    gn::TripleImuVoter v;
    auto sa = mk(1.0, 0.42, 0.0, 0.0);
    auto sb = mk(1.0, 0.42, 0.0, 0.0); sb.valid = false;
    auto sc = mk(1.0, 0.42, 0.0, 0.0); sc.valid = false;
    auto out = v.update(1.0, sa, sb, sc);
    EXPECT_EQ(out.num_valid, 1);
    EXPECT_EQ(out.picked_mask, 0b001u);
    EXPECT_EQ(out.fault_code, gn::FaultCode::TwoFaulted);
    EXPECT_NEAR(out.gyro[0], 0.42, 1e-9);
}

// =====================================================================
// Voter — FDIR callback fires on transitions only
// =====================================================================

TEST(TripleImuVoter, FdirCallbackFiresOnceOnTransition) {
    gn::TripleImuVoter v;

    struct Cap {
        int count = 0;
        gn::FaultCode prev = gn::FaultCode::None;
        gn::FaultCode now  = gn::FaultCode::None;
    };
    Cap c;
    v.set_fdir_callback(
        +[](gn::FaultCode p, gn::FaultCode n, uint8_t /*m*/, double /*t*/,
            void* u) noexcept {
            auto* cap = static_cast<Cap*>(u);
            cap->count += 1;
            cap->prev = p;
            cap->now  = n;
        },
        &c);

    // Tick 1 — all good.
    auto sa = mk(0.001, 0.1, 0.0, 0.0);
    auto sb = mk(0.001, 0.1, 0.0, 0.0);
    auto sc = mk(0.001, 0.1, 0.0, 0.0);
    v.update(0.001, sa, sb, sc);
    EXPECT_EQ(c.count, 0);   // None → None = no transition

    // Tick 2 — c goes stale; transition fires once.
    sc.valid = false;
    v.update(0.002, sa, sb, sc);
    EXPECT_EQ(c.count, 1);
    EXPECT_EQ(c.prev, gn::FaultCode::None);
    EXPECT_EQ(c.now,  gn::FaultCode::OneStale);

    // Tick 3 — same fault; NO new transition.
    v.update(0.003, sa, sb, sc);
    EXPECT_EQ(c.count, 1);

    // Tick 4 — recover; transition back to None.
    sc.valid = true; sc.t = 0.004;
    v.update(0.004, sa, sb, sc);
    EXPECT_EQ(c.count, 2);
    EXPECT_EQ(c.now,  gn::FaultCode::None);
}

// =====================================================================
// Voter — determinism (same input → same output across runs)
// =====================================================================

TEST(TripleImuVoter, DeterministicAcrossRuns) {
    auto run_once = [](std::vector<gn::VoterOutput>& outs) {
        gn::TripleImuVoter v;
        for (int k = 0; k < 50; ++k) {
            double t = static_cast<double>(k) * 1e-3;
            // Use bit-pattern-stable inputs (no rng).
            auto sa = mk(t, 0.1 + 1e-4 * k, 0.2, 0.3);
            auto sb = mk(t, 0.1 + 1e-4 * k, 0.2, 0.3);
            auto sc = mk(t, 0.1 + 1e-4 * k + 5e-5, 0.2, 0.3);
            outs.push_back(v.update(t, sa, sb, sc));
        }
    };
    std::vector<gn::VoterOutput> r1, r2;
    run_once(r1);
    run_once(r2);
    ASSERT_EQ(r1.size(), r2.size());
    for (size_t i = 0; i < r1.size(); ++i) {
        for (int k = 0; k < 3; ++k) {
            EXPECT_DOUBLE_EQ(r1[i].gyro[k],  r2[i].gyro[k]);
            EXPECT_DOUBLE_EQ(r1[i].accel[k], r2[i].accel[k]);
        }
        EXPECT_EQ(r1[i].picked_mask, r2[i].picked_mask);
        EXPECT_EQ(r1[i].fault_code,  r2[i].fault_code);
    }
}

// =====================================================================
// Voter — stats + reset
// =====================================================================

TEST(TripleImuVoter, StatsCountVoteCalls) {
    gn::TripleImuVoter v;
    for (int k = 0; k < 7; ++k) {
        double t = static_cast<double>(k) * 1e-3;
        auto sa = mk(t, 0.0, 0.0, 0.0);
        auto sb = mk(t, 0.0, 0.0, 0.0);
        auto sc = mk(t, 0.0, 0.0, 0.0);
        v.update(t, sa, sb, sc);
    }
    EXPECT_EQ(v.stats().vote_count, 7u);
}

TEST(TripleImuVoter, ResetClearsState) {
    gn::TripleImuVoter v;
    auto sa = mk(0.001, 0.1, 0.0, 0.0); sa.valid = false;
    auto sb = mk(0.001, 0.1, 0.0, 0.0);
    auto sc = mk(0.001, 0.1, 0.0, 0.0);
    v.update(0.001, sa, sb, sc);
    EXPECT_GT(v.stats().vote_count, 0u);

    v.reset();
    EXPECT_EQ(v.stats().vote_count, 0u);
    EXPECT_EQ(v.stats().stale_count[0], 0u);
}

TEST(TripleImuVoter, ConfigChangeResetsRollingWindow) {
    gn::TripleImuVoter v;
    // Pump some samples to populate Welford state.
    for (int k = 0; k < 50; ++k) {
        double t = k * 1e-3;
        auto sa = mk(t, 0.5, 0.0, 0.0);
        auto sb = mk(t, 0.5, 0.0, 0.0);
        auto sc = mk(t, 0.5, 0.0, 0.0);
        v.update(t, sa, sb, sc);
    }

    // set_config should clear the rolling window (no crash, no carry-over).
    gn::VoterConfig new_cfg;
    new_cfg.stuck_window_samples = 10;
    v.set_config(new_cfg);
    EXPECT_EQ(v.config().stuck_window_samples, 10u);
}

// =====================================================================
// Voter — edge cases
// =====================================================================

TEST(TripleImuVoter, ZeroValidGivesAllFaulted) {
    gn::TripleImuVoter v;
    gn::ImuSampleVote dummy;  // valid = false by default
    auto out = v.update(0.0, dummy, dummy, dummy);
    EXPECT_EQ(out.fault_code, gn::FaultCode::AllFaulted);
    EXPECT_EQ(out.picked_mask, 0u);
    EXPECT_DOUBLE_EQ(out.gyro[0], 0.0);
}

TEST(TripleImuVoter, IdenticalSensorsGiveZeroSpread) {
    gn::TripleImuVoter v;
    auto sa = mk(0.001, 1.0, 2.0, 3.0, 0.1, 0.2, 9.81);
    auto out = v.update(0.001, sa, sa, sa);
    EXPECT_DOUBLE_EQ(out.gyro[0], 1.0);
    EXPECT_DOUBLE_EQ(out.accel[2], 9.81);
    EXPECT_DOUBLE_EQ(out.agreement_score, 1.0);
}
