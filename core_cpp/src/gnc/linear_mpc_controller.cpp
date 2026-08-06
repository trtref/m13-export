/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of LinearMpcController.  See linear_mpc_controller.hpp
// for the design rationale and the condensed-MPC derivation.
//
// @req SR-CTL-MPC-001, SR-CTL-MPC-002, SR-CTL-MPC-003
// @req SR-CTL-MPC-004, SR-CTL-MPC-005
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"  // J-R-CTRL-1-WIRE-linear-mpc
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46)

#include <algorithm>
#include <sstream>

namespace jihad::gnc {

namespace {

// Same six-state / three-input contract as LqrController.
constexpr int kStateDim = 6;
constexpr int kInputDim = 3;

void require_shape(const Eigen::MatrixXd& M, int rows, int cols,
                    const char* name) {
    if (M.rows() != rows || M.cols() != cols) {
        std::ostringstream oss;
        oss << "LinearMpcController: " << name << " must be "
            << rows << "x" << cols
            << "; got " << M.rows() << "x" << M.cols();
        JIHAD_THROW_OR_TRAP(LinearMpcConfigError(oss.str()));
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// Default factory — matches LqrControllerParams::make_default exactly so
// the parity test can share a model.
// ---------------------------------------------------------------------------
LinearMpcParams LinearMpcParams::make_default(Scalar dt) {
    LinearMpcParams p;

    Eigen::MatrixXd A(kStateDim, kStateDim);
    A.setIdentity();
    A.block<3, 3>(0, 3) = dt * Eigen::Matrix3d::Identity();

    Eigen::MatrixXd B(kStateDim, kInputDim);
    B.setZero();
    B.block<3, 3>(3, 0) = dt * Eigen::Matrix3d::Identity();

    p.A = A;
    p.B = B;
    p.Q = Eigen::MatrixXd::Identity(kStateDim, kStateDim);
    // Penalise attitude error twice as much as rate (same as LQR
    // default) — keeps the parity test clean.
    p.Q(0, 0) = 2.0;
    p.Q(1, 1) = 2.0;
    p.Q(2, 2) = 2.0;
    p.R = 0.1 * Eigen::MatrixXd::Identity(kInputDim, kInputDim);
    p.Q_terminal = Eigen::MatrixXd();   // empty → Q is reused
    p.horizon = 10;
    return p;
}

// ---------------------------------------------------------------------------
// Constructor.
// ---------------------------------------------------------------------------
LinearMpcController::LinearMpcController(LinearMpcParams params)
    : p_(std::move(params)) {
    require_shape(p_.A, kStateDim, kStateDim, "A");
    require_shape(p_.B, kStateDim, kInputDim, "B");
    require_shape(p_.Q, kStateDim, kStateDim, "Q");
    require_shape(p_.R, kInputDim, kInputDim, "R");
    if (p_.Q_terminal.size() != 0) {
        require_shape(p_.Q_terminal, kStateDim, kStateDim, "Q_terminal");
    }
    if (p_.horizon < 1) {
        std::ostringstream oss;
        oss << "LinearMpcController: horizon must be ≥ 1; got " << p_.horizon;
        JIHAD_THROW_OR_TRAP(LinearMpcConfigError(oss.str()));
    }
    for (int i = 0; i < 3; ++i) {
        if (p_.moment_max(i) <= 0.0) {
            std::ostringstream oss;
            oss << "LinearMpcController: moment_max(" << i
                << ") must be positive; got " << p_.moment_max(i);
            JIHAD_THROW_OR_TRAP(LinearMpcConfigError(oss.str()));
        }
    }
    rebuild_prediction();
}

// J-R-CTRL-1 (Rule #46) — legacy abstract path still warns + stashes
// when an UNKNOWN scheduler type is installed. The per-family overload
// `set_schedule(LinearMpcScheduler2D)` (added J-R-CTRL-1-WIRE-linear-mpc)
// writes `scheduler_` below instead, which IS consumed each tick for
// the integral-output-correction trio.
void LinearMpcController::set_schedule(const IGainScheduler& schedule) noexcept {
    const int anchors = schedule.anchor_count();
    if (anchors > 0) {
        if (!stash_warning_emitted_) {
            scheduler_stash::emit_stash_warning(name(), schedule);
            stash_warning_emitted_ = true;
        }
        stash_kind_ = schedule.kind();
        stash_anchor_count_ = anchors;
    } else {
        stash_kind_ = "";
        stash_anchor_count_ = 0;
    }
}

// J-R-CTRL-1-WIRE-linear-mpc (2026-06-03) — per-family overload.
// Mirror of `PIDCascadeAutopilot::set_schedule(PidCascadeScheduler2D)`
// + `SlidingModeController::set_schedule(SmcScheduler2D)`.
// Empty scheduler = the "disable" idiom (reverts to static `p_`
// integral-trio bit-exact).
void LinearMpcController::set_schedule(LinearMpcScheduler2D scheduler) noexcept {
    scheduler_ = std::move(scheduler);
}

// ---------------------------------------------------------------------------
// rebuild_prediction — build Φ, Γ, H, F, lb, ub once.
// ---------------------------------------------------------------------------
void LinearMpcController::rebuild_prediction() {
    const int N = p_.horizon;
    const int n = kStateDim;
    const int m = kInputDim;
    const int dim_X = n * N;
    const int dim_U = m * N;

    // -----------------------------------------------------------------
    // Build Φ (n N × n) = [A; A²; …; A^N]
    // and  Γ (n N × m N) with Γ_{ij} = A^{i-j-1} B for i > j else 0.
    // -----------------------------------------------------------------
    Eigen::MatrixXd Phi(dim_X, n);
    Eigen::MatrixXd Gamma(dim_X, dim_U);
    Gamma.setZero();

    Eigen::MatrixXd A_pow = Eigen::MatrixXd::Identity(n, n);  // A⁰
    // Phi rows: A¹, A², …, A^N
    for (int i = 0; i < N; ++i) {
        A_pow = p_.A * A_pow;            // A^{i+1}
        Phi.block(i * n, 0, n, n) = A_pow;
    }

    // Γ block (i, j): A^{i-j-1} · B for j < i+1.  Build by stepping
    // Γ_{i, j} = A · Γ_{i-1, j}  for i > j ≥ 0 with Γ_{j, j} = B.
    for (int i = 0; i < N; ++i) {
        // Γ_{i, i} = B  (i.e. A⁰ · B)
        Gamma.block(i * n, i * m, n, m) = p_.B;
        // Γ_{i, j} for j < i: A · Γ_{i-1, j}
        for (int j = 0; j < i; ++j) {
            Gamma.block(i * n, j * m, n, m) =
                p_.A * Gamma.block((i - 1) * n, j * m, n, m);
        }
    }

    // -----------------------------------------------------------------
    // Build Q_bar (block-diag of Q (N-1 times) + Q_terminal once).
    // -----------------------------------------------------------------
    Eigen::MatrixXd Q_bar = Eigen::MatrixXd::Zero(dim_X, dim_X);
    for (int i = 0; i < N - 1; ++i) {
        Q_bar.block(i * n, i * n, n, n) = p_.Q;
    }
    const Eigen::MatrixXd& Qf = (p_.Q_terminal.size() == 0) ? p_.Q : p_.Q_terminal;
    Q_bar.block((N - 1) * n, (N - 1) * n, n, n) = Qf;

    // -----------------------------------------------------------------
    // Build R_bar (block-diag of R, N times).
    // -----------------------------------------------------------------
    Eigen::MatrixXd R_bar = Eigen::MatrixXd::Zero(dim_U, dim_U);
    for (int i = 0; i < N; ++i) {
        R_bar.block(i * m, i * m, m, m) = p_.R;
    }

    // -----------------------------------------------------------------
    // Hessian + gradient map.
    //   H = Γᵀ Q_bar Γ + R_bar
    //   F = Γᵀ Q_bar Φ      (so g = F · x_0)
    // -----------------------------------------------------------------
    H_ = Gamma.transpose() * Q_bar * Gamma + R_bar;
    F_ = Gamma.transpose() * Q_bar * Phi;

    // Symmetrise H_ to wash out FP noise from the matrix products.
    H_ = Scalar{0.5} * (H_ + H_.transpose());

    // -----------------------------------------------------------------
    // Box bounds replicate moment_max across the N stages.  Lower
    // bounds = −moment_max (symmetric saturation).
    // -----------------------------------------------------------------
    lb_.resize(dim_U);
    ub_.resize(dim_U);
    for (int i = 0; i < N; ++i) {
        for (int j = 0; j < m; ++j) {
            lb_(i * m + j) = -p_.moment_max(j);
            ub_(i * m + j) = +p_.moment_max(j);
        }
    }

    // Reset hot-path state — caller's reset() does the same but
    // calling this from the constructor before the first compute()
    // means we don't carry stale warm-start from a previous build.
    warm_start_.resize(0);
    last_solution_.resize(0);
    last_iterations_ = 0;
    last_converged_ = true;
    last_primal_residual_ = Scalar{0};
    last_dual_residual_ = Scalar{0};
}

// ---------------------------------------------------------------------------
// State-error builder — same convention as LqrController.
// ---------------------------------------------------------------------------
Eigen::VectorXd LinearMpcController::build_state_error(
        const NavState& nav, const GuidanceCmd& cmd) const {
    Eigen::VectorXd x(kStateDim);
    Vector3 dtheta = Vector3::Zero();
    if (cmd.has_quat_cmd) {
        // δθ = q_meas − q_cmd so that δθ̇ = +ω matches the MPC prediction model
        // (δθ̇ = ω, ω̇ = u). Feeding q_cmd − q_meas (δθ̇ = −ω) makes the
        // predicted loop positive-feedback and diverges (J-R7.72;
        // test_attitude_regulation_signs.cpp).
        const Vector4 q_meas = nav.quat;
        const Vector4 q_cmd = cmd.quat_cmd;
        dtheta = quat_error_axis(q_meas, q_cmd);
    }

    Vector3 omega_err = nav.omega_body;
    if (cmd.has_omega_cmd) {
        omega_err -= cmd.omega_cmd;
    }

    x.segment<3>(0) = dtheta;
    x.segment<3>(3) = omega_err;
    return x;
}

// ---------------------------------------------------------------------------
// compute — hot-path call.
// ---------------------------------------------------------------------------
ControlCmd LinearMpcController::compute(const NavState& nav,
                                         const GuidanceCmd& cmd,
                                         int /*flight_phase*/) {
    Eigen::VectorXd x0 = build_state_error(nav, cmd);

    // J-R-CTRL-1-WIRE-linear-mpc (2026-06-03) — query the live
    // scheduler ONCE per tick when active. Inactive path mirrors
    // static `p_` integral-trio bit-exact into the local `gains` so
    // the downstream code is uniform (no if/else inside the hot loop
    // — Rule #26 RT-bounded). The branch is predictable
    // (`scheduling_active()` never changes inside compute), one
    // mispredict at install boundary.
    //
    // NOTE: A/B/Q/R stay on the static `p_` (rebuild_prediction would
    // be triggered on every cell crossing — deferred to future
    // session with lazy-rebuild detection). Only the integral trio
    // is scheduled — see header docstring + MOCK_DEBT::controller-
    // scheduling-linear-mpc-wire-pending closure.
    LinearMpcGainSet gains;
    if (scheduling_active()) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        gains = scheduler_.gain_at(air.mach, air.altitude_m);
    } else {
        gains.attitude_integral_gain        = p_.attitude_integral_gain;
        gains.attitude_integral_clamp_roll  = p_.attitude_integral_clamp(0);
        gains.attitude_integral_clamp_pitch = p_.attitude_integral_clamp(1);
        gains.attitude_integral_clamp_yaw   = p_.attitude_integral_clamp(2);
        gains.attitude_integral_leak_hz     = p_.attitude_integral_leak_hz;
    }
    const Vector3 integral_clamp(gains.attitude_integral_clamp_roll,
                                  gains.attitude_integral_clamp_pitch,
                                  gains.attitude_integral_clamp_yaw);

    // J-R7.10.2-INTEGRAL-ARCH-UNIFIED — integral output correction.
    // When attitude_integral_gain == 0 (DEFAULT), the integrator stays at
    // zero and x0 is unchanged → bit-exact legacy behaviour preserved.
    // When > 0, accumulate the attitude error and magnify the apparent
    // dtheta so the QP commands more moment until SS error reaches zero
    // (Maciejowski 2002 §3.5 — integral action via error magnification).
    // @req SR-CTL-INTEGRAL-001
    if (gains.attitude_integral_gain != Scalar{0}) {
        Scalar dt = Scalar{0};
        if (last_t_.has_value()) {
            const Scalar raw = nav.t - *last_t_;
            if (std::isfinite(raw) && raw > Scalar{0} && raw < Scalar{0.1}) {
                dt = raw;
            }
        }
        last_t_ = nav.t;
        if (dt > Scalar{0}) {
            // x0.head<3>() carries `dtheta` (the attitude error sub-vector).
            const Vector3 dtheta = x0.head<3>();
            // Leaky integrator (J-R7.10.2-INTEGRAL-ARCH-UNIFIED) — see
            // PIDCascadeParams::att_integrator_leak_hz docstring for the
            // GM-measurement rationale. leak_hz=0 = pure integrator.
            if (gains.attitude_integral_leak_hz > Scalar{0}) {
                const Scalar decay = std::max(
                    Scalar{0},
                    Scalar{1} - Scalar{2} * constants::PI *
                                gains.attitude_integral_leak_hz * dt);
                att_int_ = decay * att_int_ + dtheta * dt;
            } else {
                att_int_ += dtheta * dt;
            }
            att_int_ = att_int_.cwiseMax(-integral_clamp)
                               .cwiseMin(integral_clamp);
        }
        // Magnify the apparent dtheta by the accumulated integral so the
        // QP gradient `g = F · x_0` sees a larger error and drives more
        // moment until true dtheta → 0.
        x0.head<3>() += gains.attitude_integral_gain * att_int_;
    }

    // Build the linear-term vector for this tick: g = F · x_0.
    const Eigen::VectorXd g = F_ * x0;

    // Solve the box-QP.  Warm-start with the previous solution
    // shifted by one stage when available — standard MPC practice
    // (Camacho 2007 §4.5.1).  If sizes mismatch (e.g. first tick),
    // fall back to a cold start.
    Eigen::VectorXd warm = warm_start_;
    if (warm.size() == H_.rows()) {
        const int m = kInputDim;
        // Shift: u_k <- u_{k+1}, replicate the last block.
        Eigen::VectorXd shifted(warm.size());
        shifted.head(warm.size() - m) = warm.tail(warm.size() - m);
        shifted.tail(m) = warm.tail(m);
        warm = shifted;
    } else {
        warm = Eigen::VectorXd();  // cold start
    }

    auto qp = jihad::math::solve_box_qp(H_, g, lb_, ub_, warm, p_.qp_opts);

    last_solution_ = qp.z;
    last_iterations_ = qp.iterations;
    last_converged_ = qp.converged;
    last_primal_residual_ = qp.primal_residual;
    last_dual_residual_ = qp.dual_residual;

    // Cache for next tick's warm-start — but only when we converged,
    // so non-convergence doesn't poison the next call.
    if (qp.converged) {
        warm_start_ = qp.z;
    }

    // Extract u_0 (first input block) and apply the same box clip
    // explicitly — defence in depth against any QP returning a
    // marginally infeasible point.  We treat "at the bound within
    // 1e-9" as saturated as well, because the QP projection may
    // have already clipped exactly to the bound; without that
    // tolerance the saturated flag would silently miss the case.
    Vector3 u(qp.z(0), qp.z(1), qp.z(2));

    ControlCmd out;
    out.force_body = Vector3::Zero();
    out.saturated = false;
    constexpr Scalar kSatEps = Scalar{1.0e-9};
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = p_.moment_max(i);
        if (u(i) > lim) {
            u(i) = lim;
            out.saturated = true;
        } else if (u(i) < -lim) {
            u(i) = -lim;
            out.saturated = true;
        } else if (u(i) >= lim - kSatEps || u(i) <= -lim + kSatEps) {
            out.saturated = true;
        }
    }
    out.moment_body = u;
    return out;
}

}  // namespace jihad::gnc
