// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/ltr_recovery.hpp — Doyle-Stein Loop Transfer Recovery
// (Stevens, Lewis & Johnson, 3rd ed., §6.5; original: Doyle & Stein,
// IEEE TAC 1979).
//
// The problem
// -----------
// LQG = LQR controller + Kalman filter.  Each component, considered
// alone, has guaranteed gain/phase margins (LQR: 60° phase, ½ gain;
// Kalman: dual).  But composing them throws the margins away — the
// LQG closed loop has *no* such guarantee.
//
// Doyle-Stein observe: tune the **filter** (not the controller) so its
// loop transfer asymptotically matches the LQR's:
//
//     L_LQR(s)   = K · (sI − A)⁻¹ · B          (state feedback)
//     L_LQG(s)   = K · (sI − A + B·K + L·C)⁻¹ · L · C
//
// Result: as `ρ → ∞`, with augmented process noise
//
//     Q_w_aug = Q_w + ρ · B · Bᵀ
//
// the LQG loop transfer L_LQG(jω) approaches L_LQR(jω) at every
// frequency where C·(jω·I − A)⁻¹·B is non-zero (minimum-phase plants).
//
// Discrete-time formulation (matches existing `solve_dare`)
// ---------------------------------------------------------
// Plant:  x_{k+1} = A·x_k + B·u_k + G·w_k,    y_k = C·x_k + v_k
//   w_k ~ N(0, Q_w),  v_k ~ N(0, R_v),  G = I assumed.
//
// LQR:    P  = solve_dare(A, B, Q_lqr, R_lqr).P
//         K  = solve_dare(...).K                 (m × n)
//
// Filter (dual problem): substitute A → Aᵀ, B → Cᵀ, Q → Q_w_aug, R → R_v
//         M  = solve_dare(Aᵀ, Cᵀ, Q_w_aug, R_v).P
//         L  = M · Cᵀ · (R_v + C·M·Cᵀ)⁻¹         (n × p, a-posteriori)
//
// Both problems use the same DARE solver — LTR is essentially
// composition with the right substitution + the ρ-augmented noise.
//
// Recovery sweep
// --------------
// The caller can either supply a single `rho` and read back
// (K, L, P, M), or call once and step `rho` through, e.g., 1, 10, 100,
// 1000 to plot the recovery as the LQG sensitivity functions converge
// to LQR's.  This header exposes the single-rho design; the sweep is
// just a Python loop on top.
//
// @req SR-DSN-LTR-001, SR-DSN-LTR-002, SR-DSN-LTR-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <stdexcept>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Inputs.
// ---------------------------------------------------------------------------
struct LtrSpec {
    Eigen::MatrixXd A;        // (n × n) state matrix
    Eigen::MatrixXd B;        // (n × m) input matrix
    Eigen::MatrixXd C;        // (p × n) output matrix

    Eigen::MatrixXd Q_lqr;    // (n × n) state cost (Hermitian PSD)
    Eigen::MatrixXd R_lqr;    // (m × m) control cost (Hermitian PD)

    Eigen::MatrixXd Q_w;      // (n × n) nominal process-noise covariance
    Eigen::MatrixXd R_v;      // (p × p) measurement-noise covariance

    Scalar rho = 1.0;         // recovery parameter; grow → recover LQR margins
};

// ---------------------------------------------------------------------------
// Outputs.
// ---------------------------------------------------------------------------
struct LtrResult {
    Eigen::MatrixXd K;          // (m × n) LQR state-feedback gain
    Eigen::MatrixXd L;          // (n × p) Kalman filter gain (a-posteriori)
    Eigen::MatrixXd P;          // (n × n) control Riccati solution
    Eigen::MatrixXd M;          // (n × n) filter Riccati solution
    Eigen::MatrixXd Q_w_aug;    // (n × n) augmented process noise = Q_w + ρ·B·Bᵀ

    // Diagnostics:
    int control_dare_iters = 0;
    int filter_dare_iters  = 0;
    Scalar control_residual = 0;
    Scalar filter_residual  = 0;
};

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class LtrDesignError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Main entry point — Doyle-Stein LTR design.
//
// Throws LtrDesignError on:
//   * Dimension mismatch between A, B, C, Q_lqr, R_lqr, Q_w, R_v.
//   * `rho < 0` (must be ≥ 0).
//   * DARE non-convergence (control or filter).
//   * Singular `R_v + C·M·Cᵀ` (rare; signals R_v non-PD or C·M·Cᵀ degenerate).
// ---------------------------------------------------------------------------
[[nodiscard]] LtrResult design_lqg_ltr(const LtrSpec& spec);

}  // namespace jihad::design
