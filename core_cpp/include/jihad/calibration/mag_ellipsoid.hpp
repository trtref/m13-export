// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/calibration/mag_ellipsoid.hpp — Magnetometer hard/soft-iron calibration.
//
// Body-mounted magnetometers see the Earth's field plus:
//   * Hard-iron offset b  (constant, from permanent magnetization nearby)
//   * Soft-iron distortion A (3×3, from ferromagnetic materials near sensor)
//
// Without correction, raw readings trace an offset, rotated ellipsoid in 3D
// when the vehicle is rotated through 4π steradians. Calibrated readings
// trace a sphere of radius |B_earth|.
//
// Model:
//     m_true = A · (m_meas - b)
//
// Solve via algebraic ellipsoid fit (Li-Griffiths 2004):
//   The general ellipsoid:
//     X^T·Q·X + l^T·X + c = 0      with Q symmetric 3×3
//   has 9 unknowns (Q upper-triangle 6 + l 3 + c, then normalize trace(Q)=1).
//   Stack measurements into a Nx9 matrix, solve generalized eigenvalue
//   problem to enforce ellipsoid (positive-definite Q) constraint.
//
// Output is the minimum-residual fit; caller is expected to sweep through
// many orientations (≥ 100 samples spanning at least ±90° on each axis)
// for a well-conditioned result.

#pragma once

#include "jihad/common/types.hpp"

#include <vector>

namespace jihad::calibration {

// Calibration result.
//
// Units convention: hard_iron_bias + field_magnitude carry whatever units
// the caller supplied (mGauss, nT, normalised). The fit is unit-agnostic;
// the calibration result inherits the caller's unit choice. Apply()
// preserves units — output unit equals input unit.
struct MagCalibration {
    Vector3 hard_iron_bias{Vector3::Zero()};       // caller's units (mGauss / nT / normalised)
    Matrix3 soft_iron_inv{Matrix3::Identity()};    // A — multiplies (m_meas - b)
    Scalar  field_magnitude = 0.0;                 // |B_earth|, fitted radius (caller's units)
    Scalar  residual_rms = 0.0;                    // sphere-fit RMS error (caller's units)
    int     samples_used = 0;
    bool    well_conditioned = false;              // false if fit was rank-deficient

    // Apply hard+soft iron correction.
    //
    // Rule #12 placement note: this is a measurement transformation
    // pipeline, NOT a validator boundary. Mirrors AccelCalibration::apply
    // — the documented contract is to propagate NaN/Inf forward so the
    // downstream attitude/INS estimator gate can reject the measurement
    // with full diagnostic context. Trapping here would mask the root-
    // cause sensor fault. soft_iron_inv + hard_iron_bias are themselves
    // pre-validated (mag-aided EKF ctors check `.allFinite()` at install
    // time), so the only path to non-finite output is non-finite input —
    // which the EKF measurement gate intentionally catches.
    Vector3 apply(const Vector3& m_meas) const {
        return soft_iron_inv * (m_meas - hard_iron_bias);
    }
};

// ---------------------------------------------------------------------------
// Sphere-only fit (hard-iron only, ignores soft-iron — simpler, faster,
// good when soft-iron distortion is small ~ <5%).
// Solves for (b, R) minimizing  Σ ‖m_i - b‖² - R²  via algebraic linear
// least squares (Bourke 1992 method).
//
// N ≥ 4 required.
// ---------------------------------------------------------------------------
MagCalibration fit_sphere(const std::vector<Vector3>& samples);

// ---------------------------------------------------------------------------
// Full ellipsoid fit (hard + soft iron).
// ---------------------------------------------------------------------------
// Requires N ≥ 10 well-distributed samples; the algorithm constructs the
// 9-D design matrix and solves the linear system via SVD (Eigen JacobiSVD).
//
// Algorithm (Li & Griffiths, 2004 — simplified):
//   1) Form normalized parameter vector p = (a,b,c,d,e,f,g,h,i) for
//      the quadric a·x² + b·y² + c·z² + 2d·xy + 2e·xz + 2f·yz + 2g·x + 2h·y + 2i·z = 1.
//   2) Solve in least-squares sense.
//   3) Decompose into Q (3×3 sym), l (3), const.
//   4) Center: b_est = -0.5 · Q⁻¹ · l
//   5) Q' = Q / (- (l^T · b_est + const))
//   6) Eigen-decompose Q' = V·Λ·Vᵀ  →  A = V · Λ^(1/2) · Vᵀ
//      then soft_iron_inv = A^(-1) (so that A·m_true reaches sphere of unit radius);
//      we scale to recover |B_earth|.
//
// Returns well_conditioned=false if the design matrix is rank-deficient
// (e.g. samples confined to a plane) — caller falls back to fit_sphere().
MagCalibration fit_ellipsoid(const std::vector<Vector3>& samples);

}  // namespace jihad::calibration
