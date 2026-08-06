// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/cubature_kalman.hpp — Cubature Kalman Filter (CKF)
// (Arasaratnam & Haykin "Cubature Kalman Filters" IEEE-TAC 2009).
//
// Why CKF over UKF
// ----------------
// Both are sigma-point filters; both are second-order accurate for
// any nonlinearity.  Differences:
//
//   * **CKF uses 2n cubature points** (no central point), evenly
//     distributed on a hypersphere — `Wm = Wc = 1/(2n)` uniformly.
//   * No `α/β/κ` tuning — the filter has *zero* hyperparameters.
//   * For high-dimensional systems (n ≥ 7) CKF is more numerically
//     stable than UKF: the negative weights of the central UKF point
//     can drive the posterior covariance non-PSD.
//
// CKF cubature points
// -------------------
//   X_i = x̂ + sqrt(n) · S_i           for i = 1..n
//   X_i = x̂ - sqrt(n) · S_{i-n}       for i = n+1..2n
//
// where S_i is the i-th column of the lower-triangular Cholesky
// factor of P (so that S·Sᵀ = P).
//
// Weights: all 2n points have equal weight 1/(2n).
//
// API design
// ----------
// Identical to UKF — same `predict(f, dt, Q)` / `update(h, z, R)`
// interface so the two filters are drop-in interchangeable.
//
// @req SR-EST-CKF-001, SR-EST-CKF-002, SR-EST-CKF-003

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>

#include <functional>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class CkfError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Configuration.
// ---------------------------------------------------------------------------
struct CkfConfig {
    int n_x = 0;
    int n_z = 0;
    Eigen::VectorXd x0;
    Eigen::MatrixXd P0;
};

using CkfStateTransitionFn = std::function<Eigen::VectorXd(
    const Eigen::VectorXd&, Scalar)>;
using CkfMeasurementFn = std::function<Eigen::VectorXd(
    const Eigen::VectorXd&)>;

// ---------------------------------------------------------------------------
// Filter class.
// ---------------------------------------------------------------------------
class CubatureKalmanFilter {
   public:
    explicit CubatureKalmanFilter(CkfConfig cfg);

    void predict(const CkfStateTransitionFn& f, Scalar dt,
                  const Eigen::MatrixXd& Q);
    void update(const CkfMeasurementFn& h,
                  const Eigen::VectorXd& z,
                  const Eigen::MatrixXd& R);

    void reset();

    const Eigen::VectorXd& state() const noexcept { return x_; }
    const Eigen::MatrixXd& covariance() const noexcept { return P_; }
    const CkfConfig& config() const noexcept { return cfg_; }
    Scalar last_innovation_norm() const noexcept { return last_innov_norm_; }
    int cubature_point_count() const noexcept { return 2 * cfg_.n_x; }

   private:
    CkfConfig cfg_;
    Eigen::VectorXd x_;
    Eigen::MatrixXd P_;
    Scalar last_innov_norm_ = 0;

    Eigen::MatrixXd compute_cubature_points() const;
};

}  // namespace jihad::gnc
