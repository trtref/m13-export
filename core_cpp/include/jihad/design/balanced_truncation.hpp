// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/balanced_truncation.hpp — Moore (1981) balanced model
// reduction with Hankel-singular-value truncation (Stevens.G10 hint).
//
// Motivation
// ----------
// Tactical-rocket aero models routinely carry n ≈ 12 states (rigid 6-DOF
// + actuator dynamics + flexible modes).  An onboard MPC at 100 Hz on a
// Cortex-M7 cannot afford an n = 12 QP; it needs n_r ≈ 4-6.  Balanced
// truncation answers the question:
//
//     "Which state directions are most controllable AND most observable
//      in the input/output sense, and what's the worst-case H∞ error if
//      I drop the rest?"
//
// Algorithm (Moore 1981 + Laub-Heath-Page-Ward 1987)
// --------------------------------------------------
//   1. Solve continuous Lyapunov for the gramians:
//        A · P_c + P_c · Aᵀ + B · Bᵀ = 0     (controllability)
//        Aᵀ · P_o + P_o · A + Cᵀ · C = 0     (observability)
//      Both `P_c, P_o` must be positive definite — assumes (A, B, C)
//      is a minimal realization.
//   2. Square-root factors P_c = L_c · L_cᵀ,  P_o = L_o · L_oᵀ.
//      Computed via symmetric eigendecomposition (L = V · √max(d,0)),
//      NOT Cholesky: a gramian that is theoretically PSD often carries
//      tiny negative eigenvalues (~1e-15 round-off) that make a strict
//      LLT throw.  The factors satisfy L · Lᵀ = P but are NOT lower
//      triangular — step 3 only needs `P = L · Lᵀ`, so triangularity is
//      irrelevant.
//   3. SVD: L_oᵀ · L_c = U · Σ · Vᵀ.
//      The diagonal of Σ holds the **Hankel singular values** σ₁ ≥ … ≥ σₙ
//      — invariant of the system, independent of state realization.
//   4. Balancing transformation:
//        T     = L_c · V · Σ^(-½)
//        T_inv = Σ^(-½) · Uᵀ · L_oᵀ
//      In balanced coordinates, both gramians equal `diag(σ_i)`.
//   5. Truncate to order r:  keep first r columns of T, first r rows of T_inv.
//        A_r = T_inv[:r, :] · A · T[:, :r]
//        B_r = T_inv[:r, :] · B
//        C_r = C · T[:, :r]
//   6. Glover (1984) error bound:
//        ‖G(s) − G_r(s)‖_∞  ≤  2 · Σ_{i>r} σᵢ
//      This bound is *exact* — a priori.  It tells the designer how much
//      H∞ error is sacrificed for each dropped state.
//
// API conventions
// ---------------
// Matches `eigenstructure_assignment.hpp`: real-valued double matrices,
// throws on dimension/stability/numerical failure, never returns garbage.
//
// @req SR-DSN-BAL-001, SR-DSN-BAL-002, SR-DSN-BAL-003, SR-DSN-BAL-004

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <stdexcept>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Reduced-order model + diagnostics.
// ---------------------------------------------------------------------------
struct ModelReductionResult {
    Eigen::MatrixXd A_r;   //  (r × r)
    Eigen::MatrixXd B_r;   //  (r × m)
    Eigen::MatrixXd C_r;   //  (p × r)

    // Hankel singular values of the *original* (n-state) system, sorted
    // descending.  σ_i ≥ 0 always; σ_i = 0 indicates a non-minimal
    // realisation and disqualifies the algorithm — the caller is
    // expected to extract a minimal realization first.
    std::vector<Scalar> hankel_singular_values;

    // Glover (1984) a-priori H∞ error bound:
    //     ‖G(s) − G_r(s)‖_∞ ≤ 2 · Σ_{i>r} σᵢ
    Scalar approximation_error_h_inf = 0;

    // Order actually used (=r=target_order if achievable).
    int reduced_order = 0;
};

class BalancedTruncationError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// balanced_truncate
//
// Inputs:
//   A : (n × n) state matrix; must be Hurwitz-stable
//                (every eigenvalue has Re < -stability_tol).
//   B : (n × m) input matrix.
//   C : (p × n) output matrix.
//   target_order : requested reduced order r ∈ [1, n].
//
// Throws BalancedTruncationError on:
//   * Dimension mismatch.
//   * Unstable A (Lyapunov has no positive-definite solution).
//   * Non-minimal realization (gramians lose rank → σ_i = 0 below
//     `min_hankel_sv`).
//   * `target_order < 1` or `> n`.
// ---------------------------------------------------------------------------
struct BalancedTruncationOptions {
    Scalar stability_tol = 1e-9;
    Scalar min_hankel_sv = 1e-12;  // throw if σ_n < this (non-minimal)
};

[[nodiscard]] ModelReductionResult balanced_truncate(
    const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
    const Eigen::MatrixXd& C, int target_order,
    BalancedTruncationOptions options = {});

}  // namespace jihad::design
