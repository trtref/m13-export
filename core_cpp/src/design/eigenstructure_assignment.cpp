// SPDX-License-Identifier: Apache-2.0
//
// Implementation of the Stevens §5.2 / Andry-Shapiro-Chung
// output-feedback eigenstructure assignment algorithm.  See header
// for the design references.
//
// @req SR-DSN-EIG-001, SR-DSN-EIG-002, SR-DSN-EIG-003, SR-DSN-EIG-004
//
// CATEGORY: design_only

#include "jihad/design/eigenstructure_assignment.hpp"

#include <Eigen/Dense>
#include <Eigen/Eigenvalues>
#include <Eigen/SVD>

#include <algorithm>
#include <cmath>
#include <complex>
#include <sstream>

namespace jihad::design {

namespace {

using Cplx = std::complex<Scalar>;
using MatrixCd = Eigen::MatrixXcd;
using VectorCd = Eigen::VectorXcd;

// Pseudo-inverse of a complex matrix via Jacobi SVD.  Used to project
// the desired eigenvector onto the column span of N_x.
MatrixCd pseudo_inverse(const MatrixCd& M, Scalar tol_rel = 1e-12) {
    Eigen::JacobiSVD<MatrixCd> svd(M, Eigen::ComputeThinU | Eigen::ComputeThinV);
    const auto& s = svd.singularValues();
    const Scalar tol = tol_rel * (s.size() > 0 ? s(0) : Scalar{0});
    Eigen::VectorXd s_inv(s.size());
    for (int i = 0; i < s.size(); ++i) {
        s_inv(i) = (s(i) > tol) ? Scalar{1} / s(i) : Scalar{0};
    }
    return svd.matrixV() * s_inv.asDiagonal() * svd.matrixU().adjoint();
}

// Compute the kernel of a complex matrix M (m × q) via SVD: columns of
// V corresponding to singular values below `tol_rel · s_max`.  Returns
// a (q × k) matrix whose columns span the kernel.
MatrixCd null_space(const MatrixCd& M, Scalar tol_rel = 1e-9) {
    Eigen::JacobiSVD<MatrixCd> svd(M, Eigen::ComputeFullV);
    const auto& s = svd.singularValues();
    const Scalar s_max = (s.size() > 0) ? s(0) : Scalar{0};
    const Scalar tol = tol_rel * s_max;
    int rank = 0;
    for (int i = 0; i < s.size(); ++i) {
        if (s(i) > tol) ++rank;
    }
    const auto& V = svd.matrixV();
    const int n_cols = static_cast<int>(V.cols());
    if (rank >= n_cols) {
        return MatrixCd(n_cols, 0);
    }
    return V.rightCols(n_cols - rank);
}

// cos(angle(a, b)) = |⟨a, b⟩| / (‖a‖·‖b‖) for complex vectors.
Scalar projection_cosine(const VectorCd& a, const VectorCd& b) {
    const Scalar na = a.norm();
    const Scalar nb = b.norm();
    if (na <= Scalar{0} || nb <= Scalar{0}) return Scalar{0};
    return std::abs(a.dot(b)) / (na * nb);
}

}  // namespace

EigenstructureResult assign_eigenstructure_output_feedback(
    const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
    const Eigen::MatrixXd& C, const EigenstructureSpec& spec) {
    // ------------------------------------------------------------------
    // 1. Dimension validation.
    // ------------------------------------------------------------------
    const int n = static_cast<int>(A.rows());
    if (A.cols() != n) {
        throw EigenstructureError(
            "assign_eigenstructure: A must be square");
    }
    if (B.rows() != n) {
        throw EigenstructureError(
            "assign_eigenstructure: B must have A.rows() rows");
    }
    if (C.cols() != n) {
        throw EigenstructureError(
            "assign_eigenstructure: C must have A.rows() columns");
    }
    const int m = static_cast<int>(B.cols());
    const int p = static_cast<int>(C.rows());

    if (static_cast<int>(spec.desired_eigenvalues.size()) != n ||
        static_cast<int>(spec.desired_eigenvectors.size()) != n) {
        throw EigenstructureError(
            "assign_eigenstructure: spec must contain exactly n entries "
            "(one desired eigenvalue + eigenvector per closed-loop mode)");
    }

    // ------------------------------------------------------------------
    // 2. For each mode, compute (v_i, ω_i) by projecting v_d_i onto
    //    the null-space of [λ_i I − A | B].
    // ------------------------------------------------------------------
    MatrixCd V(n, n);
    MatrixCd Omega(m, n);
    std::vector<Scalar> projection_quality(n, Scalar{0});

    for (int i = 0; i < n; ++i) {
        const Cplx       lambda = spec.desired_eigenvalues[i];
        const VectorCd&  v_d    = spec.desired_eigenvectors[i];

        if (v_d.size() != n) {
            std::ostringstream oss;
            oss << "assign_eigenstructure: desired_eigenvectors[" << i
                << "] has size " << v_d.size() << ", expected " << n;
            throw EigenstructureError(oss.str());
        }
        if (!v_d.allFinite() || v_d.norm() == Scalar{0}) {
            std::ostringstream oss;
            oss << "assign_eigenstructure: desired_eigenvectors[" << i
                << "] must be finite and non-zero";
            throw EigenstructureError(oss.str());
        }

        // Build M = [λ I − A | B], a complex (n × (n+m)) matrix.
        MatrixCd M(n, n + m);
        M.leftCols(n)  = MatrixCd(lambda * MatrixCd::Identity(n, n)
                                    - A.cast<Cplx>());
        M.rightCols(m) = B.cast<Cplx>();

        // Kernel: ((n+m) × q) where q ≥ m.
        const MatrixCd N = null_space(M);
        if (N.cols() == 0) {
            std::ostringstream oss;
            oss << "assign_eigenstructure: kernel of [λ_"
                << i << " I − A | B] is empty (numerically) — "
                << "the requested eigenvalue is unreachable from u";
            throw EigenstructureError(oss.str());
        }

        // Partition N = [N_x ; N_u].
        const MatrixCd N_x = N.topRows(n);
        const MatrixCd N_u = N.bottomRows(m);

        // Best achievable v: project v_d onto column span of N_x.
        // Coefficients: c = pinv(N_x) · v_d.  Then v = N_x · c, ω = N_u · c.
        const VectorCd c = pseudo_inverse(N_x) * v_d;
        const VectorCd v_i     = N_x * c;
        const VectorCd omega_i = N_u * c;

        V.col(i)     = v_i;
        Omega.col(i) = omega_i;
        projection_quality[i] = projection_cosine(v_i, v_d);
    }

    // ------------------------------------------------------------------
    // 3. K · (CV) = Ω  ⇒  K = Ω · pinv(CV)   (complex arithmetic).
    //    Use SVD-based pinv so a near-singular CV degrades gracefully.
    // ------------------------------------------------------------------
    const MatrixCd CV     = C.cast<Cplx>() * V;
    const MatrixCd CV_inv = pseudo_inverse(CV);
    const MatrixCd K_complex = Omega * CV_inv;

    // ------------------------------------------------------------------
    // 4. Real-valued K: imaginary part must be near zero.  A non-zero
    //    imag part means the user supplied an unpaired complex
    //    eigenvalue, or paired them with non-conjugate eigenvectors.
    // ------------------------------------------------------------------
    const Scalar imag_resid = K_complex.imag().cwiseAbs().maxCoeff();
    if (imag_resid > spec.imag_tolerance) {
        std::ostringstream oss;
        oss << "assign_eigenstructure: imaginary residual on K is "
            << imag_resid << " (> tolerance " << spec.imag_tolerance
            << ") — complex eigenvalues likely unpaired or eigenvectors "
            << "not conjugate";
        throw EigenstructureError(oss.str());
    }

    // ------------------------------------------------------------------
    // 5. Pack result + recover achieved eigenvalues from A − B·K·C.
    // ------------------------------------------------------------------
    EigenstructureResult result;
    result.K          = K_complex.real();
    result.V_achieved = V;
    result.projection_quality = projection_quality;

    const Eigen::MatrixXd A_cl = A - B * result.K * C;
    Eigen::EigenSolver<Eigen::MatrixXd> es(A_cl);
    result.achieved_eigenvalues.reserve(n);
    for (int i = 0; i < n; ++i) {
        result.achieved_eigenvalues.push_back(es.eigenvalues()(i));
    }
    std::sort(result.achieved_eigenvalues.begin(),
                result.achieved_eigenvalues.end(),
                [](const Cplx& a, const Cplx& b) {
                    return a.real() < b.real();
                });

    result.feasible = std::all_of(
        projection_quality.begin(), projection_quality.end(),
        [&](Scalar q) { return q >= spec.projection_warning_threshold; });

    (void)p;  // p only used implicitly via C dimensions in CV
    return result;
}

}  // namespace jihad::design
