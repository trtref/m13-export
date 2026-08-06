// SPDX-License-Identifier: Apache-2.0
// test_nav_adversarial.cpp — Rule #12 (J-R7.6.1) adversarial-input fixture
// for the four 15/22-state navigation filters: EKF15, EKF22, UKF15, CKF15.
//
// What this proves
// ----------------
// Before J-R7.6.1, every filter contained the same NaN-poisoning bug:
//
//   1. R = sigma * sigma  (no floor)
//   2. S_inv = S.inverse() (no PSD/success check)
//   3. if (chi² > threshold) reject;   ← NaN > 25 == false → BYPASS
//   4. P = (I - K H) P                 ← naive form, can lose PSD
//
// A malformed sensor packet with σ = 0, NaN, or Inf would:
//   - drive S to singular,
//   - produce NaN in S.inverse(),
//   - silently pass the chi² gate,
//   - poison the entire state and covariance,
//   - and the diagnostic counter `rejections_total` would NOT be incremented.
//
// After J-R7.6.1 the four hardenings (R-floor, LDLT-with-info-check,
// NaN-safe gate, Joseph form) collectively guarantee:
//
//   * State remains finite and bounded under any combination of:
//     σ = 0, σ = NaN, σ = Inf, NaN measurement, P-collapse + tight-R.
//   * `rejections_total` is incremented for each rejected adversarial input.
//   * Covariance remains symmetric and PSD throughout.
//
// Each TEST below feeds one adversarial pattern and asserts:
//   (a) state finite,
//   (b) covariance symmetric + PSD-ish (smallest LDLT pivot non-negative),
//   (c) rejections_total strictly increased vs. baseline.

#include <gtest/gtest.h>

#include <Eigen/Cholesky>
#include <Eigen/LU>  // .inverse() — explicit, not via common/types.hpp (Rule #15)
#include <cmath>
#include <limits>

#include "jihad/nav/ckf15.hpp"
#include "jihad/nav/ekf15.hpp"
#include "jihad/nav/ekf22.hpp"
#include "jihad/nav/mhe.hpp"
#include "jihad/nav/ukf15.hpp"

namespace jnav = jihad::nav;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;

namespace {

constexpr Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
constexpr Scalar kInf = std::numeric_limits<Scalar>::infinity();

// Standard one-second IMU coast (no GPS) at 100 Hz with stationary truth.
template <typename Filter>
void coast_one_second(Filter& f) {
    jnav::ImuSample s;
    s.dt = 0.01;
    s.gyro_rad_s = Vector3::Zero();
    s.accel_m_s2 = Vector3(0.0, 0.0, -9.80665);  // specific force = -g ⇒ static
    for (int i = 0; i < 100; ++i) f.predict(s);
}

template <typename Filter>
void initialise_static(Filter& f) {
    jnav::NavStateInternal s;
    s.pos_ned = Vector3::Zero();
    s.vel_ned = Vector3::Zero();
    s.quat_body_to_ned = Vector4(1, 0, 0, 0);
    f.initialize(s, Filter::default_initial_covariance());
}

// PSD probe: smallest LDLT pivot (≥ 0 means PSD up to round-off).
template <typename Mat>
Scalar smallest_ldlt_pivot(const Mat& P) {
    Eigen::LDLT<Mat> ldlt(P);
    if (ldlt.info() != Eigen::Success) {
        return -1.0;  // signal failure
    }
    return ldlt.vectorD().minCoeff();
}

template <typename Mat>
bool is_symmetric(const Mat& P, Scalar tol) {
    return (P - P.transpose()).cwiseAbs().maxCoeff() < tol;
}

// Generic state-finite probe — every filter exposes the same `state()` view.
template <typename Filter>
bool state_is_finite(const Filter& f) {
    const auto& s = f.state();
    return s.pos_ned.allFinite() && s.vel_ned.allFinite() &&
           s.quat_body_to_ned.allFinite() && s.gyro_bias.allFinite() &&
           s.accel_bias.allFinite();
}

// Build a malformed GPS packet with the chosen pos/vel sigmas and innovation.
jnav::GpsMeas gps_with(Scalar pos_sigma, Scalar vel_sigma, Scalar y_pos = 0.0,
                       bool has_velocity = true, Scalar y_pos_xyz_nan = false) {
    jnav::GpsMeas m;
    m.pos_sigma_m = pos_sigma;
    m.vel_sigma_m_s = vel_sigma;
    m.has_velocity = has_velocity;
    m.pos_ned = Vector3(y_pos, y_pos, y_pos);
    if (y_pos_xyz_nan) m.pos_ned(0) = kNaN;
    m.vel_ned = Vector3::Zero();
    return m;
}

}  // namespace

// ===========================================================================
// PARAMETERIZED TEST PER FILTER
// ===========================================================================
//
// Tests below are written four times (once per filter type) because the
// filters have distinct C++ types (different Covariance, StateVec aliases)
// and gtest's TYPED_TEST machinery would force us to declare a common
// concept that is more invasive than four short copies.
//
// Each block exercises the same six adversarial fixtures. The asserts are
// identical modulo the filter type.

#define ADVERSARIAL_BLOCK(SUITE, FILTER, CONFIG)                              \
    TEST(SUITE, RejectsZeroSigma) {                                           \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        const int r0 = f.diagnostics().rejections_total;                      \
        f.update_gps(gps_with(0.0, 0.0));                                     \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_GT(f.diagnostics().rejections_total, r0)                       \
            << "σ=0 must be rejected (Rule #12 R-floor + input validation)"; \
    }                                                                         \
                                                                              \
    TEST(SUITE, RejectsNaNSigma) {                                            \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        const int r0 = f.diagnostics().rejections_total;                      \
        f.update_gps(gps_with(kNaN, 1.0));                                    \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_GT(f.diagnostics().rejections_total, r0);                      \
    }                                                                         \
                                                                              \
    TEST(SUITE, RejectsInfSigma) {                                            \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        const int r0 = f.diagnostics().rejections_total;                      \
        f.update_gps(gps_with(kInf, 1.0));                                    \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_GT(f.diagnostics().rejections_total, r0);                      \
    }                                                                         \
                                                                              \
    TEST(SUITE, RejectsNegativeSigma) {                                       \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        const int r0 = f.diagnostics().rejections_total;                      \
        f.update_gps(gps_with(-1.0, 1.0));                                    \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_GT(f.diagnostics().rejections_total, r0);                      \
    }                                                                         \
                                                                              \
    TEST(SUITE, RejectsNaNMeasurement) {                                      \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        const int r0 = f.diagnostics().rejections_total;                      \
        f.update_gps(gps_with(1.0, 1.0, 0.0, true, /*nan*/ true));            \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_GT(f.diagnostics().rejections_total, r0);                      \
    }                                                                         \
                                                                              \
    TEST(SUITE, RejectsBaroNaN) {                                             \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        const int r0 = f.diagnostics().rejections_total;                      \
        jnav::BaroMeas b;                                                     \
        b.altitude_m = kNaN;                                                  \
        b.sigma_m = 1.0;                                                      \
        f.update_baro(b);                                                     \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_GT(f.diagnostics().rejections_total, r0);                      \
    }                                                                         \
                                                                              \
    TEST(SUITE, RejectsBaroZeroSigma) {                                       \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        jnav::BaroMeas b;                                                     \
        b.altitude_m = 0.0;                                                   \
        b.sigma_m = 0.0;                                                      \
        f.update_baro(b);                                                     \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_TRUE(is_symmetric(f.covariance(), 1e-6));                      \
        /* σ=0 is floored to kRFloor — update may complete without an       \
         * explicit rejection, but the state must remain finite and P        \
         * symmetric. The invariant is no poisoning. */                      \
    }                                                                         \
                                                                              \
    TEST(SUITE, CovariancePsdAfterAdversarialBurst) {                         \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        coast_one_second(f);                                                  \
        for (int i = 0; i < 50; ++i) {                                        \
            /* Alternating malformed/valid packets to stress the gate. */     \
            if (i % 3 == 0) f.update_gps(gps_with(0.0, 0.0));                 \
            else if (i % 3 == 1) f.update_gps(gps_with(kNaN, 1.0));           \
            else f.update_gps(gps_with(2.0, 0.2));                            \
            EXPECT_TRUE(state_is_finite(f));                                  \
            EXPECT_TRUE(is_symmetric(f.covariance(), 1e-6));                  \
            EXPECT_GE(smallest_ldlt_pivot(f.covariance()),                    \
                      -1e-9 /* round-off slack */);                           \
        }                                                                     \
    }

ADVERSARIAL_BLOCK(Ekf15Adversarial, jnav::Ekf15, jnav::Ekf15Config)
ADVERSARIAL_BLOCK(Ekf22Adversarial, jnav::Ekf22, jnav::Ekf22Config)
ADVERSARIAL_BLOCK(Ukf15Adversarial, jnav::Ukf15, jnav::Ukf15Config)
ADVERSARIAL_BLOCK(Ckf15Adversarial, jnav::Ckf15, jnav::Ckf15Config)

#undef ADVERSARIAL_BLOCK

// ===========================================================================
// Mag-specific fixture (only EKF22 has update_mag).
// ===========================================================================
TEST(Ekf22Adversarial, MagRejectsNaN) {
    jnav::Ekf22 f((jnav::Ekf22Config){});
    initialise_static(f);
    const int r0 = f.diagnostics().rejections_total;

    jnav::MagMeas m;
    m.field_body_nt = Vector3(kNaN, 0.0, 0.0);
    m.sigma_nt = 100.0;
    f.update_mag(m);

    EXPECT_TRUE(state_is_finite(f));
    EXPECT_GT(f.diagnostics().rejections_total, r0);
}

TEST(Ekf22Adversarial, MagRejectsZeroSigma) {
    jnav::Ekf22 f((jnav::Ekf22Config){});
    initialise_static(f);

    jnav::MagMeas m;
    m.field_body_nt = Vector3(20000.0, 0.0, 40000.0);
    m.sigma_nt = 0.0;  // floored to kRFloor — must not poison
    f.update_mag(m);

    EXPECT_TRUE(state_is_finite(f));
    EXPECT_TRUE(is_symmetric(f.covariance(), 1e-6));
}

// ===========================================================================
// Covariance-collapse fixture (Rule #12 / Rule #13) — UKF15 + CKF15 predict.
//
// Before the PSD-repair fix, when the state covariance drifted indefinite or
// non-finite the sigma-point (UKF) / cubature-point (CKF) Cholesky failed and
// the generator returned a ZERO spread, silently collapsing the predicted
// covariance to the process-noise term Q alone — no counter, no flag. These
// tests inject a degenerate covariance and assert the failure is now (a)
// repaired (covariance stays finite + PSD, real information preserved), and
// (b) observable via the cov_repairs_total / cov_resets_total counters.
// ===========================================================================
namespace {

// One 100 Hz stationary IMU sample (specific force cancels gravity).
jnav::ImuSample static_imu() {
    jnav::ImuSample s;
    s.dt = 0.01;
    s.gyro_rad_s = Vector3::Zero();
    s.accel_m_s2 = Vector3(0.0, 0.0, -9.80665);
    return s;
}

// Build an INDEFINITE 15×15 covariance: default prior + a pos/vel
// cross-coupling so large that the (p_N, v_N) 2×2 minor has negative
// determinant (|[[100,50],[50,1]]| = 100 - 2500 < 0 ⇒ one negative
// eigenvalue ≈ -19.85, one healthy ≈ 120.85). The remaining eigenvalues stay
// positive — exactly the round-off-collapse pattern the repair must survive
// without destroying the healthy information.
template <typename Mat>
Mat indefinite_covariance() {
    Mat P = Mat::Zero();
    P.diagonal().template segment<3>(jnav::IDX_POS).setConstant(100.0);
    P.diagonal().template segment<3>(jnav::IDX_VEL).setConstant(1.0);
    P.diagonal().template segment<3>(jnav::IDX_ATT).setConstant(0.0076);
    P.diagonal().template segment<3>(jnav::IDX_BG).setConstant(0.0025);
    P.diagonal().template segment<3>(jnav::IDX_BA).setConstant(0.25);
    P(jnav::IDX_POS, jnav::IDX_VEL) = 50.0;
    P(jnav::IDX_VEL, jnav::IDX_POS) = 50.0;
    return P;
}

}  // namespace

#define COV_REPAIR_BLOCK(SUITE, FILTER, CONFIG, COV)                          \
    TEST(SUITE, PredictRepairsIndefiniteCovariance) {                         \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        f.mutable_covariance() = indefinite_covariance<COV>();                \
        ASSERT_LT(smallest_ldlt_pivot(f.covariance()), 0.0)                   \
            << "fixture must start indefinite";                               \
        const int rep0 = f.diagnostics().cov_repairs_total;                   \
        f.predict(static_imu());                                              \
        EXPECT_GT(f.diagnostics().cov_repairs_total, rep0)                    \
            << "PSD repair must be counted (Rule #13 fail-loud)";             \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_TRUE(f.covariance().allFinite());                             \
        EXPECT_TRUE(is_symmetric(f.covariance(), 1e-6));                      \
        EXPECT_GE(smallest_ldlt_pivot(f.covariance()), -1e-9);               \
        /* Information preserved: the healthy eigenvalue survives, so the     \
         * covariance does NOT collapse to ~Q (the pre-fix silent bug). */    \
        EXPECT_GT(f.covariance().trace(), 1.0)                               \
            << "covariance collapsed — silent zero-spread regression";       \
    }                                                                         \
                                                                              \
    TEST(SUITE, PredictResetsNonFiniteCovariance) {                          \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        COV bad = FILTER::default_initial_covariance();                       \
        bad(jnav::IDX_POS, jnav::IDX_POS) = kNaN;                             \
        f.mutable_covariance() = bad;                                         \
        const int res0 = f.diagnostics().cov_resets_total;                    \
        f.predict(static_imu());                                              \
        EXPECT_GT(f.diagnostics().cov_resets_total, res0)                     \
            << "non-finite covariance must be reset + counted";              \
        EXPECT_TRUE(state_is_finite(f));                                      \
        EXPECT_TRUE(f.covariance().allFinite());                             \
        EXPECT_GE(smallest_ldlt_pivot(f.covariance()), -1e-9);               \
        EXPECT_GT(f.covariance().trace(), 1.0);                              \
    }                                                                         \
                                                                              \
    TEST(SUITE, PredictHealthyCovarianceNeedsNoRepair) {                     \
        FILTER f((CONFIG){});                                                 \
        initialise_static(f);                                                 \
        coast_one_second(f);                                                  \
        EXPECT_EQ(f.diagnostics().cov_repairs_total, 0);                      \
        EXPECT_EQ(f.diagnostics().cov_resets_total, 0)                        \
            << "healthy covariance must never trigger a repair/reset";       \
    }

COV_REPAIR_BLOCK(Ukf15CovRepair, jnav::Ukf15, jnav::Ukf15Config,
                 jnav::Covariance15Ukf)
COV_REPAIR_BLOCK(Ckf15CovRepair, jnav::Ckf15, jnav::Ckf15Config,
                 jnav::Covariance15Ckf)

#undef COV_REPAIR_BLOCK

// ===========================================================================
// MHE (Moving Horizon Estimator) — Rule #12 adversarial fixture.
//
// The Mhe has a distinct API from the EKF-family filters (add_measurement +
// estimate, not predict/update_gps), so it gets standalone cases rather than
// the ADVERSARIAL_BLOCK macro. The hardened mhe.cpp rejects non-finite inputs
// at the add_measurement() gate (++rejections_total, the node is NOT appended
// to the horizon) and falls back to the prior snapshot if a solve produced a
// non-finite output. These tests assert: (a) the estimate stays finite, (b)
// the rejection counter increments, (c) a rejected node does not grow the
// horizon.
// ===========================================================================
namespace {

jnav::ImuSample mhe_static_imu(Scalar dt = 0.01) {
    jnav::ImuSample s;
    s.dt = dt;
    s.gyro_rad_s = Vector3::Zero();
    s.accel_m_s2 = Vector3(0.0, 0.0, -9.80665);  // specific force = -g ⇒ static
    return s;
}

bool nav_state_internal_finite(const jnav::NavStateInternal& s) {
    return s.pos_ned.allFinite() && s.vel_ned.allFinite() &&
           s.quat_body_to_ned.allFinite();
}

}  // namespace

TEST(MheAdversarial, RejectsNonFiniteDt) {
    jnav::Mhe f;
    f.initialize();
    const int sz0 = f.horizon_size();
    const int r0 = f.diagnostics().rejections_total;
    f.add_measurement(mhe_static_imu(), kNaN);  // NaN dt — not dt<=0
    EXPECT_EQ(f.horizon_size(), sz0) << "rejected node must not grow the horizon";
    EXPECT_GT(f.diagnostics().rejections_total, r0)
        << "NaN dt must be rejected at the input gate (Rule #12)";
}

TEST(MheAdversarial, RejectsNaNImuAccel) {
    jnav::Mhe f;
    f.initialize();
    jnav::ImuSample bad = mhe_static_imu();
    bad.accel_m_s2(0) = kNaN;
    const int sz0 = f.horizon_size();
    const int r0 = f.diagnostics().rejections_total;
    f.add_measurement(bad, 0.01);
    EXPECT_EQ(f.horizon_size(), sz0);
    EXPECT_GT(f.diagnostics().rejections_total, r0);
}

TEST(MheAdversarial, RejectsInfGyro) {
    jnav::Mhe f;
    f.initialize();
    jnav::ImuSample bad = mhe_static_imu();
    bad.gyro_rad_s(2) = kInf;
    const int r0 = f.diagnostics().rejections_total;
    f.add_measurement(bad, 0.01);
    EXPECT_GT(f.diagnostics().rejections_total, r0);
}

TEST(MheAdversarial, RejectsNaNGpsMeasurement) {
    jnav::Mhe f;
    f.initialize();
    jnav::GpsMeas g;
    g.pos_ned = Vector3(kNaN, 0.0, 0.0);
    g.vel_ned = Vector3::Zero();
    g.has_velocity = true;
    const int r0 = f.diagnostics().rejections_total;
    f.add_measurement(mhe_static_imu(), 0.01, &g);
    EXPECT_GT(f.diagnostics().rejections_total, r0);
}

TEST(MheAdversarial, EstimateStaysFiniteThroughAdversarialBurst) {
    jnav::Mhe f;
    f.initialize();
    const int r0 = f.diagnostics().rejections_total;
    jnav::NavStateInternal out;
    out.pos_ned = Vector3::Zero();
    out.vel_ned = Vector3::Zero();
    out.quat_body_to_ned = Vector4(1, 0, 0, 0);
    for (int i = 0; i < 40; ++i) {
        if (i % 4 == 0) {
            jnav::ImuSample bad = mhe_static_imu();
            bad.accel_m_s2(1) = kNaN;
            f.add_measurement(bad, 0.01);
        } else if (i % 4 == 1) {
            f.add_measurement(mhe_static_imu(), kInf);  // non-finite dt
        } else {
            f.add_measurement(mhe_static_imu(), 0.01);  // valid node
        }
        f.estimate(out);
        EXPECT_TRUE(nav_state_internal_finite(out))
            << "MHE estimate must stay finite under adversarial burst (i=" << i
            << ")";
    }
    EXPECT_GT(f.diagnostics().rejections_total, r0)
        << "the malformed nodes in the burst must be counted as rejected";
}
