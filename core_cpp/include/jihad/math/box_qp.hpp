// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/math/box_qp.hpp — Box-constrained Quadratic Program (QP) solver.
//
// Problem statement
// -----------------
//
//     minimise   ½ xᵀ P x + qᵀ x
//     subject to lb ≤ x ≤ ub                                   (1)
//
// where P ⪰ 0 (symmetric positive semidefinite) and lb, ub ∈ ℝⁿ are
// finite per-component bounds.  The active set may be empty (purely
// unconstrained) or saturate every component.
//
// Why a custom solver?
// --------------------
// Linear MPC for tactical-rocket inner-loop autopilots needs (a) the
// determinism of pure C++17, (b) the same numeric semantics on host,
// WASM, and arm-none-eabi cross-compiles, and (c) zero external
// dependencies that would force ugly FetchContent gymnastics inside
// `core_cpp/CMakeLists.txt`.  An external library such as OSQP has
// excellent algorithms but introduces a build-system dependency we
// don't want to take inside `jihad_core` at this point.  The
// algorithm here is the same operator-splitting approach (ADMM)
// pioneered by Boyd 2011 and implemented in OSQP, but specialised
// to the box-only constraint geometry — which is the exact case the
// MPC condensed formulation produces (input-saturation only).
//
// Algorithm (per-iteration)
// -------------------------
//
//     factor   M = P + ρ I  once   (ρ > 0 fixed)
//     iterate  x_{k+1} = M⁻¹ (ρ z_k − ρ y_k − q)        (linear solve)
//              z_{k+1} = clip(x_{k+1} + y_k, lb, ub)     (projection)
//              y_{k+1} = y_k + x_{k+1} − z_{k+1}         (dual update)
//
// We declare convergence when both
//
//     ‖x_{k+1} − z_{k+1}‖_∞     < eps_pri          (primal residual)
//     ρ ‖z_{k+1} − z_k‖_∞       < eps_dual         (dual residual)
//
// and on max_iters we return the latest iterate flagged ``converged
// = false`` so the caller can fall back to a previous feasible
// solution rather than abort the control tick.  Stopping silently is
// the right behaviour for a real-time autopilot — every clock cycle
// must produce a command — but the test suite still asserts
// convergence on the canonical problems.
//
// Determinism
// -----------
// Eigen ``LDLT`` is used for the factorisation, which is bitwise
// reproducible across glibc / musl / Emscripten / arm-none-eabi when
// ``-ffp-contract=off`` is set globally (see Rule #4: bit-exact
// parity).  No transcendental functions appear in the iteration.
//
// @req SR-MAT-QP-001, SR-MAT-QP-002, SR-MAT-QP-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>
#include <stdexcept>
#include <string>

namespace jihad::math {

// ---------------------------------------------------------------------------
// Configuration knobs.
// ---------------------------------------------------------------------------
struct BoxQpOptions {
    // ADMM penalty parameter.  Larger ρ → faster primal convergence
    // but slower dual convergence; the canonical 1.0 is a good
    // compromise for the n ≤ 64 problems we hit.
    Scalar rho = Scalar{1.0};
    // Tolerance on the primal residual (∞-norm of x − z).
    Scalar eps_pri = Scalar{1.0e-6};
    // Tolerance on the dual residual (∞-norm of ρ·(z − z_prev)).
    Scalar eps_dual = Scalar{1.0e-6};
    // Maximum ADMM iterations before declaring non-convergence.
    int max_iters = 200;
    // Floor for ‖P‖ — used to detect a numerically zero Hessian and
    // route the problem to the fast unconstrained branch.
    Scalar tiny_p_norm = Scalar{1.0e-14};
};

// ---------------------------------------------------------------------------
// Solution struct.
// ---------------------------------------------------------------------------
struct BoxQpResult {
    Eigen::VectorXd x;          // primal iterate at termination
    Eigen::VectorXd z;          // projected primal (= clip(x, lb, ub))
    Eigen::VectorXd y;          // dual iterate (scaled by ρ)
    int iterations = 0;
    bool converged = false;
    Scalar primal_residual = Scalar{0};
    Scalar dual_residual = Scalar{0};
};

// ---------------------------------------------------------------------------
// Exceptions.  Distinct types let the caller (LinearMpcController)
// map "your problem is malformed" vs "the iteration ran out" to
// different audit codes.
// ---------------------------------------------------------------------------
class BoxQpInputError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// Solve the box-constrained QP (1).
//
// Inputs:
//   P     — n×n symmetric PSD Hessian
//   q     — n-vector linear term
//   lb    — n-vector (use −∞ via large negative if a side is unbounded)
//   ub    — n-vector  (use +∞ via large positive if a side is unbounded)
//   x_warm — optional n-vector warm-start; pass empty for cold start
//   opts  — solver knobs
//
// Throws BoxQpInputError on dimension mismatch, asymmetric P, or
// inconsistent bounds (lb > ub anywhere).
//
// On success returns ``converged = true`` together with the primal
// solution ``z``.  On non-convergence the result still contains the
// best iterate so far and ``converged = false``; the caller is
// expected to treat the residual as a warning, not a hard fault.
//
// @req SR-MAT-QP-001, SR-MAT-QP-002, SR-MAT-QP-003
// ---------------------------------------------------------------------------
[[nodiscard]] BoxQpResult solve_box_qp(const Eigen::MatrixXd& P,
                          const Eigen::VectorXd& q,
                          const Eigen::VectorXd& lb,
                          const Eigen::VectorXd& ub,
                          const Eigen::VectorXd& x_warm,
                          const BoxQpOptions& opts = {});

// Convenience: cold-start overload.
[[nodiscard]] inline BoxQpResult solve_box_qp(const Eigen::MatrixXd& P,
                                  const Eigen::VectorXd& q,
                                  const Eigen::VectorXd& lb,
                                  const Eigen::VectorXd& ub,
                                  const BoxQpOptions& opts = {}) {
    return solve_box_qp(P, q, lb, ub, Eigen::VectorXd(), opts);
}

}  // namespace jihad::math
