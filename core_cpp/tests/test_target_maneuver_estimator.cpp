// SPDX-License-Identifier: Apache-2.0
//
// test_target_maneuver_estimator.cpp — Zarchan Ch.7 Listing 7.4 three-state
// target-maneuver estimator contract (J-R7.CH7.5).
//
// Coverage map (Rule #29 essential tests for DAL >= B):
//   #1 Adversarial       — NaN/Inf injection on BOTH inputs (Rule #12)
//   #2 Industry baseline — Zarchan Ch.7 Listing 7.4 frozen response
//   #6 Fault-injection   — every rejection path (NaN, dt envelope, beta)
//   #9 Reproducibility   — same inputs -> bit-identical outputs (Rule #20)
//
// The Listing-7.4-specific property (the reason this exists over a bare 3-state
// filter): with the missile maneuvering at a KNOWN a_M, the estimator's third
// state converges to the TARGET acceleration (not the observed relative accel).
//
// @req SR-GUI-TGT-MANEUVER-001
// @req SR-GUI-TGT-MANEUVER-002
// @req SR-GUI-TGT-MANEUVER-003
// @req SR-GUI-TGT-MANEUVER-004
//
// CATEGORY: design_only (test fixture)

#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <random>
#include <vector>

#include "jihad/common/types.hpp"
#include "jihad/gnc/target_maneuver_estimator.hpp"

using jihad::Scalar;
using jihad::Vector3;
using jihad::gnc::TargetManeuverEstimator;

namespace {
constexpr Scalar kDt = 0.1;  // Zarchan Ch.7 nominal sample time Ts
}  // namespace

// =====================================================================
// #2 Industry baseline — Zarchan Ch.7 Listing 7.4 frozen response.
//    Mirror of core_cpp/tests/baselines/target_maneuver_estimator/
//    maneuvering_missile_target_accel_beta80.csv (a_T=30, a_M=20, beta=0.8).
// =====================================================================
TEST(TargetManeuverEstimator, Listing74_FrozenResponse_Beta80) {
    struct Row { Scalar pos; Scalar vel; Scalar accel; };
    constexpr Row kFrozen[21] = {
        {0.0, 0.0, 0.0},
        {-0.026800000000000032, -1.838, 0.11999999999999993},
        {-0.06112000000000006, -3.2752000000000003, 0.5279999999999997},
        {-0.029232000000000147, -4.211520000000001, 1.2767999999999993},
        {0.11187199999999975, -4.632320000000002, 2.3519999999999985},
        {0.38492479999999957, -4.572352000000002, 3.7036799999999976},
        {0.7996584959999997, -4.091888640000002, 5.266713599999997},
        {1.3578032383999998, -3.261364736000002, 6.973271039999997},
        {2.05646495744, -2.1518934016000024, 8.760044543999996},
        {2.89035883008, -0.8297708544000026, 10.571983871999995},
        {3.8532437319679995, 0.6463665356799961, 12.363790540799995},
        {4.938806061178879, 2.2266703044607965, 14.100031070207995},
        {6.141170302451712, 3.870142304747518, 15.754452472627197},
        {7.455161879188275, 5.544074213097469, 17.308887036395515},
        {8.87641023266816, 7.223160082202622, 18.751996047851517},
        {10.401352945217372, 8.888474568169878, 20.078007070949372},
        {12.027182303943224, 10.526437602884581, 21.28553472103809},
        {13.75176191377248, 12.12783703812457, 22.376531730768594},
        {15.573531277434256, 13.68694767286355, 23.355389109777573},
        {17.491409531017986, 15.200763354350247, 24.22818671756197},
        {19.5047049216209, 16.66834508206236, 25.002085277529314},
    };

    constexpr Scalar a_T = 30.0;
    constexpr Scalar a_M = 20.0;
    constexpr Scalar rel_accel = a_T - a_M;  // observed = 10

    auto est = TargetManeuverEstimator<Scalar>::from_beta(0.8);
    for (int n = 0; n <= 20; ++n) {
        const Scalar t = static_cast<Scalar>(n) * kDt;
        const Scalar y_star = 0.5 * rel_accel * t * t;
        const Scalar accel = est.update(y_star, a_M, kDt);
        EXPECT_NEAR(est.rel_position(), kFrozen[n].pos, 1e-12) << "n=" << n;
        EXPECT_NEAR(est.rel_velocity(), kFrozen[n].vel, 1e-12) << "n=" << n;
        EXPECT_NEAR(accel, kFrozen[n].accel, 1e-12)
            << "Listing 7.4 target-accel drift at n=" << n
            << " — see baselines/target_maneuver_estimator/"
               "maneuvering_missile_target_accel_beta80.csv";
    }
}

// =====================================================================
// Listing 7.4 property: the known-missile-accel coupling isolates the TARGET
// maneuver — n_T_hat converges to a_T (30), NOT the observed relative accel (10).
// @req SR-GUI-TGT-MANEUVER-002
// =====================================================================
TEST(TargetManeuverEstimator, CouplingIsolatesTargetManeuver) {
    constexpr Scalar a_T = 30.0;
    constexpr Scalar a_M = 20.0;
    auto est = TargetManeuverEstimator<Scalar>::from_beta(0.8);
    Scalar accel = 0.0;
    for (int n = 0; n < 600; ++n) {
        const Scalar t = static_cast<Scalar>(n) * kDt;
        accel = est.update(0.5 * (a_T - a_M) * t * t, a_M, kDt);
    }
    EXPECT_NEAR(accel, a_T, 1e-3)
        << "estimate must isolate the TARGET accel (30), not the relative (10)";
    EXPECT_GT(accel, 25.0) << "must NOT converge to the relative accel (10)";
}

// With a_M = 0 the recursion reduces to a bare three-state filter: the third
// state then tracks the OBSERVED relative acceleration directly.
TEST(TargetManeuverEstimator, ZeroMissileAccelTracksRelativeAccel) {
    constexpr Scalar rel_accel = 12.0;
    auto est = TargetManeuverEstimator<Scalar>::from_beta(0.8);
    Scalar accel = 0.0;
    for (int n = 0; n < 600; ++n) {
        const Scalar t = static_cast<Scalar>(n) * kDt;
        accel = est.update(0.5 * rel_accel * t * t, 0.0, kDt);
    }
    EXPECT_NEAR(accel, rel_accel, 1e-3)
        << "with a_M=0 the third state tracks the relative accel";
}

// Vectorised (Vector3) path — NED relative position + NED missile accel.
TEST(TargetManeuverEstimator, Vector3_IsolatesPerAxisTargetAccel) {
    const Vector3 a_T(30.0, -10.0, 5.0);
    const Vector3 a_M(20.0, 4.0, -3.0);
    const Vector3 rel = a_T - a_M;
    auto est = TargetManeuverEstimator<Vector3>::from_beta(0.8);
    Vector3 accel = Vector3::Zero();
    for (int n = 0; n < 800; ++n) {
        const Scalar t = static_cast<Scalar>(n) * kDt;
        accel = est.update(0.5 * rel * t * t, a_M, kDt);
    }
    EXPECT_NEAR(accel.x(), a_T.x(), 1e-2);
    EXPECT_NEAR(accel.y(), a_T.y(), 1e-2);
    EXPECT_NEAR(accel.z(), a_T.z(), 1e-2);
}

// =====================================================================
// #1 Adversarial (Rule #12) — NaN/Inf on EITHER input must not corrupt state.
// =====================================================================
TEST(TargetManeuverEstimator, AdversarialNaN_MeasurementOrMissileAccel) {
    auto est = TargetManeuverEstimator<Scalar>::from_beta(0.5);
    est.update(0.0, 5.0, kDt);
    est.update(0.1, 5.0, kDt);
    est.update(0.25, 5.0, kDt);
    const Scalar good = est.target_accel();

    constexpr Scalar nan = std::numeric_limits<Scalar>::quiet_NaN();
    constexpr Scalar inf = std::numeric_limits<Scalar>::infinity();
    EXPECT_EQ(est.update(nan, 5.0, kDt), good) << "NaN measurement rejected";
    EXPECT_EQ(est.update(0.4, inf, kDt), good) << "Inf missile-accel rejected";
    EXPECT_EQ(est.rejected_count(), 2U);
    EXPECT_TRUE(std::isfinite(est.update(0.5, 5.0, kDt)));  // recovery
}

TEST(TargetManeuverEstimator, AdversarialInf_Vector3_StateUntouched) {
    auto est = TargetManeuverEstimator<Vector3>::from_beta(0.5);
    est.update(Vector3(0.0, 0.0, 0.0), Vector3::Zero(), kDt);
    est.update(Vector3(0.1, 0.2, 0.0), Vector3::Zero(), kDt);
    est.update(Vector3(0.4, 0.8, 0.0), Vector3::Zero(), kDt);
    const Vector3 good = est.target_accel();
    est.update(Vector3(std::numeric_limits<Scalar>::infinity(), 0, 0),
               Vector3::Zero(), kDt);
    EXPECT_TRUE((est.target_accel() - good).norm() < 1e-12);
    EXPECT_EQ(est.rejected_count(), 1U);
}

// =====================================================================
// #6 Fault-injection — construction + dt envelope (Rule #13 / Rule #32).
// =====================================================================
TEST(TargetManeuverEstimator, RejectsOutOfRangeBeta) {
    EXPECT_THROW(TargetManeuverEstimator<Scalar>::from_beta(-0.1),
                 std::invalid_argument);
    EXPECT_THROW(TargetManeuverEstimator<Scalar>::from_beta(1.0),
                 std::invalid_argument);
    EXPECT_THROW(TargetManeuverEstimator<Scalar>::from_beta(
                     std::numeric_limits<Scalar>::quiet_NaN()),
                 std::invalid_argument);
    EXPECT_NO_THROW(TargetManeuverEstimator<Scalar>::from_beta(0.0));
}

TEST(TargetManeuverEstimator, RejectsOutOfEnvelopeDt) {
    auto est = TargetManeuverEstimator<Scalar>::from_beta(0.5);
    est.update(1.0, 0.0, 0.001);  // seed at a valid dt
    EXPECT_THROW(est.update(1.0, 0.0, 0.5), std::invalid_argument);
    EXPECT_THROW(est.update(1.0, 0.0, 1e-9), std::invalid_argument);
    EXPECT_THROW(est.update(1.0, 0.0, -0.01), std::invalid_argument);
}

// =====================================================================
// #9 Determinism (Rule #20).
// =====================================================================
TEST(TargetManeuverEstimator, Deterministic_SameInputsSameOutputs) {
    std::vector<Scalar> meas;
    std::vector<Scalar> accel_in;
    std::mt19937_64 rng(2024);
    std::uniform_real_distribution<Scalar> dist(-5.0, 5.0);
    for (int i = 0; i < 1000; ++i) {
        meas.push_back(dist(rng));
        accel_in.push_back(dist(rng));
    }
    auto run = [&]() {
        auto e = TargetManeuverEstimator<Scalar>::from_beta(0.7);
        std::vector<Scalar> out;
        out.reserve(meas.size());
        for (std::size_t i = 0; i < meas.size(); ++i) {
            out.push_back(e.update(meas[i], accel_in[i], kDt));
        }
        return out;
    };
    const auto a = run();
    const auto b = run();
    ASSERT_EQ(a.size(), b.size());
    for (std::size_t i = 0; i < a.size(); ++i) {
        EXPECT_EQ(a[i], b[i]) << "non-bit-identical at i=" << i;
    }
}

TEST(TargetManeuverEstimator, ResetClearsState) {
    auto est = TargetManeuverEstimator<Scalar>::from_beta(0.5);
    est.update(1.0, 0.0, kDt);
    est.update(2.0, 0.0, kDt);
    EXPECT_TRUE(est.has_state());
    est.reset();
    EXPECT_FALSE(est.has_state());
    EXPECT_EQ(est.target_accel(), 0.0);
    EXPECT_EQ(est.update(5.0, 0.0, kDt), 0.0) << "post-reset first sample seeds";
}
