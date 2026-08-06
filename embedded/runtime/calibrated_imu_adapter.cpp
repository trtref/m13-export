// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/calibrated_imu_adapter.cpp
// @req SR-CAL-001 SR-HAL-001 SR-HW-IMU-VOTE-001 SR-DEP-001
//
// J-CRT Phase 1 — IMU calibration adapter implementation.
//
// See calibrated_imu_adapter.hpp for the design rationale + sign
// convention. This TU is a thin algorithmic core wired by the explicit board
// initialization path.

#include "jihad/runtime/calibrated_imu_adapter.hpp"

#include "jihad/runtime/calibration_loader.hpp"

#include <cstdio>
#include <cstring>

namespace jihad::runtime {

CalibratedImuAdapter::CalibratedImuAdapter(
    jihad::hal::IIMU& raw,
    float gyro_bias_x,  float gyro_bias_y,  float gyro_bias_z,
    float accel_bias_x, float accel_bias_y, float accel_bias_z,
    float accel_scale_x,
    float accel_scale_y,
    float accel_scale_z) noexcept
    : raw_(raw),
      gyro_bias_x_(gyro_bias_x),
      gyro_bias_y_(gyro_bias_y),
      gyro_bias_z_(gyro_bias_z),
      accel_bias_x_(accel_bias_x),
      accel_bias_y_(accel_bias_y),
      accel_bias_z_(accel_bias_z),
      accel_scale_x_(accel_scale_x),
      accel_scale_y_(accel_scale_y),
      accel_scale_z_(accel_scale_z)
{
    // Decorate the wrapped driver's name with a "cal:" prefix so the
    // adapter's identity is visible in audit + log lines. Fixed-cap
    // buffer; truncation is intentional (boot log lines stay fixed-len).
    const char* raw_name = raw_.name();
    if (raw_name == nullptr) raw_name = "?";
    std::snprintf(name_buf_, sizeof(name_buf_), "cal:%s", raw_name);
    name_buf_[sizeof(name_buf_) - 1] = '\0';
}

jihad::hal::HalStatus CalibratedImuAdapter::init()
{
    // Delegate to the raw driver — the adapter doesn't own driver init
    // (matches the HalImuSource lifetime contract: init is multi-ms,
    // belongs in boot, not the hot path).
    return raw_.init();
}

jihad::hal::ImuSample CalibratedImuAdapter::read()
{
    jihad::hal::ImuSample sample = raw_.read();

    // J-CRT Phase 1 invariant — on a raw read whose status is not OK,
    // pass the sample VERBATIM (no correction). Applying bias/scale to
    // invalid data would manufacture credible-looking garbage that the
    // voter might misinterpret as a healthy outlier. The downstream
    // HalImuSource + voter already handle non-OK status by excluding
    // the channel; this preserves that semantic.
    if (sample.status != jihad::hal::HalStatus::OK) {
        return sample;
    }

    // Sign convention (locked by calibration_loader.hpp:69-83):
    //   gyro:  corrected = raw - bias
    //   accel: corrected = (raw - bias) * scale
    // The arrays are std::array<double,3>; promote floats to doubles
    // before the subtract to keep the bias resolution (Rule #20 —
    // float→double promotion is exact, no precision loss).
    sample.gyro_rad_s[0]  -= static_cast<double>(gyro_bias_x_);
    sample.gyro_rad_s[1]  -= static_cast<double>(gyro_bias_y_);
    sample.gyro_rad_s[2]  -= static_cast<double>(gyro_bias_z_);

    sample.accel_m_s2[0]  = (sample.accel_m_s2[0] - static_cast<double>(accel_bias_x_))
                            * static_cast<double>(accel_scale_x_);
    sample.accel_m_s2[1]  = (sample.accel_m_s2[1] - static_cast<double>(accel_bias_y_))
                            * static_cast<double>(accel_scale_y_);
    sample.accel_m_s2[2]  = (sample.accel_m_s2[2] - static_cast<double>(accel_bias_z_))
                            * static_cast<double>(accel_scale_z_);

    return sample;
}

double CalibratedImuAdapter::nominal_rate_hz() const
{
    return raw_.nominal_rate_hz();
}

const char* CalibratedImuAdapter::name() const
{
    return name_buf_;
}

CalibratedImuAdapter apply_calibration_to_imu(
    jihad::hal::IIMU& raw,
    const CalibrationRecord& record) noexcept
{
    return CalibratedImuAdapter{
        raw,
        record.gyro_bias_x,  record.gyro_bias_y,  record.gyro_bias_z,
        record.accel_bias_x, record.accel_bias_y, record.accel_bias_z,
        record.accel_scale_x, record.accel_scale_y, record.accel_scale_z,
    };
}

}  // namespace jihad::runtime
