// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-MHT-001 SR-NAV-MHT-002 SR-NAV-MHT-003 SR-NAV-MHT-004
// test_mht_tracker.cpp — R3.5.4 MHT tracker correctness tests.

#include "jihad/gnc/mht_tracker.hpp"

#include <Eigen/Dense>  // Eigen::SelfAdjointEigenSolver — explicit (Rule #15)
#include <gtest/gtest.h>

#include <cmath>
#include <vector>

using jihad::Scalar;
using namespace jihad::gnc;

namespace {

MhtMeasurement mk_meas(Scalar t, double x, double y, double z, double sigma = 1.0) {
    MhtMeasurement m;
    m.t = t;
    m.pos << x, y, z;
    m.covariance = Eigen::Matrix<Scalar, 3, 3>::Identity() * (sigma * sigma);
    return m;
}

// Helper that builds std::vector<MhtMeasurement> from a single measurement.
// We avoid brace-init lists for std::vector<MhtMeasurement> because Eigen's
// fixed-size matrix fields break the required MoveInsertable semantics in
// some libstdc++ combinations on older Eigen releases (they trip the
// 16-byte alignment assertion inside vector's internal relocation).
std::vector<MhtMeasurement> one(MhtMeasurement m) {
    std::vector<MhtMeasurement> v;
    v.reserve(1);
    v.push_back(std::move(m));
    return v;
}

std::vector<MhtMeasurement> two(MhtMeasurement a, MhtMeasurement b) {
    std::vector<MhtMeasurement> v;
    v.reserve(2);
    v.push_back(std::move(a));
    v.push_back(std::move(b));
    return v;
}

std::vector<MhtMeasurement> three(MhtMeasurement a, MhtMeasurement b, MhtMeasurement c) {
    std::vector<MhtMeasurement> v;
    v.reserve(3);
    v.push_back(std::move(a));
    v.push_back(std::move(b));
    v.push_back(std::move(c));
    return v;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction + initial state
// ---------------------------------------------------------------------------
TEST(MhtTracker, StartsWithSingleEmptyHypothesis) {
    MultipleHypothesisTracker mht;
    EXPECT_EQ(mht.hypotheses().size(), 1u);
    EXPECT_TRUE(mht.hypotheses().front().tracks.empty());
    EXPECT_EQ(mht.scans_processed(), 0);
}

TEST(MhtTracker, ResetClearsEverything) {
    MultipleHypothesisTracker mht;
    auto meas = one(mk_meas(0.1, 10, 0, 0));
    mht.step(0.1, meas);
    EXPECT_GE(mht.scans_processed(), 1);
    EXPECT_GT(mht.next_track_id(), 1);

    mht.reset();
    EXPECT_EQ(mht.scans_processed(), 0);
    EXPECT_EQ(mht.next_track_id(), 1);
    EXPECT_EQ(mht.hypotheses().size(), 1u);
    EXPECT_TRUE(mht.hypotheses().front().tracks.empty());
}

// ---------------------------------------------------------------------------
// Single-target tracking
// ---------------------------------------------------------------------------
TEST(MhtTracker, SingleTargetIsTrackedAndEventuallyConfirmed) {
    MhtConfig cfg;
    cfg.confirm_hits = 3;
    cfg.confirm_within_scans = 5;
    MultipleHypothesisTracker mht(cfg);

    // 5 scans of a target moving at ~10 m/s in +x.
    for (int k = 0; k < 5; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, one(mk_meas(t, 10.0 * t, 0.0, 0.0, 1.0)));
    }

    // Best hypothesis should carry a confirmed track.
    auto confirmed = mht.confirmed_tracks();
    EXPECT_GE(confirmed.size(), 1u)
        << "No confirmed tracks after 5 scans of a clean target.";
    if (!confirmed.empty()) {
        // State x≈5 m at t=0.5, vx≈10 m/s; tolerate EKF convergence slop.
        EXPECT_NEAR(confirmed.front().state[0], 5.0, 2.0);
        EXPECT_GT(confirmed.front().state[3], 5.0);  // vx positive
    }
}

TEST(MhtTracker, TwoWellSeparatedTargetsProduceTwoConfirmedTracks) {
    MhtConfig cfg;
    cfg.confirm_hits = 3;
    cfg.confirm_within_scans = 5;
    cfg.max_hypotheses = 32;
    MultipleHypothesisTracker mht(cfg);

    for (int k = 0; k < 5; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, two(
            mk_meas(t,  100.0 + 5.0 * t,  0.0, 0.0, 1.0),
            mk_meas(t, -100.0 - 5.0 * t, 10.0, 0.0, 1.0)));
    }

    auto confirmed = mht.confirmed_tracks();
    EXPECT_GE(confirmed.size(), 2u)
        << "Two well-separated targets should both confirm.";
}

// ---------------------------------------------------------------------------
// Clutter rejection
// ---------------------------------------------------------------------------
TEST(MhtTracker, ClutterOnlyDoesNotConfirmTracks) {
    MhtConfig cfg;
    cfg.confirm_hits = 3;
    cfg.confirm_within_scans = 5;
    cfg.delete_after_misses = 2;
    cfg.pd = 0.9;
    cfg.clutter_density = 1e-3;  // plenty of clutter
    MultipleHypothesisTracker mht(cfg);

    // 10 scans of pure clutter — each scan drops a random-looking
    // measurement that doesn't persist near the previous one.
    const double positions[10][3] = {
        { 50,  20,   0}, {-80, -40,  10}, { 120, -60, -30}, { -30,  60,  40},
        { 200, -10,   5}, {-150,  70, -20}, {   0, -90,  15}, {  80,  30, -50},
        {-200,   0,  25}, {  60, -70,  35},
    };
    for (int k = 0; k < 10; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, one(mk_meas(t, positions[k][0], positions[k][1], positions[k][2], 1.0)));
    }

    auto confirmed = mht.confirmed_tracks();
    EXPECT_EQ(confirmed.size(), 0u)
        << "Clutter should not persist long enough to confirm.";
}

// ---------------------------------------------------------------------------
// Pruning discipline
// ---------------------------------------------------------------------------
TEST(MhtTracker, HypothesisCountStaysBelowCap) {
    MhtConfig cfg;
    cfg.max_hypotheses = 5;
    MultipleHypothesisTracker mht(cfg);

    for (int k = 0; k < 10; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, three(
            mk_meas(t,  100.0 + 5.0 * t, 0.0, 0.0, 1.0),
            mk_meas(t,    0.0,          50.0, 0.0, 1.0),
            mk_meas(t, -100.0,           0.0, 0.0, 1.0)));
        EXPECT_LE(static_cast<int>(mht.hypotheses().size()), cfg.max_hypotheses)
            << "Scan " << k << " exceeded max_hypotheses cap.";
    }
}

TEST(MhtTracker, ProbabilitiesNormalised) {
    MultipleHypothesisTracker mht;
    mht.step(0.1, two(mk_meas(0.1, 10, 0, 0, 1.0),
                       mk_meas(0.1,  0, 10, 0, 1.0)));
    Scalar sum = 0.0;
    for (const auto& h : mht.hypotheses()) sum += h.probability;
    EXPECT_NEAR(sum, 1.0, 1e-9);
    // Hypotheses sorted descending.
    for (size_t i = 1; i < mht.hypotheses().size(); ++i) {
        EXPECT_GE(mht.hypotheses()[i - 1].probability,
                  mht.hypotheses()[i].probability);
    }
}

// ---------------------------------------------------------------------------
// Covariance + prediction hygiene
// ---------------------------------------------------------------------------
TEST(MhtTracker, CovarianceStaysPositiveDefiniteAfterUpdates) {
    MultipleHypothesisTracker mht;
    for (int k = 0; k < 6; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, one(mk_meas(t, 10.0 * t, 0.0, 0.0, 1.0)));
        for (const auto& h : mht.hypotheses()) {
            for (const auto& tr : h.tracks) {
                Eigen::SelfAdjointEigenSolver<Eigen::Matrix<Scalar, 6, 6>> es(
                    tr.covariance);
                EXPECT_GT(es.eigenvalues().minCoeff(), -1e-10)
                    << "Non-PSD covariance at scan " << k
                    << ", track " << tr.id;
            }
        }
    }
}

TEST(MhtTracker, PredictGrowsCovarianceWithoutMeasurements) {
    MhtConfig cfg;
    cfg.delete_after_misses = 1000;  // don't delete so we can observe growth
    MultipleHypothesisTracker mht(cfg);

    // Seed with one measurement to birth a track.
    mht.step(0.1, one(mk_meas(0.1, 0, 0, 0, 1.0)));
    const auto& initial = mht.hypotheses().front().tracks.front();
    const Scalar p00 = initial.covariance(0, 0);

    // Now predict without any measurements → track stays, cov grows.
    mht.step(1.0, std::vector<MhtMeasurement>{});
    const auto& after = mht.hypotheses().front().tracks.front();
    EXPECT_GT(after.covariance(0, 0), p00);
}

// ---------------------------------------------------------------------------
// Gating
// ---------------------------------------------------------------------------
TEST(MhtTracker, HugeOutlierIsGatedOutAndDoesNotUpdateTrack) {
    MhtConfig cfg;
    cfg.gate_chi2 = 16.266;
    MultipleHypothesisTracker mht(cfg);

    // Seed: track at origin with tight covariance.
    mht.step(0.1, one(mk_meas(0.1, 0, 0, 0, 0.1)));
    const auto best_before = mht.best_hypothesis();

    // Wait: confirm_within_scans default is 5; we only care that a
    // wild outlier doesn't drag the best hypothesis to that position.
    mht.step(0.2, one(mk_meas(0.2, 1000, 0, 0, 0.1)));

    const auto best_after = mht.best_hypothesis();
    // The best hypothesis after the outlier should either (a) keep
    // the original track near the origin (gated-out), or (b) add a
    // new birth track at x=1000 but the original still exists near 0.
    bool original_near_origin = false;
    for (const auto& tr : best_after.tracks) {
        if (std::abs(tr.state[0]) < 100.0) {
            original_near_origin = true;
            break;
        }
    }
    EXPECT_TRUE(original_near_origin)
        << "Outlier pulled the best hypothesis away from the origin "
           "track — gating broken.";
}

// ---------------------------------------------------------------------------
// Track deletion
// ---------------------------------------------------------------------------
TEST(MhtTracker, TrackIsDeletedAfterConsecutiveMisses) {
    MhtConfig cfg;
    cfg.delete_after_misses = 2;
    cfg.confirm_hits = 1;  // fast confirm so we can test deletion
    cfg.confirm_within_scans = 5;
    MultipleHypothesisTracker mht(cfg);

    // Seed: confirm the track.
    mht.step(0.1, one(mk_meas(0.1, 0, 0, 0, 0.1)));
    mht.step(0.2, one(mk_meas(0.2, 1, 0, 0, 0.1)));

    EXPECT_GE(mht.confirmed_tracks().size(), 1u);

    // Now miss 3 scans in a row — track should be erased.
    const std::vector<MhtMeasurement> empty;
    mht.step(0.3, empty);
    mht.step(0.4, empty);
    mht.step(0.5, empty);

    EXPECT_EQ(mht.confirmed_tracks().size(), 0u);
}

// ---------------------------------------------------------------------------
// Config accessors
// ---------------------------------------------------------------------------
TEST(MhtTracker, ConfigIsQueryable) {
    MhtConfig cfg;
    cfg.max_hypotheses = 42;
    cfg.pd = 0.75;
    MultipleHypothesisTracker mht(cfg);
    EXPECT_EQ(mht.config().max_hypotheses, 42);
    EXPECT_NEAR(mht.config().pd, 0.75, 1e-12);
}

// ---------------------------------------------------------------------------
// Velocity learning + cross-axis purity
// ---------------------------------------------------------------------------
TEST(MhtTracker, VelocityEstimateConvergesOverManyScans) {
    MhtConfig cfg;
    cfg.confirm_hits = 3;
    MultipleHypothesisTracker mht(cfg);
    // 12 scans of a target moving at 8 m/s in +x at dt=0.1s.
    for (int k = 0; k < 12; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, one(mk_meas(t, 8.0 * t, 0.0, 0.0, 0.5)));
    }
    auto confirmed = mht.confirmed_tracks();
    ASSERT_GE(confirmed.size(), 1u);
    // After 12 KF updates the velocity should converge near 8 m/s.
    EXPECT_NEAR(confirmed.front().state[3], 8.0, 1.5)
        << "vx should converge near the true 8 m/s after 12 scans.";
    // Cross-axis velocities should stay close to zero.
    EXPECT_LT(std::abs(confirmed.front().state[4]), 2.0);
    EXPECT_LT(std::abs(confirmed.front().state[5]), 2.0);
}

// ---------------------------------------------------------------------------
// Track ID stability across scans (no spurious renumbering)
// ---------------------------------------------------------------------------
TEST(MhtTracker, ConfirmedTrackKeepsSameIdAcrossUpdates) {
    MhtConfig cfg;
    cfg.confirm_hits = 2;
    MultipleHypothesisTracker mht(cfg);
    mht.step(0.1, one(mk_meas(0.1, 0, 0, 0, 0.5)));
    mht.step(0.2, one(mk_meas(0.2, 1, 0, 0, 0.5)));
    auto first = mht.confirmed_tracks();
    ASSERT_GE(first.size(), 1u);
    int64_t id0 = first.front().id;

    mht.step(0.3, one(mk_meas(0.3, 2, 0, 0, 0.5)));
    mht.step(0.4, one(mk_meas(0.4, 3, 0, 0, 0.5)));
    auto later = mht.confirmed_tracks();
    ASSERT_GE(later.size(), 1u);
    bool found = false;
    for (const auto& tr : later) {
        if (tr.id == id0) { found = true; break; }
    }
    EXPECT_TRUE(found)
        << "Confirmed track ID should persist across subsequent updates.";
}

// ---------------------------------------------------------------------------
// Pruning bookkeeping — pruned_last_scan reports a non-negative count.
// ---------------------------------------------------------------------------
TEST(MhtTracker, PrunedCounterIsConsistent) {
    MhtConfig cfg;
    cfg.max_hypotheses = 4;
    MultipleHypothesisTracker mht(cfg);
    EXPECT_EQ(mht.pruned_last_scan(), 0);
    for (int k = 0; k < 6; ++k) {
        Scalar t = 0.1 * (k + 1);
        mht.step(t, three(
            mk_meas(t,  10.0 + k, 0.0, 0.0, 1.0),
            mk_meas(t,   0.0, 50.0, 0.0, 1.0),
            mk_meas(t, -10.0,  0.0, 0.0, 1.0)));
        EXPECT_GE(mht.pruned_last_scan(), 0);
        EXPECT_LE(static_cast<int>(mht.hypotheses().size()), cfg.max_hypotheses);
    }
}

// ---------------------------------------------------------------------------
// Empty step bumps the scan counter without crashing.
// ---------------------------------------------------------------------------
TEST(MhtTracker, EmptyMeasurementListIsHandledGracefully) {
    MultipleHypothesisTracker mht;
    mht.step(0.1, std::vector<MhtMeasurement>{});
    mht.step(0.2, std::vector<MhtMeasurement>{});
    EXPECT_EQ(mht.scans_processed(), 2);
    // No targets ever seen → no confirmed tracks.
    EXPECT_EQ(mht.confirmed_tracks().size(), 0u);
    // Hypotheses simplex still sums to 1.0.
    Scalar sum = 0.0;
    for (const auto& h : mht.hypotheses()) sum += h.probability;
    EXPECT_NEAR(sum, 1.0, 1e-9);
}
