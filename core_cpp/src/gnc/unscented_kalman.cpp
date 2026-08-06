// SPDX-License-Identifier: Apache-2.0
//
// Implementation of UnscentedKalmanFilter (Wan & van der Merwe 2000).
//
// @req SR-EST-UKF-001, SR-EST-UKF-002, SR-EST-UKF-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/unscented_kalman.hpp"

#include <Eigen/Cholesky>
#include <Eigen/Eigenvalues>
#include <Eigen/LU>  // .inverse() — explicit, not via common/types.hpp (Rule #15)

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

// Square-root via eigendecomposition + clamp — survives PSD matrices
// with small numerical-noise eigenvalues that would break LLT.
Eigen::MatrixXd safe_chol(const Eigen::MatrixXd& M) {
    Eigen::SelfAdjointEigenSolver<Eigen::MatrixXd> es(M);
    if (es.info() != Eigen::Success) {
        JIHAD_THROW_OR_TRAP(UkfError(
            "UKF: eigendecomposition failed in safe_chol "
            "(matrix may be ill-conditioned)"));
    }
    Eigen::VectorXd evals = es.eigenvalues();
    // Clamp tiny / slightly negative eigenvalues to zero.
    constexpr Scalar floor_val = 1e-12;
    for (Eigen::Index i = 0; i < evals.size(); ++i) {
        if (evals(i) < floor_val) evals(i) = floor_val;
    }
    return es.eigenvectors() * evals.cwiseSqrt().asDiagonal();
}

// Symmetrise (numerical hygiene).
inline Eigen::MatrixXd symmetrise(const Eigen::MatrixXd& M) {
    return Scalar{0.5} * (M + M.transpose());
}

}  // namespace

UnscentedKalmanFilter::UnscentedKalmanFilter(UkfConfig cfg)
    : cfg_(std::move(cfg)) {
    if (cfg_.n_x < 1) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF: n_x must be ≥ 1"));
    }
    if (cfg_.n_z < 1) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF: n_z must be ≥ 1"));
    }
    if (!(cfg_.alpha > 0)) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF: alpha must be > 0"));
    }
    if (cfg_.x0.size() != cfg_.n_x) {
        std::ostringstream oss;
        oss << "UKF: x0.size() (" << cfg_.x0.size()
            << ") != n_x (" << cfg_.n_x << ")";
        JIHAD_THROW_OR_TRAP(UkfError(oss.str()));
    }
    if (cfg_.P0.rows() != cfg_.n_x || cfg_.P0.cols() != cfg_.n_x) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF: P0 must be n_x × n_x"));
    }

    // Compute sigma-point weights (Wan & van der Merwe).
    const Scalar n = static_cast<Scalar>(cfg_.n_x);
    lambda_ = cfg_.alpha * cfg_.alpha * (n + cfg_.kappa) - n;
    const Scalar c = n + lambda_;
    if (!(c > 0)) {
        JIHAD_THROW_OR_TRAP(UkfError(
            "UKF: (n + λ) ≤ 0 — invalid α/κ combination"));
    }

    const int n_sigma = 2 * cfg_.n_x + 1;
    Wm_.resize(n_sigma);
    Wc_.resize(n_sigma);
    Wm_(0) = lambda_ / c;
    Wc_(0) = lambda_ / c + (Scalar{1} - cfg_.alpha * cfg_.alpha + cfg_.beta);
    const Scalar w_rest = Scalar{1} / (Scalar{2} * c);
    for (int i = 1; i < n_sigma; ++i) {
        Wm_(i) = w_rest;
        Wc_(i) = w_rest;
    }

    x_ = cfg_.x0;
    P_ = symmetrise(cfg_.P0);
    last_innov_norm_ = 0;
}

void UnscentedKalmanFilter::reset() {
    x_ = cfg_.x0;
    P_ = symmetrise(cfg_.P0);
    last_innov_norm_ = 0;
}

Eigen::MatrixXd UnscentedKalmanFilter::compute_sigma_points() const {
    const int n = cfg_.n_x;
    const Scalar c = std::sqrt(static_cast<Scalar>(n) + lambda_);
    Eigen::MatrixXd L = safe_chol(P_) * c;       // n × n square-root scaled

    Eigen::MatrixXd X(n, 2 * n + 1);
    X.col(0) = x_;
    for (int i = 0; i < n; ++i) {
        X.col(i + 1)         = x_ + L.col(i);
        X.col(i + 1 + n)      = x_ - L.col(i);
    }
    return X;
}

void UnscentedKalmanFilter::predict(const StateTransitionFn& f, Scalar dt,
                                      const Eigen::MatrixXd& Q) {
    if (Q.rows() != cfg_.n_x || Q.cols() != cfg_.n_x) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF::predict: Q must be n_x × n_x"));
    }
    if (!(dt >= 0)) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF::predict: dt must be ≥ 0"));
    }
    if (!f) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF::predict: f callback must be set"));
    }

    Eigen::MatrixXd X = compute_sigma_points();          // n_x × n_sigma
    const int n_sigma = static_cast<int>(X.cols());
    Eigen::MatrixXd X_pred(cfg_.n_x, n_sigma);
    for (int i = 0; i < n_sigma; ++i) {
        Eigen::VectorXd y = f(X.col(i), dt);
        if (y.size() != cfg_.n_x) {
            JIHAD_THROW_OR_TRAP(UkfError(
                "UKF::predict: f(x) returned vector of wrong size"));
        }
        X_pred.col(i) = y;
    }

    // Posterior mean.
    Eigen::VectorXd x_post = Eigen::VectorXd::Zero(cfg_.n_x);
    for (int i = 0; i < n_sigma; ++i) {
        x_post += Wm_(i) * X_pred.col(i);
    }
    // Posterior covariance.
    Eigen::MatrixXd P_post = Eigen::MatrixXd::Zero(cfg_.n_x, cfg_.n_x);
    for (int i = 0; i < n_sigma; ++i) {
        Eigen::VectorXd dx = X_pred.col(i) - x_post;
        P_post += Wc_(i) * dx * dx.transpose();
    }
    P_post += Q;
    x_ = x_post;
    P_ = symmetrise(P_post);
}

void UnscentedKalmanFilter::update(const MeasurementFn& h,
                                       const Eigen::VectorXd& z,
                                       const Eigen::MatrixXd& R) {
    if (z.size() != cfg_.n_z) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF::update: z.size() must equal n_z"));
    }
    if (R.rows() != cfg_.n_z || R.cols() != cfg_.n_z) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF::update: R must be n_z × n_z"));
    }
    if (!h) {
        JIHAD_THROW_OR_TRAP(UkfError("UKF::update: h callback must be set"));
    }

    Eigen::MatrixXd X = compute_sigma_points();
    const int n_sigma = static_cast<int>(X.cols());
    Eigen::MatrixXd Z(cfg_.n_z, n_sigma);
    for (int i = 0; i < n_sigma; ++i) {
        Eigen::VectorXd y = h(X.col(i));
        if (y.size() != cfg_.n_z) {
            JIHAD_THROW_OR_TRAP(UkfError(
                "UKF::update: h(x) returned vector of wrong size"));
        }
        Z.col(i) = y;
    }

    // Predicted measurement mean.
    Eigen::VectorXd z_hat = Eigen::VectorXd::Zero(cfg_.n_z);
    for (int i = 0; i < n_sigma; ++i) {
        z_hat += Wm_(i) * Z.col(i);
    }
    // Innovation covariance S and cross-covariance C.
    Eigen::MatrixXd S = Eigen::MatrixXd::Zero(cfg_.n_z, cfg_.n_z);
    Eigen::MatrixXd C = Eigen::MatrixXd::Zero(cfg_.n_x, cfg_.n_z);
    for (int i = 0; i < n_sigma; ++i) {
        Eigen::VectorXd dz = Z.col(i) - z_hat;
        Eigen::VectorXd dx = X.col(i) - x_;
        S += Wc_(i) * dz * dz.transpose();
        C += Wc_(i) * dx * dz.transpose();
    }
    S += R;

    // Rule #12 (J-R7.6.2): LDLT replaces S.inverse() — a singular S
    // from collapsed P or zero-R now rejects instead of producing NaN.
    Eigen::LDLT<Eigen::MatrixXd> ldlt(S);
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        return;
    }

    // K = C · S⁻¹  ↔  K^T = S⁻¹ · C^T  (S symmetric).
    Eigen::MatrixXd K = ldlt.solve(C.transpose()).transpose();

    // Innovation.
    Eigen::VectorXd y = z - z_hat;
    if (!y.allFinite()) return;
    last_innov_norm_ = y.norm();

    // Posterior.
    x_ += K * y;
    P_ -= K * S * K.transpose();
    P_ = symmetrise(P_);
}

}  // namespace jihad::gnc
