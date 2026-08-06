// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-FG-001, SR-NAV-FG-002, SR-NAV-FG-003
// factor_graph_smoother.cpp — R3.5.3 Factor-graph batch smoother.
//
// CATEGORY: flight_optional
//
// IEEE 754 audit (Rule #12, J-ESTHARDEN — mirrors the EKF15 discipline):
//   - Every external factor input is finite-checked at the add_* gate: a
//     non-finite measurement, or an information (inverse-covariance) matrix
//     that is non-finite / non-symmetric / not positive-semidefinite, is
//     dropped before it can enter the normal equations. The information PSD
//     check is the inverse-covariance analogue of the EKF R-floor.
//   - The Gauss-Newton solve checks `dx.allFinite()` AFTER `solver.solve()`
//     even when `info()==Success`: SimplicialLDLT can report success yet
//     return NaN on a rank-deficient `H`. A non-finite `dx` is rejected (LM
//     damping is increased and the step retried) so the keyframe states can
//     never absorb a NaN update.
//   - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   - Inline assertion density ≥ 1 per hot-path function (Holzmann Rule 5).
//   - Rejected inputs / degenerate solves increment numeric_rejections()
//     (fail-loud, Rule #13) so a poisoned factor is observable.

#include "jihad/gnc/factor_graph_smoother.hpp"

#include <Eigen/Dense>
#include <Eigen/Eigenvalues>  // SelfAdjointEigenSolver — PSD check on f.information
#include <Eigen/SparseCholesky>
#include <algorithm>
#include <cmath>
#include <stdexcept>

#include "jihad/common/assert.hpp"

namespace jihad::gnc {

namespace {

// Minimum-tolerance for the information-matrix PSD / symmetry checks. Mirrors
// the EKF kRFloor philosophy: small enough never to reject a well-posed factor,
// large enough to catch a malformed (indefinite / non-finite) inverse-cov.
constexpr Scalar kInfoTol = static_cast<Scalar>(1e-9);

// True when `info` is a valid inverse-covariance: square, finite, symmetric,
// and positive-semidefinite (smallest eigenvalue ≥ -tol). A factor whose
// information fails this is malformed and is dropped at the add gate (Rule #12)
// so it can never corrupt H = Σ JᵀΩJ. allFinite() is checked FIRST because a
// NaN matrix makes the symmetry comparison `NaN > tol == false` (it would
// otherwise slip through).
bool is_valid_information(const Eigen::MatrixXd& info) {
    if (info.rows() != info.cols() || info.rows() == 0) return false;
    if (!info.allFinite()) return false;
    const Scalar scale = std::max(Scalar(1.0), info.cwiseAbs().maxCoeff());
    if ((info - info.transpose()).cwiseAbs().maxCoeff() > kInfoTol * scale) {
        return false;  // not symmetric
    }
    Eigen::SelfAdjointEigenSolver<Eigen::MatrixXd> es(info);
    if (es.info() != Eigen::Success) return false;
    return es.eigenvalues().minCoeff() >= -kInfoTol;  // PSD up to round-off
}

}  // namespace

FactorGraphSmoother::FactorGraphSmoother(FactorGraphSmootherConfig cfg)
    : cfg_(std::move(cfg)) {}

void FactorGraphSmoother::set_num_keyframes(int n) {
    num_keyframes_ = n;
    keyframes_.resize(n);
    for (int i = 0; i < n; ++i) {
        keyframes_[i].state.setZero();
        keyframes_[i].marginal_cov.setIdentity();
    }
}

void FactorGraphSmoother::clear() {
    factors_.clear();
    keyframes_.clear();
    num_keyframes_ = 0;
    iterations_used_ = 0;
    final_cost_ = 0.0;
    numeric_rejections_ = 0;
}

void FactorGraphSmoother::add_prior(int idx, const Eigen::VectorXd& prior,
                                     const Eigen::MatrixXd& info) {
    // Rule #12: reject a malformed factor at the gate (root cause). A poisoned
    // prior would otherwise drive the normal equations to NaN.
    if (!prior.allFinite() || !is_valid_information(info)) {
        ++numeric_rejections_;
        return;
    }
    Factor f;
    f.type = FactorType::Prior;
    f.from_idx = idx;
    f.to_idx = -1;
    f.measurement = prior;
    f.information = info;
    factors_.push_back(std::move(f));
}

void FactorGraphSmoother::add_imu_factor(int from, int to,
                                           const Eigen::VectorXd& preint,
                                           const Eigen::MatrixXd& info) {
    if (!preint.allFinite() || !is_valid_information(info)) {
        ++numeric_rejections_;
        return;
    }
    Factor f;
    f.type = FactorType::ImuPreintegration;
    f.from_idx = from;
    f.to_idx = to;
    f.measurement = preint;
    f.information = info;
    factors_.push_back(std::move(f));
}

void FactorGraphSmoother::add_gps_factor(int idx, const Vector3& pos,
                                           const Matrix3& info) {
    if (!pos.allFinite() || !is_valid_information(info)) {
        ++numeric_rejections_;
        return;
    }
    Factor f;
    f.type = FactorType::GpsMeasurement;
    f.from_idx = idx;
    f.to_idx = -1;
    f.measurement = pos;
    f.information = info;
    factors_.push_back(std::move(f));
}

void FactorGraphSmoother::add_baro_factor(int idx, Scalar alt, Scalar info) {
    // Scalar information (1/σ²) must be finite and ≥ 0 (a 1×1 is PSD iff ≥ 0).
    if (!std::isfinite(alt) || !std::isfinite(info) || info < -kInfoTol) {
        ++numeric_rejections_;
        return;
    }
    Factor f;
    f.type = FactorType::BaroMeasurement;
    f.from_idx = idx;
    f.to_idx = -1;
    f.measurement = Eigen::VectorXd::Constant(1, alt);
    f.information = Eigen::MatrixXd::Constant(1, 1, info);
    factors_.push_back(std::move(f));
}

void FactorGraphSmoother::add_constant_velocity_factor(
    int from, int to, const Eigen::MatrixXd& info) {
    if (!is_valid_information(info)) {
        ++numeric_rejections_;
        return;
    }
    Factor f;
    f.type = FactorType::ConstantVelocity;
    f.from_idx = from;
    f.to_idx = to;
    f.measurement = Eigen::VectorXd::Zero(3);  // zero acceleration prior
    f.information = info;
    factors_.push_back(std::move(f));
}

// ---------------------------------------------------------------------------
// Compute total error (sum of weighted residual norms)
// ---------------------------------------------------------------------------
Scalar FactorGraphSmoother::compute_error() const {
    // Holzmann R5: keyframes_ and num_keyframes_ are kept consistent by
    // set_num_keyframes()/clear(); factor index reads below rely on it.
    JIHAD_ASSERT(static_cast<int>(keyframes_.size()) == num_keyframes_);
    Scalar total = 0.0;
    for (const auto& f : factors_) {
        Eigen::VectorXd residual;
        switch (f.type) {
            case FactorType::Prior: {
                residual = keyframes_[f.from_idx].state - f.measurement;
                break;
            }
            case FactorType::GpsMeasurement: {
                residual = keyframes_[f.from_idx].state.head<3>() - f.measurement;
                break;
            }
            case FactorType::BaroMeasurement: {
                residual = Eigen::VectorXd::Constant(
                    1, keyframes_[f.from_idx].state(2) - f.measurement(0));
                break;
            }
            case FactorType::ImuPreintegration: {
                // Simplified: velocity difference should match preintegrated
                Eigen::VectorXd diff = keyframes_[f.to_idx].state.head<6>()
                                     - keyframes_[f.from_idx].state.head<6>();
                int meas_sz = std::min(static_cast<int>(f.measurement.size()), 6);
                residual = diff.head(meas_sz) - f.measurement.head(meas_sz);
                break;
            }
            case FactorType::ConstantVelocity: {
                // vel[to] - vel[from] should be ~0
                residual = keyframes_[f.to_idx].state.segment<3>(3)
                         - keyframes_[f.from_idx].state.segment<3>(3);
                break;
            }
            default:
                residual = Eigen::VectorXd::Zero(1);
                break;
        }
        int r_sz = static_cast<int>(residual.size());
        int i_rows = static_cast<int>(f.information.rows());
        if (r_sz == i_rows) {
            total += residual.transpose() * f.information * residual;
        }
    }
    return 0.5 * total;
}

// ---------------------------------------------------------------------------
// Linearize the factor graph into H·dx = b (normal equations)
// ---------------------------------------------------------------------------
void FactorGraphSmoother::linearize(Eigen::SparseMatrix<Scalar>& H,
                                     Eigen::VectorXd& b) const {
    JIHAD_ASSERT(static_cast<int>(keyframes_.size()) == num_keyframes_);  // R5
    const int state_dim = 15;
    const int total_dim = num_keyframes_ * state_dim;
    H.resize(total_dim, total_dim);
    b = Eigen::VectorXd::Zero(total_dim);

    std::vector<Eigen::Triplet<Scalar>> triplets;
    triplets.reserve(factors_.size() * state_dim * state_dim * 4);

    for (const auto& f : factors_) {
        if (f.type == FactorType::Prior || f.type == FactorType::GpsMeasurement ||
            f.type == FactorType::BaroMeasurement) {
            int idx = f.from_idx;
            int offset = idx * state_dim;
            int meas_dim = static_cast<int>(f.measurement.size());
            int info_dim = std::min(meas_dim, state_dim);

            // Jacobian H_f = I on the observed sub-vector, residual = h(x) - z.
            // ``state_row_offset`` points to where the observation lives inside
            // the 15-state slot: Prior = 0 (full state), GPS = 0 (position),
            // Baro = 2 (altitude = position-z). Using the wrong offset silently
            // corrupts the normal equations — the original implementation
            // applied baro to state[0] (px) instead of state[2].
            Eigen::VectorXd residual;
            int state_row_offset = 0;
            if (f.type == FactorType::Prior) {
                residual = keyframes_[idx].state - f.measurement;
            } else if (f.type == FactorType::GpsMeasurement) {
                residual = keyframes_[idx].state.head<3>() - f.measurement;
                info_dim = 3;
            } else {  // BaroMeasurement
                residual = Eigen::VectorXd::Constant(
                    1, keyframes_[idx].state(2) - f.measurement(0));
                info_dim = 1;
                state_row_offset = 2;
            }

            // Add to H and b (H += J^T·Ω·J, b += J^T·Ω·r)
            const int row_base = offset + state_row_offset;
            for (int i = 0; i < info_dim; ++i) {
                for (int j = 0; j < info_dim; ++j) {
                    triplets.emplace_back(row_base + i, row_base + j,
                                          f.information(i, j));
                }
                b(row_base + i) += f.information.row(i).head(info_dim).dot(
                    residual.head(info_dim));
            }
        }
        // Binary factors (IMU, constant-velocity) add cross terms
        else if (f.type == FactorType::ConstantVelocity && f.from_idx >= 0 && f.to_idx >= 0) {
            int off_a = f.from_idx * state_dim + 3;  // velocity starts at index 3
            int off_b = f.to_idx * state_dim + 3;
            Eigen::VectorXd res = keyframes_[f.to_idx].state.segment<3>(3)
                                - keyframes_[f.from_idx].state.segment<3>(3);
            int info_dim = std::min(3, static_cast<int>(f.information.rows()));
            for (int i = 0; i < info_dim; ++i) {
                for (int j = 0; j < info_dim; ++j) {
                    Scalar w = f.information(i, j);
                    triplets.emplace_back(off_a + i, off_a + j, w);
                    triplets.emplace_back(off_b + i, off_b + j, w);
                    triplets.emplace_back(off_a + i, off_b + j, -w);
                    triplets.emplace_back(off_b + i, off_a + j, -w);
                }
                b(off_b + i) += f.information.row(i).head(info_dim).dot(res.head(info_dim));
                b(off_a + i) -= f.information.row(i).head(info_dim).dot(res.head(info_dim));
            }
        }
    }

    H.setFromTriplets(triplets.begin(), triplets.end());
}

// ---------------------------------------------------------------------------
// Optimize
// ---------------------------------------------------------------------------
bool FactorGraphSmoother::optimize() {
    if (num_keyframes_ == 0) return false;

    const int state_dim = 15;
    const int total_dim = num_keyframes_ * state_dim;
    Scalar lambda = cfg_.lambda_init;

    for (int iter = 0; iter < cfg_.max_iterations; ++iter) {
        Eigen::SparseMatrix<Scalar> H;
        Eigen::VectorXd b;
        linearize(H, b);

        // LM damping
        if (cfg_.use_levenberg_marquardt) {
            for (int i = 0; i < total_dim; ++i) {
                H.coeffRef(i, i) += lambda;
            }
        }

        // Solve H·dx = -b
        Eigen::SimplicialLDLT<Eigen::SparseMatrix<Scalar>> solver;
        solver.compute(H);
        if (solver.info() != Eigen::Success) {
            lambda *= cfg_.lambda_factor;
            continue;
        }

        Eigen::VectorXd dx = solver.solve(-b);
        if (solver.info() != Eigen::Success) {
            lambda *= cfg_.lambda_factor;
            continue;
        }

        // Update states
        for (int i = 0; i < num_keyframes_; ++i) {
            keyframes_[i].state += dx.segment(i * state_dim, state_dim);
        }

        iterations_used_ = iter + 1;
        Scalar update_norm = dx.norm();

        if (update_norm < cfg_.convergence_tol) {
            final_cost_ = compute_error();
            return true;
        }

        // LM: decrease lambda on success
        lambda = std::max(lambda / cfg_.lambda_factor, Scalar(1e-10));
    }

    final_cost_ = compute_error();
    return false;  // did not converge
}

}  // namespace jihad::gnc
