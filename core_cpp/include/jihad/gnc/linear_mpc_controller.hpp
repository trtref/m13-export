/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/linear_mpc_controller.hpp — Constrained Linear MPC autopilot.
//
// LinearMpcController solves, at every control tick, the condensed
// finite-horizon problem
//
//     min   ½ Σ_{k=0..N-1} (xₖᵀ Q xₖ + uₖᵀ R uₖ)  +  ½ x_Nᵀ Q_f x_N
//     s.t.  x_{k+1} = A xₖ + B uₖ                                 (1)
//           uₖ ∈ [u_min, u_max]                                   (2)
//
// where the rolling horizon N is fixed at construction.  Stage state
// cost Q ⪰ 0 penalises tracking error, R ≻ 0 penalises actuator
// effort, and Q_f ⪰ 0 captures the terminal cost — typically the
// LQR cost-to-go solution to the same (A, B, Q, R) tuple, which is
// the standard textbook recipe for ensuring closed-loop stability
// of unconstrained linear MPC (Camacho 2007 §4.5; Maciejowski 2002
// §3.3).
//
// State + input contract
// ----------------------
// x = [δθ ; ω] ∈ ℝ⁶   — body-frame attitude error + body rates
// u = M_body  ∈ ℝ³    — commanded body-frame moments
// δt                  — caller-supplied control period
//
// We use the same six-state / three-input contract as the existing
// LqrController so the wizard, server, and pybind layers can swap
// between them without touching anything outside the controller
// module.
//
// Condensed formulation
// ---------------------
// Stack the predicted states X = [x_1; x_2; …; x_N] ∈ ℝ^{nN} and
// the input vector U = [u_0; u_1; …; u_{N-1}] ∈ ℝ^{mN}:
//
//     X = Φ x_0 + Γ U,
//
//     Φ = [A; A²; …; A^N]                                  (n N × n)
//     Γ_{ij} = A^{i-j-1} B  if i > j else 0                (n N × m N)
//
// Define block-diagonals  Q_bar = diag(Q, …, Q, Q_f)  ∈ ℝ^{nN×nN}
// and  R_bar = diag(R, …, R)  ∈ ℝ^{mN×mN}.  The cost is
//
//     J(U) = ½ U^T H U  +  (Φ x_0)^T Q_bar Γ · U  +  const
//
// with
//
//     H = Γ^T Q_bar Γ + R_bar      ∈ ℝ^{mN×mN}             (3)
//     F = Γ^T Q_bar Φ              ∈ ℝ^{mN×n}              (4)
//
// The QP solved every tick is therefore the box-constrained
//
//     min   ½ U^T H U + (F x_0)^T U
//     s.t.  u_min ≤ uₖ ≤ u_max for all k
//
// which we hand off to ``jihad::math::solve_box_qp``.  Because H, F,
// and the bounds depend only on (A, B, Q, R, Q_f, N, u_min, u_max),
// they are computed once at construction (and again whenever
// ``rebuild_prediction()`` is called by a future scheduler).  Only
// ``g = F x_0`` is built inside the hot path — a single (m N × n)
// matrix-vector product.
//
// Behaviour on QP non-convergence
// -------------------------------
// The autopilot must produce a moment every tick.  If the QP fails
// to converge within ``BoxQpOptions::max_iters`` we (a) return the
// best iterate so far (saturated to the box), (b) flag
// ``last_converged() == false`` so a higher-level FDIR can reason
// about it, and (c) leave the warm-start cache untouched so the
// next tick can still benefit from the previous converged solution.
//
// Why a custom solver instead of OSQP / qpOASES?
// ----------------------------------------------
// See ``box_qp.hpp`` — same determinism + zero-deps argument.  The
// MPC condensed form has only box constraints (no Ax ≤ b) so the
// general-purpose solvers' extra machinery is unused.
//
// @req SR-CTL-MPC-001, SR-CTL-MPC-002, SR-CTL-MPC-003
// @req SR-CTL-MPC-004, SR-CTL-MPC-005

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/gain_scheduler.hpp"  // Rule #46 — IGainScheduler
#include "jihad/gnc/linear_mpc_scheduler_2d.hpp"  // J-R-CTRL-1-WIRE-linear-mpc
#include "jihad/gnc/types.hpp"
#include "jihad/math/box_qp.hpp"

#include <Eigen/Dense>
#include <optional>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// LinearMpcParams
// ---------------------------------------------------------------------------
struct LinearMpcParams {
    // Discrete-time state-space model.  Same shape as LqrController:
    //   A is 6×6, B is 6×3.
    Eigen::MatrixXd A;
    Eigen::MatrixXd B;

    // Stage cost matrices.  Q ⪰ 0 (state penalty); R ≻ 0 (input
    // penalty).  Q_f ⪰ 0 is the terminal cost — set to the LQR
    // cost-to-go solution to recover the textbook stability proof.
    // If left zero (default), the controller falls back to using
    // ``Q`` as the terminal cost.
    Eigen::MatrixXd Q;
    Eigen::MatrixXd R;
    Eigen::MatrixXd Q_terminal;

    // Prediction horizon (number of stages).  Must be ≥ 1.
    int horizon = 10;

    // Per-axis moment saturation (roll, pitch, yaw) — same shape as
    // LqrController so the wizard keeps a single ``moment_max``
    // knob.  Lower bounds default to the symmetric negation.
    Vector3 moment_max{0.5, 5.0, 5.0};

    // QP solver knobs (passed through to ``solve_box_qp``).
    jihad::math::BoxQpOptions qp_opts{};

    // ── Integral output correction (J-R7.10.2-INTEGRAL-ARCH-UNIFIED, 2026-06-02)
    //
    // Standard LMPC with state `[dtheta, omega]` minimises deviation from
    // the ORIGIN, NOT from the REFERENCE — so under plant damping the
    // closed-loop equilibrium attitude error is NON-ZERO (verified: ~94%
    // SS on the canonical pitch plant). The textbook fix is full state
    // augmentation (`x → [dtheta, omega, e_int]` per Maciejowski 2002
    // §3.5 / Camacho-Bordons 2007 §4.5), but we use the simpler
    // INTEGRAL OUTPUT CORRECTION pattern: accumulate the attitude error
    // integral OUTSIDE the QP and feed a magnified `dtheta_corrected =
    // dtheta + attitude_integral_gain · att_int_` to the existing gradient
    // map. The LMPC sees larger apparent error → applies more moment →
    // drives true `dtheta` toward 0 → att_int_ stabilises → SS=0.
    //
    // Setting `attitude_integral_gain = 0` (DEFAULT) bypasses the
    // correction → bit-exact legacy behaviour (every existing LMPC parity
    // test stays green). Typical canonical-plant tuning:
    // attitude_integral_gain = 0.5 .. 2.0 + clamp around ±1.0 rad·s.
    //
    // @req SR-CTL-INTEGRAL-001 (shared with PID-cascade outer integral)
    Scalar attitude_integral_gain = 0.0;
    Vector3 attitude_integral_clamp{1.0, 1.0, 1.0};  // rad·s per axis

    // Leaky integrator (same rationale as PIDCascadeParams::
    // att_integrator_leak_hz — see that field's docstring for the
    // GM-measurement well-definedness motivation). Default 0 = pure
    // integrator → bit-exact legacy path when attitude_integral_gain is
    // also 0. For the canonical pitch plant: leak_hz ≈ 0.08 .. 0.3 Hz.
    Scalar attitude_integral_leak_hz = 0.0;

    // Convenience: build the same default model as LqrController
    // (double-integrator attitude + unit inertia) so the unit tests
    // and parity tests have a single canonical problem they can
    // share between LQR and MPC.
    static LinearMpcParams make_default(Scalar dt = Scalar{0.01});
};

// ---------------------------------------------------------------------------
// LinearMpcController
// ---------------------------------------------------------------------------
class LinearMpcController : public AutopilotBackend {
   public:
    explicit LinearMpcController(LinearMpcParams params);

    // AutopilotBackend interface.
    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override {
        warm_start_.resize(0);
        last_converged_ = true;
        last_iterations_ = 0;
        last_primal_residual_ = Scalar{0};
        last_dual_residual_ = Scalar{0};
        att_int_.setZero();  // J-R7.10.2-INTEGRAL-ARCH-UNIFIED
        last_t_.reset();
    }
    const char* name() const noexcept override { return "linear-mpc"; }
    AutopilotGuidanceInputContract guidance_input_contract(
        int) const noexcept override {
        AutopilotGuidanceInputContract contract;
        contract.accepted_domains = GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority[0] =
            GuidanceOutputDomain::AttitudeQuaternion;
        contract.alternative_priority_count = 1u;
        return contract;
    }

    // Read-only views for diagnostics + tests.
    const LinearMpcParams& params() const noexcept { return p_; }
    const Eigen::MatrixXd& hessian() const noexcept { return H_; }
    const Eigen::MatrixXd& gradient_map() const noexcept { return F_; }
    const Eigen::VectorXd& last_solution() const noexcept { return last_solution_; }
    int last_iterations() const noexcept { return last_iterations_; }
    bool last_converged() const noexcept { return last_converged_; }
    Scalar last_primal_residual() const noexcept { return last_primal_residual_; }
    Scalar last_dual_residual() const noexcept { return last_dual_residual_; }
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override {
        AutopilotDiagnostics d;
        d.kind = AutopilotDiagnosticKind::LinearMpc;
        d.has_mpc_diagnostics = true;
        d.mpc_iterations = last_iterations_;
        d.mpc_converged = last_converged_;
        d.mpc_primal_residual = last_primal_residual_;
        d.mpc_dual_residual = last_dual_residual_;
        Scalar l1 = Scalar{0};
        for (Eigen::Index i = 0; i < last_solution_.size(); ++i) {
            l1 += std::abs(last_solution_[i]);
        }
        d.mpc_solution_l1 = l1;
        d.has_pid_integrators = true;
        d.attitude_integrator = att_int_;
        return d;
    }

    // Recompute the prediction matrices (Φ, Γ, H, F) and bounds
    // (lb, ub) from the current params.  A future gain-scheduling
    // host can mutate ``p_`` and call this between flight phases.
    void rebuild_prediction();

    // Diagnostics: attitude-error integral (J-R7.10.2-INTEGRAL-ARCH-UNIFIED).
    const Vector3& attitude_integrator() const noexcept { return att_int_; }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **declared_but_scalar** (`MDB.yaml::linear-mpc::
    // supports_scheduling = declared_but_scalar`). LMPC has a natural
    // 2-D scheduling story: the linearisation `(A, B)` + cost `(Q, R)`
    // both vary with Mach × altitude, and the `rebuild_prediction()`
    // method above is the obvious hook (re-solve the QP coefficients
    // once per cell transition rather than once per tick). That
    // wiring lives in J-R-CTRL-1-WIRE-linear-mpc (see
    // MOCK_DEBT::controller-scheduling-linear-mpc-wire-pending). Until
    // then, `compute()` continues to use the construction-time
    // `LinearMpcParams`.
    //
    // Identical stash-and-warn contract as the other 4 declared_but_scalar
    // controllers — see `PIDCascadeAutopilot::set_schedule`.
    void set_schedule(const IGainScheduler& schedule) noexcept;

    // J-R-CTRL-1-WIRE-linear-mpc (2026-06-03) — per-family overload
    // that replaces the stash slot with a live scheduler `compute()`
    // queries each tick. Mirror of `PIDCascadeAutopilot::set_schedule
    // (PidCascadeScheduler2D)` + `SlidingModeController::set_schedule
    // (SmcScheduler2D)`.
    //
    // Empty `LinearMpcScheduler2D{}` = the "disable" idiom (reverts to
    // static `p_` integral-trio bit-exact). The 5-field payload covers
    // the integral-output-correction trio only (gain + clamp Vector3
    // + leak_hz). A/B/Q/R/Q_terminal/horizon/moment_max stay on the
    // static `LinearMpcParams` (touching them would require
    // `rebuild_prediction()` on every cell crossing — deferred).
    void set_schedule(LinearMpcScheduler2D scheduler) noexcept;

    bool scheduling_stashed() const noexcept { return stash_anchor_count_ > 0; }
    const char* stashed_scheduler_kind() const noexcept {
        return stash_kind_;
    }
    int stashed_anchor_count() const noexcept { return stash_anchor_count_; }

    // True iff the per-family overload was called with a non-empty
    // scheduler. When true, `compute()` queries the scheduler each tick.
    bool scheduling_active() const noexcept {
        return scheduler_.anchor_count() > 0;
    }
    const LinearMpcScheduler2D& scheduler() const noexcept {
        return scheduler_;
    }

   private:
    LinearMpcParams p_;

    // Prediction matrices — built once.
    Eigen::MatrixXd H_;          // (mN × mN) Hessian
    Eigen::MatrixXd F_;          // (mN × n) gradient map: g = F · x_0
    Eigen::VectorXd lb_;         // (mN) lower bounds
    Eigen::VectorXd ub_;         // (mN) upper bounds

    // Hot-path buffers (kept across calls for zero-allocation).
    Eigen::VectorXd warm_start_;
    Eigen::VectorXd last_solution_;
    int last_iterations_ = 0;
    bool last_converged_ = true;
    Scalar last_primal_residual_ = Scalar{0};
    Scalar last_dual_residual_ = Scalar{0};

    // J-R7.10.2-INTEGRAL-ARCH-UNIFIED — attitude-error integrator state
    // for integral output correction. Stays at zero (and is unused) when
    // p_.attitude_integral_gain == 0 (DEFAULT) → bit-exact legacy path.
    Vector3 att_int_ = Vector3::Zero();
    std::optional<Scalar> last_t_;

    // Same state-error builder as LqrController — kept in sync so
    // both controllers see the same x₀ for any given (nav, cmd).
    Eigen::VectorXd build_state_error(const NavState& nav,
                                       const GuidanceCmd& cmd) const;

    // J-R-CTRL-1 (Rule #46) — declared_but_scalar stash slot.
    const char* stash_kind_ = "";
    int stash_anchor_count_ = 0;
    bool stash_warning_emitted_ = false;

    // J-R-CTRL-1-WIRE-linear-mpc (2026-06-03) — live integral-trio
    // scheduler. Default-constructed empty; `set_schedule(
    // LinearMpcScheduler2D)` installs a live grid + activates the
    // tick-body query path.
    LinearMpcScheduler2D scheduler_;
};

// ---------------------------------------------------------------------------
// Exception thrown when (A, B, Q, R, Q_f, horizon, moment_max) violate
// the controller contract (dimension mismatch, non-positive horizon,
// negative moment limits, ...).
// ---------------------------------------------------------------------------
class LinearMpcConfigError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

}  // namespace jihad::gnc
