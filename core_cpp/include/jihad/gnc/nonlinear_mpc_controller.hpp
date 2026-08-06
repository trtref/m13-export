/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-CTL-NMPC-001, SR-CTL-NMPC-002, SR-CTL-NMPC-003
// CATEGORY: flight_optional

// jihad/gnc/nonlinear_mpc_controller.hpp — R3.3.3 Nonlinear MPC.
//
// Implements a Sequential Convex Programming (SCP) approach to nonlinear
// MPC for rocket attitude control. At each step:
//   1. Linearize the nonlinear dynamics around current trajectory
//   2. Solve the resulting convex sub-problem (reuses LinearMpcController QP)
//   3. Iterate until convergence or max_scp_iters
//
// This avoids the CasADi/IPOPT dependency while providing nonlinear
// trajectory optimization capability for terminal phase replanning.
//
// References:
//   * Rawlings, Mayne & Diehl, "Model Predictive Control", ch. 8
//   * Mao, Szmuk & Açıkmeşe, "Successive Convexification" (AIAA 2016)
//   * Dueri et al., "Customized Real-Time Interior-Point Methods" (2017)

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/types.hpp"

#include <Eigen/Core>
#include <functional>
#include <stdexcept>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Configuration
// ---------------------------------------------------------------------------
struct NonlinearMpcParams {
    // Prediction horizon (number of steps)
    int horizon = 15;

    // Discretization time step (s)
    Scalar dt = 0.01;

    // State dimension (default: 6 = [euler_err(3), omega(3)])
    int nx = 6;

    // Input dimension (default: 3 = [moment_body(3)])
    int nu = 3;

    // Cost matrices
    Eigen::MatrixXd Q;  // state cost (nx × nx)
    Eigen::MatrixXd R;  // input cost (nu × nu)
    Eigen::MatrixXd Qf; // terminal cost (nx × nx)

    // Input constraints
    Vector3 moment_max{5.0, 5.0, 0.5};

    // SCP parameters
    int max_scp_iters = 3;           // max linearization iterations
    Scalar scp_tol = 1e-3;           // convergence tolerance (norm of Δu)
    Scalar trust_region = 0.5;       // trust-region radius for SCP

    // Warm-start: shift previous solution
    bool warm_start = true;
};

// ---------------------------------------------------------------------------
// Linearized dynamics at a point (A, B, c) such that:
//   x_{k+1} = A·x_k + B·u_k + c
// ---------------------------------------------------------------------------
struct LinearizedDynamics {
    Eigen::MatrixXd A;  // nx × nx
    Eigen::MatrixXd B;  // nx × nu
    Eigen::VectorXd c;  // nx × 1 (affine term)
};

// ---------------------------------------------------------------------------
// User-supplied dynamics model interface
// ---------------------------------------------------------------------------
using DynamicsLinearizer = std::function<LinearizedDynamics(
    const Eigen::VectorXd& x, const Eigen::VectorXd& u, Scalar dt)>;

// ---------------------------------------------------------------------------
// NonlinearMpcController
// ---------------------------------------------------------------------------
class NonlinearMpcController : public AutopilotBackend {
   public:
    explicit NonlinearMpcController(NonlinearMpcParams params);

    // Set the linearizer callback (must be called before first compute)
    void set_dynamics_linearizer(DynamicsLinearizer linearizer) {
        linearizer_ = std::move(linearizer);
    }

    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override;
    const char* name() const noexcept override { return "nonlinear-mpc"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains = GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **supports_scheduling=false** (`MDB.yaml::nonlinear-mpc::
    // supports_scheduling = false`). NMPC solves the entire
    // trajectory-optimization problem each tick via Sequential Convex
    // Programming — the optimal feedback IS the solution to the
    // implicit per-tick QP, not a precomputed K(Mach, altitude). A
    // hand-rolled gain table would be DISCARDED at every iteration of
    // the SCP outer loop, so calling `set_schedule` indicates the
    // operator misunderstands the controller class — the catalog
    // should not declare a `gain_table` for an NMPC mission.
    //
    // Per Rule #46 the call is REJECTED loudly: a stderr message
    // surfaces via `scheduler_stash::emit_reject_warning` (so the
    // operator's miswiring is visible in the run log) and the schedule
    // is dropped. `compute()` is unchanged — the legacy NMPC path
    // remains bit-exact (Rule #20 backward compat).
    //
    // **Why no throw?** NMPC is registered as `flight_optional` and
    // its `compute()` is throwing-free in the hot path; throwing from
    // `set_schedule` (which the catalog wiring might call at boot)
    // would risk crashing the run pipeline on a config bug that
    // SHOULD be a warning. The reject is loud (stderr) + audit-only.
    void set_schedule(const IGainScheduler& schedule) noexcept;

    // Diagnostics
    int last_scp_iters() const noexcept { return last_iters_; }
    Scalar last_cost() const noexcept { return last_cost_; }
    const std::vector<Eigen::VectorXd>& last_u_trajectory() const {
        return u_traj_;
    }

   private:
    NonlinearMpcParams p_;
    DynamicsLinearizer linearizer_;

    // Warm-start trajectory
    std::vector<Eigen::VectorXd> u_traj_;
    std::vector<Eigen::VectorXd> x_traj_;

    // Diagnostics
    int last_iters_ = 0;
    Scalar last_cost_ = 0.0;

    // Internal: simulate trajectory given u sequence
    std::vector<Eigen::VectorXd> rollout(
        const Eigen::VectorXd& x0,
        const std::vector<Eigen::VectorXd>& u_seq) const;

    // Internal: solve one SCP iteration (linearized QP)
    std::vector<Eigen::VectorXd> solve_convex_subproblem(
        const Eigen::VectorXd& x0,
        const std::vector<LinearizedDynamics>& lin,
        const std::vector<Eigen::VectorXd>& u_ref) const;
};

// ---------------------------------------------------------------------------
// Exception
// ---------------------------------------------------------------------------
class NonlinearMpcConfigError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

}  // namespace jihad::gnc
