// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/calibration/calibrated_imu.hpp — Calibration-applying IIMU adapter.
//
// @req SR-CAL-IMU-WIRE-001 (J-R7.20.1 — closes orphan-backend gap: the
//                            AccelCalibration / GyroBiasModel math layer
//                            existed since R1 but was never applied to a
//                            live IIMU stream — every consumer (EKF15,
//                            EKF22, UKF15, CKF15, IMM, MHE) saw raw
//                            samples). Rule #10 violation closure.
//
// What this fixes
// ───────────────
// Before: `Bmi088Driver::read()` → `EKF15::predict()` (raw counts → m/s²
// passed through unchanged. `accel_sixpos`, `gyro_bias` produced
// AccelCalibration / GyroBiasModel objects that NO consumer applied.)
//
// After:  `Bmi088Driver` (or any IIMU) wrapped in `CalibratedImu` →
//         `EKF15::predict()` reads calibration-corrected samples.
//
// Decorator pattern (Rule #23 — extensibility): wraps any IIMU. The
// inner pointer/reference is non-owning — caller owns the lifetime of
// both the raw IIMU and the calibration models.
//
// What it does per sample
// ───────────────────────
// Given a raw sample `s` from the inner IIMU:
//
//   1.  bias_g(T)   = gyro_cal_.evaluate(s.temperature_c)     // 3-vec
//   2.  a_corrected = accel_cal_.apply(s.accel_m_s2)           // M·(a-b)
//   3.  g_corrected = s.gyro_rad_s - bias_g(T) - G_·a_corrected
//
// G-sensitivity matrix `G_` is OPTIONAL (default = zero matrix). When
// zero, the third term vanishes — equivalent to the no-g-sens case.
// The matrix is loaded by the caller from datasheet typicals (J-R7.20.2
// will add a centrifuge-test fit; for now this is a forward-compatible
// stub).
//
// Real-time properties (Rule #26)
// ───────────────────────────────
//   * Zero allocation per read() — all temporaries are Eigen fixed-size.
//   * No virtual call beyond the single inner IIMU dispatch.
//   * Bounded WCET: one 3×3 matrix-vector multiply + two subtractions
//     + one polynomial evaluation. ≤ 30 FLOPS on every supported target.
//
// Determinism (Rule #20)
// ──────────────────────
//   * No RNG. The adapter is a pure function of (inner read, calibration
//     state). Calling `read()` twice with the same inner sample produces
//     bit-identical output.
//
// Adversarial input handling (Rule #12)
// ────────────────────────────────────
//   * If the inner sample carries NaN/Inf, the adapter propagates the
//     NaN forward (downstream EKF will reject via R-floor + LDLT gate).
//     We do NOT swallow NaN here — that would mask a sensor fault.
//   * If the calibration matrix M_accel is singular, accel_cal_.apply()
//     still returns finite values (`M · (a-b)` cannot become singular —
//     only `M⁻¹` would). The caller is responsible for ensuring the
//     calibration fit was well-conditioned.

#pragma once

#include "jihad/calibration/accel_sixpos.hpp"
#include "jihad/calibration/gyro_bias.hpp"
#include "jihad/common/types.hpp"
#include "hal/i_imu.hpp"

namespace jihad::calibration {

// ---------------------------------------------------------------------------
// G-sensitivity matrix
// ---------------------------------------------------------------------------
// Models the gyro's spurious response to specific force (acceleration).
// Units: (rad/s) per (m/s²). For a typical MEMS like BMI088: 0.1 °/s/g
// ≈ 1.78e-4 rad/s per m/s², i.e. G_matrix diagonal ≈ 1.78e-4.
//
// The full 3×3 form captures cross-axis effects (e.g. accel on body-X
// disturbing gyro reading on body-Y). The default identity-scaled value
// in the typical_bmi088() helper is a conservative diagonal — replace
// with centrifuge-fit data when available.
struct GSensitivityMatrix {
    Matrix3 G{Matrix3::Zero()};   // gyro_error = G · accel_body

    // Sentinel for "no g-sens compensation needed" (default).
    static GSensitivityMatrix none() { return {}; }

    // Conservative diagonal stub matching BMI088 datasheet typical
    // (0.1 °/s/g per axis, no cross-coupling).
    //
    // Reference: Bosch BMI088 datasheet rev. 1.6, §1.4 "Sensitivity to
    // mechanical acceleration: ±0.1 °/s/g (typical)".
    static GSensitivityMatrix typical_bmi088();
};

// ---------------------------------------------------------------------------
// CalibratedImu — decorator that applies calibration to an inner IIMU.
// ---------------------------------------------------------------------------
class CalibratedImu : public hal::IIMU {
public:
    // Non-owning: caller keeps `inner` alive for the lifetime of the
    // CalibratedImu instance. Calibration objects are copied in.
    CalibratedImu(hal::IIMU& inner,
                  AccelCalibration accel_cal,
                  GyroBiasModel    gyro_cal,
                  GSensitivityMatrix g_sens = GSensitivityMatrix::none());

    ~CalibratedImu() override = default;

    // IIMU API ─ delegates init() to inner.
    hal::HalStatus init() override;
    hal::ImuSample read() override;
    double         nominal_rate_hz() const override;
    const char*    name() const override { return "calibrated-imu"; }

    // Introspection (for tests + telemetry).
    const AccelCalibration&   accel_calibration() const noexcept { return accel_cal_; }
    const GyroBiasModel&      gyro_calibration()  const noexcept { return gyro_cal_; }
    const GSensitivityMatrix& g_sensitivity()     const noexcept { return g_sens_;   }

    // Identity-calibration helper for tests + bring-up scenarios where
    // the caller wants the adapter inserted but with no corrections
    // applied (M=I, bias=0, G=0). Useful for parity tests that prove
    // the wrapper is transparent under the no-op calibration.
    static AccelCalibration identity_accel() { return {}; }
    static GyroBiasModel    identity_gyro()  { return {}; }

private:
    hal::IIMU&         inner_;
    AccelCalibration   accel_cal_;
    GyroBiasModel      gyro_cal_;
    GSensitivityMatrix g_sens_;
};

}  // namespace jihad::calibration
