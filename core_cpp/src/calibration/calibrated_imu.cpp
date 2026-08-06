// SPDX-License-Identifier: Apache-2.0
// jihad/calibration/calibrated_imu.cpp — CalibratedImu IIMU adapter.
//
// CATEGORY: flight_essential
// @req SR-CAL-IMU-WIRE-001
//
// Inline assertion density (Holzmann Rule 5 / AGENTS.md Rule #12):
//   * ctor()    : pre-condition — the supplied calibration (accel M + bias,
//                 gyro per-axis T-comp coefficients, and the G-sensitivity
//                 matrix) must be finite. A corrupt calibration upload is
//                 rejected here, once, before it can poison every read().
//                 (A *singular* M is deliberately NOT rejected — M·(a-b)
//                 stays finite; only NaN/Inf coefficients are caught.)
//   * init()    : post-condition — an inner sensor that reports OK must
//                 expose a positive nominal sample rate. A 0 Hz "OK"
//                 sensor is an anomalous state the scheduler cannot use.
//   * read()    : post-condition — the returned ImuSample carries the
//                 inner sample's timestamp_us + sample_count + status
//                 byte-identical. Calibration must never invent or drop a
//                 sample; it only transforms the accel + gyro values.
//
// IEEE 754 audit (Rule #12):
//   * NaN/Inf in inner sample propagates forward — downstream EKF must
//     gate via R-floor + LDLT + isfinite (which it does — see
//     ekf15.cpp:22-31 header).
//   * No division here. Calibration M is a *multiplicative* matrix that
//     was already inverted at fit time.
//   * Temperature polynomial is bounded (degree-2). At T=±100 °C the
//     evaluation cannot overflow double precision.

#include "jihad/calibration/calibrated_imu.hpp"

#include "jihad/common/assert.hpp"

#include <cmath>

namespace jihad::calibration {

namespace {

// degrees-to-radians factor for the BMI088 datasheet typical (in °/s/g)
// → SI (rad/s per m/s²).
//   1 deg/s = π/180 rad/s   (≈ 0.0174533)
//   1 g     = 9.80665 m/s²
// → conversion factor = (π/180) / 9.80665  ≈ 1.78e-3 (per °/s/g unit)
constexpr double kDegPerSPerG_To_RadPerSPerMps2 =
    0.017453292519943295 / 9.80665;

}  // namespace

// ---------------------------------------------------------------------------
// GSensitivityMatrix::typical_bmi088
// ---------------------------------------------------------------------------
GSensitivityMatrix GSensitivityMatrix::typical_bmi088() {
    // BMI088 datasheet rev. 1.6 §1.4 Sensitivity to mechanical
    // acceleration: ±0.1 °/s/g typical, per axis, no cross-coupling
    // characterised. We populate the diagonal only — cross-coupling
    // remains 0 until centrifuge-fit data is available (J-R7.20.2).
    GSensitivityMatrix g;
    const double k = 0.1 * kDegPerSPerG_To_RadPerSPerMps2;   // rad/s per m/s²
    g.G(0, 0) = k;
    g.G(1, 1) = k;
    g.G(2, 2) = k;
    return g;
}

// ---------------------------------------------------------------------------
// CalibratedImu
// ---------------------------------------------------------------------------
CalibratedImu::CalibratedImu(hal::IIMU& inner,
                             AccelCalibration accel_cal,
                             GyroBiasModel    gyro_cal,
                             GSensitivityMatrix g_sens)
    : inner_(inner),
      accel_cal_(accel_cal),
      gyro_cal_(gyro_cal),
      g_sens_(g_sens) {
    // Pre-condition (Holzmann Rule 5 / Rule #12): reject a calibration
    // whose coefficients are NaN/Inf at construction — the alternative is
    // silently poisoning every downstream read(). A *singular* (e.g. zero)
    // M is allowed: M·(a-b) cannot become NaN/Inf from a finite M.
    JIHAD_ASSERT(accel_cal_.M.allFinite());
    JIHAD_ASSERT(accel_cal_.bias.allFinite());
    JIHAD_ASSERT(g_sens_.G.allFinite());
    const bool gyro_coeffs_finite =
        std::isfinite(gyro_cal_.x.c0) && std::isfinite(gyro_cal_.x.c1) &&
        std::isfinite(gyro_cal_.x.c2) && std::isfinite(gyro_cal_.y.c0) &&
        std::isfinite(gyro_cal_.y.c1) && std::isfinite(gyro_cal_.y.c2) &&
        std::isfinite(gyro_cal_.z.c0) && std::isfinite(gyro_cal_.z.c1) &&
        std::isfinite(gyro_cal_.z.c2);
    JIHAD_ASSERT(gyro_coeffs_finite);
}

hal::HalStatus CalibratedImu::init() {
    // Decorator: defer initialisation to the inner sensor. The
    // calibration objects are POD-style structs and need no init.
    const hal::HalStatus status = inner_.init();
    // Post-condition (Holzmann Rule 5 / Rule #12): a sensor that reports
    // OK must expose a positive nominal sample rate — a 0 Hz "OK" sensor
    // is an anomalous state the scheduler/FDIR cannot use. Non-OK statuses
    // make no rate promise, so they pass the guard.
    JIHAD_ASSERT(status != hal::HalStatus::OK || inner_.nominal_rate_hz() > 0.0);
    return status;
}

double CalibratedImu::nominal_rate_hz() const {
    return inner_.nominal_rate_hz();
}

hal::ImuSample CalibratedImu::read() {
    hal::ImuSample raw = inner_.read();

    // Short-circuit on failure / non-OK status: pass the sample through
    // unchanged so the EKF sees the same status word it would have seen
    // without the decorator. NaN/Inf are NOT filtered out here — that
    // is the EKF's gate.
    if (raw.status != hal::HalStatus::OK) {
        return raw;
    }

    // Convert std::array<double,3> ↔ Eigen::Vector3 (Scalar = double on
    // host, no narrowing).
    const Vector3 a_in(raw.accel_m_s2[0], raw.accel_m_s2[1], raw.accel_m_s2[2]);
    const Vector3 g_in(raw.gyro_rad_s[0], raw.gyro_rad_s[1], raw.gyro_rad_s[2]);

    // 1. Accel: M · (a - b)
    const Vector3 a_cal = accel_cal_.apply(a_in);

    // 2. Gyro bias from temperature polynomial (per-axis quadratic)
    const Vector3 bias_g = gyro_cal_.evaluate(raw.temperature_c);

    // 3. Gyro: raw - bias(T) - G · a_calibrated
    //    G defaults to zero matrix — when caller wants no g-sens
    //    compensation, the third term vanishes deterministically.
    const Vector3 g_cal = g_in - bias_g - g_sens_.G * a_cal;

    hal::ImuSample out      = raw;   // copy timestamp_us, sample_count, status, temp_c
    out.accel_m_s2 = {a_cal(0), a_cal(1), a_cal(2)};
    out.gyro_rad_s = {g_cal(0), g_cal(1), g_cal(2)};
    // temperature_c carried through unchanged (not a compensated value).

    // Post-condition (Holzmann Rule 5 / Rule #12): calibration is a pure
    // per-sample transform of accel + gyro. It must NEVER invent or drop a
    // sample — the timestamp, monotonic counter, and status word are
    // carried through byte-identical. (These hold even on the NaN/Inf path:
    // metadata are integer/enum fields untouched by the float transform.)
    JIHAD_ASSERT(out.timestamp_us == raw.timestamp_us);
    JIHAD_ASSERT(out.sample_count == raw.sample_count);
    JIHAD_ASSERT(out.status == raw.status);
    return out;
}

}  // namespace jihad::calibration
