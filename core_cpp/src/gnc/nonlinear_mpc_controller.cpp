/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-CTL-NMPC-001, SR-CTL-NMPC-002, SR-CTL-NMPC-003
// nonlinear_mpc_controller.cpp — R3.3.3 Sequential-convex nonlinear MPC.
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/control.hpp"  // quat_error_axis (shared with PID/LQR/LMPC/H∞/SMC)
#include "jihad/gnc/nonlinear_mpc_controller.hpp"
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46) — reject-warn helper

#include <Eigen/Dense>  // .ldlt() — explicit, not via common/types.hpp (Rule #15)
#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Default linearizer: simple double-integrator model (attitude)
// x = [att_err(3), omega(3)], u = [moment(3)]
// x_{k+1} = [I dt·I; 0 I] x + [0.5dt²·J⁻¹; dt·J⁻¹] u
// ---------------------------------------------------------------------------
namespace {

LinearizedDynamics default_linearizer(const Eigen::VectorXd& /*x*/,
                                       const Eigen::VectorXd& /*u*/,
                                       Scalar dt) {
    LinearizedDynamics ld;
    const int nx = 6, nu = 3;
    ld.A = Eigen::MatrixXd::Identity(nx, nx);
    ld.A.block(0, 3, 3, 3) = dt * Eigen::Matrix3d::Identity();

    ld.B = Eigen::MatrixXd::Zero(nx, nu);
    // Assume unit inertia for default (caller should override via set_dynamics_linearizer)
    ld.B.block(0, 0, 3, 3) = 0.5 * dt * dt * Eigen::Matrix3d::Identity();
    ld.B.block(3, 0, 3, 3) = dt * Eigen::Matrix3d::Identity();

    ld.c = Eigen::VectorXd::Zero(nx);
    return ld;
}

}  // namespace

// ---------------------------------------------------------------------------
// Constructor
// ---------------------------------------------------------------------------
NonlinearMpcController::NonlinearMpcController(NonlinearMpcParams params)
    : p_(std::move(params))
{
    if (p_.horizon <= 0)
        JIHAD_THROW_OR_TRAP(NonlinearMpcConfigError("NonlinearMpcController: horizon must be > 0"));
    if (p_.nx <= 0 || p_.nu <= 0)
        JIHAD_THROW_OR_TRAP(NonlinearMpcConfigError("NonlinearMpcController: nx and nu must be > 0"));
    if (p_.dt <= 0)
        JIHAD_THROW_OR_TRAP(NonlinearMpcConfigError("NonlinearMpcController: dt must be > 0"));
    if (p_.max_scp_iters <= 0)
        JIHAD_THROW_OR_TRAP(NonlinearMpcConfigError("NonlinearMpcController: max_scp_iters must be > 0"));

    // Default cost matrices if not provided
    if (p_.Q.size() == 0) p_.Q = Eigen::MatrixXd::Identity(p_.nx, p_.nx);
    if (p_.R.size() == 0) p_.R = 0.01 * Eigen::MatrixXd::Identity(p_.nu, p_.nu);
    if (p_.Qf.size() == 0) p_.Qf = 10.0 * Eigen::MatrixXd::Identity(p_.nx, p_.nx);

    // Initialize trajectories
    u_traj_.resize(p_.horizon, Eigen::VectorXd::Zero(p_.nu));
    x_traj_.resize(p_.horizon + 1, Eigen::VectorXd::Zero(p_.nx));

    // Use default linearizer if none set
    linearizer_ = default_linearizer;
}

// ---------------------------------------------------------------------------
void NonlinearMpcController::reset() {
    for (auto& u : u_traj_) u.setZero();
    for (auto& x : x_traj_) x.setZero();
    last_iters_ = 0;
    last_cost_ = 0.0;
}

// J-R-CTRL-1 (Rule #46) — supports_scheduling=false reject. NMPC solves
// the entire trajectory-optimisation problem each tick — a hand-rolled
// gain table would be DISCARDED on every SCP iteration. The reject is
// loud (stderr) but NOT throwing (the catalog wiring may call this at
// boot — crashing the run pipeline on a config bug would be worse than
// audit). See header docstring for the rationale.
void NonlinearMpcController::set_schedule(const IGainScheduler& schedule) noexcept {
    if (schedule.anchor_count() > 0) {
        scheduler_stash::emit_reject_warning(name(), schedule);
    }
    // Empty schedule (NoOpScheduler / disable idiom) is silently accepted
    // as a no-op — keeps the test path uniform with the 5
    // declared_but_scalar controllers.
}

// ---------------------------------------------------------------------------
// Rollout: simulate x trajectory given u sequence from x0
// ---------------------------------------------------------------------------
std::vector<Eigen::VectorXd> NonlinearMpcController::rollout(
    const Eigen::VectorXd& x0,
    const std::vector<Eigen::VectorXd>& u_seq) const
{
    const int N = static_cast<int>(u_seq.size());
    std::vector<Eigen::VectorXd> x_seq(N + 1);
    x_seq[0] = x0;
    for (int k = 0; k < N; ++k) {
        auto ld = linearizer_(x_seq[k], u_seq[k], p_.dt);
        x_seq[k + 1] = ld.A * x_seq[k] + ld.B * u_seq[k] + ld.c;
    }
    return x_seq;
}

// ---------------------------------------------------------------------------
// Solve convex sub-problem (one SCP iteration)
// Simplified: Riccati backward pass for unconstrained + saturation clamp
// ---------------------------------------------------------------------------
std::vector<Eigen::VectorXd> NonlinearMpcController::solve_convex_subproblem(
    const Eigen::VectorXd& x0,
    const std::vector<LinearizedDynamics>& lin,
    const std::vector<Eigen::VectorXd>& u_ref) const
{
    const int N = p_.horizon;
    std::vector<Eigen::VectorXd> u_opt(N);

    // LQR backward pass (discrete-time Riccati)
    std::vector<Eigen::MatrixXd> P(N + 1);
    P[N] = p_.Qf;

    std::vector<Eigen::MatrixXd> K(N);
    for (int k = N - 1; k >= 0; --k) {
        const auto& A = lin[k].A;
        const auto& B = lin[k].B;
        Eigen::MatrixXd S = p_.R + B.transpose() * P[k + 1] * B;
        // Rule #12: a singular / non-PSD control-cost S would make ldlt().solve()
        // emit NaN gains that poison the whole Riccati recursion. Check
        // info()/PSD before consuming the solve; on failure (or a non-finite
        // result) drop the feedback for this step (K = 0) so the backward pass
        // stays finite — the trust-region + saturation below keep u bounded.
        Eigen::LDLT<Eigen::MatrixXd> ldlt(S);
        if (ldlt.info() == Eigen::Success && ldlt.isPositive()) {
            K[k] = ldlt.solve(B.transpose() * P[k + 1] * A);
            if (!K[k].allFinite()) {
                K[k] = Eigen::MatrixXd::Zero(B.cols(), A.rows());
            }
        } else {
            K[k] = Eigen::MatrixXd::Zero(B.cols(), A.rows());
        }
        P[k] = p_.Q + A.transpose() * P[k + 1] * (A - B * K[k]);
    }

    // Forward pass with gains
    std::vector<Eigen::VectorXd> x_seq(N + 1);
    x_seq[0] = x0;
    for (int k = 0; k < N; ++k) {
        u_opt[k] = -K[k] * x_seq[k];

        // Trust region: clamp change from reference
        Eigen::VectorXd du = u_opt[k] - u_ref[k];
        Scalar du_norm = du.norm();
        if (du_norm > p_.trust_region) {
            du *= p_.trust_region / du_norm;
            u_opt[k] = u_ref[k] + du;
        }

        // Input saturation
        for (int i = 0; i < std::min(p_.nu, 3); ++i) {
            Scalar lim = p_.moment_max(i);
            u_opt[k](i) = std::clamp(u_opt[k](i), -lim, lim);
        }

        x_seq[k + 1] = lin[k].A * x_seq[k] + lin[k].B * u_opt[k] + lin[k].c;
    }

    return u_opt;
}

// ---------------------------------------------------------------------------
// Main compute
// ---------------------------------------------------------------------------
ControlCmd NonlinearMpcController::compute(const NavState& nav,
                                            const GuidanceCmd& cmd,
                                            int /*flight_phase*/) {
    // Build state error vector: x = [δθ(3); ω - ω_cmd(3)].
    //
    // Convention matches the rest of the R3.3 controller family
    // (PID cascade, LQR, Linear MPC, H∞, Sliding-Mode): δθ is the
    // small-angle body-frame rotation returned by quat_error_axis,
    // which (a) handles the quaternion double-cover via sign(qe_w)
    // flip — well-conditioned for arbitrarily large attitudes
    // (cf. Krantz et al. 2026 §IV-B, Rawlings-Mayne-Diehl 2020 ch. 8),
    // and (b) safely returns Vector3::Zero() on degenerate or
    // non-finite quaternion inputs (Rule #12 hardened in the helper).
    //
    // Was previously broken: lines 156-164 declared `Vector4 q_err`
    // unused, assigned `q_err = q_nav` as a "placeholder", and
    // built the state error from `2.0 * q_nav.tail<3>()` — entirely
    // discarding q_cmd, so the SCP loop optimised against the current
    // attitude instead of the commanded one (regulator-only). Closed
    // by J-R7.6.4.
    // δθ = q_meas − q_cmd so that δθ̇ = +ω matches the prediction model
    // (δθ̇ = ω, ω̇ = u). Feeding q_cmd − q_meas (δθ̇ = −ω) makes the predicted
    // loop positive-feedback and diverges (J-R7.72;
    // test_attitude_regulation_signs.cpp).
    Eigen::VectorXd x0 = Eigen::VectorXd::Zero(p_.nx);
    if (cmd.has_quat_cmd) {
        x0.head<3>() = quat_error_axis(Vector4(nav.quat),
                                        Vector4(cmd.quat_cmd));
    }

    Vector3 omega_des = Vector3::Zero();
    if (cmd.has_omega_cmd) {
        omega_des = Vector3(cmd.omega_cmd);
    }
    x0.tail<3>() = Vector3(nav.omega_body) - omega_des;

    // Warm-start: shift trajectory
    if (p_.warm_start && !u_traj_.empty()) {
        for (int k = 0; k < p_.horizon - 1; ++k) {
            u_traj_[k] = u_traj_[k + 1];
        }
        u_traj_.back().setZero();
    }

    // SCP iterations
    auto u_ref = u_traj_;
    for (int iter = 0; iter < p_.max_scp_iters; ++iter) {
        // Linearize along current trajectory
        auto x_seq = rollout(x0, u_ref);
        std::vector<LinearizedDynamics> lin(p_.horizon);
        for (int k = 0; k < p_.horizon; ++k) {
            lin[k] = linearizer_(x_seq[k], u_ref[k], p_.dt);
        }

        // Solve convex sub-problem
        auto u_new = solve_convex_subproblem(x0, lin, u_ref);

        // Check convergence
        Scalar delta = 0.0;
        for (int k = 0; k < p_.horizon; ++k) {
            delta += (u_new[k] - u_ref[k]).squaredNorm();
        }
        delta = std::sqrt(delta / p_.horizon);

        u_ref = u_new;
        last_iters_ = iter + 1;

        if (delta < p_.scp_tol) break;
    }

    u_traj_ = u_ref;
    x_traj_ = rollout(x0, u_traj_);

    // Compute cost for diagnostics
    last_cost_ = 0.0;
    for (int k = 0; k < p_.horizon; ++k) {
        last_cost_ += x_traj_[k].transpose() * p_.Q * x_traj_[k];
        last_cost_ += u_traj_[k].transpose() * p_.R * u_traj_[k];
    }
    last_cost_ += x_traj_[p_.horizon].transpose() * p_.Qf * x_traj_[p_.horizon];

    // Apply first input
    ControlCmd out;
    Vector3 moment = u_traj_[0].head<3>();

    // Final saturation check
    bool saturated = false;
    for (int i = 0; i < 3; ++i) {
        if (std::abs(moment(i)) >= p_.moment_max(i) * 0.99) {
            saturated = true;
        }
    }

    out.moment_body = moment;
    out.force_body = Vector3::Zero();
    out.saturated = saturated;
    return out;
}

}  // namespace jihad::gnc
