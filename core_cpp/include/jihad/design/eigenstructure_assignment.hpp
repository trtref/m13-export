// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/eigenstructure_assignment.hpp — Output-feedback
// eigenstructure assignment per Stevens, Lewis & Johnson, *Aircraft
// Control and Simulation* (3rd ed.), §5.2 (eq. 5.2-8 to 5.2-12).
//
// Algorithm (Andry, Shapiro & Chung, IEEE TAC 1983)
// -------------------------------------------------
// Given continuous-time plant
//
//     ẋ = A x + B u,  y = C x,
//
// design a static output-feedback gain `K` (m × p) so that
//
//     A_cl  =  A − B · K · C
//
// has a chosen set of closed-loop eigenvalues `{λᵢ}` and, as far as
// the (n+m)-dimensional null space allows, a chosen set of closed-loop
// right eigenvectors `{v_d_i}`.
//
// For each desired pair (λᵢ, v_d_i):
//
//   1. Form  M_i = [ λᵢ I − A   B ]      (n × (n+m))
//   2. N_i  = ker(M_i)                   ((n+m) × q_i, q_i ≥ m)
//   3. Partition N_i = [ N_x_i ; N_u_i ]
//        N_x_i is n × q_i,  N_u_i is m × q_i.
//   4. Best achievable eigenvector + control direction:
//        v_i  = N_x_i · pinv(N_x_i) · v_d_i
//        ω_i  = N_u_i · pinv(N_x_i) · v_d_i
//   5. Stack V = [v₁ … v_n], Ω = [ω₁ … ω_n].
//   6. Solve for K from  K · C · V = Ω   (Stevens eq. 5.2-12).
//
// The convention is `u = -K·y`, matching `LqrController`.  Closed-loop
// eigenvalues are exactly `{λᵢ}` whenever `C·V` is invertible (the
// generic case when the user supplies p distinct desired modes).
//
// Complex conjugate pair support
// ------------------------------
// Real `K` requires that complex desired eigenvalues come in complex
// conjugate pairs with conjugate desired eigenvectors.  The user is
// responsible for supplying both halves of every pair; the algorithm
// pairs them only by index ordering and validates the imaginary
// residual of the recovered `K`.  An exception is raised if the
// residual exceeds `imag_tolerance` (default 1e-6).
//
// Use cases
// ---------
//   * Pitch/yaw modal decoupling: choose `v_d_pitch` so `C_yaw v_pitch = 0`.
//   * Short-period damping shape: place a real-real pair instead of an
//     under-damped complex pair.
//   * Sensitivity reduction: align `v` with desired modal directions
//     in the output space (Stevens p. 384, "engineering interpretation").
//
// @req SR-DSN-EIG-001, SR-DSN-EIG-002, SR-DSN-EIG-003, SR-DSN-EIG-004

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <complex>
#include <stdexcept>
#include <vector>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Inputs.
// ---------------------------------------------------------------------------
struct EigenstructureSpec {
    // Desired closed-loop eigenvalues (one per intended mode).
    // Complex eigenvalues must appear in conjugate pairs (the user
    // supplies both halves explicitly — the algorithm does NOT auto-
    // pair them).  Length must equal the number of states `n`.
    std::vector<std::complex<Scalar>> desired_eigenvalues;

    // Desired right eigenvectors (one per eigenvalue, in the same
    // order).  Each VectorXcd has length `n`.  For a complex
    // conjugate eigenvalue pair, the two eigenvector entries must be
    // complex conjugates of each other.
    std::vector<Eigen::VectorXcd> desired_eigenvectors;

    // Tolerance below which the recovered `K`'s imaginary part is
    // considered zero (real K).
    Scalar imag_tolerance = 1e-6;

    // Threshold used by the optional `EigenstructureResult::feasible`
    // sanity flag — projections falling below this fraction of unit
    // overlap are flagged as poorly achievable.
    Scalar projection_warning_threshold = 0.95;
};

// ---------------------------------------------------------------------------
// Outputs.
// ---------------------------------------------------------------------------
struct EigenstructureResult {
    // Static output-feedback gain (m × p) — meant to be used as
    // `u = -K · y`.  Always real-valued (imaginary residual checked
    // against `imag_tolerance`).
    Eigen::MatrixXd K;

    // The eigenvectors that were *actually* achievable (after
    // projecting v_d onto the null-space x-block).  Same column order
    // as the spec.
    Eigen::MatrixXcd V_achieved;

    // Closed-loop eigenvalues recovered from `eig(A − B·K·C)`.  Sorted
    // by real part for stability inspection (most negative first).
    std::vector<std::complex<Scalar>> achieved_eigenvalues;

    // cos(angle(v_d_i, v_achieved_i)) per mode, in [0, 1].  1 ⇒
    // perfect achievement.  Stevens recommends ≥ 0.95 for design
    // acceptance (per the "DAL B test" in
    // `revrance/STEVENS_GAP_COVERAGE.md` G4 hint).
    std::vector<Scalar> projection_quality;

    // True iff every projection_quality is ≥ spec.projection_warning_threshold.
    bool feasible = false;
};

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class EigenstructureError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Main entry point — Stevens §5.2 output-feedback algorithm.
//
// Throws EigenstructureError on:
//   * Dimension mismatch between A, B, C, spec.
//   * Spec count not equal to n (one mode per state).
//   * Eigenvector with non-finite or zero-norm entries.
//   * (CV) singular — the supplied modes overconstrain the output.
//   * Recovered K with imaginary residual > spec.imag_tolerance —
//     symptom of an unpaired complex eigenvalue.
// ---------------------------------------------------------------------------
[[nodiscard]] EigenstructureResult assign_eigenstructure_output_feedback(
    const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
    const Eigen::MatrixXd& C, const EigenstructureSpec& spec);

}  // namespace jihad::design
