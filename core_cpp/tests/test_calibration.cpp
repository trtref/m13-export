// SPDX-License-Identifier: Apache-2.0
// test_calibration.cpp — Sensor calibration modules (gyro, accel, mag, pitot).
//
// Test priority (AGENTS.md Rule #29):
//   * Happy-path + recovery-from-known-bias for the 4 fits + 2 apply paths.
//   * Essential #1 adversarial fixtures (Rule #12 — NaN/Inf injection,
//     empty/degenerate input rejection, envelope-out-of-range temperature
//     for the metadata-path apply() in gyro_bias + pitot_zero). The
//     adapter-level adversarial coverage (CalibratedImu wrapping these
//     models) lives in test_calibrated_imu.cpp.

#include <gtest/gtest.h>

#include <Eigen/Dense>  // .inverse() — explicit, not via common/types.hpp (Rule #15)
#include <cmath>
#include <limits>
#include <random>
#include <stdexcept>
#include <vector>

#include "jihad/calibration/accel_sixpos.hpp"
#include "jihad/calibration/gyro_bias.hpp"
#include "jihad/calibration/mag_ellipsoid.hpp"
#include "jihad/calibration/pitot_zero.hpp"

namespace jc = jihad::calibration;
using jihad::Vector3;
using jihad::Matrix3;
using jihad::Scalar;

// ===========================================================================
// Gyro bias (static + T-comp)
// ===========================================================================

TEST(GyroBias, StaticBias) {
    std::vector<Vector3> samples;
    for (int i = 0; i < 100; ++i) {
        samples.emplace_back(0.001, -0.002, 0.003);
    }
    Vector3 bias = jc::fit_static_bias(samples);
    EXPECT_NEAR(bias(0),  0.001, 1e-12);
    EXPECT_NEAR(bias(1), -0.002, 1e-12);
    EXPECT_NEAR(bias(2),  0.003, 1e-12);
}

TEST(GyroBias, TCompQuadraticConstant) {
    // True bias is constant 0.005 rad/s on each axis, no temperature drift.
    std::vector<Scalar> temps;
    std::vector<Vector3> samples;
    for (int i = 0; i < 50; ++i) {
        temps.push_back(static_cast<Scalar>(i));
        samples.emplace_back(0.005, 0.005, 0.005);
    }
    auto m = jc::fit_t_comp_quadratic(temps, samples);
    EXPECT_NEAR(m.x.c0, 0.005, 1e-9);
    EXPECT_NEAR(m.x.c1, 0.0, 1e-9);
    EXPECT_NEAR(m.x.c2, 0.0, 1e-9);
    EXPECT_LT(m.residual_rms, 1e-9);
}

TEST(GyroBias, TCompQuadraticLinearDrift) {
    // True: b(T) = 0.001 + 0.0005·T (no quadratic).
    std::vector<Scalar> temps;
    std::vector<Vector3> samples;
    for (int i = 0; i <= 80; ++i) {
        Scalar T = static_cast<Scalar>(i - 20);
        temps.push_back(T);
        Scalar bx = 0.001 + 0.0005 * T;
        Scalar by = 0.002 - 0.0003 * T;
        Scalar bz = -0.001 + 0.0001 * T;
        samples.emplace_back(bx, by, bz);
    }
    auto m = jc::fit_t_comp_quadratic(temps, samples);
    EXPECT_NEAR(m.x.c0, 0.001, 1e-9);
    EXPECT_NEAR(m.x.c1, 0.0005, 1e-9);
    EXPECT_NEAR(m.x.c2, 0.0, 1e-9);
    EXPECT_NEAR(m.y.c0, 0.002, 1e-9);
    EXPECT_NEAR(m.y.c1, -0.0003, 1e-9);
    EXPECT_NEAR(m.z.c0, -0.001, 1e-9);
    EXPECT_NEAR(m.z.c1, 0.0001, 1e-9);
    EXPECT_LT(m.residual_rms, 1e-9);
}

TEST(GyroBias, OnlineEstimator) {
    jc::GyroBiasEstimator est;
    for (int i = 0; i < 30; ++i) {
        Scalar T = i * 1.0;
        est.add_sample(T, Vector3(0.001 + 0.0001 * T, 0.0, 0.0));
    }
    auto m = est.resolve();
    EXPECT_NEAR(m.x.c0, 0.001, 1e-9);
    EXPECT_NEAR(m.x.c1, 0.0001, 1e-9);
}

// ===========================================================================
// Accelerometer 6-position
// ===========================================================================

TEST(AccelSixPos, IdealSensor) {
    // Generate 6 readings with no bias, no scale error.
    auto Rs = jc::canonical_six_orientations();
    Vector3 g_ned(0.0, 0.0, 9.80665);

    std::vector<jc::AccelPose> poses;
    for (const auto& R : Rs) {
        jc::AccelPose p;
        p.orientation_body_to_ned = R;
        p.accel_meas = R.transpose() * g_ned;   // ideal
        poses.push_back(p);
    }
    auto cal = jc::fit_six_position(poses);
    EXPECT_NEAR(cal.bias.norm(), 0.0, 1e-9);
    EXPECT_NEAR((cal.M - Matrix3::Identity()).norm(), 0.0, 1e-9);
    EXPECT_LT(cal.residual_rms, 1e-9);
}

TEST(AccelSixPos, RecoverBias) {
    // True bias: [0.05, -0.03, 0.02]
    Vector3 true_bias(0.05, -0.03, 0.02);
    auto Rs = jc::canonical_six_orientations();
    Vector3 g_ned(0.0, 0.0, 9.80665);

    std::vector<jc::AccelPose> poses;
    for (const auto& R : Rs) {
        jc::AccelPose p;
        p.orientation_body_to_ned = R;
        // a_meas = M⁻¹ · g_body + b   (M=I → a_meas = g_body + b)
        p.accel_meas = R.transpose() * g_ned + true_bias;
        poses.push_back(p);
    }
    auto cal = jc::fit_six_position(poses);
    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(cal.bias(i), true_bias(i), 1e-9);
    }
    EXPECT_NEAR((cal.M - Matrix3::Identity()).norm(), 0.0, 1e-9);
}

TEST(AccelSixPos, RecoverScaleAndBias) {
    // True: M = diag(1.02, 0.98, 1.01), b = (0.05, -0.03, 0.02)
    Matrix3 M_true;
    M_true << 1.02, 0.0, 0.0,
              0.0, 0.98, 0.0,
              0.0, 0.0, 1.01;
    Vector3 true_bias(0.05, -0.03, 0.02);

    auto Rs = jc::canonical_six_orientations();
    Vector3 g_ned(0.0, 0.0, 9.80665);

    std::vector<jc::AccelPose> poses;
    for (const auto& R : Rs) {
        jc::AccelPose p;
        p.orientation_body_to_ned = R;
        // a_meas = M⁻¹ · g_body + b
        p.accel_meas = M_true.inverse() * (R.transpose() * g_ned) + true_bias;
        poses.push_back(p);
    }
    auto cal = jc::fit_six_position(poses);
    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(cal.bias(i), true_bias(i), 1e-9);
        EXPECT_NEAR(cal.M(i, i), M_true(i, i), 1e-9);
    }
}

// ===========================================================================
// Magnetometer ellipsoid fit
// ===========================================================================

TEST(MagEllipsoid, SphereFitRecoverBias) {
    // True hard-iron offset (0.5, -0.3, 0.2), sphere radius 1.0.
    Vector3 true_b(0.5, -0.3, 0.2);
    Scalar R_true = 1.0;
    std::mt19937_64 rng(42);
    std::uniform_real_distribution<Scalar> u(-1.0, 1.0);

    std::vector<Vector3> samples;
    while (samples.size() < 200) {
        Vector3 d(u(rng), u(rng), u(rng));
        if (d.norm() < 1e-3) continue;
        d.normalize();
        samples.push_back(R_true * d + true_b);
    }
    auto cal = jc::fit_sphere(samples);
    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(cal.hard_iron_bias(i), true_b(i), 1e-6);
    }
    EXPECT_NEAR(cal.field_magnitude, R_true, 1e-6);
}

TEST(MagEllipsoid, EllipsoidFitRecoverShape) {
    // True ellipsoid: scale (1.5, 1.0, 1.0), bias (0.2, -0.1, 0.0).
    // Generate samples on sphere then transform.
    Matrix3 A_true;
    A_true << 1.5, 0.0, 0.0,
              0.0, 1.0, 0.0,
              0.0, 0.0, 1.0;
    Vector3 true_b(0.2, -0.1, 0.0);

    std::mt19937_64 rng(123);
    std::uniform_real_distribution<Scalar> u(-1.0, 1.0);

    std::vector<Vector3> samples;
    while (samples.size() < 500) {
        Vector3 d(u(rng), u(rng), u(rng));
        if (d.norm() < 1e-3) continue;
        d.normalize();
        // m_meas = A · d + b   where A is the inverse of soft_iron_inv.
        // We model: soft_iron_inv · (m_meas - b) = unit sphere.
        // Equivalently: m_meas = A · unit_sphere + b
        // where A = soft_iron_inv⁻¹.
        samples.push_back(A_true * d + true_b);
    }
    auto cal = jc::fit_ellipsoid(samples);
    EXPECT_TRUE(cal.well_conditioned);
    for (int i = 0; i < 3; ++i) {
        EXPECT_NEAR(cal.hard_iron_bias(i), true_b(i), 1e-3);
    }

    // Verify the calibration produces near-unit-magnitude vectors.
    Scalar sum_norm = 0.0;
    for (const auto& m : samples) {
        sum_norm += cal.apply(m).norm();
    }
    Scalar mean_norm = sum_norm / static_cast<Scalar>(samples.size());
    EXPECT_NEAR(mean_norm, 1.0, 0.02);
}

// ===========================================================================
// Pitot zero offset
// ===========================================================================

TEST(PitotZero, MeanOffset) {
    std::vector<Scalar> samples = {1.5, 2.0, 1.8, 1.9, 2.1, 1.7, 1.6, 2.0};
    auto cal = jc::fit_zero_offset(samples);
    EXPECT_NEAR(cal.offset_pa, 1.825, 1e-9);
    EXPECT_GT(cal.noise_sigma_pa, 0.0);
    EXPECT_LT(cal.noise_sigma_pa, 0.5);
    EXPECT_FALSE(cal.has_temperature_fit);
}

TEST(PitotZero, TemperatureCompensation) {
    // True: q_offset(T) = 1.0 + 0.05·T
    std::vector<Scalar> temps;
    std::vector<Scalar> samples;
    for (int i = -20; i <= 60; ++i) {
        temps.push_back(static_cast<Scalar>(i));
        samples.push_back(1.0 + 0.05 * i);
    }
    auto cal = jc::fit_zero_offset_with_temperature(samples, temps);
    EXPECT_TRUE(cal.has_temperature_fit);
    EXPECT_NEAR(cal.offset_pa, 1.0, 1e-9);
    EXPECT_NEAR(cal.offset_slope_pa_per_c, 0.05, 1e-9);

    // Apply to a sample at T=25°C — predicted = 1.0 + 0.05·25 = 2.25.
    // Apply: corrected = 2.25 - 2.25 = 0.
    Scalar corrected = cal.apply(2.25, 25.0);
    EXPECT_NEAR(corrected, 0.0, 1e-9);
}

// ===========================================================================
// Adversarial fixtures (Rule #29 essential #1 — Rule #12 hardening)
//
// Two flavours:
//   1. Fit-time rejection — empty / degenerate / size-mismatched input
//      MUST raise loudly (Rule #13 fail-loud at producer) rather than
//      silently produce a finite-but-wrong calibration that poisons
//      every downstream EKF predict.
//   2. Apply-time envelope — metadata channels (temperature) MUST be
//      finite + inside the physical envelope (Rule #32); measurement
//      channels propagate by documented contract (covered in
//      test_calibrated_imu.cpp::NaNInputPropagatesForward).
// ===========================================================================

namespace {
constexpr Scalar kNaN = std::numeric_limits<Scalar>::quiet_NaN();
constexpr Scalar kInf = std::numeric_limits<Scalar>::infinity();
}  // namespace

// ─── GyroBias — fit-time + apply-time hardening ────────────────────────────

TEST(GyroBias_Adversarial, FitStaticBiasRejectsEmptySamples) {
    std::vector<Vector3> empty;
    EXPECT_THROW(jc::fit_static_bias(empty), std::invalid_argument);
}

TEST(GyroBias_Adversarial, FitTCompRejectsSizeMismatch) {
    std::vector<Scalar> temps = {10.0, 20.0, 30.0};
    std::vector<Vector3> samples;  // empty — mismatch
    EXPECT_THROW(jc::fit_t_comp_quadratic(temps, samples),
                 std::invalid_argument);
}

TEST(GyroBias_Adversarial, EstimatorResolveRejectsZeroSamples) {
    jc::GyroBiasEstimator est;  // never added a sample
    EXPECT_THROW(est.resolve(), std::runtime_error);
}

TEST(GyroBias_Adversarial, EvaluateRejectsNaNTemperature) {
    // Temperature is metadata, not a measurement — NaN here would
    // silently corrupt the bias estimate. Must fail loud.
    jc::GyroAxisTComp axis;
    axis.c0 = 0.001;
    axis.c1 = 0.0001;
    EXPECT_THROW(axis.evaluate(kNaN), std::invalid_argument);
    EXPECT_THROW(axis.evaluate(kInf), std::invalid_argument);
}

TEST(GyroBias_Adversarial, EvaluateRejectsTemperatureOutOfEnvelope) {
    // Envelope: ±150 °C (kGyroDieTempMin_C / kGyroDieTempMax_C).
    // A garbage 1e10 °C from corrupt I²C would otherwise overflow the
    // quadratic c2·T² ≈ 1e14 × tiny coefficient ≈ huge bias.
    jc::GyroAxisTComp axis;
    axis.c2 = 1e-6;  // realistic per-axis quadratic
    EXPECT_NO_THROW(axis.evaluate(jc::kGyroDieTempMax_C));   // boundary OK
    EXPECT_NO_THROW(axis.evaluate(jc::kGyroDieTempMin_C));   // boundary OK
    EXPECT_THROW(axis.evaluate(jc::kGyroDieTempMax_C + 1.0),
                 std::invalid_argument);
    EXPECT_THROW(axis.evaluate(jc::kGyroDieTempMin_C - 1.0),
                 std::invalid_argument);
}

TEST(GyroBias_Adversarial, ModelEvaluateRejectsCorruptTemperature) {
    // GyroBiasModel::evaluate forwards to per-axis evaluate — the
    // envelope guard must propagate through the 3-axis aggregator.
    jc::GyroBiasModel model;
    model.x.c0 = 0.001;
    EXPECT_THROW(model.evaluate(kNaN), std::invalid_argument);
    EXPECT_THROW(model.evaluate(1e10), std::invalid_argument);
}

// ─── AccelSixPos — fit-time hardening ──────────────────────────────────────

TEST(AccelSixPos_Adversarial, RejectsLessThanSixPoses) {
    std::vector<jc::AccelPose> too_few(5);
    for (auto& p : too_few) {
        p.orientation_body_to_ned = Matrix3::Identity();
        p.accel_meas = Vector3(0.0, 0.0, 9.80665);
    }
    EXPECT_THROW(jc::fit_six_position(too_few), std::invalid_argument);
}

TEST(AccelSixPos_Adversarial, DegeneratePosesRaiseLoudly) {
    // J-R7.CAL-HARDEN regression — 6 IDENTICAL poses (all upright)
    // produce a rank-deficient M_inv that .inverse() turns into NaN.
    // Pre-fix this leaked into cal.M and surfaced only at the
    // CalibratedImu ctor — far from the root cause "degenerate
    // poses". Post-fix: fail loud here with an operator-actionable
    // message.
    std::vector<jc::AccelPose> degenerate(6);
    for (auto& p : degenerate) {
        p.orientation_body_to_ned = Matrix3::Identity();
        p.accel_meas = Vector3(0.0, 0.0, 9.80665);   // all the same
    }
    EXPECT_THROW(jc::fit_six_position(degenerate), std::runtime_error);
}

TEST(AccelSixPos_Adversarial, NaNMeasurementInPoseRaisesLoudly) {
    // A poisoned pose (e.g. operator triggered the next-pose capture
    // during a sensor I²C burst that returned NaN) must abort the fit
    // here, not leak NaN into cal.M for CalibratedImu ctor to reject
    // 6 layers away from the root cause.
    auto Rs = jc::canonical_six_orientations();
    Vector3 g_ned(0.0, 0.0, 9.80665);
    std::vector<jc::AccelPose> poses;
    for (std::size_t i = 0; i < Rs.size(); ++i) {
        jc::AccelPose p;
        p.orientation_body_to_ned = Rs[i];
        p.accel_meas = (i == 3)
            ? Vector3(kNaN, 0.0, 0.0)               // pose #3 corrupted
            : Vector3(Rs[i].transpose() * g_ned);
        poses.push_back(p);
    }
    EXPECT_THROW(jc::fit_six_position(poses), std::runtime_error);
}

// ─── MagEllipsoid — fit-time hardening (graceful degradation path) ─────────

TEST(MagEllipsoid_Adversarial, SphereFitTooFewSamplesIsNotWellConditioned) {
    // 3 samples is below the algebraic minimum for a 4-parameter sphere
    // fit. Documented contract: the fit returns gracefully with
    // well_conditioned = false (caller policy: fall back to defaults).
    std::vector<Vector3> too_few = {
        Vector3(1.0, 0.0, 0.0),
        Vector3(0.0, 1.0, 0.0),
        Vector3(0.0, 0.0, 1.0),
    };
    auto cal = jc::fit_sphere(too_few);
    EXPECT_FALSE(cal.well_conditioned);
    EXPECT_EQ(cal.samples_used, 3);
}

TEST(MagEllipsoid_Adversarial, EllipsoidFitFallsBackOnTooFewSamples) {
    // < 10 samples → graceful fall-through to fit_sphere (documented
    // contract, Rule #13 graceful degradation with explicit signal via
    // well_conditioned + sphere-only soft_iron_inv = Identity).
    std::vector<Vector3> samples = {
        Vector3(1.0, 0.0, 0.0), Vector3(-1.0, 0.0, 0.0),
        Vector3(0.0, 1.0, 0.0), Vector3(0.0, -1.0, 0.0),
        Vector3(0.0, 0.0, 1.0), Vector3(0.0, 0.0, -1.0),
    };
    auto cal = jc::fit_ellipsoid(samples);
    // 6 samples → sphere fit on the 6 ±-axis points → recovers
    // hard_iron_bias ≈ 0 with soft_iron_inv = Identity.
    EXPECT_EQ(cal.samples_used, 6);
    EXPECT_TRUE(cal.well_conditioned);
    EXPECT_NEAR(cal.hard_iron_bias.norm(), 0.0, 1e-9);
    EXPECT_EQ((cal.soft_iron_inv - Matrix3::Identity()).norm(), 0.0);
}

// ─── PitotZero — fit-time + apply-time envelope hardening ──────────────────

TEST(PitotZero_Adversarial, FitZeroOffsetRejectsEmptySamples) {
    std::vector<Scalar> empty;
    EXPECT_THROW(jc::fit_zero_offset(empty), std::invalid_argument);
}

TEST(PitotZero_Adversarial, FitWithTemperatureRejectsSizeMismatch) {
    std::vector<Scalar> q = {1.0, 2.0, 3.0};
    std::vector<Scalar> t = {10.0, 20.0};  // size mismatch
    EXPECT_THROW(jc::fit_zero_offset_with_temperature(q, t),
                 std::invalid_argument);
}

TEST(PitotZero_Adversarial, FitWithTemperatureRejectsEmpty) {
    std::vector<Scalar> empty_q;
    std::vector<Scalar> empty_t;
    EXPECT_THROW(jc::fit_zero_offset_with_temperature(empty_q, empty_t),
                 std::invalid_argument);
}

TEST(PitotZero_Adversarial, ApplyRejectsCorruptTemperatureWhenTCompActive) {
    // T-comp branch — temperature is metadata, envelope must reject NaN
    // + ±150 °C bounds (kPitotAmbientTempMin_C / kPitotAmbientTempMax_C).
    // Constant-offset branch (has_temperature_fit = false) intentionally
    // does NOT envelope-check (it never reads temperature_c).
    jc::PitotZeroCalibration cal;
    cal.offset_pa = 1.0;
    cal.offset_slope_pa_per_c = 0.05;
    cal.has_temperature_fit = true;

    EXPECT_NO_THROW(cal.apply(2.0, 25.0));                     // nominal
    EXPECT_NO_THROW(cal.apply(2.0, jc::kPitotAmbientTempMax_C)); // boundary
    EXPECT_THROW(cal.apply(2.0, kNaN), std::invalid_argument);
    EXPECT_THROW(cal.apply(2.0, kInf), std::invalid_argument);
    EXPECT_THROW(cal.apply(2.0, jc::kPitotAmbientTempMax_C + 1.0),
                 std::invalid_argument);
    EXPECT_THROW(cal.apply(2.0, jc::kPitotAmbientTempMin_C - 1.0),
                 std::invalid_argument);
}

TEST(PitotZero_Adversarial, ApplySkipsEnvelopeWhenTCompInactive) {
    // Constant-offset branch (legacy path): never reads temperature_c,
    // so a garbage value passes through to a pure subtraction. Documents
    // the asymmetric behaviour explicitly so a future maintainer doesn't
    // "tighten" the guard and break the legacy path.
    jc::PitotZeroCalibration cal;
    cal.offset_pa = 1.5;
    cal.has_temperature_fit = false;

    Scalar corrected = cal.apply(2.0, kNaN);  // T ignored, no envelope
    EXPECT_NEAR(corrected, 0.5, 1e-12);
}
