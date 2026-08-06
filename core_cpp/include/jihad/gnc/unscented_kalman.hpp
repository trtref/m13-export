// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/unscented_kalman.hpp — Unscented Kalman Filter (UKF)
// (Wan & van der Merwe 2000; Julier-Uhlmann 1997).
//
// Why UKF over EKF
// ----------------
// EKF15 linearises f(x), h(x) at the current estimate and propagates
// the Jacobian — first-order accuracy.  For strongly nonlinear flight
// regimes (high-altitude post-apogee, terminal manoeuvring) the EKF
// can diverge.  The UKF avoids linearisation entirely:
//
//   1. Generate (2n+1) deterministically-chosen "sigma points" around
//      the mean such that their sample mean = x and sample covariance
//      = P (with weights `Wm` and `Wc`).
//   2. Propagate each sigma point through the *exact* nonlinear
//      function f(x) (or h(x) for measurement update).
//   3. Recover the posterior mean and covariance from the propagated
//      sigma points.
//
// This is **second-order accurate** for any nonlinearity — better
// than EKF1 — and avoids the algebraic burden of Jacobians.
//
// Sigma-point parameters (Wan & van der Merwe scaled-UT):
//
//   * α (alpha)   — spread (typically 1e-3..1).  Smaller = tighter
//                   sigma-point cloud around the mean.
//   * β (beta)    — distribution prior knowledge (β=2 optimal for
//                   Gaussian).
//   * κ (kappa)   — secondary scaling (typically 0 or 3-n).
//
//   λ = α²·(n + κ) − n
//   X₀ = x̂                          (centre point)
//   X_i = x̂ ± ((n + λ) · P)^(1/2)   for i = 1..2n
//   Wm₀ = λ / (n + λ)
//   Wc₀ = λ / (n + λ) + (1 - α² + β)
//   Wm_i = Wc_i = 1 / (2 · (n + λ))   for i ≥ 1
//
// API design
// ----------
// Generic in state dimension `n_x`, measurement dimension `n_z`.
// User supplies:
//
//   * `f(x, dt) → x`   — state transition function (deterministic)
//   * `h(x) → z`        — measurement function
//   * `Q` (n_x × n_x)  — process-noise covariance
//   * `R` (n_z × n_z)  — measurement-noise covariance
//
// Caller is responsible for time-step handling and re-evaluating Q
// when dt changes (for high-rate sensors a constant Q per dt is fine).
//
// @req SR-EST-UKF-001, SR-EST-UKF-002, SR-EST-UKF-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <functional>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class UkfError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct UkfConfig {
    int n_x = 0;             // state dimension (≥ 1)
    int n_z = 0;             // measurement dimension (≥ 1)

    // Sigma-point spread parameters (Wan & van der Merwe).
    Scalar alpha = 1e-3;
    Scalar beta  = 2.0;
    Scalar kappa = 0.0;

    // Initial state and covariance.
    Eigen::VectorXd x0;       // (n_x)
    Eigen::MatrixXd P0;       // (n_x × n_x), symmetric PD
};

// ---------------------------------------------------------------------------
// User-supplied callbacks.
// ---------------------------------------------------------------------------
using StateTransitionFn  = std::function<Eigen::VectorXd(
    const Eigen::VectorXd& /*x*/, Scalar /*dt*/)>;
using MeasurementFn      = std::function<Eigen::VectorXd(
    const Eigen::VectorXd& /*x*/)>;

// ---------------------------------------------------------------------------
// Filter class.
// ---------------------------------------------------------------------------
class UnscentedKalmanFilter {
   public:
    explicit UnscentedKalmanFilter(UkfConfig cfg);

    // Predict step: propagate sigma points through `f(x, dt)` and
    // accumulate (mean, covariance) updated in place.
    //
    //   Q — process noise covariance, n_x × n_x.
    void predict(const StateTransitionFn& f, Scalar dt,
                  const Eigen::MatrixXd& Q);

    // Update step: incorporate measurement `z` via `h(x)` with
    // covariance `R`, n_z × n_z.
    void update(const MeasurementFn& h,
                  const Eigen::VectorXd& z,
                  const Eigen::MatrixXd& R);

    // Reset to the initial state (x0, P0).
    void reset();

    // Read accessors.
    const Eigen::VectorXd& state() const noexcept { return x_; }
    const Eigen::MatrixXd& covariance() const noexcept { return P_; }
    const UkfConfig& config() const noexcept { return cfg_; }

    // Diagnostics.
    Scalar last_innovation_norm() const noexcept { return last_innov_norm_; }
    int sigma_point_count() const noexcept { return 2 * cfg_.n_x + 1; }

    // Sigma-point weights (read-only; computed once at construction).
    const Eigen::VectorXd& weights_mean() const noexcept { return Wm_; }
    const Eigen::VectorXd& weights_cov()  const noexcept { return Wc_; }

   private:
    UkfConfig cfg_;
    Eigen::VectorXd x_;        // current mean
    Eigen::MatrixXd P_;        // current covariance
    Eigen::VectorXd Wm_;       // sigma-point mean weights (2n+1)
    Eigen::VectorXd Wc_;       // sigma-point covariance weights (2n+1)
    Scalar lambda_;             // scaled-UT parameter
    Scalar last_innov_norm_ = 0;

    // Generate the (2n_x + 1) sigma points around (x_, P_).  Each
    // column is one sigma point.
    Eigen::MatrixXd compute_sigma_points() const;
};

}  // namespace jihad::gnc
