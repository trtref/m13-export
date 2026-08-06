// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/calibration/accel_sixpos.hpp — Accelerometer 6-position calibration.
//
// Standard "tumble" calibration: place vehicle in 6 orthogonal orientations
// such that each axis aligns with gravity ±1g. From the 6 mean readings,
// solve for the bias vector b and the 3×3 scale-misalignment matrix M
// such that:
//
//     a_true = M · (a_meas - b)
//
// Reference truth in each pose i is g_pose_i = R_i · [0, 0, +g]_NED in body
// frame (where R_i is the known orientation of pose i, scalar-first quat
// or rotation matrix).
//
// Closed-form fit:
//   * Stack 6 rows (one per pose):  M·(a_meas - b) = g_pose
//   * Re-parameterize: a_meas = M⁻¹·g_pose + b   (linear in M⁻¹ and b)
//   * Solve via least-squares over 6 poses (over-determined for 12 unknowns
//     when each pose contributes 3 equations → 18 equations / 12 unknowns).

#pragma once

#include "jihad/common/types.hpp"

#include <array>
#include <stdexcept>
#include <vector>

namespace jihad::calibration {

// Result of the 6-position fit.
struct AccelCalibration {
    Vector3 bias{Vector3::Zero()};                 // m/s² — additive offset
    Matrix3 M{Matrix3::Identity()};                // scale + cross-axis misalignment
    Scalar residual_rms = 0.0;                     // m/s² — RMS after fit
    int poses_used = 0;

    // Apply the calibration to a raw measurement.
    //   a_true = M · (a_meas - bias)
    //
    // Rule #12 placement note: this is a measurement transformation
    // pipeline, NOT a validator boundary. The documented adapter contract
    // (calibrated_imu.cpp::read — IEEE 754 audit) deliberately lets a
    // NaN/Inf sensor sample propagate forward so the downstream EKF gate
    // (R-floor + LDLT + isfinite) can reject the measurement WITH
    // diagnostic context (which channel, which axis). Trapping at this
    // pre-condition would mask the root-cause sensor fault. Fail-loud
    // lives at the validator boundary — the EKF — not at the transform.
    //
    // The matrix-vector product `M · (NaN - bias)` is finite-preserving
    // (M is loaded by the caller and pre-validated by the CalibratedImu
    // ctor's `JIHAD_ASSERT(accel_cal_.M.allFinite())`), so the only path
    // to NaN/Inf output is NaN/Inf input — exactly what the contract
    // promises to propagate.
    Vector3 apply(const Vector3& a_meas) const {
        return M * (a_meas - bias);
    }
};

// One pose: vehicle orientation + averaged accel reading at that pose.
//   orientation_body_to_ned : rotation from body to NED at the time of soak
//   accel_meas              : mean of accel samples taken while still in pose (m/s²)
struct AccelPose {
    Matrix3 orientation_body_to_ned;
    Vector3 accel_meas;
};

// ---------------------------------------------------------------------------
// 6-position fit (closed form via Eigen pseudoinverse).
// ---------------------------------------------------------------------------
// Requires N ≥ 6 poses (typically the canonical six: ±X-up, ±Y-up, ±Z-up).
// For exactly 6 well-conditioned poses, the system is over-determined
// (18 eqs / 12 unknowns) and pseudo-inverse gives a numerically stable fit.
//
// `gravity_magnitude` is the local |g| (m/s²) — caller supplies for high
// fidelity (Somigliana). Default 9.80665 is the ISA standard.
//
// Throws std::invalid_argument if N < 6.
AccelCalibration fit_six_position(const std::vector<AccelPose>& poses,
                                  Scalar gravity_magnitude = 9.80665);

// ---------------------------------------------------------------------------
// Convenience: build the canonical 6 orientations (±X up, ±Y up, ±Z up)
// for a body-axis frame where +Z is "down". Returns 6 rotation matrices
// such that R_i · [0, 0, g]_NED = expected body accel for pose i.
// Use this when the wizard says "place rocket nose-up", etc.
// ---------------------------------------------------------------------------
std::array<Matrix3, 6> canonical_six_orientations();

}  // namespace jihad::calibration
