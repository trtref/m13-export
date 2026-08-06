/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// h_infinity_controller_design.cpp — host-only LQG/LTR default factory.
//
// CATEGORY: design_only
// Rule #6 (AGENTS.md §1): `HInfControllerParams::make_lqg_default` is the
// only function in the HInfController family that calls `design_lqg_ltr`
// (which in turn calls `solve_dare`, the throwing DARE wrapper now living
// in `dare_throwing.cpp::design_only`). The runtime `compute()` only needs
// the pre-computed (A_K, B_K, C_K, D_K) LTI realisation — it never calls
// DARE.
//
// J-R7.3.4b split (2026-06-02): this file is the third matching half of
// the DARE-throwing-out-of-flight refactor (the first two: `dare_throwing
// .cpp` + `lqr_controller_design.cpp`). Before the split, `make_lqg_
// default` lived alongside the runtime `compute()` in `h_infinity_
// controller.cpp` (CATEGORY: flight_optional), so the flight library
// silently linked `design_lqg_ltr` → `solve_dare` → the throwing DARE
// wrapper. The fix mirrors the LqrController split: factory moves to
// design, runtime stays in flight, and the flight library is now self-
// consistent with zero references to the throwing DARE solver.
//
// What stays in `h_infinity_controller.cpp` (flight_optional):
//   • throwing ctor `HInfController(HInfControllerParams)`  (NO DARE — only
//     shape + finiteness validation via JIHAD_THROW_OR_TRAP which becomes
//     __builtin_trap on -fno-exceptions builds, no `solve_dare` pull-in)
//   • set_schedule, build_state_error, compute  (the hot path)
//
// What moves here (design_only):
//   • HInfControllerParams::make_lqg_default  (calls design_lqg_ltr → DARE)
//
// @req SR-CTL-HINF-001, SR-CTL-HINF-002, SR-CTL-HINF-003
// @req SR-CTL-HINF-004, SR-CTL-HINF-005
// @req SR-FLIGHT-SPLIT-001 — J-R7.3.4b

#include "jihad/common/no_exceptions.hpp"
#include "jihad/design/ltr_recovery.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"

#include <Eigen/Core>

namespace jihad::gnc {

namespace {

// Mirrored from h_infinity_controller.cpp — both TUs share the same
// state-vector contract (x = [δθ ; ω] ∈ ℝ⁶, u = M_body ∈ ℝ³).
constexpr int kStateDim = 6;
constexpr int kInputDim = 3;

}  // namespace

// ---------------------------------------------------------------------------
// Default factory — LQG/LTR on the canonical 6-state unit-inertia plant.
//
// Plant model (matches LqrControllerParams::make_default):
//   A_p = [[I, dt·I]; [0, I]],   B_p = [[0]; [dt·I]]
//   C_p = I (full state observed)
//
// Cost / noise weights:
//   Q_lqr   = diag(2,2,2, 1,1,1)
//   R_lqr   = 0.1·I
//   Q_w     = 0.01·I       (small nominal process noise)
//   R_v     = 0.1·I        (small measurement noise)
//   ρ       = caller-supplied recovery parameter
//
// LTR controller realisation (Stevens-Lewis 3rd ed. §6.5):
//   A_K = A_p − B_p·K − L·C_p
//   B_K = L
//   C_K = −K
//   D_K = 0
// ---------------------------------------------------------------------------
HInfControllerParams HInfControllerParams::make_lqg_default(Scalar dt,
                                                              Scalar rho) {
    const int n = kStateDim;
    const int m = kInputDim;
    const int p = kStateDim;          // full-state observation

    // Plant.
    Eigen::MatrixXd A(n, n);
    A.setIdentity();
    A.block<3, 3>(0, 3) = dt * Eigen::Matrix3d::Identity();

    Eigen::MatrixXd B(n, m);
    B.setZero();
    B.block<3, 3>(3, 0) = dt * Eigen::Matrix3d::Identity();

    Eigen::MatrixXd C = Eigen::MatrixXd::Identity(p, n);

    // Cost + noise.
    Eigen::MatrixXd Q_lqr = Eigen::MatrixXd::Identity(n, n);
    Q_lqr(0, 0) = 2.0;
    Q_lqr(1, 1) = 2.0;
    Q_lqr(2, 2) = 2.0;
    Eigen::MatrixXd R_lqr = 0.1 * Eigen::MatrixXd::Identity(m, m);
    Eigen::MatrixXd Q_w = 0.01 * Eigen::MatrixXd::Identity(n, n);
    Eigen::MatrixXd R_v = 0.1 * Eigen::MatrixXd::Identity(p, p);

    jihad::design::LtrSpec spec;
    spec.A = A;
    spec.B = B;
    spec.C = C;
    spec.Q_lqr = Q_lqr;
    spec.R_lqr = R_lqr;
    spec.Q_w = Q_w;
    spec.R_v = R_v;
    spec.rho = rho;

    const auto res = jihad::design::design_lqg_ltr(spec);

    HInfControllerParams pr;
    pr.A_K = A - B * res.K - res.L * C;       // n × n
    pr.B_K = res.L;                            // n × p
    pr.C_K = -res.K;                            // m × n
    pr.D_K = Eigen::MatrixXd::Zero(m, p);       // m × p
    pr.moment_max = Vector3(0.5, 5.0, 5.0);
    return pr;
}

}  // namespace jihad::gnc
