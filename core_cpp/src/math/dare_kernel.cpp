/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// dare_kernel.cpp — hardened offline DARE solver kernel.
//
// CATEGORY: design_only
// Rule #6: Riccati design is performed offline. A noexcept status surface does
// not make an unbounded eigen/iteration solver flight-safe. Both this kernel
// and the throwing wrapper belong to `jihad_core_design`; flight consumes only
// signed K/P gain-table anchors. The binary-level gate rejects every DARE
// symbol from `jihad_core_flight`.
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-002, SR-CTL-LQR-003
// @req SR-CTL-LQR-LOADER-003 — R7.3.3c
// @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b
//
// Success means more than a small fixed-point step. Before `Ok`, this TU
// verifies the standard existence assumptions and the returned solution:
// Q/P PSD, R/inner PD and conditioned, PBH stabilisability/detectability,
// symplectic-pencil separation, the unregularised DARE residual, and strict
// Schur stability of A-BK. Output remains untouched on every failure.

#include "jihad/math/dare.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <Eigen/Cholesky>
#include <Eigen/Eigenvalues>
#include <Eigen/LU>
#include <Eigen/QR>

#include <algorithm>
#include <cmath>
#include <complex>
#include <limits>
#include <utility>

namespace jihad::math {

namespace {

// Symmetrise. The fixed-point update can drift O(eps) off symmetry after
// thousands of iterations; the LQR feedback law silently uses only the
// symmetric part, but P being asymmetric biases the residual norm. Folding
// (P + P^T)/2 each step keeps both clean.
inline Eigen::MatrixXd symmetrise(const Eigen::MatrixXd& M) {
    return Scalar{0.5} * (M + M.transpose());
}

inline bool is_finite(const Eigen::MatrixXd& M) {
    return M.allFinite();
}

// R7.3.3c — noexcept predicate variants. The legacy throwing helpers
// (require_*) wrap these and add diagnostic messages; the noexcept path
// returns DareStatus instead. Centralising the check logic keeps the two
// surfaces bit-identical.
inline bool is_square(const Eigen::MatrixXd& M) noexcept {
    return M.rows() == M.cols();
}

inline bool is_symmetric(const Eigen::MatrixXd& M, Scalar tolerance) noexcept {
    return M.isApprox(M.transpose(), tolerance);
}

bool options_are_valid(const DareOptions& opts) noexcept {
    return opts.max_iterations > 0 &&
           std::isfinite(opts.tolerance) && opts.tolerance > Scalar{0} &&
           std::isfinite(opts.regulariser_eps) &&
           opts.regulariser_eps > Scalar{0} &&
           std::isfinite(opts.max_condition_number) &&
           opts.max_condition_number > Scalar{1} &&
           std::isfinite(opts.psd_tolerance) && opts.psd_tolerance >= Scalar{0} &&
           std::isfinite(opts.rank_tolerance) && opts.rank_tolerance > Scalar{0} &&
           std::isfinite(opts.unit_circle_tolerance) &&
           opts.unit_circle_tolerance > Scalar{0} &&
           std::isfinite(opts.stability_margin) &&
           opts.stability_margin > Scalar{0} && opts.stability_margin < Scalar{1} &&
           std::isfinite(opts.equation_residual_tolerance) &&
           opts.equation_residual_tolerance > Scalar{0};
}

struct SymmetricSpectrum {
    bool success = false;
    Scalar minimum = Scalar{0};
    Scalar maximum = Scalar{0};
    Eigen::MatrixXd eigenvectors;
    Eigen::VectorXd eigenvalues;
};

SymmetricSpectrum symmetric_spectrum(const Eigen::MatrixXd& matrix) {
    SymmetricSpectrum result;
    Eigen::SelfAdjointEigenSolver<Eigen::MatrixXd> solver(matrix);
    if (solver.info() != Eigen::Success || !solver.eigenvalues().allFinite()) {
        return result;
    }
    result.success = true;
    result.minimum = solver.eigenvalues().minCoeff();
    result.maximum = solver.eigenvalues().maxCoeff();
    result.eigenvectors = solver.eigenvectors();
    result.eigenvalues = solver.eigenvalues();
    return result;
}

bool is_positive_semidefinite(const SymmetricSpectrum& spectrum,
                              Scalar tolerance) noexcept {
    if (!spectrum.success) {
        return false;
    }
    const Scalar scale = std::max(Scalar{1}, std::abs(spectrum.maximum));
    return spectrum.minimum >= -tolerance * scale;
}

bool is_positive_definite(const SymmetricSpectrum& spectrum) noexcept {
    return spectrum.success && spectrum.minimum > Scalar{0};
}

bool is_well_conditioned(const SymmetricSpectrum& spectrum,
                         Scalar max_condition_number) noexcept {
    if (!is_positive_definite(spectrum)) {
        return false;
    }
    const Scalar condition = spectrum.maximum / spectrum.minimum;
    return std::isfinite(condition) && condition <= max_condition_number;
}

bool full_row_rank(const Eigen::MatrixXcd& matrix,
                   Eigen::Index expected_rank,
                   Scalar threshold) {
    Eigen::FullPivLU<Eigen::MatrixXcd> lu(matrix);
    lu.setThreshold(threshold);
    return lu.rank() == expected_rank;
}

bool full_column_rank(const Eigen::MatrixXcd& matrix,
                      Eigen::Index expected_rank,
                      Scalar threshold) {
    Eigen::FullPivLU<Eigen::MatrixXcd> lu(matrix);
    lu.setThreshold(threshold);
    return lu.rank() == expected_rank;
}

DareStatus validate_stabilisability_detectability(
    const Eigen::MatrixXd& A,
    const Eigen::MatrixXd& B,
    const SymmetricSpectrum& q_spectrum,
    const DareOptions& opts) {
    Eigen::ComplexEigenSolver<Eigen::MatrixXd> eigen_solver(A, false);
    if (eigen_solver.info() != Eigen::Success ||
        !eigen_solver.eigenvalues().allFinite()) {
        return DareStatus::SystemEigenAnalysisFailed;
    }

    Eigen::VectorXd q_sqrt_values =
        q_spectrum.eigenvalues.cwiseMax(Scalar{0}).cwiseSqrt();
    const Eigen::MatrixXd q_sqrt =
        q_spectrum.eigenvectors * q_sqrt_values.asDiagonal() *
        q_spectrum.eigenvectors.transpose();
    const Eigen::Index n = A.rows();

    for (Eigen::Index i = 0; i < eigen_solver.eigenvalues().size(); ++i) {
        const std::complex<Scalar> lambda = eigen_solver.eigenvalues()(i);
        if (std::abs(lambda) < Scalar{1} - opts.stability_margin) {
            continue;
        }

        Eigen::MatrixXcd controllability(n, n + B.cols());
        controllability.leftCols(n) =
            lambda * Eigen::MatrixXcd::Identity(n, n) - A.cast<std::complex<Scalar>>();
        controllability.rightCols(B.cols()) = B.cast<std::complex<Scalar>>();
        if (!full_row_rank(controllability, n, opts.rank_tolerance)) {
            return DareStatus::PairNotStabilisable;
        }

        Eigen::MatrixXcd observability(n + q_sqrt.rows(), n);
        observability.topRows(n) =
            lambda * Eigen::MatrixXcd::Identity(n, n) - A.cast<std::complex<Scalar>>();
        observability.bottomRows(q_sqrt.rows()) =
            q_sqrt.cast<std::complex<Scalar>>();
        if (!full_column_rank(observability, n, opts.rank_tolerance)) {
            return DareStatus::PairNotDetectable;
        }
    }
    return DareStatus::Ok;
}

DareStatus validate_symplectic_pencil(const Eigen::MatrixXd& A,
                                       const Eigen::MatrixXd& B,
                                       const Eigen::MatrixXd& Q,
                                       const Eigen::MatrixXd& R,
                                       const DareOptions& opts) {
    const Eigen::Index n = A.rows();
    const Eigen::Index m = B.cols();
    const Eigen::Index pencil_size = 2 * n + m;
    Eigen::MatrixXd H = Eigen::MatrixXd::Zero(pencil_size, pencil_size);
    Eigen::MatrixXd J = Eigen::MatrixXd::Zero(pencil_size, pencil_size);

    // Extended symplectic pencil used by scipy.linalg.solve_discrete_are
    // for E=I and cross-weight S=0.
    H.block(0, 0, n, n) = A;
    H.block(0, 2 * n, n, m) = B;
    H.block(n, 0, n, n) = -Q;
    H.block(n, n, n, n).setIdentity();
    H.block(2 * n, 2 * n, m, m) = R;

    J.block(0, 0, n, n).setIdentity();
    J.block(0, 2 * n, n, m) = B;
    J.block(n, n, n, n) = A.transpose();
    J.block(2 * n, n, m, n) = -B.transpose();

    // The last m columns encode algebraic input constraints, not dynamic
    // modes. Deflate them before QZ (van Dooren's extended-pencil method;
    // the same step used by scipy.linalg.solve_discrete_are). Analysing the
    // raw (2n+m)-pencil produces spurious unit-circle eigenvalues and rejects
    // valid stabilisable systems.
    Eigen::HouseholderQR<Eigen::MatrixXd> qr(H.rightCols(m));
    const Eigen::MatrixXd q_full =
        qr.householderQ() * Eigen::MatrixXd::Identity(pencil_size, pencil_size);
    const Eigen::MatrixXd q_deflate = q_full.rightCols(2 * n);
    const Eigen::MatrixXd H_deflated =
        q_deflate.transpose() * H.leftCols(2 * n);
    const Eigen::MatrixXd J_deflated =
        q_deflate.transpose() * J.leftCols(2 * n);

    Eigen::GeneralizedEigenSolver<Eigen::MatrixXd> solver(
        H_deflated, J_deflated, false);
    if (solver.info() != Eigen::Success) {
        return DareStatus::SymplecticPencilEigenFailure;
    }
    const auto alphas = solver.alphas();
    const auto betas = solver.betas();
    bool saw_finite_eigenvalue = false;
    for (Eigen::Index i = 0; i < alphas.size(); ++i) {
        const Scalar beta_scale =
            std::max(Scalar{1}, static_cast<Scalar>(std::abs(alphas(i))));
        if (std::abs(betas(i)) <= opts.regulariser_eps * beta_scale) {
            continue;  // Infinite generalized eigenvalue.
        }
        const std::complex<Scalar> lambda = alphas(i) / betas(i);
        if (!std::isfinite(lambda.real()) || !std::isfinite(lambda.imag())) {
            return DareStatus::SymplecticPencilEigenFailure;
        }
        saw_finite_eigenvalue = true;
        if (std::abs(std::abs(lambda) - Scalar{1}) <=
            opts.unit_circle_tolerance) {
            return DareStatus::SymplecticPencilNearUnitCircle;
        }
    }
    return saw_finite_eigenvalue ? DareStatus::Ok
                                 : DareStatus::SymplecticPencilEigenFailure;
}

}  // namespace

// ---------------------------------------------------------------------------
// R7.3.3c — try_solve_dare — noexcept kernel.
//
// All validation is short-circuited at the FIRST failure; the `out` struct
// is left untouched on every failure path.
// ---------------------------------------------------------------------------
DareStatus try_solve_dare(const Eigen::MatrixXd& A,
                           const Eigen::MatrixXd& B,
                           const Eigen::MatrixXd& Q,
                           const Eigen::MatrixXd& R,
                           const DareOptions& opts,
                           DareResult* out) noexcept {
    if (out == nullptr) {
        return DareStatus::NullOutput;
    }

    if (!options_are_valid(opts)) {
        return DareStatus::InvalidOptions;
    }

    // ---- shape + sanity checks ------------------------------------
    if (!is_square(A)) {
        return DareStatus::ANotSquare;
    }
    const auto n = A.rows();
    if (n == 0 || B.cols() == 0) {
        return DareStatus::EmptySystem;
    }
    if (B.rows() != n) {
        return DareStatus::BRowsMismatch;
    }
    const auto m = B.cols();
    if (Q.rows() != n || Q.cols() != n) {
        return DareStatus::QShapeMismatch;
    }
    if (R.rows() != m || R.cols() != m) {
        return DareStatus::RShapeMismatch;
    }
    if (!is_finite(A) || !is_finite(B) ||
        !is_finite(Q) || !is_finite(R)) {
        return DareStatus::NonFiniteInputs;
    }
    if (!is_square(Q)) {  // Q already shape-checked above, but defensive
        return DareStatus::QShapeMismatch;
    }
    if (!is_symmetric(Q, opts.psd_tolerance)) {
        return DareStatus::QNotSymmetric;
    }
    if (!is_square(R)) {
        return DareStatus::RShapeMismatch;
    }
    if (!is_symmetric(R, opts.psd_tolerance)) {
        return DareStatus::RNotSymmetric;
    }

    const SymmetricSpectrum q_spectrum = symmetric_spectrum(symmetrise(Q));
    if (!is_positive_semidefinite(q_spectrum, opts.psd_tolerance)) {
        return DareStatus::QNotPositiveSemidefinite;
    }
    const SymmetricSpectrum r_spectrum = symmetric_spectrum(symmetrise(R));
    if (!is_positive_definite(r_spectrum)) {
        return DareStatus::RNotPositiveDefinite;
    }
    if (!is_well_conditioned(r_spectrum, opts.max_condition_number)) {
        return DareStatus::RIllConditioned;
    }

    const DareStatus pair_status = validate_stabilisability_detectability(
        A, B, q_spectrum, opts);
    if (pair_status != DareStatus::Ok) {
        return pair_status;
    }
    const DareStatus pencil_status =
        validate_symplectic_pencil(A, B, Q, R, opts);
    if (pencil_status != DareStatus::Ok) {
        return pencil_status;
    }

    // ---- fixed-point iteration ------------------------------------
    Eigen::MatrixXd P = symmetrise(Q);  // P₀ = Q (PSD)
    Eigen::MatrixXd P_next(n, n);
    Eigen::MatrixXd inner(m, m);
    Eigen::MatrixXd BtP(m, n);

    for (int k = 0; k < opts.max_iterations; ++k) {
        BtP.noalias() = B.transpose() * P;
        inner.noalias() = R + BtP * B;

        const Scalar inner_norm = inner.norm();
        if (!std::isfinite(inner_norm)) {
            return DareStatus::InnerSystemNonFinite;
        }

        const SymmetricSpectrum inner_spectrum =
            symmetric_spectrum(symmetrise(inner));
        if (!is_positive_definite(inner_spectrum)) {
            return DareStatus::InnerSystemNotPositiveDefinite;
        }
        if (!is_well_conditioned(inner_spectrum,
                                 opts.max_condition_number)) {
            return DareStatus::InnerSystemIllConditioned;
        }

        Eigen::LDLT<Eigen::MatrixXd> ldlt(inner);
        if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
            return DareStatus::InnerSystemSingular;
        }
        const Eigen::MatrixXd X = ldlt.solve(BtP * A);
        if (!X.allFinite()) {
            return DareStatus::InnerSystemNonFinite;
        }

        P_next.noalias() = A.transpose() * P * A
                          - (A.transpose() * P * B) * X
                          + Q;
        P_next = symmetrise(P_next);

        const Scalar residual = (P_next - P).norm();
        P.swap(P_next);

        if (!std::isfinite(residual)) {
            return DareStatus::ResidualNonFinite;
        }

        if (residual <= opts.tolerance) {
            // Recompute K from the unregularised equation, then validate the
            // candidate as a stabilising DARE solution before publishing it.
            BtP.noalias() = B.transpose() * P;
            inner.noalias() = R + BtP * B;
            const SymmetricSpectrum final_inner_spectrum =
                symmetric_spectrum(symmetrise(inner));
            if (!is_positive_definite(final_inner_spectrum)) {
                return DareStatus::InnerSystemNotPositiveDefinite;
            }
            if (!is_well_conditioned(final_inner_spectrum,
                                     opts.max_condition_number)) {
                return DareStatus::InnerSystemIllConditioned;
            }
            Eigen::LDLT<Eigen::MatrixXd> ldlt2(inner);
            if (ldlt2.info() != Eigen::Success || !ldlt2.isPositive()) {
                return DareStatus::KRecoveryFailed;
            }
            Eigen::MatrixXd K = ldlt2.solve(BtP * A);
            if (!K.allFinite()) {
                return DareStatus::GainNonFinite;
            }

            const SymmetricSpectrum p_spectrum = symmetric_spectrum(P);
            if (!is_positive_semidefinite(p_spectrum, opts.psd_tolerance)) {
                return DareStatus::SolutionNotPositiveSemidefinite;
            }

            const Eigen::MatrixXd equation_residual =
                A.transpose() * P * A -
                (A.transpose() * P * B) * K + Q - P;
            const Scalar equation_residual_norm = equation_residual.norm();
            if (!std::isfinite(equation_residual_norm)) {
                return DareStatus::ResidualNonFinite;
            }
            const Scalar equation_scale =
                std::max(Scalar{1}, P.norm() + Q.norm() +
                                      (A.transpose() * P * A).norm());
            if (equation_residual_norm >
                opts.equation_residual_tolerance * equation_scale) {
                return DareStatus::SolutionResidualTooLarge;
            }

            const Eigen::MatrixXd closed_loop = A - B * K;
            Eigen::ComplexEigenSolver<Eigen::MatrixXd> closed_loop_solver(
                closed_loop, false);
            if (closed_loop_solver.info() != Eigen::Success ||
                !closed_loop_solver.eigenvalues().allFinite()) {
                return DareStatus::ClosedLoopEigenFailure;
            }
            Scalar spectral_radius = Scalar{0};
            for (Eigen::Index i = 0;
                 i < closed_loop_solver.eigenvalues().size(); ++i) {
                spectral_radius = std::max(
                    spectral_radius,
                    static_cast<Scalar>(
                        std::abs(closed_loop_solver.eigenvalues()(i))));
            }
            if (!std::isfinite(spectral_radius) ||
                spectral_radius >= Scalar{1} - opts.stability_margin) {
                return DareStatus::ClosedLoopNotStable;
            }

            DareResult candidate;
            candidate.P = std::move(P);
            candidate.K = std::move(K);
            candidate.iterations = k + 1;
            candidate.residual_norm = equation_residual_norm;
            candidate.converged = true;
            *out = std::move(candidate);
            return DareStatus::Ok;
        }
    }

    return DareStatus::IterationCapExceeded;
}

// ---------------------------------------------------------------------------
// dare_status_name — diagnostic helper. Stable strings, never null.
//
// Lives in the design kernel TU beside `try_solve_dare`; neither symbol is
// reachable from a flight binary.
// ---------------------------------------------------------------------------
const char* dare_status_name(DareStatus s) noexcept {
    switch (s) {
        case DareStatus::Ok:                   return "DareStatus::Ok";
        case DareStatus::NullOutput:           return "DareStatus::NullOutput";
        case DareStatus::ANotSquare:           return "DareStatus::ANotSquare";
        case DareStatus::BRowsMismatch:        return "DareStatus::BRowsMismatch";
        case DareStatus::QShapeMismatch:       return "DareStatus::QShapeMismatch";
        case DareStatus::RShapeMismatch:       return "DareStatus::RShapeMismatch";
        case DareStatus::NonFiniteInputs:      return "DareStatus::NonFiniteInputs";
        case DareStatus::QNotSymmetric:        return "DareStatus::QNotSymmetric";
        case DareStatus::RNotSymmetric:        return "DareStatus::RNotSymmetric";
        case DareStatus::RNotPositiveDefinite: return "DareStatus::RNotPositiveDefinite";
        case DareStatus::InnerSystemNonFinite: return "DareStatus::InnerSystemNonFinite";
        case DareStatus::InnerSystemSingular:  return "DareStatus::InnerSystemSingular";
        case DareStatus::ResidualNonFinite:    return "DareStatus::ResidualNonFinite";
        case DareStatus::KRecoveryFailed:      return "DareStatus::KRecoveryFailed";
        case DareStatus::IterationCapExceeded: return "DareStatus::IterationCapExceeded";
        case DareStatus::InvalidOptions:       return "DareStatus::InvalidOptions";
        case DareStatus::EmptySystem:          return "DareStatus::EmptySystem";
        case DareStatus::QNotPositiveSemidefinite:
            return "DareStatus::QNotPositiveSemidefinite";
        case DareStatus::RIllConditioned:       return "DareStatus::RIllConditioned";
        case DareStatus::SystemEigenAnalysisFailed:
            return "DareStatus::SystemEigenAnalysisFailed";
        case DareStatus::PairNotStabilisable:  return "DareStatus::PairNotStabilisable";
        case DareStatus::PairNotDetectable:    return "DareStatus::PairNotDetectable";
        case DareStatus::SymplecticPencilEigenFailure:
            return "DareStatus::SymplecticPencilEigenFailure";
        case DareStatus::SymplecticPencilNearUnitCircle:
            return "DareStatus::SymplecticPencilNearUnitCircle";
        case DareStatus::InnerSystemNotPositiveDefinite:
            return "DareStatus::InnerSystemNotPositiveDefinite";
        case DareStatus::InnerSystemIllConditioned:
            return "DareStatus::InnerSystemIllConditioned";
        case DareStatus::GainNonFinite:        return "DareStatus::GainNonFinite";
        case DareStatus::SolutionNotPositiveSemidefinite:
            return "DareStatus::SolutionNotPositiveSemidefinite";
        case DareStatus::SolutionResidualTooLarge:
            return "DareStatus::SolutionResidualTooLarge";
        case DareStatus::ClosedLoopEigenFailure:
            return "DareStatus::ClosedLoopEigenFailure";
        case DareStatus::ClosedLoopNotStable:  return "DareStatus::ClosedLoopNotStable";
    }
    return "DareStatus::Unknown";
}

}  // namespace jihad::math
