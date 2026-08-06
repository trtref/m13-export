// SPDX-License-Identifier: Apache-2.0
//
// Implementation of `fit_arx` (Stevens.G9).
//
// @req SR-DSN-SYSID-001, SR-DSN-SYSID-002, SR-DSN-SYSID-003
//
// CATEGORY: design_only

#include "jihad/design/arx_identifier.hpp"

#include <Eigen/Dense>
#include <Eigen/SVD>

#include <algorithm>
#include <sstream>

namespace jihad::design {

namespace {

// Compute the smallest k for which the regressor row is fully defined:
//   y[k-n_a] needs k ≥ n_a
//   u[k-d-n_b+1] needs k ≥ d + n_b − 1
inline int regressor_start(const ArxSpec& s) {
    return std::max(s.n_a, s.delay + s.n_b - 1);
}

}  // namespace

ArxResult fit_arx(const Eigen::VectorXd& u, const Eigen::VectorXd& y,
                    const ArxSpec& spec) {
    // ------------------------------------------------------------------
    // 1. Validate.
    // ------------------------------------------------------------------
    if (spec.n_a <= 0) {
        throw ArxFitError("fit_arx: n_a must be > 0");
    }
    if (spec.n_b <= 0) {
        throw ArxFitError("fit_arx: n_b must be > 0");
    }
    if (spec.delay < 0) {
        throw ArxFitError("fit_arx: delay must be ≥ 0");
    }
    if (u.size() != y.size()) {
        throw ArxFitError(
            "fit_arx: u.size() must equal y.size()");
    }
    if (!u.allFinite() || !y.allFinite()) {
        throw ArxFitError(
            "fit_arx: u and y must be finite (no NaN/Inf)");
    }

    const int N = static_cast<int>(y.size());
    const int k_start = regressor_start(spec);
    const int N_eq = N - k_start;
    const int p = spec.n_a + spec.n_b;
    if (N_eq < p) {
        std::ostringstream oss;
        oss << "fit_arx: need at least " << (k_start + p)
            << " samples for n_a=" << spec.n_a
            << ", n_b=" << spec.n_b
            << ", delay=" << spec.delay
            << " (got " << N << ")";
        throw ArxFitError(oss.str());
    }

    // ------------------------------------------------------------------
    // 2. Build Φ (N_eq × p) and Y (N_eq).
    // ------------------------------------------------------------------
    Eigen::MatrixXd Phi(N_eq, p);
    Eigen::VectorXd Y(N_eq);

    for (int row = 0; row < N_eq; ++row) {
        const int k = row + k_start;
        // AR part: -y[k-1], …, -y[k-n_a]
        for (int i = 0; i < spec.n_a; ++i) {
            Phi(row, i) = -y(k - 1 - i);
        }
        // Exogenous part: u[k-d], …, u[k-d-n_b+1]
        for (int j = 0; j < spec.n_b; ++j) {
            Phi(row, spec.n_a + j) = u(k - spec.delay - j);
        }
        Y(row) = y(k);
    }

    // ------------------------------------------------------------------
    // 3. Solve least-squares via JacobiSVD (rank-revealing, robust).
    // ------------------------------------------------------------------
    Eigen::JacobiSVD<Eigen::MatrixXd> svd(Phi,
        Eigen::ComputeThinU | Eigen::ComputeThinV);
    const Eigen::VectorXd theta = svd.solve(Y);

    // The rank test uses the singular-value ratio of Φ, cond(Φ) =
    // σ_max/σ_min: treat any σ below `eps_rel · σ_max` as numerically
    // zero — this catches non-exciting inputs (Φ rank-deficient up to
    // floating-point noise).  The *reported* `condition`, however, is
    // cond(ΦᵀΦ) = cond(Φ)² — the conditioning of the normal equations,
    // consistent with the parameter covariance Cov(θ̂) ∝ (ΦᵀΦ)⁻¹ formed
    // below (and with the header/SRS definition).
    const Eigen::VectorXd sv = svd.singularValues();
    const Scalar sigma_max = (sv.size() > 0) ? sv.maxCoeff() : Scalar{0};
    const Scalar sigma_min = (sv.size() > 0) ? sv.minCoeff() : Scalar{0};
    const Scalar eps_rel   = std::numeric_limits<Scalar>::epsilon() *
                                std::max<Scalar>(N_eq, p);
    const Scalar threshold = eps_rel * sigma_max;
    const bool rank_deficient =
        (sigma_max == 0) || (sigma_min < threshold);
    const Scalar cond_phi = rank_deficient
                              ? std::numeric_limits<Scalar>::infinity()
                              : sigma_max / sigma_min;
    const Scalar cond = cond_phi * cond_phi;  // cond(ΦᵀΦ) = cond(Φ)²

    if (rank_deficient) {
        throw ArxFitError(
            "fit_arx: regression is rank-deficient (input not exciting "
            "enough — increase amplitude / bandwidth of u)");
    }

    // ------------------------------------------------------------------
    // 4. Residuals + diagnostics.
    // ------------------------------------------------------------------
    const Eigen::VectorXd residuals = Y - Phi * theta;
    const Scalar dof = std::max(1, N_eq - p);
    const Scalar res_var = residuals.squaredNorm() / dof;

    const Scalar y_mean = Y.mean();
    const Scalar var_y = (Y.array() - y_mean).square().sum() / std::max(1, N_eq - 1);
    const Scalar r2 = (var_y > 0) ? Scalar{1} - res_var / var_y : 0;

    // Coefficient covariance via SVD (avoids forming Phi^T·Phi).
    Eigen::VectorXd inv_sv2(sv.size());
    for (Eigen::Index i = 0; i < sv.size(); ++i) {
        inv_sv2(i) = (sv(i) > 0) ? Scalar{1} / (sv(i) * sv(i)) : 0;
    }
    const Eigen::MatrixXd cov_theta =
        res_var * (svd.matrixV() * inv_sv2.asDiagonal() *
                    svd.matrixV().transpose());

    // ------------------------------------------------------------------
    // 5. Pack.
    // ------------------------------------------------------------------
    ArxResult r;
    r.a = theta.head(spec.n_a);
    r.b = theta.tail(spec.n_b);
    r.residual_variance = res_var;
    r.r_squared = r2;
    r.condition = cond;
    r.samples_used = N_eq;
    r.covariance = cov_theta;
    return r;
}

Eigen::VectorXd predict_arx(const Eigen::VectorXd& u,
                              const Eigen::VectorXd& y,
                              const ArxResult& model,
                              const ArxSpec& spec) {
    if (u.size() != y.size()) {
        throw ArxFitError(
            "predict_arx: u and y must be the same length");
    }
    if (!u.allFinite() || !y.allFinite()) {
        throw ArxFitError(
            "predict_arx: u and y must be finite (no NaN/Inf)");
    }
    const int N = static_cast<int>(y.size());
    Eigen::VectorXd y_hat = Eigen::VectorXd::Zero(N);
    const int k_start = regressor_start(spec);

    for (int k = k_start; k < N; ++k) {
        Scalar pred = 0;
        for (int i = 0; i < spec.n_a; ++i) {
            pred -= model.a(i) * y(k - 1 - i);
        }
        for (int j = 0; j < spec.n_b; ++j) {
            pred += model.b(j) * u(k - spec.delay - j);
        }
        y_hat(k) = pred;
    }
    return y_hat;
}

}  // namespace jihad::design
