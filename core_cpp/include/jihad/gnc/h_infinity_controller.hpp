/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/h_infinity_controller.hpp — Mixed-sensitivity H∞ autopilot.
//
// Closes the `h-infinity` controller backend that the wizard exposes.
// The runtime is a *generic* discrete-time LTI controller of order
// n_K, fed by the standard 6-state error vector  e = [δθ; ω]  and
// returning a 3-vector body-moment command:
//
//     x_K[k+1] = A_K · x_K[k] + B_K · e[k]                (1)
//     u[k]     = C_K · x_K[k] + D_K · e[k]
//
// The matrices (A_K, B_K, C_K, D_K) are *the* synthesis output: a
// designer (offline tool, MATLAB hinfsyn, or our own LTR recovery)
// produces them and hands them to the constructor.  The controller
// itself is pure linear algebra at run-time — exactly what we want
// for DAL B real-time use.
//
// Why a generic LTI shell instead of "build hinfsyn in C++"?
// ----------------------------------------------------------
// * Real H∞ synthesis (Glover-Doyle 1988) requires a continuous-time
//   CARE solve plus γ-iteration — ~500 lines of state-of-the-art
//   numerics that we don't have in-tree yet.
// * The synthesis is offline; only the resulting controller has to
//   run on the FC.  The wire-level honesty is therefore the LTI
//   realisation, not the synthesis algorithm.
// * Multiple synthesis backends can target the same runtime:
//   LQG/LTR (Doyle-Stein 1979 — implemented as `design_lqg_ltr`),
//   loop-shaping (McFarlane-Glover 1990), µ-synthesis, …  Any of
//   them can produce (A_K, B_K, C_K, D_K) and slot in.
//
// Default factory
// ---------------
// `HInfControllerParams::make_lqg_default(dt, rho)` builds a baseline
// controller via LQG with Doyle-Stein loop transfer recovery on the
// canonical 6-state unit-inertia attitude+rate plant.  In the LTR
// limit (ρ → ∞) the closed-loop sensitivity functions match LQR's,
// which is the textbook *asymptotic equivalence* between LQG/LTR and
// H∞ mixed-sensitivity for minimum-phase plants (Stevens-Lewis 3rd
// ed. §6.5; Skogestad-Postlethwaite §9.4).
//
// State + input contract  (matches LqrController, MPC, SMC)
// ---------------------------------------------------------
//   e = [δθ ; ω]   ∈ ℝ⁶       — body-frame attitude error + body rates
//   u = M_body     ∈ ℝ³       — commanded body moments
//
// The internal controller state x_K ∈ ℝ^{n_K} is reset to zero on
// `reset()` and exposed via `controller_state()` for FDIR audit.
//
// @req SR-CTL-HINF-001, SR-CTL-HINF-002, SR-CTL-HINF-003
// @req SR-CTL-HINF-004, SR-CTL-HINF-005

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/control.hpp"
// J-GS.1.6 — HInfControllerParams was moved to its own header so
// HinfScheduler can depend on the params struct without sucking in
// the full HInfController class. Same cycle-break rationale as the
// three-loop autopilot — see h_infinity_controller_params.hpp.
#include "jihad/gnc/h_infinity_controller_params.hpp"
#include "jihad/gnc/hinf_scheduler.hpp"
#include "jihad/gnc/types.hpp"

#include <Eigen/Dense>
#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// HInfController
// ---------------------------------------------------------------------------
class HInfController : public AutopilotBackend {
   public:
    explicit HInfController(HInfControllerParams params);

    // AutopilotBackend interface.
    ControlCmd compute(const NavState& nav, const GuidanceCmd& cmd,
                        int flight_phase) override;
    void reset() override { x_K_.setZero(); }
    const char* name() const noexcept override { return "h-infinity"; }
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
    const HInfControllerParams& params() const noexcept { return p_; }
    int controller_order() const noexcept {
        return static_cast<int>(p_.A_K.rows());
    }
    const Eigen::VectorXd& controller_state() const noexcept { return x_K_; }
    const Vector3& last_unsaturated_command() const noexcept {
        return last_u_unsat_;
    }
    AutopilotDiagnostics diagnostics_snapshot() const noexcept override {
        AutopilotDiagnostics d;
        d.kind = AutopilotDiagnosticKind::HInfinity;
        d.has_hinf_diagnostics = true;
        d.hinf_controller_order = controller_order();
        Scalar l1 = Scalar{0};
        for (Eigen::Index i = 0; i < x_K_.size(); ++i) {
            l1 += std::abs(x_K_[i]);
        }
        d.hinf_state_l1 = l1;
        d.has_sliding_diagnostics = true;
        d.unsat_moment_body = last_u_unsat_;
        return d;
    }

    // ---------------------------------------------------------------------
    // J-GS.1.6 — install a 2-D (Mach × altitude) gain schedule.
    //
    // After this call, `compute()` queries `schedule.params_at(mach,
    // altitude_m)` each tick and overrides the LTI realisation
    // (A_K, B_K, C_K, D_K, moment_max) with the bilinearly-
    // interpolated values. The internal controller state `x_K_`
    // persists across the swap — the schedule changes the controller
    // dynamics, not its memory.
    //
    // Pass a default-constructed (empty) `HinfScheduler` to disable
    // scheduling and revert to the construction-time `p_`.
    //
    // **HARD LIMITATION** (Rule #38 honest disclosure): the schedule's
    // controller order `n_K` (== `A_K.rows()` of every anchor) MUST
    // match the construction-time `p_.A_K.rows()`. The reason: the
    // internal controller state `x_K_` was sized to that `n_K` at
    // construction; if a schedule with a different `n_K` were
    // installed, `x_K_` would have to be (a) re-sized AND (b)
    // re-initialised (zero-padded? truncated? extrapolated from the
    // old state? — there is no single answer that preserves closed-
    // loop stability across the dimension change). Rather than pick
    // a wrong default silently, we **reject** the install:
    //
    //   * Empty schedule (default-constructed) → install (disable mode)
    //   * `schedule.controller_order() == this->controller_order()` →
    //         install (active mode)
    //   * `schedule.controller_order() != this->controller_order()` →
    //         REJECT (set `scheduling_active_` = false, leave
    //         `scheduler_` empty)
    //
    // The reject path is fail-loud against Rule #13: the boolean
    // return communicates the rejection so the caller can audit it.
    // A future J-GS.x.y session that wants to support n_K-changing
    // schedules would need to design (and test) an explicit state-
    // injection policy — outside this session's scope.
    //
    // `noexcept` — no allocation, no throw, all checks are integer
    // comparisons + `std::vector` move assignments.
    //
    // **Return value**: `true` if the schedule was installed (either
    // active or as the explicit disable), `false` if rejected on n_K
    // mismatch. Callers MUST inspect the return to surface a
    // rejection in the operator log (`[[nodiscard]]` enforces this
    // per Rule #28 + Holzmann Rule 7).
    //
    // @req SR-CTL-HINF-SCHED-RUNTIME-001 (registered in
    //   docs/system/SRS.yaml — J-R7.SR-BACKFILL-2)
    // ---------------------------------------------------------------------
    [[nodiscard]] bool set_schedule(HinfScheduler schedule) noexcept;

    // True iff a non-empty schedule is currently installed.
    bool scheduling_active() const noexcept { return scheduling_active_; }

    // Read-only access to the installed schedule (default-constructed
    // when no schedule is active).
    const HinfScheduler& schedule() const noexcept { return scheduler_; }

   private:
    HInfControllerParams p_;
    Eigen::VectorXd x_K_;        // controller state ∈ ℝ^{n_K}
    Vector3 last_u_unsat_ = Vector3::Zero();

    // J-GS.1.6 — optional 2-D scheduler. Empty (default-constructed)
    // means "use static p_". When active, every anchor in the schedule
    // shares the same n_K as the static p_ (enforced by set_schedule).
    HinfScheduler scheduler_;
    bool scheduling_active_ = false;

    // Same state-error builder as LqrController / MPC / SMC.
    Eigen::VectorXd build_state_error(const NavState& nav,
                                       const GuidanceCmd& cmd) const;
};

// ---------------------------------------------------------------------------
// Exception thrown when params violate the controller contract
// (dimension mismatch on (A_K, B_K, C_K, D_K), non-finite entries,
// non-positive moment_max, etc.).
// ---------------------------------------------------------------------------
class HInfControllerConfigError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

}  // namespace jihad::gnc
