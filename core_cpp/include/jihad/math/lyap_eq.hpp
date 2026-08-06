// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/math/lyap_eq.hpp — Continuous-time symmetric matrix-equation
//                         solver (the "Lyapunov" equation in standard
//                         control-theory texts; renamed locally to
//                         avoid colliding with a removed guidance
//                         vaporware token of the same name).
//
// Solves
//
//     A · X + X · Aᵀ + Q = 0
//
// for symmetric `X`, given square stable `A` and symmetric `Q`.  Used by
// the balanced-truncation model reduction (Stevens.G10).
//
// Algorithm (Kronecker product, suitable for n ≤ ~30)
// ---------------------------------------------------
// vec the equation:
//
//     vec(A·X) + vec(X·Aᵀ) = −vec(Q)
//   ⇒ (I_n ⊗ A) · vec(X) + (A ⊗ I_n) · vec(X) = −vec(Q)
//   ⇒ M · vec(X) = −vec(Q),  M ≜ I_n ⊗ A + A ⊗ I_n
//
// `M` is non-singular iff no two eigenvalues of `A` sum to zero — which
// is automatic for stable `A` (all `Re λ < 0`).  We solve the linear
// system via partial-pivot LU and reshape the result back into an
// (n × n) matrix.  Symmetry is enforced by the `½(X + Xᵀ)` projection
// at the end (numerical hygiene).
//
// Why not Bartels-Stewart?
//   * Bartels-Stewart is O(n³) but requires a Schur form whose Eigen
//     implementation needs care for repeated eigenvalues.  For the
//     n ≤ ~20 aero models that drive `balanced_truncate`, the Kronecker
//     route is O(n⁶) ≈ 64 M ops at n = 20 — tens of milliseconds, fine
//     for design-time tooling.
//   * If/when JIHAD ships a Hessenberg-Schur Lyapunov solver, this
//     header keeps the same signature so callers won't break.
//
// @req SR-MAT-LYAP-001, SR-MAT-LYAP-002

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <stdexcept>

namespace jihad::math {

class LyapunovError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// solve_continuous_lyapunov — returns symmetric `X` satisfying
//   A·X + X·Aᵀ + Q = 0.
//
// Throws `LyapunovError` if:
//   * A non-square or dimension mismatch with Q,
//   * A not stable (any eigenvalue with Re ≥ −stability_tol),
//   * the Kronecker linear system is numerically singular.
// ---------------------------------------------------------------------------
Eigen::MatrixXd solve_continuous_lyapunov(
    const Eigen::MatrixXd& A, const Eigen::MatrixXd& Q,
    Scalar stability_tol = 1e-9);

}  // namespace jihad::math
