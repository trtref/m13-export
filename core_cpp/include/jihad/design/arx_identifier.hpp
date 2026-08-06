// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/arx_identifier.hpp — ARX (AutoRegressive eXogenous-input)
// least-squares model fit (Stevens.G9; Ljung "System Identification:
// Theory for the User" §4.2).
//
// The model
// ---------
// SISO ARX model of orders (n_a, n_b) with delay `d`:
//
//   y[k] + a₁·y[k-1] + … + a_{n_a}·y[k-n_a] =
//       b₁·u[k-d] + b₂·u[k-d-1] + … + b_{n_b}·u[k-d-n_b+1] + ε[k]
//
// Vector form per sample:
//
//   y[k] = φᵀ[k] · θ  with
//       φ[k]  = (-y[k-1], …, -y[k-n_a], u[k-d], …, u[k-d-n_b+1])ᵀ
//       θ     = (a₁, …, a_{n_a}, b₁, …, b_{n_b})ᵀ
//
// Least-squares solve:
//
//   θ̂ = argmin ‖Φ·θ − Y‖²    solved via JacobiSVD (thin U/V, rank-revealing).
//   A rank-deficient Φ (σ_min < ε_rel·σ_max) is rejected with ArxFitError
//   instead of returning an unstable fit.
//
// Diagnostics:
//
//   * Residual variance σ²_ε = ‖Y − Φ·θ̂‖² / (N − p).
//   * Coefficient covariance: Cov(θ̂) = σ²_ε · (Φᵀ·Φ)⁻¹.
//   * R² fit metric: 1 − σ²_ε / Var(Y).
//   * Condition number of (Φᵀ·Φ).
//
// Use case
// --------
// Post-flight tool: feed in (u[k], y[k]) telemetry from a single flight
// or a single test, fit ARX, and read out (a, b, σ²_ε, R², cond).  The
// fit is then a linearised model the GNC team can use for re-tuning
// LQR / H∞ / LTR designs.
//
// @req SR-DSN-SYSID-001, SR-DSN-SYSID-002, SR-DSN-SYSID-003
//
#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <stdexcept>

namespace jihad::design {

// ---------------------------------------------------------------------------
// Inputs.
// ---------------------------------------------------------------------------
struct ArxSpec {
    int n_a = 2;          // AR order  (output history)
    int n_b = 1;          // exogenous order (input history)
    int delay = 1;        // input delay (≥ 0)
};

// ---------------------------------------------------------------------------
// Outputs.
// ---------------------------------------------------------------------------
struct ArxResult {
    Eigen::VectorXd a;         // a₁, …, a_{n_a}
    Eigen::VectorXd b;         // b₁, …, b_{n_b}
    Scalar residual_variance = 0;
    Scalar r_squared = 0;
    Scalar condition = 0;       // cond(Φᵀ·Φ)
    int samples_used = 0;
    Eigen::MatrixXd covariance; // Cov(θ̂)
};

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class ArxFitError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// `fit_arx` — solve the ARX least-squares problem.
//
// Throws ArxFitError on:
//   * `u`, `y` size mismatch.
//   * `n_a, n_b ≤ 0` or `delay < 0`.
//   * Insufficient samples: `N − max(n_a, n_b + delay − 1) − 1 < n_a + n_b`.
//   * Numerically singular regression.
// ---------------------------------------------------------------------------
[[nodiscard]] ArxResult fit_arx(const Eigen::VectorXd& u, const Eigen::VectorXd& y,
                    const ArxSpec& spec);

// ---------------------------------------------------------------------------
// `predict_arx` — one-step-ahead prediction with a fit ARX model.
//
//   ŷ[k] = -a₁·y[k-1] − … + b₁·u[k-d] + …
//
// Convenience for unit tests; not flight code.
// ---------------------------------------------------------------------------
Eigen::VectorXd predict_arx(const Eigen::VectorXd& u,
                              const Eigen::VectorXd& y,
                              const ArxResult& model,
                              const ArxSpec& spec);

}  // namespace jihad::design
