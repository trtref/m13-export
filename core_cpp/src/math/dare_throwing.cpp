/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// dare_throwing.cpp — legacy throwing `solve_dare` wrapper.
//
// CATEGORY: design_only
// Rule #6 (AGENTS.md §1): the throwing API is a HOST-ONLY convenience for
// the ~50 design-tool tests that expect `DareInputError` / `DareConvergence
// Error` exceptions on the failure paths. It maps the noexcept kernel's
// `DareStatus` enum onto the same exception spectrum the pre-R7.3.3c
// implementation produced, so substring-matching tests keep passing.
//
// J-R7.3.4b split (2026-06-02): the throwing wrapper now lives in its OWN
// translation unit so it can be excluded from `jihad_core_flight`. The
// hardened kernel is design-only too: offline gain generation owns all DARE
// work, while flight links only the gain-table loader.
//
// The matching `lqr_controller_design.cpp` split moves the throwing
// `LqrController(LqrControllerParams)` ctor + `recompute_gain()` into the
// design library, so the flight library is fully self-consistent.
//
// CI gate `tools/check_no_dare_in_flight_binary.py` runs `nm` on the
// flight static library + asserts:
//   • `solve_dare`              — NOT present  (this TU, design_only)
//   • `recompute_gain`          — NOT present  (lqr_controller_design.cpp)
//   • throwing `LqrController(LqrControllerParams)` ctor — NOT present
//   • `try_solve_dare`          — NOT present  (dare_kernel.cpp, design_only)
//   • `dare_status_name`        — NOT present  (dare_kernel.cpp, design_only)
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-002, SR-CTL-LQR-003
// @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b

#include "jihad/math/dare.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <sstream>

namespace jihad::math {

// ---------------------------------------------------------------------------
// Legacy throwing API — thin wrapper around try_solve_dare.
//
// Each DareStatus value maps onto the same diagnostic message the
// pre-R7.3.3c implementation produced, so callers that match on substring
// keep matching. The wrapper itself is the ONLY place in the DARE family
// that throws after R7.3.3c — the iteration kernel is noexcept.
// ---------------------------------------------------------------------------
DareResult solve_dare(const Eigen::MatrixXd& A, const Eigen::MatrixXd& B,
                       const Eigen::MatrixXd& Q, const Eigen::MatrixXd& R,
                       const DareOptions& opts) {
    DareResult out;
    const DareStatus status = try_solve_dare(A, B, Q, R, opts, &out);

    if (status == DareStatus::Ok) {
        return out;
    }

    // Input-validation failures → DareInputError
    switch (status) {
        case DareStatus::NullOutput:
            // Cannot happen — we pass &out above. Fall through to generic
            // input error so the compiler stops warning.
            [[fallthrough]];
        case DareStatus::ANotSquare: {
            std::ostringstream oss;
            oss << "DARE: A must be square; got "
                << A.rows() << "x" << A.cols();
            JIHAD_THROW_OR_TRAP(DareInputError(oss.str()));
        }
        case DareStatus::BRowsMismatch: {
            std::ostringstream oss;
            oss << "DARE: B has " << B.rows()
                << " rows; expected n=" << A.rows();
            JIHAD_THROW_OR_TRAP(DareInputError(oss.str()));
        }
        case DareStatus::QShapeMismatch: {
            std::ostringstream oss;
            oss << "DARE: Q must be " << A.rows() << "x" << A.rows()
                << "; got " << Q.rows() << "x" << Q.cols();
            JIHAD_THROW_OR_TRAP(DareInputError(oss.str()));
        }
        case DareStatus::RShapeMismatch: {
            std::ostringstream oss;
            oss << "DARE: R must be " << B.cols() << "x" << B.cols()
                << "; got " << R.rows() << "x" << R.cols();
            JIHAD_THROW_OR_TRAP(DareInputError(oss.str()));
        }
        case DareStatus::NonFiniteInputs:
            JIHAD_THROW_OR_TRAP(DareInputError("DARE: A, B, Q, R must be finite"));
            break;
        case DareStatus::QNotSymmetric:
            JIHAD_THROW_OR_TRAP(DareInputError("DARE: Q must be symmetric"));
            break;
        case DareStatus::RNotSymmetric:
            JIHAD_THROW_OR_TRAP(DareInputError("DARE: R must be symmetric"));
            break;
        case DareStatus::RNotPositiveDefinite:
            JIHAD_THROW_OR_TRAP(DareInputError("DARE: R must be positive definite"));
            break;
        case DareStatus::InvalidOptions:
            JIHAD_THROW_OR_TRAP(DareInputError(
                "DARE: solver options must be finite and within their declared domains"));
            break;
        case DareStatus::EmptySystem:
            JIHAD_THROW_OR_TRAP(DareInputError(
                "DARE: A and B must describe a non-empty system"));
            break;
        case DareStatus::QNotPositiveSemidefinite:
            JIHAD_THROW_OR_TRAP(DareInputError(
                "DARE: Q must be positive semidefinite"));
            break;
        case DareStatus::RIllConditioned:
            JIHAD_THROW_OR_TRAP(DareInputError(
                "DARE: R is too ill-conditioned for a trustworthy solution"));
            break;

        // Convergence failures → DareConvergenceError
        case DareStatus::InnerSystemNonFinite:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: iterate produced non-finite inner system"));
            break;
        case DareStatus::InnerSystemSingular:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: inner system became singular during iteration"));
            break;
        case DareStatus::ResidualNonFinite:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: residual became non-finite — model likely "
                "non-stabilisable"));
            break;
        case DareStatus::KRecoveryFailed:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: K-recovery factorisation failed"));
            break;
        case DareStatus::IterationCapExceeded: {
            std::ostringstream oss;
            oss << "DARE: failed to converge in " << opts.max_iterations
                << " iterations";
            JIHAD_THROW_OR_TRAP(DareConvergenceError(oss.str()));
        }
        case DareStatus::SystemEigenAnalysisFailed:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: system eigenvalue analysis failed"));
            break;
        case DareStatus::PairNotStabilisable:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: (A,B) has an uncontrollable unstable mode"));
            break;
        case DareStatus::PairNotDetectable:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: (A,sqrt(Q)) has an unobservable unstable mode"));
            break;
        case DareStatus::SymplecticPencilEigenFailure:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: symplectic-pencil eigenvalue analysis failed"));
            break;
        case DareStatus::SymplecticPencilNearUnitCircle:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: symplectic-pencil eigenvalues are too close to the unit circle"));
            break;
        case DareStatus::InnerSystemNotPositiveDefinite:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: R+B^T P B is not positive definite"));
            break;
        case DareStatus::InnerSystemIllConditioned:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: R+B^T P B is too ill-conditioned"));
            break;
        case DareStatus::GainNonFinite:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: recovered gain contains NaN or Inf"));
            break;
        case DareStatus::SolutionNotPositiveSemidefinite:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: candidate P is not positive semidefinite"));
            break;
        case DareStatus::SolutionResidualTooLarge:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: candidate does not satisfy the Riccati equation"));
            break;
        case DareStatus::ClosedLoopEigenFailure:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: closed-loop eigenvalue analysis failed"));
            break;
        case DareStatus::ClosedLoopNotStable:
            JIHAD_THROW_OR_TRAP(DareConvergenceError(
                "DARE: candidate gain does not make A-BK Schur-stable"));
            break;
        case DareStatus::Ok:
            // Already handled above; included for switch completeness.
            return out;
    }

    // Unreachable — every DareStatus value above either returns or throws.
    // The unreachable hint keeps -Wreturn-type quiet.
    __builtin_unreachable();  // allow-portability: exhaustiveness hint; std::unreachable() is C++23 (toolchain not yet on baseline) — MOCK_DEBT::portability-dare-unreachable
}

}  // namespace jihad::math
