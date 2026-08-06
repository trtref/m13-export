// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/calibrated_imu_adapter.hpp
// @req SR-CAL-001 SR-HAL-001 SR-HW-IMU-VOTE-001 SR-DEP-001
//
// J-CRT Phase 1 — IMU calibration adapter (HAL → HAL, bias + scale).
//
// Closes HARDWARE_STAGE6_AUDIT §34 (HalImuSource::latest() raw
// passthrough — no bias correction). Today the EKF receives uncorrected
// samples regardless of what `CalibrationRecord` is loaded; this
// adapter is the runtime primitive that finally subtracts the bias.
//
// Wiring topology after this phase (Phase 2 plumbs it end-to-end):
//
//   ICM-42688P (hal::IIMU) ─┐
//                           ├─> CalibratedImuAdapter ──┐
//   ICM-45686  (hal::IIMU) ─┤   (bias+scale)           ├─> HalImuSource ─> voter
//                           │                          │
//   BMI088     (hal::IIMU) ─┘   per-driver instance    │
//                                                       │
//   CalibrationRecord ──> apply_calibration_to_imu() ──┘
//
// Sign convention — locked by the calibration_loader.hpp field
// docstrings:
//   gyro_rad_s_corrected[i]  = raw.gyro_rad_s[i]  - gyro_bias[i]
//   accel_m_s2_corrected[i]  = (raw.accel_m_s2[i] - accel_bias[i]) * accel_scale[i]
//
// Getting the sign wrong flips the EKF's drift direction (Rule #13 +
// Rule #20). The unit tests lock this — see test_calibrated_imu_adapter.cpp.
//
// Default-zero record (gyro_bias=0, accel_bias=0, accel_scale=1) is
// BIT-IDENTICAL to legacy raw passthrough (Rule #20 baseline). This
// invariant is asserted by `test_zero_record_is_bit_identical_passthrough`.

#pragma once

#include "hal/i_imu.hpp"

namespace jihad::runtime {

struct CalibrationRecord;  // forward — defined in calibration_loader.hpp

// ─────────────────────────────────────────────────────────────────────
// CalibratedImuAdapter — IIMU adapter that returns bias/scale-corrected
// samples from a wrapped raw IIMU driver.
//
// Lifetime contract:
//   * The wrapped raw `IIMU*` MUST outlive this adapter — the adapter
//     stores the pointer, never owns it.
//   * The adapter's coefficients are immutable after construction; to
//     change them, construct a new adapter (cheap — no allocation).
//   * Calling `init()` delegates to the raw driver — the adapter does
//     NOT own driver init. Allocation-free, non-blocking (matches the
//     IIMU hot-path contract per `hal/i_imu.hpp`).
//   * On a raw `read()` whose `status != OK`, the sample is returned
//     VERBATIM without correction — applying bias to invalid data
//     would manufacture credible-looking garbage; passing through the
//     bad status lets the voter exclude the channel cleanly.
// ─────────────────────────────────────────────────────────────────────
class CalibratedImuAdapter final : public jihad::hal::IIMU {
public:
    // Direct construction (bias/scale floats). The 7-arg ctor is the
    // primitive; `apply_calibration_to_imu` below is the convenience
    // factory that picks the fields out of a CalibrationRecord.
    CalibratedImuAdapter(jihad::hal::IIMU& raw,
                         float gyro_bias_x,  float gyro_bias_y,  float gyro_bias_z,
                         float accel_bias_x, float accel_bias_y, float accel_bias_z,
                         float accel_scale_x = 1.0f,
                         float accel_scale_y = 1.0f,
                         float accel_scale_z = 1.0f) noexcept;

    // IIMU contract — every method delegates appropriately to the
    // wrapped raw driver; `read()` post-processes via subtract+scale.
    jihad::hal::HalStatus  init()                  override;
    jihad::hal::ImuSample  read()                  override;
    double                 nominal_rate_hz() const override;
    const char*            name()            const override;

    // Read-back accessors for tests / diagnostics. Not on the hot path.
    float gyro_bias_x()  const noexcept { return gyro_bias_x_; }
    float gyro_bias_y()  const noexcept { return gyro_bias_y_; }
    float gyro_bias_z()  const noexcept { return gyro_bias_z_; }
    float accel_bias_x() const noexcept { return accel_bias_x_; }
    float accel_bias_y() const noexcept { return accel_bias_y_; }
    float accel_bias_z() const noexcept { return accel_bias_z_; }
    float accel_scale_x() const noexcept { return accel_scale_x_; }
    float accel_scale_y() const noexcept { return accel_scale_y_; }
    float accel_scale_z() const noexcept { return accel_scale_z_; }

private:
    jihad::hal::IIMU& raw_;
    float gyro_bias_x_;
    float gyro_bias_y_;
    float gyro_bias_z_;
    float accel_bias_x_;
    float accel_bias_y_;
    float accel_bias_z_;
    float accel_scale_x_;
    float accel_scale_y_;
    float accel_scale_z_;

    // The decorated name buffer ("cal:<raw_name>") so audit/log lines
    // make the calibration wrapping visible. Fixed-cap, no allocation.
    static constexpr int kNameCap = 32;
    char name_buf_[kNameCap];
};

// ─────────────────────────────────────────────────────────────────────
// apply_calibration_to_imu — factory that builds a CalibratedImuAdapter
// from a CalibrationRecord, picking the IMU coefficients (gyro_bias_*,
// accel_bias_*, accel_scale_*) out of the record's IMU section.
//
// Pure function; allocation-free. The returned adapter MUST be stored
// somewhere that outlives all `read()` calls against it (the caller —
// typically board_init — owns the storage; Phase 2 wires it into
// HalImuSource).
//
// A default-constructed CalibrationRecord (all zeros / scale=1.0) maps
// to a Rule #20 bit-identical passthrough adapter — locked by the
// `apply_calibration_to_imu_with_zero_record_is_passthrough` test.
// ─────────────────────────────────────────────────────────────────────
CalibratedImuAdapter apply_calibration_to_imu(
    jihad::hal::IIMU& raw,
    const CalibrationRecord& record) noexcept;

}  // namespace jihad::runtime
