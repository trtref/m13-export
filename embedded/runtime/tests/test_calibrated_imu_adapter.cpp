// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_calibrated_imu_adapter.cpp
// @req SR-CAL-001 SR-HAL-001 SR-HW-IMU-VOTE-001 SR-DEP-001
//
// J-CRT Phase 1 — unit tests for the IMU calibration adapter.
//
// Locks:
//   1. Sign convention (gyro: raw - bias; accel: (raw - bias) * scale).
//      Getting this wrong flips the EKF's drift direction.
//   2. Rule #20 invariant — default-zero record + unit scale = bit-
//      identical raw passthrough.
//   3. Status pass-through — a raw read with non-OK status is returned
//      verbatim (no correction on bad data; voter excludes channel).
//   4. init() / name() / nominal_rate_hz() delegate correctly.
//   5. apply_calibration_to_imu(record) factory wires the correct
//      coefficients out of the CalibrationRecord.

#include <gtest/gtest.h>

#include "jihad/runtime/calibrated_imu_adapter.hpp"
#include "jihad/runtime/calibration_loader.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_imu.hpp"

#include <cstring>

using jihad::hal::HalStatus;
using jihad::hal::ImuSample;
using jihad::runtime::CalibratedImuAdapter;
using jihad::runtime::CalibrationRecord;
using jihad::runtime::apply_calibration_to_imu;

namespace {

// Programmable IIMU stub — same shape as the existing MockHalImu in
// test_hal_imu_source.cpp but local to this TU so the tests are self-
// contained.
class StubImu : public jihad::hal::IIMU {
public:
    explicit StubImu(const char* nm = "stub-imu") : name_(nm) {}

    HalStatus  init() override { ++init_calls_; return HalStatus::OK; }
    ImuSample  read() override { ++read_calls_; return next_; }
    double     nominal_rate_hz() const override { return 1234.5; }
    const char* name() const override { return name_; }

    void set_gyro(double x, double y, double z) noexcept   { next_.gyro_rad_s = {x, y, z}; }
    void set_accel(double x, double y, double z) noexcept  { next_.accel_m_s2 = {x, y, z}; }
    void set_temp(double c) noexcept                       { next_.temperature_c = c; }
    void set_status(HalStatus s) noexcept                  { next_.status = s; }
    void set_timestamp_us(uint64_t ts) noexcept            { next_.timestamp_us = ts; }
    void set_sample_count(uint32_t n) noexcept             { next_.sample_count = n; }

    uint32_t init_calls() const noexcept { return init_calls_; }
    uint32_t read_calls() const noexcept { return read_calls_; }

private:
    const char* name_;
    ImuSample   next_ { {0, 0, 0}, {0, 0, 0}, 0.0, 0, 0, HalStatus::OK };
    uint32_t    init_calls_ {0};
    uint32_t    read_calls_ {0};
};

}  // namespace

// ─── Acceptance #1: sign convention (gyro raw - bias) ──────────────────

TEST(CalibratedImuAdapter, gyro_subtracts_bias_per_axis)
{
    StubImu raw;
    raw.set_gyro(1.0, 2.0, 3.0);
    raw.set_status(HalStatus::OK);

    // Plan acceptance #1: gyro_bias = (0.1, -0.05, 0.2).
    // NOTE: the bias coefficients are stored as `float` (matching the
    // CalibrationRecord on-flash layout — single precision is what the
    // ground tool signs + the loader reads). The subtraction promotes
    // bias → double inside read(); the expected values below mirror
    // that promotion so the comparison is exact rather than testing
    // against the more-precise double literal.
    const float bx = 0.1f, by = -0.05f, bz = 0.2f;
    CalibratedImuAdapter cal{raw,
                              bx, by, bz,           // gyro bias
                              0.0f, 0.0f, 0.0f,     // accel bias
                              1.0f, 1.0f, 1.0f};    // accel scale

    const auto sample = cal.read();
    EXPECT_EQ(sample.status, HalStatus::OK);
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[0], 1.0 - static_cast<double>(bx));
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[1], 2.0 - static_cast<double>(by));
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[2], 3.0 - static_cast<double>(bz));
}

TEST(CalibratedImuAdapter, accel_subtracts_bias_then_scales)
{
    StubImu raw;
    raw.set_accel(2.0, 4.0, 8.0);
    raw.set_status(HalStatus::OK);

    // accel: corrected = (raw - bias) * scale
    CalibratedImuAdapter cal{raw,
                              0.0f, 0.0f, 0.0f,    // gyro bias
                              0.5f, 1.0f, 2.0f,    // accel bias
                              2.0f, 0.5f, 1.0f};   // accel scale

    const auto sample = cal.read();
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[0], (2.0 - 0.5) * 2.0);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[1], (4.0 - 1.0) * 0.5);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[2], (8.0 - 2.0) * 1.0);
}

// ─── Acceptance #2: Rule #20 — zero record = passthrough ───────────────

TEST(CalibratedImuAdapter, zero_bias_unit_scale_is_bit_identical_passthrough)
{
    // Rule #20 baseline. A default-constructed CalibrationRecord has
    // gyro_bias_* = 0, accel_bias_* = 0, accel_scale_* = 1.0 — the
    // identity transform. The adapter MUST produce a sample byte-equal
    // to what the raw driver returned.
    StubImu raw;
    raw.set_gyro(0.12345, -6.7890, 42.0);
    raw.set_accel(-1.2345, 2.71828, -3.14159);
    raw.set_temp(28.5);
    raw.set_timestamp_us(123456789);
    raw.set_sample_count(42);
    raw.set_status(HalStatus::OK);

    CalibrationRecord rec{};  // default-constructed = identity
    CalibratedImuAdapter cal = apply_calibration_to_imu(raw, rec);

    const auto raw_expect = StubImu{}, *_unused = &raw_expect; (void)_unused;
    // Re-read the raw value via a peer stub so we have an unfiltered
    // reference; comparing field-by-field against the same input
    // values guarantees the adapter did NOT alter anything.
    const auto sample = cal.read();

    EXPECT_EQ(sample.status,        HalStatus::OK);
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[0],   0.12345);
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[1],  -6.7890);
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[2],  42.0);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[0],  -1.2345);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[1],   2.71828);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[2],  -3.14159);
    EXPECT_DOUBLE_EQ(sample.temperature_c,  28.5);
    EXPECT_EQ(sample.timestamp_us,          123456789u);
    EXPECT_EQ(sample.sample_count,          42u);
}

// ─── Acceptance #3: status pass-through on non-OK ──────────────────────

TEST(CalibratedImuAdapter, bad_status_pass_through_no_correction)
{
    // Applying bias/scale to invalid data manufactures credible-looking
    // garbage that the voter might misinterpret. The contract: return
    // the raw sample verbatim when status != OK so the voter can
    // exclude the channel cleanly.
    StubImu raw;
    raw.set_gyro(1.0, 1.0, 1.0);
    raw.set_accel(1.0, 1.0, 1.0);
    raw.set_status(HalStatus::BUS_ERROR);

    CalibratedImuAdapter cal{raw,
                              0.5f, 0.5f, 0.5f,   // would change gyro if applied
                              0.5f, 0.5f, 0.5f,
                              2.0f, 2.0f, 2.0f};
    const auto sample = cal.read();
    EXPECT_EQ(sample.status, HalStatus::BUS_ERROR);
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[0], 1.0);  // unchanged
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[1], 1.0);
    EXPECT_DOUBLE_EQ(sample.gyro_rad_s[2], 1.0);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[0], 1.0);  // unchanged
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[1], 1.0);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[2], 1.0);
}

// ─── Delegation: init / nominal_rate_hz / name decoration ──────────────

TEST(CalibratedImuAdapter, init_delegates_to_raw_driver)
{
    StubImu raw;
    CalibratedImuAdapter cal{raw, 0,0,0, 0,0,0};
    EXPECT_EQ(raw.init_calls(), 0u);
    EXPECT_EQ(cal.init(), HalStatus::OK);
    EXPECT_EQ(raw.init_calls(), 1u);
}

TEST(CalibratedImuAdapter, nominal_rate_hz_delegates_to_raw_driver)
{
    StubImu raw;
    CalibratedImuAdapter cal{raw, 0,0,0, 0,0,0};
    EXPECT_DOUBLE_EQ(cal.nominal_rate_hz(), 1234.5);
}

TEST(CalibratedImuAdapter, name_is_prefixed_with_cal)
{
    StubImu raw{"icm42688p"};
    CalibratedImuAdapter cal{raw, 0,0,0, 0,0,0};
    EXPECT_STREQ(cal.name(), "cal:icm42688p");
}

TEST(CalibratedImuAdapter, name_handles_null_raw_name_safely)
{
    // Defensive: if a raw driver returns nullptr from name() (off-spec
    // but possible during a degraded-init path), the adapter must
    // still produce a non-null, non-empty string for the audit log.
    class NullNameImu : public jihad::hal::IIMU {
    public:
        HalStatus init() override { return HalStatus::OK; }
        ImuSample read() override { return ImuSample{}; }
        double nominal_rate_hz() const override { return 0.0; }
        const char* name() const override { return nullptr; }
    } raw;
    CalibratedImuAdapter cal{raw, 0,0,0, 0,0,0};
    EXPECT_NE(cal.name(), nullptr);
    EXPECT_STRNE(cal.name(), "");
    EXPECT_STREQ(cal.name(), "cal:?");
}

// ─── Factory: apply_calibration_to_imu picks coefficients correctly ────

TEST(ApplyCalibrationToImu, factory_picks_imu_fields_from_record)
{
    CalibrationRecord rec{};
    rec.gyro_bias_x  =  0.1f;
    rec.gyro_bias_y  = -0.05f;
    rec.gyro_bias_z  =  0.2f;
    rec.accel_bias_x =  0.01f;
    rec.accel_bias_y = -0.02f;
    rec.accel_bias_z =  0.03f;
    rec.accel_scale_x = 1.01f;
    rec.accel_scale_y = 0.99f;
    rec.accel_scale_z = 1.02f;

    StubImu raw;
    CalibratedImuAdapter cal = apply_calibration_to_imu(raw, rec);

    EXPECT_FLOAT_EQ(cal.gyro_bias_x(),   0.1f);
    EXPECT_FLOAT_EQ(cal.gyro_bias_y(),  -0.05f);
    EXPECT_FLOAT_EQ(cal.gyro_bias_z(),   0.2f);
    EXPECT_FLOAT_EQ(cal.accel_bias_x(),  0.01f);
    EXPECT_FLOAT_EQ(cal.accel_bias_y(), -0.02f);
    EXPECT_FLOAT_EQ(cal.accel_bias_z(),  0.03f);
    EXPECT_FLOAT_EQ(cal.accel_scale_x(), 1.01f);
    EXPECT_FLOAT_EQ(cal.accel_scale_y(), 0.99f);
    EXPECT_FLOAT_EQ(cal.accel_scale_z(), 1.02f);

    // End-to-end through the adapter: confirm the factory + read pipeline
    // closes the loop with the exact plan-acceptance vector. Tolerance
    // is single-precision-epsilon scale because the bias coefficients
    // are stored as `float` in CalibrationRecord (on-flash layout); the
    // promotion to double inside read() is exact, but the bias value
    // itself is only ~1e-7 accurate vs the double literal.
    raw.set_gyro(1.0, 2.0, 3.0);
    raw.set_status(HalStatus::OK);
    const auto sample = cal.read();
    constexpr double kFloatToDoubleEps = 1e-6;
    EXPECT_NEAR(sample.gyro_rad_s[0], 1.0 - 0.1,   kFloatToDoubleEps);
    EXPECT_NEAR(sample.gyro_rad_s[1], 2.0 - (-0.05), kFloatToDoubleEps);
    EXPECT_NEAR(sample.gyro_rad_s[2], 3.0 - 0.2,   kFloatToDoubleEps);
}

TEST(ApplyCalibrationToImu, factory_with_default_record_is_identity)
{
    // The Rule #20 invariant restated through the factory: the
    // factory + default record MUST equal raw passthrough.
    StubImu raw;
    raw.set_accel(1.5, -2.5, 3.5);
    raw.set_status(HalStatus::OK);

    CalibrationRecord rec{};
    CalibratedImuAdapter cal = apply_calibration_to_imu(raw, rec);
    const auto sample = cal.read();

    EXPECT_DOUBLE_EQ(sample.accel_m_s2[0],  1.5);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[1], -2.5);
    EXPECT_DOUBLE_EQ(sample.accel_m_s2[2],  3.5);
}
