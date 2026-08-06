/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of Doyle-Stein Loop Transfer Recovery.  See header
// for the design references.
//
// @req SR-DSN-LTR-001, SR-DSN-LTR-002, SR-DSN-LTR-003
//
// CATEGORY: design_only
// Rule #6 (AGENTS.md §1): LTR/LQG-LTR loop transfer recovery is a DESIGN-TIME
// synthesis procedure (Stein-Athans 1987) — not a runtime control loop. The
// implementation uses try/catch + throws `LtrDesignError` on failure, which
// only compiles when exceptions are enabled (= host / design tools), not on
// the ARM / WASM flight targets that build with `-fno-exceptions`.
//
// J-R7.3.4b (2026-06-02): re-tagged from `flight_optional` to `design_only`
// because this file's `solve_dare` calls keep `jihad_core_flight` linked
// to the throwing DARE wrapper (now in `dare_throwing.cpp`, also
// `design_only`). The honest taxonomy: LTR-recovery is part of the offline
// gain-design pipeline; the produced K matrix lands in `gain_table.bin`
// and the flight binary loads it via `LqrController::load_from_table`.

#include "jihad/design/ltr_recovery.hpp"

#include "jihad/math/dare.hpp"

#include <Eigen/Dense>

#include <sstream>

namespace jihad::design {

LtrResult design_lqg_ltr(const LtrSpec& spec) {
    // ------------------------------------------------------------------
    // 1. Dimension validation.
    // ------------------------------------------------------------------
    const Eigen::Index n = spec.A.rows();
    if (spec.A.cols() != n) {
        throw LtrDesignError("design_lqg_ltr: A must be square");
    }
    if (spec.B.rows() != n) {
        throw LtrDesignError("design_lqg_ltr: B.rows() must equal A.rows()");
    }
    if (spec.C.cols() != n) {
        throw LtrDesignError(
            "design_lqg_ltr: C.cols() must equal A.rows()");
    }
    const Eigen::Index m = spec.B.cols();
    const Eigen::Index p = spec.C.rows();

    if (spec.Q_lqr.rows() != n || spec.Q_lqr.cols() != n) {
        throw LtrDesignError(
            "design_lqg_ltr: Q_lqr must be n × n");
    }
    if (spec.R_lqr.rows() != m || spec.R_lqr.cols() != m) {
        throw LtrDesignError(
            "design_lqg_ltr: R_lqr must be m × m");
    }
    if (spec.Q_w.rows() != n || spec.Q_w.cols() != n) {
        throw LtrDesignError(
            "design_lqg_ltr: Q_w must be n × n");
    }
    if (spec.R_v.rows() != p || spec.R_v.cols() != p) {
        throw LtrDesignError(
            "design_lqg_ltr: R_v must be p × p");
    }
    if (spec.rho < Scalar{0}) {
        std::ostringstream oss;
        oss << "design_lqg_ltr: rho must be ≥ 0 (got " << spec.rho << ")";
        throw LtrDesignError(oss.str());
    }

    // ------------------------------------------------------------------
    // 2. LQR gain via DARE.
    // ------------------------------------------------------------------
    jihad::math::DareResult ctrl_dare;
    try {
        ctrl_dare = jihad::math::solve_dare(
            spec.A, spec.B, spec.Q_lqr, spec.R_lqr);
    } catch (const std::exception& e) {
        throw LtrDesignError(
            std::string("design_lqg_ltr: control DARE failed: ") +
            e.what());
    }

    // ------------------------------------------------------------------
    // 3. Augmented process noise Q_w_aug = Q_w + ρ · B · Bᵀ.
    // ------------------------------------------------------------------
    const Eigen::MatrixXd Q_w_aug =
        spec.Q_w + spec.rho * (spec.B * spec.B.transpose());

    // ------------------------------------------------------------------
    // 4. Filter Riccati via dual DARE.
    //    Filter: M = AMAᵀ + Q_w_aug − AMCᵀ(R_v + CMCᵀ)⁻¹CMAᵀ
    //    is solved by substituting (A → Aᵀ, B → Cᵀ, Q → Q_w_aug, R → R_v).
    //    The DARE solver returns P which equals M.
    // ------------------------------------------------------------------
    jihad::math::DareResult filt_dare;
    try {
        filt_dare = jihad::math::solve_dare(
            spec.A.transpose(), spec.C.transpose(), Q_w_aug, spec.R_v);
    } catch (const std::exception& e) {
        throw LtrDesignError(
            std::string("design_lqg_ltr: filter DARE failed: ") +
            e.what());
    }

    const Eigen::MatrixXd M = filt_dare.P;

    // ------------------------------------------------------------------
    // 5. Kalman gain (a-posteriori form).
    //    L = M · Cᵀ · (R_v + C · M · Cᵀ)⁻¹.
    // ------------------------------------------------------------------
    const Eigen::MatrixXd S = spec.R_v + spec.C * M * spec.C.transpose();
    Eigen::FullPivLU<Eigen::MatrixXd> lu(S);
    if (!lu.isInvertible()) {
        throw LtrDesignError(
            "design_lqg_ltr: (R_v + C·M·Cᵀ) is singular — "
            "R_v likely non-PD or C·M·Cᵀ degenerate");
    }
    const Eigen::MatrixXd L = M * spec.C.transpose() * lu.inverse();

    // ------------------------------------------------------------------
    // 6. Pack result.
    // ------------------------------------------------------------------
    LtrResult result;
    result.K = ctrl_dare.K;
    result.L = L;
    result.P = ctrl_dare.P;
    result.M = M;
    result.Q_w_aug = Q_w_aug;
    result.control_dare_iters = ctrl_dare.iterations;
    result.filter_dare_iters  = filt_dare.iterations;
    result.control_residual   = ctrl_dare.residual_norm;
    result.filter_residual    = filt_dare.residual_norm;

    (void)p;
    return result;
}

}  // namespace jihad::design
