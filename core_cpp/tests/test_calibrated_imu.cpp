// SPDX-License-Identifier: Apache-2.0
// test_calibrated_imu.cpp — CalibratedImu IIMU adapter contract tests.
// @req SR-CAL-IMU-WIRE-001
//
// Test priority (AGENTS.md Rule #29):
//   essential #1  adversarial  — NaN/Inf injection through calibration
//   essential #3  parity       — wrapper transparent under identity cal
//   essential #6  fault inject — inner IIMU returns NOT_INITIALIZED
//   essential #9  reproducible — same inputs → same outputs bit-identical

#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <limits>
#include <stdexcept>

#include "jihad/calibration/calibrated_imu.hpp"
#include "hal/i_imu.hpp"

namespace jc = jihad::calibration;
namespace jh = jihad::hal;
using jihad::Vector3;
using jihad::Matrix3;
using jihad::Scalar;

// ─────────────────────────────────────────────────────────────────────
// Stub IIMU — emits caller-provided samples. Deterministic by design
// (Rule #20).
// ─────────────────────────────────────────────────────────────────────
class StubImu : public jh::IIMU {
public:
    jh::HalStatus init() override {
        initialized_ = true;
        return jh::HalStatus::OK;
    }

    jh::ImuSample read() override {
        jh::ImuSample s = next_;
        s.status = initialized_ ? next_.status : jh::HalStatus::NOT_INITIALIZED;
        s.sample_count = ++counter_;
        return s;
    }

    double      nominal_rate_hz() const override { return 1000.0; }
    const char* name() const override { return "stub-imu"; }

    // Caller sets the next sample before each read().
    void set_next(const Vector3& accel, const Vector3& gyro,
                  double temp_c = 25.0,
                  jh::HalStatus status = jh::HalStatus::OK,
                  jh::Timestamp ts_us = 1000) {
        next_.accel_m_s2  = {accel(0), accel(1), accel(2)};
        next_.gyro_rad_s  = {gyro(0),  gyro(1),  gyro(2)};
        next_.temperature_c = temp_c;
        next_.timestamp_us  = ts_us;
        next_.status        = status;
    }

private:
    bool          initialized_ = false;
    uint32_t      counter_     = 0;
    jh::ImuSample next_        = {};
};

// ─────────────────────────────────────────────────────────────────────
// Essential #3 — Parity: identity calibration ≡ inner pass-through.
// ─────────────────────────────────────────────────────────────────────
TEST(CalibratedImu, IdentityCalibrationIsTransparent) {
    StubImu inner;
    inner.init();

    jc::CalibratedImu wrapped(inner,
                              jc::CalibratedImu::identity_accel(),
                              jc::CalibratedImu::identity_gyro(),
                              jc::GSensitivityMatrix::none());
    ASSERT_EQ(wrapped.init(), jh::HalStatus::OK);

    const Vector3 a(1.23, -4.56, 9.81);
    const Vector3 g(0.01, -0.02, 0.03);
    inner.set_next(a, g, /*temp_c=*/25.0);

    auto out = wrapped.read();
    EXPECT_EQ(out.status, jh::HalStatus::OK);
    EXPECT_DOUBLE_EQ(out.accel_m_s2[0],  a(0));
    EXPECT_DOUBLE_EQ(out.accel_m_s2[1],  a(1));
    EXPECT_DOUBLE_EQ(out.accel_m_s2[2],  a(2));
    EXPECT_DOUBLE_EQ(out.gyro_rad_s[0],  g(0));
    EXPECT_DOUBLE_EQ(out.gyro_rad_s[1],  g(1));
    EXPECT_DOUBLE_EQ(out.gyro_rad_s[2],  g(2));
    EXPECT_DOUBLE_EQ(out.temperature_c,  25.0);
}

// Apply a known accel bias + scale and verify CalibratedImu inverts it.
TEST(CalibratedImu, AppliesAccelBiasAndScale) {
    StubImu inner;
    inner.init();

    // Calibration that, given raw a = M⁻¹·g + b, recovers g via M·(a-b).
    // Here M = diag(2, 0.5, 1) → scale on each axis.
    jc::AccelCalibration cal;
    cal.bias = Vector3(0.10, -0.20, 0.05);
    cal.M    = Matrix3::Identity();
    cal.M(0, 0) = 2.0;
    cal.M(1, 1) = 0.5;
    cal.M(2, 2) = 1.0;

    jc::CalibratedImu wrapped(inner, cal, jc::CalibratedImu::identity_gyro());
    wrapped.init();

    const Vector3 a_raw(1.0, 2.0, 9.8);
    inner.set_next(a_raw, Vector3::Zero());

    auto out  = wrapped.read();
    const Vector3 expected = cal.apply(a_raw);
    EXPECT_DOUBLE_EQ(out.accel_m_s2[0], expected(0));
    EXPECT_DOUBLE_EQ(out.accel_m_s2[1], expected(1));
    EXPECT_DOUBLE_EQ(out.accel_m_s2[2], expected(2));
}

// Gyro bias from temperature polynomial — verify per-axis quadratic
// evaluation and subtraction.
TEST(CalibratedImu, AppliesTemperatureBiasToGyro) {
    StubImu inner;
    inner.init();

    jc::GyroBiasModel gcal;
    // b_x(T) = 0.001 + 0.0001·T + 0          rad/s
    gcal.x.c0 = 0.001;
    gcal.x.c1 = 0.0001;
    // b_y(T) = -0.002                         rad/s (constant)
    gcal.y.c0 = -0.002;
    // b_z(T) = 0 + 0 + 1e-6·T²                rad/s
    gcal.z.c2 = 1e-6;

    jc::CalibratedImu wrapped(inner, jc::CalibratedImu::identity_accel(), gcal);
    wrapped.init();

    const double T = 40.0;   // °C
    const Vector3 g_raw(0.10, 0.20, 0.30);
    inner.set_next(Vector3::Zero(), g_raw, /*temp_c=*/T);

    auto out = wrapped.read();
    const Vector3 expected_bias(0.001 + 0.0001 * T, -0.002, 1e-6 * T * T);
    EXPECT_NEAR(out.gyro_rad_s[0], g_raw(0) - expected_bias(0), 1e-12);
    EXPECT_NEAR(out.gyro_rad_s[1], g_raw(1) - expected_bias(1), 1e-12);
    EXPECT_NEAR(out.gyro_rad_s[2], g_raw(2) - expected_bias(2), 1e-12);
}

// G-sensitivity: BMI088 typical diagonal subtracts 0.1°/s/g coupling.
TEST(CalibratedImu, AppliesGSensitivity) {
    StubImu inner;
    inner.init();

    jc::CalibratedImu wrapped(inner,
                              jc::CalibratedImu::identity_accel(),
                              jc::CalibratedImu::identity_gyro(),
                              jc::GSensitivityMatrix::typical_bmi088());
    wrapped.init();

    // 1 g on body-X. Expected gyro_x error contribution = 0.1°/s.
    const Vector3 a_raw(9.80665, 0.0, 0.0);
    const Vector3 g_raw(0.0, 0.0, 0.0);
    inner.set_next(a_raw, g_raw);

    auto out  = wrapped.read();
    // Compensation subtracts: g_corrected = g_raw - G·a = 0 - 0.1°/s on X.
    constexpr double k_deg_to_rad = 0.017453292519943295;
    const double expected_x = -0.1 * k_deg_to_rad;   // rad/s
    EXPECT_NEAR(out.gyro_rad_s[0], expected_x, 1e-9);
    EXPECT_NEAR(out.gyro_rad_s[1], 0.0,        1e-12);
    EXPECT_NEAR(out.gyro_rad_s[2], 0.0,        1e-12);
}

// ─────────────────────────────────────────────────────────────────────
// Essential #1 — Adversarial (Rule #12): NaN/Inf MUST propagate, not
// be silently filtered, so the downstream EKF can gate via its
// R-floor + LDLT + isfinite gate. Swallowing NaN here would mask a
// real sensor fault.
// ─────────────────────────────────────────────────────────────────────
TEST(CalibratedImu, NaNInputPropagatesForward) {
    StubImu inner;
    inner.init();

    jc::CalibratedImu wrapped(inner,
                              jc::CalibratedImu::identity_accel(),
                              jc::CalibratedImu::identity_gyro());
    wrapped.init();

    const double nan_v = std::numeric_limits<double>::quiet_NaN();
    const Vector3 a(nan_v, 0.0, 9.81);
    inner.set_next(a, Vector3::Zero());

    auto out = wrapped.read();
    EXPECT_EQ(out.status, jh::HalStatus::OK);   // adapter doesn't reject
    // NaN in one accel component infects the whole vector through the
    // M·(a-b) matrix multiply (M is identity here, but Eigen still does
    // the full multiply). This is the desired behaviour — the EKF's
    // R-floor + LDLT + isfinite gate will reject the entire sample,
    // which is safer than ambiguously partial corruption. Rule #12.
    EXPECT_TRUE(std::isnan(out.accel_m_s2[0]));
    EXPECT_TRUE(std::isnan(out.accel_m_s2[1]));
    EXPECT_TRUE(std::isnan(out.accel_m_s2[2]));
}

TEST(CalibratedImu, InfInputPropagatesForward) {
    StubImu inner;
    inner.init();

    jc::CalibratedImu wrapped(inner,
                              jc::CalibratedImu::identity_accel(),
                              jc::CalibratedImu::identity_gyro());
    wrapped.init();

    const double inf_v = std::numeric_limits<double>::infinity();
    const Vector3 g(0.0, inf_v, 0.0);
    inner.set_next(Vector3::Zero(), g);

    auto out = wrapped.read();
    EXPECT_TRUE(std::isinf(out.gyro_rad_s[1]));
}

// Calibration values that are themselves degenerate (e.g. zero scale)
// must not cause the adapter to crash — the matrix-vector multiply
// remains finite (it's M·v, not M⁻¹).
TEST(CalibratedImu, ZeroScaleAccelCalibrationProducesZero) {
    StubImu inner;
    inner.init();

    jc::AccelCalibration cal;
    cal.M = Matrix3::Zero();    // pathological: every axis annihilated
    cal.bias = Vector3(1.0, 2.0, 3.0);
    jc::CalibratedImu wrapped(inner, cal, jc::CalibratedImu::identity_gyro());
    wrapped.init();

    const Vector3 a(5.0, -5.0, 10.0);
    inner.set_next(a, Vector3::Zero());

    auto out = wrapped.read();
    EXPECT_DOUBLE_EQ(out.accel_m_s2[0], 0.0);
    EXPECT_DOUBLE_EQ(out.accel_m_s2[1], 0.0);
    EXPECT_DOUBLE_EQ(out.accel_m_s2[2], 0.0);
}

// ─────────────────────────────────────────────────────────────────────
// Holzmann Rule 5 / Rule #12 + #13 — constructor pre-condition: a
// calibration whose coefficients are NaN/Inf is rejected at build time
// (fail-loud) instead of silently poisoning every read(). On host the
// JIHAD_ASSERT macro throws std::invalid_argument.
// ─────────────────────────────────────────────────────────────────────
TEST(CalibratedImu, RejectsNaNAccelCalibrationAtConstruction) {
    StubImu inner;
    jc::AccelCalibration bad;
    bad.M(1, 1) = std::numeric_limits<double>::quiet_NaN();
    EXPECT_THROW(
        jc::CalibratedImu(inner, bad, jc::CalibratedImu::identity_gyro()),
        std::invalid_argument);
}

TEST(CalibratedImu, RejectsInfAccelBiasAtConstruction) {
    StubImu inner;
    jc::AccelCalibration bad;
    bad.bias(2) = std::numeric_limits<double>::infinity();
    EXPECT_THROW(
        jc::CalibratedImu(inner, bad, jc::CalibratedImu::identity_gyro()),
        std::invalid_argument);
}

TEST(CalibratedImu, RejectsNaNGyroCalibrationAtConstruction) {
    StubImu inner;
    jc::GyroBiasModel bad;
    bad.z.c2 = std::numeric_limits<double>::quiet_NaN();
    EXPECT_THROW(
        jc::CalibratedImu(inner, jc::CalibratedImu::identity_accel(), bad),
        std::invalid_argument);
}

TEST(CalibratedImu, RejectsNaNGSensitivityAtConstruction) {
    StubImu inner;
    jc::GSensitivityMatrix bad;
    bad.G(0, 0) = std::numeric_limits<double>::quiet_NaN();
    EXPECT_THROW(
        jc::CalibratedImu(inner,
                          jc::CalibratedImu::identity_accel(),
                          jc::CalibratedImu::identity_gyro(),
                          bad),
        std::invalid_argument);
}

// A *singular* (zero) M is finite — it must NOT be rejected (M·(a-b)
// stays finite). Confirms the pre-condition catches NaN/Inf only, never
// merely ill-conditioned but finite calibration.
TEST(CalibratedImu, AcceptsSingularButFiniteCalibration) {
    StubImu inner;
    jc::AccelCalibration singular;
    singular.M = Matrix3::Zero();
    EXPECT_NO_THROW(
        jc::CalibratedImu(inner, singular, jc::CalibratedImu::identity_gyro()));
}

// ─────────────────────────────────────────────────────────────────────
// Essential #6 — Fault injection (Rule #13): non-OK inner status MUST
// propagate verbatim. The adapter shall NOT silently convert a fault
// into OK by applying calibration to invalid data.
// ─────────────────────────────────────────────────────────────────────
TEST(CalibratedImu, NonOkInnerStatusPropagates) {
    StubImu inner;
    // Do NOT call inner.init() — read() will return NOT_INITIALIZED.

    jc::CalibratedImu wrapped(inner,
                              jc::CalibratedImu::identity_accel(),
                              jc::CalibratedImu::identity_gyro());
    // wrapped.init() would propagate to inner.init() — we want the
    // not-initialised path:
    auto out = wrapped.read();
    EXPECT_EQ(out.status, jh::HalStatus::NOT_INITIALIZED);
}

TEST(CalibratedImu, BusErrorPropagatesWithoutCalibration) {
    StubImu inner;
    inner.init();

    jc::AccelCalibration cal;
    cal.bias = Vector3(100.0, 100.0, 100.0);   // would corrupt if applied
    jc::CalibratedImu wrapped(inner, cal, jc::CalibratedImu::identity_gyro());
    wrapped.init();

    inner.set_next(Vector3(1.0, 2.0, 3.0), Vector3::Zero(),
                   /*temp_c=*/25.0, jh::HalStatus::BUS_ERROR);

    auto out = wrapped.read();
    EXPECT_EQ(out.status, jh::HalStatus::BUS_ERROR);
    // Calibration is NOT applied when status != OK — the raw values
    // are returned untouched so the caller's fault handler sees the
    // sensor's actual bad reading.
    EXPECT_DOUBLE_EQ(out.accel_m_s2[0], 1.0);
    EXPECT_DOUBLE_EQ(out.accel_m_s2[1], 2.0);
    EXPECT_DOUBLE_EQ(out.accel_m_s2[2], 3.0);
}

// ─────────────────────────────────────────────────────────────────────
// Essential #9 — Reproducibility (Rule #20): same input → same output,
// bit-identical, on every call. No RNG, no clock, no hidden state.
// ─────────────────────────────────────────────────────────────────────
TEST(CalibratedImu, BitIdenticalAcrossRepeatedReads) {
    StubImu inner;
    inner.init();

    jc::AccelCalibration cal;
    cal.bias = Vector3(0.01, -0.02, 0.03);
    cal.M(0, 0) = 1.001;
    cal.M(1, 1) = 0.999;
    cal.M(2, 2) = 1.000;

    jc::GyroBiasModel gcal;
    gcal.x.c0 = 0.001;
    gcal.y.c0 = -0.002;
    gcal.z.c0 = 0.0005;

    jc::CalibratedImu wrapped(inner, cal, gcal,
                              jc::GSensitivityMatrix::typical_bmi088());
    wrapped.init();

    const Vector3 a(2.5, -1.7, 9.6);
    const Vector3 g(0.05, -0.01, 0.02);
    inner.set_next(a, g, /*temp_c=*/30.0);

    auto out_1 = wrapped.read();
    inner.set_next(a, g, /*temp_c=*/30.0);
    auto out_2 = wrapped.read();
    inner.set_next(a, g, /*temp_c=*/30.0);
    auto out_3 = wrapped.read();

    EXPECT_EQ(out_1.accel_m_s2, out_2.accel_m_s2);
    EXPECT_EQ(out_2.accel_m_s2, out_3.accel_m_s2);
    EXPECT_EQ(out_1.gyro_rad_s, out_2.gyro_rad_s);
    EXPECT_EQ(out_2.gyro_rad_s, out_3.gyro_rad_s);
}

// ─────────────────────────────────────────────────────────────────────
// Industry baseline anchor (Rule #19): G-sensitivity diagonal matches
// BMI088 datasheet rev. 1.6 typical of 0.1 °/s/g (per axis).
// ─────────────────────────────────────────────────────────────────────
TEST(CalibratedImu, GSensitivityTypicalBmi088MatchesDatasheet) {
    auto g = jc::GSensitivityMatrix::typical_bmi088();

    // 0.1 °/s/g = (0.1 × π/180) rad/s per 9.80665 m/s²
    constexpr double k_deg_to_rad = 0.017453292519943295;
    const double expected = 0.1 * k_deg_to_rad / 9.80665;

    EXPECT_NEAR(g.G(0, 0), expected, 1e-9);
    EXPECT_NEAR(g.G(1, 1), expected, 1e-9);
    EXPECT_NEAR(g.G(2, 2), expected, 1e-9);
    // No cross-coupling characterised in datasheet (off-diagonals = 0).
    EXPECT_DOUBLE_EQ(g.G(0, 1), 0.0);
    EXPECT_DOUBLE_EQ(g.G(0, 2), 0.0);
    EXPECT_DOUBLE_EQ(g.G(1, 0), 0.0);
    EXPECT_DOUBLE_EQ(g.G(1, 2), 0.0);
    EXPECT_DOUBLE_EQ(g.G(2, 0), 0.0);
    EXPECT_DOUBLE_EQ(g.G(2, 1), 0.0);
}

// Decorator must not invent timestamps or sample counts — those are
// the inner sensor's source-of-truth.
TEST(CalibratedImu, PreservesTimestampAndCounter) {
    StubImu inner;
    inner.init();

    jc::CalibratedImu wrapped(inner,
                              jc::CalibratedImu::identity_accel(),
                              jc::CalibratedImu::identity_gyro());
    wrapped.init();

    inner.set_next(Vector3::Zero(), Vector3::Zero(),
                   /*temp_c=*/22.5, jh::HalStatus::OK, /*ts_us=*/123456);

    auto out = wrapped.read();
    EXPECT_EQ(out.timestamp_us, 123456u);
    EXPECT_EQ(out.sample_count, 1u);
    EXPECT_DOUBLE_EQ(out.temperature_c, 22.5);

    inner.set_next(Vector3::Zero(), Vector3::Zero(),
                   /*temp_c=*/22.6, jh::HalStatus::OK, /*ts_us=*/123556);
    auto out_2 = wrapped.read();
    EXPECT_EQ(out_2.timestamp_us, 123556u);
    EXPECT_EQ(out_2.sample_count, 2u);
}
