/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/math/dare.hpp — Discrete Algebraic Riccati Equation solver.
//
// The DARE for an infinite-horizon LQR with discrete-time dynamics
//
//     x_{k+1} = A x_k + B u_k
//
// minimising the cost
//
//     J = Σ (x_k^T Q x_k + u_k^T R u_k)
//
// is the matrix equation
//
//     P = A^T P A − A^T P B (R + B^T P B)^{-1} B^T P A + Q.
//
// Once the stabilising solution P ⪰ 0 is known, the optimal feedback
// is u_k = −K x_k where
//
//     K = (R + B^T P B)^{-1} B^T P A.
//
// We solve the equation by **fixed-point iteration on P** starting at
// P₀ = Q.  Iteration convergence is necessary but is not accepted as
// proof of a stabilising DARE solution: the implementation also checks
// Q ⩰, R ≻0 and conditioning, PBH stabilisability/detectability,
// symplectic-pencil separation from the unit circle, the final equation
// residual, P ⩰, and ρ(A−BK)<1 before returning success.
//
// Why not Schur / doubling?  Both win at higher dimensions but
// require complex eigen-decomposition / explicit matrix inverses on
// the symplectic pencil.  The fixed-point loop touches only Eigen's
// dense LDLT factorisation, runs in pure C++17, and is easy to
// verify against a SciPy reference.  When R3.3 controllers later
// need higher-rate solves we will swap implementations behind this
// stable interface.
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-002

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>
#include <cstdint>
#include <stdexcept>
#include <string>

namespace jihad::math {

// ---------------------------------------------------------------------------
// Configuration knobs.  Defaults are tuned for the (n ≤ 12, m ≤ 4)
// tactical-rocket linearisations we care about; they let the unit
// tests run in milliseconds while still detecting non-stabilisable
// pairs decisively.
// ---------------------------------------------------------------------------
struct DareOptions {
    // Maximum number of fixed-point iterations before declaring failure.
    int max_iterations = 5000;
    // Frobenius-norm tolerance on ‖P_{k+1} − P_k‖ for convergence.
    Scalar tolerance = 1.0e-10;
    // Relative eigenvalue floor used by rank / singularity checks. The
    // production equation is never silently regularised.
    Scalar regulariser_eps = 1.0e-12;
    // Maximum accepted 2-norm condition number for R and R+BᵀPB.
    Scalar max_condition_number = 1.0e12;
    // Relative tolerance for Q/P positive-semidefinite checks.
    Scalar psd_tolerance = 1.0e-10;
    // Relative threshold used by PBH rank tests.
    Scalar rank_tolerance = 1.0e-9;
    // Minimum distance required between every finite symplectic-pencil
    // eigenvalue magnitude and the unit circle.
    Scalar unit_circle_tolerance = 1.0e-8;
    // Required closed-loop Schur margin: rho(A-BK) < 1-stability_margin.
    Scalar stability_margin = 1.0e-9;
    // Relative tolerance for the final, unregularised DARE residual.
    Scalar equation_residual_tolerance = 1.0e-8;
};

// ---------------------------------------------------------------------------
// Solution struct.
// ---------------------------------------------------------------------------
struct DareResult {
    Eigen::MatrixXd P;        // n×n  positive-semidefinite cost-to-go
    Eigen::MatrixXd K;        // m×n  optimal feedback gain
    int iterations = 0;       // number of fixed-point iterations used
    Scalar residual_norm = 0; // Frobenius norm of the final DARE equation residual
    bool converged = false;   // true iff every existence/solution check passed
};

// ---------------------------------------------------------------------------
// R7.3.3c — DareStatus enum, noexcept-friendly status surface.
//
// Returned by `try_solve_dare` (the noexcept variant of `solve_dare`).
// Maps one-to-one onto the rejection messages the legacy throwing
// API used; the legacy wrapper translates each enum back into the
// corresponding exception type for backward-compat with the ~50
// tests that still expect throws.
//
// Values are stable `uint8_t` — operators may pin to them in audit
// logs.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding DareStatus requires:
//   - dare.cpp solve() branch + corresponding exception-type analogue
//   - test_dare.cpp + LQR controller / scheduler tests
//   - py_glue host-side exception mapping
//   - DAL B reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: values cover the complete DARE-solver failure lattice
// (Ok + input-validation analogues of DareInputError + convergence
// failures of DareConvergenceError). Numeric values stable for audit
// logs. A new value = new validation check OR new convergence failure.
enum class DareStatus : std::uint8_t {
    Ok = 0,

    // ── Input validation failures (DareInputError analogues) ────────
    NullOutput = 1,           // out == nullptr
    ANotSquare = 2,
    BRowsMismatch = 3,        // B has wrong number of rows vs n=A.rows()
    QShapeMismatch = 4,
    RShapeMismatch = 5,
    NonFiniteInputs = 6,      // A/B/Q/R contain NaN/Inf
    QNotSymmetric = 7,
    RNotSymmetric = 8,
    RNotPositiveDefinite = 9,

    // ── Convergence failures (DareConvergenceError analogues) ──────
    InnerSystemNonFinite = 10,
    InnerSystemSingular = 11,
    ResidualNonFinite = 12,
    KRecoveryFailed = 13,
    IterationCapExceeded = 14,

    // ── Hardened input / existence validation (append-only) ───────
    InvalidOptions = 15,
    EmptySystem = 16,
    QNotPositiveSemidefinite = 17,
    RIllConditioned = 18,
    SystemEigenAnalysisFailed = 19,
    PairNotStabilisable = 20,
    PairNotDetectable = 21,
    SymplecticPencilEigenFailure = 22,
    SymplecticPencilNearUnitCircle = 23,

    // ── Hardened iterate / returned-solution validation ────────
    InnerSystemNotPositiveDefinite = 24,
    InnerSystemIllConditioned = 25,
    GainNonFinite = 26,
    SolutionNotPositiveSemidefinite = 27,
    SolutionResidualTooLarge = 28,
    ClosedLoopEigenFailure = 29,
    ClosedLoopNotStable = 30,
};

// ---------------------------------------------------------------------------
// `try_solve_dare` — noexcept status surface for offline design tools.
//
// Returns DareStatus and writes the result into `*out` on success.
// On any failure the output is LEFT UNTOUCHED so callers can never
// consume partial state.
//
// This symbol is design-only even though it is noexcept. Flight binaries
// consume signed gain tables and must not contain any DARE solver symbol.
//
// @req SR-CTL-LQR-LOADER-003 — R7.3.3c
// ---------------------------------------------------------------------------
[[nodiscard]] DareStatus try_solve_dare(const Eigen::MatrixXd& A,
                           const Eigen::MatrixXd& B,
                           const Eigen::MatrixXd& Q,
                           const Eigen::MatrixXd& R,
                           const DareOptions& opts,
                           DareResult* out) noexcept;

// Diagnostic helper — name string for any DareStatus value.
const char* dare_status_name(DareStatus s) noexcept;

// ---------------------------------------------------------------------------
// Exceptions thrown on bad inputs.  We make these distinct types so
// the LqrController can map "your model is wrong" vs "the solver
// gave up" to different audit codes.
// ---------------------------------------------------------------------------
class DareInputError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

class DareConvergenceError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Solve the discrete-time algebraic Riccati equation.
//
// Throws DareInputError on dimension / definiteness mismatches and
// DareConvergenceError if the iteration hits `max_iterations` without
// dropping below `tolerance`.
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-002, SR-CTL-LQR-003
// ---------------------------------------------------------------------------
[[nodiscard]] DareResult solve_dare(const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
                       const Eigen::MatrixXd& Q, const Eigen::MatrixXd& R,
                       const DareOptions& opts = {});

}  // namespace jihad::math
