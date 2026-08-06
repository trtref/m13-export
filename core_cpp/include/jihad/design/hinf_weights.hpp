/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/hinf_weights.hpp — H∞ mixed-sensitivity weights
// (Stevens.G3; Skogestad-Postlethwaite "Multivariable Feedback Control"
// 2nd ed. ch. 9; Doyle-Glover-Khargonekar-Francis IEEE TAC 1989).
//
// The mixed-sensitivity problem
// -----------------------------
// Find K stabilising plant G such that
//
//     ‖ [ W₁ · S    ] ‖
//     ‖ [ W₂ · K·S  ] ‖_∞   <   γ
//     ‖ [ W₃ · T    ] ‖
//
// with
//
//   S  =  (I + G·K)⁻¹           (sensitivity)
//   T  =  G·K·(I + G·K)⁻¹       (complementary sensitivity)
//   KS =  K·(I + G·K)⁻¹         (control effort)
//
//   W₁ : performance weight     (high gain at low ω)
//   W₂ : control-effort weight  (high gain at all ω, often constant)
//   W₃ : robustness weight      (high gain at high ω)
//
// This header implements the **weight-construction + verification**
// portion (the synthesis itself is left to the design-tool follow-up
// — `hinfsyn` is two CARE solves and a γ-iteration, ~500 lines).
//
// Provided utilities
// ------------------
//   * `make_first_order_weight(K_dc, K_inf, ω_c, type)` —
//     first-order weight as state-space (A, B, C, D):
//
//        Low-pass:   W(s)  =  (K_dc · ω_c + K_inf · s) / (s + ω_c)
//        High-pass:  W(s)  =  (K_inf · ω_c + K_dc · s) / (s + ω_c)
//
//     yielding W(0) = K_dc, W(∞) = K_inf, single corner at ω_c.
//
//   * `frequency_response(A, B, C, D, ω)` — H(jω) ∈ ℂ^{p×m}.
//
//   * `h_inf_norm(A, B, C, D, ω_grid)` — peak σ̄(H(jω)) over the grid.
//     Frequency-grid approach (Bode-style) — sufficient for design
//     verification.  Hamiltonian-eigenvalue computation of the exact
//     ‖·‖_∞ is left to a follow-up (it requires `solve_care`).
//
// @req SR-DSN-HINF-001, SR-DSN-HINF-002, SR-DSN-HINF-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <complex>
#include <stdexcept>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Weight type.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding WeightShape requires:
//   - hinf_weights.cpp::compute_weight transfer-function branch
//   - test_hinf_weights.cpp + H∞ controller design tools
//   - DAL D reviewer pass (design-time H∞ synthesis)
// Rationale: 2 shapes (LowPass / HighPass) cover the canonical H∞
// performance/robustness weight pair (Skogestad & Postlethwaite §3.5).
// BandPass/notch can be composed from these primitives. A new shape =
// new transfer-function topology.
enum class WeightShape { LowPass, HighPass };

// ---------------------------------------------------------------------------
// State-space tuple — (A, B, C, D).
// ---------------------------------------------------------------------------
struct StateSpaceLti {
    Eigen::MatrixXd A;
    Eigen::MatrixXd B;
    Eigen::MatrixXd C;
    Eigen::MatrixXd D;
};

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class HinfError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Build a 1×1 first-order weight in state-space.
//
// Low-pass form (W(0) = K_dc, W(∞) = K_inf):
//
//     A = -ω_c
//     B = ω_c · (K_dc - K_inf)
//     C = 1
//     D = K_inf
//
// Verify:  H(s) = C(sI - A)⁻¹ B + D
//                = ω_c·(K_dc-K_inf) / (s + ω_c) + K_inf
//                = (K_inf·s + K_dc·ω_c) / (s + ω_c)
//
//   H(0)  = K_dc                                 ✓
//   H(∞)  = K_inf                                ✓
//   corner = ω_c                                 ✓
//
// High-pass form: swap the roles of K_dc and K_inf.
// ---------------------------------------------------------------------------
StateSpaceLti make_first_order_weight(Scalar K_dc, Scalar K_inf,
                                          Scalar omega_c, WeightShape type);

// ---------------------------------------------------------------------------
// Frequency response H(jω) for a continuous-time state-space system.
//
//   H(jω) = C·(jω·I - A)⁻¹·B + D
//
// Throws `HinfError` on dimension mismatch or singular (jω·I - A).
// ---------------------------------------------------------------------------
Eigen::MatrixXcd frequency_response(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& C,
                                       const Eigen::MatrixXd& D,
                                       Scalar omega);

inline Eigen::MatrixXcd frequency_response(const StateSpaceLti& s,
                                                Scalar omega) {
    return frequency_response(s.A, s.B, s.C, s.D, omega);
}

// ---------------------------------------------------------------------------
// Approximate H∞ norm — peak singular value over a logarithmic grid.
//
// Returns (peak_value, peak_frequency).  Use `omega_grid` lengths of
// 200-1000 for design verification; for certification work use the
// follow-up Hamiltonian solver.
// ---------------------------------------------------------------------------
struct HinfNormResult {
    Scalar peak = 0;
    Scalar peak_omega = 0;
};

[[nodiscard]] HinfNormResult h_inf_norm(const Eigen::MatrixXd& A,
                              const Eigen::MatrixXd& B,
                              const Eigen::MatrixXd& C,
                              const Eigen::MatrixXd& D,
                              const Eigen::VectorXd& omega_grid);

[[nodiscard]] inline HinfNormResult h_inf_norm(const StateSpaceLti& s,
                                      const Eigen::VectorXd& omega_grid) {
    return h_inf_norm(s.A, s.B, s.C, s.D, omega_grid);
}

// ---------------------------------------------------------------------------
// Logarithmic frequency grid generator (rad/s).
// ---------------------------------------------------------------------------
Eigen::VectorXd logspace(Scalar omega_min, Scalar omega_max, int n);

}  // namespace jihad::design
