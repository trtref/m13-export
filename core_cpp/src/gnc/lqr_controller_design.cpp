/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// lqr_controller_design.cpp — throwing host-only LqrController surface.
//
// CATEGORY: design_only
// Rule #6 (AGENTS.md §1): the throwing `LqrController(LqrControllerParams)`
// ctor + `recompute_gain()` method are HOST-ONLY conveniences for design
// tools (Monte Carlo studio, gain scheduling, fleet retuning, host tests)
// that want exceptions on the failure paths. Flight binaries get the same
// class declaration from `lqr_controller.hpp` BUT link only the table-backed
// implementations in `lqr_controller.cpp` (`load_from_table`, `compute`,
// `set_schedule`, `build_state_error`) — every DARE-backed symbol is
// design-only, regardless of whether it throws.
// ctor + `recompute_gain` symbols are UNDEFINED in flight builds, so any
// attempt to instantiate the throwing ctor in flight code is a LINKER
// ERROR. Rule #13 fail-loud + Rule #6 source-set classification, machine-
// enforced by `tools/check_no_dare_in_flight_binary.py`.
//
// J-R7.3.4b split (2026-06-02): this file is the matching half of `dare_
// throwing.cpp`. Before the split, the throwing ctor lived alongside the
// noexcept paths in `lqr_controller.cpp` (CATEGORY: flight_optional), so
// the flight library SILENTLY linked `recompute_gain()` → `solve_dare()`
// → the entire throwing DARE wrapper. The dare.cpp header comment named
// the split explicitly: "R7.3.4b will split this file: the noexcept
// kernel stays `flight_optional`, the throwing wrapper moves to a
// separate TU tagged `design_only`." This file is that follow-through.
//
// What stays in flight (`lqr_controller.cpp` slim):
//   • LqrController() = default                  (header default)
//   • LqrControllerParams::make_default          (pure constants, no DARE)
//   • LqrController::load_from_table             (noexcept, flight path)
//   • LqrController::build_state_error
//   • LqrController::set_schedule
//   • LqrController::compute                     (the hot path)
//
// What moves here (design only):
//   • LqrController::LqrController(LqrControllerParams)  (throwing ctor)
//   • LqrController::recompute_gain()                    (calls solve_dare)
//   • LqrController::try_from_params                      (calls try_solve_dare)
//
// @req SR-CTL-LQR-001, SR-CTL-LQR-004, SR-CTL-LQR-005
// @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b

#include "jihad/gnc/lqr_controller.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/math/dare.hpp"

#include <sstream>
#include <utility>

namespace jihad::gnc {

namespace {

// State-vector contract: x = [δθ ; ω] ∈ ℝ⁶, u = M_body ∈ ℝ³.
// Mirrored from lqr_controller.cpp because the throwing ctor needs the
// same shape checks. Keeping a local copy avoids exposing kStateDim /
// kInputDim as public symbols — both TUs see the same constants.
constexpr int kStateDim = 6;
constexpr int kInputDim = 3;

inline bool has_shape(const Eigen::MatrixXd& M, int rows, int cols) noexcept {
    return M.rows() == rows && M.cols() == cols;
}

// Throwing variant — host-only. Calls JIHAD_THROW_OR_TRAP which is `throw`
// on the host (with exceptions) and `__builtin_trap` on `-fno-exceptions`
// builds. Since this whole TU is design_only / host-only, the host path
// is the only one ever exercised in practice — the trap branch exists for
// build-time consistency, not runtime reachability.
void require_shape(const Eigen::MatrixXd& M, int rows, int cols,
                    const char* name) {
    if (!has_shape(M, rows, cols)) {
        std::ostringstream oss;
        oss << "LqrController: " << name << " must be "
            << rows << "x" << cols
            << "; got " << M.rows() << "x" << M.cols();
        JIHAD_THROW_OR_TRAP(LqrConfigError(oss.str()));
    }
}

LqrError lqr_error_from_dare_status(jihad::math::DareStatus status) noexcept {
    switch (status) {
        case jihad::math::DareStatus::Ok:
            return LqrError::Ok;
        case jihad::math::DareStatus::PairNotStabilisable:
        case jihad::math::DareStatus::PairNotDetectable:
        case jihad::math::DareStatus::SymplecticPencilNearUnitCircle:
        case jihad::math::DareStatus::ClosedLoopNotStable:
        case jihad::math::DareStatus::ANotSquare:
        case jihad::math::DareStatus::BRowsMismatch:
        case jihad::math::DareStatus::QShapeMismatch:
        case jihad::math::DareStatus::RShapeMismatch:
        case jihad::math::DareStatus::NonFiniteInputs:
        case jihad::math::DareStatus::QNotSymmetric:
        case jihad::math::DareStatus::RNotSymmetric:
        case jihad::math::DareStatus::RNotPositiveDefinite:
        case jihad::math::DareStatus::InvalidOptions:
        case jihad::math::DareStatus::EmptySystem:
        case jihad::math::DareStatus::QNotPositiveSemidefinite:
        case jihad::math::DareStatus::RIllConditioned:
            return LqrError::NonStabilisable;
        case jihad::math::DareStatus::NullOutput:
        case jihad::math::DareStatus::InnerSystemNonFinite:
        case jihad::math::DareStatus::InnerSystemSingular:
        case jihad::math::DareStatus::ResidualNonFinite:
        case jihad::math::DareStatus::KRecoveryFailed:
        case jihad::math::DareStatus::IterationCapExceeded:
        case jihad::math::DareStatus::SystemEigenAnalysisFailed:
        case jihad::math::DareStatus::SymplecticPencilEigenFailure:
        case jihad::math::DareStatus::InnerSystemNotPositiveDefinite:
        case jihad::math::DareStatus::InnerSystemIllConditioned:
        case jihad::math::DareStatus::GainNonFinite:
        case jihad::math::DareStatus::SolutionNotPositiveSemidefinite:
        case jihad::math::DareStatus::SolutionResidualTooLarge:
        case jihad::math::DareStatus::ClosedLoopEigenFailure:
            return LqrError::SolverDidNotConverge;
        default:
            return LqrError::SolverDidNotConverge;
    }
}

}  // namespace

LqrError LqrController::try_from_params(LqrControllerParams params,
                                         LqrController* out) noexcept {
    if (out == nullptr) {
        return LqrError::NullOutput;
    }
    if (!has_shape(params.A, kStateDim, kStateDim) ||
        !has_shape(params.B, kStateDim, kInputDim) ||
        !has_shape(params.Q, kStateDim, kStateDim) ||
        !has_shape(params.R, kInputDim, kInputDim)) {
        return LqrError::BadParamShape;
    }

    jihad::math::DareResult result;
    const jihad::math::DareStatus status = jihad::math::try_solve_dare(
        params.A, params.B, params.Q, params.R, params.dare_opts, &result);
    if (status != jihad::math::DareStatus::Ok) {
        return lqr_error_from_dare_status(status);
    }

    out->p_ = std::move(params);
    out->K_ = std::move(result.K);
    out->P_ = std::move(result.P);
    out->dare_iterations_ = result.iterations;
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// Throwing constructor — design-tool convenience.
//
// Validates shapes (throws LqrConfigError on mismatch), then runs DARE via
// the throwing `solve_dare` wrapper which lives in `dare_throwing.cpp`
// (CATEGORY: design_only). Flight code MUST use `LqrController::
// try_from_params` (noexcept, uses `try_solve_dare` kernel directly) or
// `LqrController::load_from_table` (noexcept, gain-table path) instead.
// ---------------------------------------------------------------------------
LqrController::LqrController(LqrControllerParams params)
    : p_(std::move(params)) {
    require_shape(p_.A, kStateDim, kStateDim, "A");
    require_shape(p_.B, kStateDim, kInputDim, "B");
    require_shape(p_.Q, kStateDim, kStateDim, "Q");
    require_shape(p_.R, kInputDim, kInputDim, "R");
    recompute_gain();
}

// ---------------------------------------------------------------------------
// recompute_gain — pulls a fresh K from the throwing DARE solver.
//
// CATEGORY: design_only. Used by gain-scheduling host tools to refresh K
// between flight phases without re-allocating the controller. Flight code
// must use the noexcept `try_from_params` path (which uses `try_solve_
// dare` directly) or pre-computed gain tables (`load_from_table`) instead.
// ---------------------------------------------------------------------------
void LqrController::recompute_gain() {
    auto res = jihad::math::solve_dare(p_.A, p_.B, p_.Q, p_.R, p_.dare_opts);
    P_ = res.P;
    K_ = res.K;
    dare_iterations_ = res.iterations;
}

}  // namespace jihad::gnc
