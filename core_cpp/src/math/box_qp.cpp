// SPDX-License-Identifier: Apache-2.0
//
// Implementation of the box-constrained QP solver (ADMM splitting).
// See box_qp.hpp for the algorithmic + design rationale.
//
// @req SR-MAT-QP-001, SR-MAT-QP-002, SR-MAT-QP-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/math/box_qp.hpp"

#include <Eigen/Dense>  // Eigen::LDLT — explicit, not via common/types.hpp (Rule #15)
#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::math {

namespace {

void require_square(const Eigen::MatrixXd& M, const char* name) {
    if (M.rows() != M.cols()) {
        std::ostringstream oss;
        oss << "solve_box_qp: " << name
            << " must be square; got " << M.rows() << "x" << M.cols();
        JIHAD_THROW_OR_TRAP(BoxQpInputError(oss.str()));
    }
}

void require_finite(const Eigen::MatrixXd& M, const char* name) {
    if (!M.allFinite()) {
        std::ostringstream oss;
        oss << "solve_box_qp: " << name << " contains non-finite entries";
        JIHAD_THROW_OR_TRAP(BoxQpInputError(oss.str()));
    }
}

void require_finite(const Eigen::VectorXd& v, const char* name) {
    if (!v.allFinite()) {
        std::ostringstream oss;
        oss << "solve_box_qp: " << name << " contains non-finite entries";
        JIHAD_THROW_OR_TRAP(BoxQpInputError(oss.str()));
    }
}

}  // namespace

BoxQpResult solve_box_qp(const Eigen::MatrixXd& P,
                          const Eigen::VectorXd& q,
                          const Eigen::VectorXd& lb,
                          const Eigen::VectorXd& ub,
                          const Eigen::VectorXd& x_warm,
                          const BoxQpOptions& opts) {
    // ---------------------------------------------------------------
    // Input validation.
    // ---------------------------------------------------------------
    require_square(P, "P");
    require_finite(P, "P");
    require_finite(q, "q");
    require_finite(lb, "lb");
    require_finite(ub, "ub");

    const Eigen::Index n = P.rows();
    if (q.size() != n || lb.size() != n || ub.size() != n) {
        std::ostringstream oss;
        oss << "solve_box_qp: dimension mismatch; P is " << n << "x" << n
            << ", q is " << q.size()
            << ", lb is " << lb.size()
            << ", ub is " << ub.size();
        JIHAD_THROW_OR_TRAP(BoxQpInputError(oss.str()));
    }

    if (opts.rho <= 0.0) {
        JIHAD_THROW_OR_TRAP(BoxQpInputError("solve_box_qp: rho must be positive"));
    }
    if (opts.eps_pri < 0.0 || opts.eps_dual < 0.0) {
        JIHAD_THROW_OR_TRAP(BoxQpInputError("solve_box_qp: tolerances must be non-negative"));
    }
    if (opts.max_iters < 1) {
        JIHAD_THROW_OR_TRAP(BoxQpInputError("solve_box_qp: max_iters must be ≥ 1"));
    }

    for (Eigen::Index i = 0; i < n; ++i) {
        if (lb(i) > ub(i)) {
            std::ostringstream oss;
            oss << "solve_box_qp: lb(" << i << ") = " << lb(i)
                << " exceeds ub(" << i << ") = " << ub(i);
            JIHAD_THROW_OR_TRAP(BoxQpInputError(oss.str()));
        }
    }

    // Symmetrise P numerically (ADMM derivation assumes P symmetric).
    // Matches OSQP's preprocess step; cheap and stabilises corner
    // cases where the caller produced P from a least-squares product
    // with FP noise on the upper/lower triangles.
    const Eigen::MatrixXd P_sym = Scalar{0.5} * (P + P.transpose());

    if (x_warm.size() != 0 && x_warm.size() != n) {
        std::ostringstream oss;
        oss << "solve_box_qp: x_warm has wrong size " << x_warm.size()
            << "; expected 0 (cold start) or " << n;
        JIHAD_THROW_OR_TRAP(BoxQpInputError(oss.str()));
    }

    BoxQpResult res;
    res.x.setZero(n);
    res.z.setZero(n);
    res.y.setZero(n);

    // Warm start if provided; project into the box up-front to
    // guarantee z is feasible from iteration 0.
    if (x_warm.size() == n) {
        res.x = x_warm;
        res.z = x_warm.cwiseMax(lb).cwiseMin(ub);
    } else {
        // Cold start: pick the projection of zero (i.e. clip 0 to box).
        res.z = Eigen::VectorXd::Zero(n).cwiseMax(lb).cwiseMin(ub);
    }

    // ---------------------------------------------------------------
    // Fast path: if P is numerically zero, the QP collapses to
    //   min qᵀ x   s.t. lb ≤ x ≤ ub
    // which is solved by per-component clipping of −sign(q)·∞.
    // ---------------------------------------------------------------
    if (P_sym.norm() < opts.tiny_p_norm) {
        for (Eigen::Index i = 0; i < n; ++i) {
            if (q(i) > 0.0) {
                res.z(i) = lb(i);
            } else if (q(i) < 0.0) {
                res.z(i) = ub(i);
            } else {
                res.z(i) = std::clamp(Scalar{0}, lb(i), ub(i));
            }
        }
        res.x = res.z;
        res.iterations = 0;
        res.converged = true;
        res.primal_residual = 0.0;
        res.dual_residual = 0.0;
        return res;
    }

    // ---------------------------------------------------------------
    // Pre-factor M = P + ρI  (one LDLT per solve_box_qp call).
    // ---------------------------------------------------------------
    Eigen::MatrixXd M = P_sym;
    for (Eigen::Index i = 0; i < n; ++i) {
        M(i, i) += opts.rho;
    }
    Eigen::LDLT<Eigen::MatrixXd> ldlt(M);
    if (ldlt.info() != Eigen::Success) {
        // Should not happen because P ⪰ 0 and ρ > 0 ⇒ M ≻ 0; but
        // surface it cleanly if Eigen disagrees.
        JIHAD_THROW_OR_TRAP(BoxQpInputError(
            "solve_box_qp: LDLT factorisation of (P + ρI) failed"));
    }

    // ---------------------------------------------------------------
    // ADMM iteration.
    // ---------------------------------------------------------------
    Eigen::VectorXd z_prev = res.z;
    for (int k = 0; k < opts.max_iters; ++k) {
        // Linear solve: x = M⁻¹ (ρ z − ρ y − q)
        const Eigen::VectorXd rhs = opts.rho * (res.z - res.y) - q;
        res.x = ldlt.solve(rhs);

        // Projection: z = clip(x + y, lb, ub)
        z_prev = res.z;
        res.z = (res.x + res.y).cwiseMax(lb).cwiseMin(ub);

        // Dual update: y = y + (x − z)
        res.y += res.x - res.z;

        // Residuals (∞-norm)
        const Scalar pri = (res.x - res.z).cwiseAbs().maxCoeff();
        const Scalar dual = opts.rho * (res.z - z_prev).cwiseAbs().maxCoeff();

        res.iterations = k + 1;
        res.primal_residual = pri;
        res.dual_residual = dual;

        if (pri < opts.eps_pri && dual < opts.eps_dual) {
            res.converged = true;
            return res;
        }
    }

    // Max iterations exhausted — return best iterate so far,
    // unconverged.  Caller decides whether to use it.
    res.converged = false;
    return res;
}

}  // namespace jihad::math
