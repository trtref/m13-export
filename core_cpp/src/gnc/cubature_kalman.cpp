// SPDX-License-Identifier: Apache-2.0
//
// Implementation of CubatureKalmanFilter (Arasaratnam-Haykin 2009).
//
// @req SR-EST-CKF-001, SR-EST-CKF-002, SR-EST-CKF-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/cubature_kalman.hpp"

#include <Eigen/Cholesky>
#include <Eigen/Eigenvalues>
#include <Eigen/LU>  // .inverse() — explicit, not via common/types.hpp (Rule #15)

#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

Eigen::MatrixXd safe_chol(const Eigen::MatrixXd& M) {
    Eigen::SelfAdjointEigenSolver<Eigen::MatrixXd> es(M);
    if (es.info() != Eigen::Success) {
        JIHAD_THROW_OR_TRAP(CkfError(
            "CKF: eigendecomposition failed in safe_chol"));
    }
    Eigen::VectorXd evals = es.eigenvalues();
    constexpr Scalar floor_val = 1e-12;
    for (Eigen::Index i = 0; i < evals.size(); ++i) {
        if (evals(i) < floor_val) evals(i) = floor_val;
    }
    return es.eigenvectors() * evals.cwiseSqrt().asDiagonal();
}

inline Eigen::MatrixXd symmetrise(const Eigen::MatrixXd& M) {
    return Scalar{0.5} * (M + M.transpose());
}

}  // namespace

CubatureKalmanFilter::CubatureKalmanFilter(CkfConfig cfg)
    : cfg_(std::move(cfg)) {
    if (cfg_.n_x < 1) JIHAD_THROW_OR_TRAP(CkfError("CKF: n_x must be ≥ 1"));
    if (cfg_.n_z < 1) JIHAD_THROW_OR_TRAP(CkfError("CKF: n_z must be ≥ 1"));
    if (cfg_.x0.size() != cfg_.n_x) {
        std::ostringstream oss;
        oss << "CKF: x0.size() (" << cfg_.x0.size() << ") != n_x ("
            << cfg_.n_x << ")";
        JIHAD_THROW_OR_TRAP(CkfError(oss.str()));
    }
    if (cfg_.P0.rows() != cfg_.n_x || cfg_.P0.cols() != cfg_.n_x) {
        JIHAD_THROW_OR_TRAP(CkfError("CKF: P0 must be n_x × n_x"));
    }
    x_ = cfg_.x0;
    P_ = symmetrise(cfg_.P0);
    last_innov_norm_ = 0;
}

void CubatureKalmanFilter::reset() {
    x_ = cfg_.x0;
    P_ = symmetrise(cfg_.P0);
    last_innov_norm_ = 0;
}

Eigen::MatrixXd CubatureKalmanFilter::compute_cubature_points() const {
    const int n = cfg_.n_x;
    const Scalar c = std::sqrt(static_cast<Scalar>(n));
    Eigen::MatrixXd S = safe_chol(P_) * c;       // n × n

    Eigen::MatrixXd X(n, 2 * n);
    for (int i = 0; i < n; ++i) {
        X.col(i)         = x_ + S.col(i);
        X.col(i + n)      = x_ - S.col(i);
    }
    return X;
}

void CubatureKalmanFilter::predict(const CkfStateTransitionFn& f,
                                       Scalar dt,
                                       const Eigen::MatrixXd& Q) {
    if (Q.rows() != cfg_.n_x || Q.cols() != cfg_.n_x) {
        JIHAD_THROW_OR_TRAP(CkfError("CKF::predict: Q must be n_x × n_x"));
    }
    if (!(dt >= 0)) JIHAD_THROW_OR_TRAP(CkfError("CKF::predict: dt must be ≥ 0"));
    if (!f) JIHAD_THROW_OR_TRAP(CkfError("CKF::predict: f callback must be set"));

    Eigen::MatrixXd X = compute_cubature_points();
    const int n_cub = 2 * cfg_.n_x;
    Eigen::MatrixXd X_pred(cfg_.n_x, n_cub);
    for (int i = 0; i < n_cub; ++i) {
        Eigen::VectorXd y = f(X.col(i), dt);
        if (y.size() != cfg_.n_x) {
            JIHAD_THROW_OR_TRAP(CkfError("CKF::predict: f(x) returned wrong size"));
        }
        X_pred.col(i) = y;
    }

    // Equal weights → mean is simple average.
    const Scalar w = Scalar{1} / static_cast<Scalar>(n_cub);
    Eigen::VectorXd x_post = w * X_pred.rowwise().sum();
    Eigen::MatrixXd P_post = Eigen::MatrixXd::Zero(cfg_.n_x, cfg_.n_x);
    for (int i = 0; i < n_cub; ++i) {
        Eigen::VectorXd dx = X_pred.col(i) - x_post;
        P_post += w * dx * dx.transpose();
    }
    P_post += Q;
    x_ = x_post;
    P_ = symmetrise(P_post);
}

void CubatureKalmanFilter::update(const CkfMeasurementFn& h,
                                       const Eigen::VectorXd& z,
                                       const Eigen::MatrixXd& R) {
    if (z.size() != cfg_.n_z) {
        JIHAD_THROW_OR_TRAP(CkfError("CKF::update: z.size() must equal n_z"));
    }
    if (R.rows() != cfg_.n_z || R.cols() != cfg_.n_z) {
        JIHAD_THROW_OR_TRAP(CkfError("CKF::update: R must be n_z × n_z"));
    }
    if (!h) JIHAD_THROW_OR_TRAP(CkfError("CKF::update: h callback must be set"));

    Eigen::MatrixXd X = compute_cubature_points();
    const int n_cub = 2 * cfg_.n_x;
    Eigen::MatrixXd Z(cfg_.n_z, n_cub);
    for (int i = 0; i < n_cub; ++i) {
        Eigen::VectorXd y = h(X.col(i));
        if (y.size() != cfg_.n_z) {
            JIHAD_THROW_OR_TRAP(CkfError("CKF::update: h(x) returned wrong size"));
        }
        Z.col(i) = y;
    }

    const Scalar w = Scalar{1} / static_cast<Scalar>(n_cub);
    Eigen::VectorXd z_hat = w * Z.rowwise().sum();
    Eigen::MatrixXd S = Eigen::MatrixXd::Zero(cfg_.n_z, cfg_.n_z);
    Eigen::MatrixXd C = Eigen::MatrixXd::Zero(cfg_.n_x, cfg_.n_z);
    for (int i = 0; i < n_cub; ++i) {
        Eigen::VectorXd dz = Z.col(i) - z_hat;
        Eigen::VectorXd dx = X.col(i) - x_;
        S += w * dz * dz.transpose();
        C += w * dx * dz.transpose();
    }
    S += R;

    // Rule #12 (J-R7.6.2): LDLT replaces S.inverse().
    Eigen::LDLT<Eigen::MatrixXd> ldlt(S);
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        return;
    }

    Eigen::MatrixXd K = ldlt.solve(C.transpose()).transpose();
    Eigen::VectorXd y = z - z_hat;
    if (!y.allFinite()) return;
    last_innov_norm_ = y.norm();
    x_ += K * y;
    P_ -= K * S * K.transpose();
    P_ = symmetrise(P_);
}

}  // namespace jihad::gnc
