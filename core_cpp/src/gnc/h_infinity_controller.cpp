/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of HInfController.  See the header for the design
// rationale and the LTI realisation contract.
//
// @req SR-CTL-HINF-001, SR-CTL-HINF-002, SR-CTL-HINF-003
// @req SR-CTL-HINF-004, SR-CTL-HINF-005
//
// CATEGORY: flight_optional
//
// J-R7.3.4b split (2026-06-02): the `HInfControllerParams::make_lqg_default`
// factory MOVED to `h_infinity_controller_design.cpp` (CATEGORY: design_only)
// because it calls `jihad::design::design_lqg_ltr` → `solve_dare` (throwing
// DARE wrapper, now in `dare_throwing.cpp::design_only`). The runtime
// `compute()` only needs the pre-computed (A_K, B_K, C_K, D_K) LTI
// realisation — it never calls DARE — so it stays here and is safe to link
// into a flight binary. The throwing ctor below stays here too: it ONLY
// validates shapes + finiteness via JIHAD_THROW_OR_TRAP (which becomes
// `__builtin_trap` on -fno-exceptions builds and pulls in zero design
// symbols), so it is flight-safe.

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"

#include "jihad/gnc/scheduler_air_data.hpp"

#include <algorithm>
#include <sstream>
#include <utility>

namespace jihad::gnc {

namespace {

// Same state contract as LqrController / LinearMpcController /
// SlidingModeController.
constexpr int kStateDim = 6;
constexpr int kInputDim = 3;

void require_finite(const Eigen::MatrixXd& M, const char* name) {
    if (!M.allFinite()) {
        std::ostringstream oss;
        oss << "HInfController: " << name << " contains non-finite entries";
        JIHAD_THROW_OR_TRAP(HInfControllerConfigError(oss.str()));
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// Constructor.
// ---------------------------------------------------------------------------
HInfController::HInfController(HInfControllerParams params)
    : p_(std::move(params)) {
    if (p_.A_K.rows() != p_.A_K.cols()) {
        std::ostringstream oss;
        oss << "HInfController: A_K must be square; got "
            << p_.A_K.rows() << "x" << p_.A_K.cols();
        JIHAD_THROW_OR_TRAP(HInfControllerConfigError(oss.str()));
    }
    const int n_K = static_cast<int>(p_.A_K.rows());
    if (n_K < 1) {
        JIHAD_THROW_OR_TRAP(HInfControllerConfigError(
            "HInfController: A_K must be at least 1x1"));
    }
    if (p_.B_K.rows() != n_K || p_.B_K.cols() != kStateDim) {
        std::ostringstream oss;
        oss << "HInfController: B_K must be " << n_K << "x" << kStateDim
            << "; got " << p_.B_K.rows() << "x" << p_.B_K.cols();
        JIHAD_THROW_OR_TRAP(HInfControllerConfigError(oss.str()));
    }
    if (p_.C_K.rows() != kInputDim || p_.C_K.cols() != n_K) {
        std::ostringstream oss;
        oss << "HInfController: C_K must be " << kInputDim << "x" << n_K
            << "; got " << p_.C_K.rows() << "x" << p_.C_K.cols();
        JIHAD_THROW_OR_TRAP(HInfControllerConfigError(oss.str()));
    }
    if (p_.D_K.rows() != kInputDim || p_.D_K.cols() != kStateDim) {
        std::ostringstream oss;
        oss << "HInfController: D_K must be " << kInputDim << "x" << kStateDim
            << "; got " << p_.D_K.rows() << "x" << p_.D_K.cols();
        JIHAD_THROW_OR_TRAP(HInfControllerConfigError(oss.str()));
    }
    require_finite(p_.A_K, "A_K");
    require_finite(p_.B_K, "B_K");
    require_finite(p_.C_K, "C_K");
    require_finite(p_.D_K, "D_K");

    for (int i = 0; i < 3; ++i) {
        if (p_.moment_max(i) <= 0.0) {
            std::ostringstream oss;
            oss << "HInfController: moment_max(" << i
                << ") must be positive; got " << p_.moment_max(i);
            JIHAD_THROW_OR_TRAP(HInfControllerConfigError(oss.str()));
        }
    }

    x_K_.setZero(n_K);
}

// ---------------------------------------------------------------------------
// J-GS.1.6 — set_schedule — install a 2-D (Mach × altitude) gain
// schedule for the LTI realisation.
//
// Activation policy:
//   * Empty schedule (default-constructed) → install (disable mode).
//   * Non-empty + `schedule.controller_order() == p_.A_K.rows()` →
//     install (active mode). The state x_K_ is preserved across the
//     swap so the controller does not lose its memory at the moment
//     the schedule lights up.
//   * Non-empty + n_K mismatch → REJECT (return false, leave
//     scheduler_ empty + scheduling_active_ false). The reason and
//     the alternatives are documented in the header.
//
// Return: `[[nodiscard]] bool` — true on install (active or disable),
// false on reject. Callers MUST inspect (Rule #28 + Holzmann Rule 7).
//
// All branches are noexcept: integer comparison + std::vector + Eigen
// matrix move assignment are all noexcept.
// ---------------------------------------------------------------------------
bool HInfController::set_schedule(HinfScheduler schedule) noexcept {
    const int sched_mach = schedule.mach_count();
    const int sched_alt = schedule.altitude_count();
    if (sched_mach == 0 || sched_alt == 0) {
        // Empty — disable scheduling, revert to static p_.
        scheduler_ = std::move(schedule);
        scheduling_active_ = false;
        return true;
    }

    const int sched_n_K = schedule.controller_order();
    if (sched_n_K != static_cast<int>(p_.A_K.rows())) {
        // n_K mismatch — REJECT (Rule #13 fail-loud via the
        // [[nodiscard]] boolean return; the header documents that
        // re-sizing x_K_ across a dimension change has no safe
        // default policy, so this session's contract is to refuse).
        scheduler_ = HinfScheduler{};
        scheduling_active_ = false;
        return false;
    }

    scheduler_ = std::move(schedule);
    scheduling_active_ = true;
    return true;
}

// ---------------------------------------------------------------------------
// State-error builder — same convention as LqrController.
// ---------------------------------------------------------------------------
Eigen::VectorXd HInfController::build_state_error(const NavState& nav,
                                                    const GuidanceCmd& cmd) const {
    Eigen::VectorXd e(kStateDim);
    Vector3 dtheta = Vector3::Zero();
    if (cmd.has_quat_cmd) {
        // δθ = q_meas − q_cmd so that δθ̇ = +ω matches the plant model the H∞
        // controller K(s) was synthesised against. Feeding q_cmd − q_meas
        // (δθ̇ = −ω) makes the loop positive-feedback and diverges
        // (J-R7.72; test_attitude_regulation_signs.cpp).
        const Vector4 q_meas = nav.quat;
        const Vector4 q_cmd = cmd.quat_cmd;
        dtheta = quat_error_axis(q_meas, q_cmd);
    }

    Vector3 omega_err = nav.omega_body;
    if (cmd.has_omega_cmd) {
        omega_err -= cmd.omega_cmd;
    }

    e.segment<3>(0) = dtheta;
    e.segment<3>(3) = omega_err;
    return e;
}

// ---------------------------------------------------------------------------
// compute — hot-path call.
//
// Note the order: we read x_K[k], compute u[k] from it, then update
// x_K[k+1] for the next tick.  This is the standard feed-forward
// convention; the alternative (update first, then read) would inject
// a one-step phase shift that the synthesis didn't account for.
// ---------------------------------------------------------------------------
ControlCmd HInfController::compute(const NavState& nav,
                                     const GuidanceCmd& cmd,
                                     int /*flight_phase*/) {
    const Eigen::VectorXd e = build_state_error(nav, cmd);

    // J-GS.1.6 — pick the active LTI realisation. When scheduling is
    // off, point to the construction-time static p_ (bit-exact
    // backward compat, no copies). When on, query the scheduler and
    // bind to the returned struct (which holds bilinearly-
    // interpolated A_K/B_K/C_K/D_K/moment_max; n_K guaranteed equal
    // to the static p_.A_K.rows() by set_schedule).
    //
    // Cost note: the scheduled path allocates a temporary
    // HInfControllerParams (~4 Eigen heap blocks for the matrices).
    // That is acceptable for J-GS.1.6 — the scheduled tick is opt-in,
    // and the J-GS.1.x roadmap explicitly notes (lqr_scheduler_2d.hpp
    // line 32-35) that a pinned working buffer is a Phase 2
    // optimisation. Rule #26 is honoured for the unscheduled path
    // (which is the only one all existing tests exercise).
    HInfControllerParams scheduled;
    const HInfControllerParams* active = &p_;
    if (scheduling_active_) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        scheduled = scheduler_.params_at(air.mach, air.altitude_m);
        active = &scheduled;
    }

    // Output equation:  u = C_K · x_K + D_K · e
    const Eigen::VectorXd u_unsat_v = active->C_K * x_K_ + active->D_K * e;
    Vector3 u_unsat(u_unsat_v(0), u_unsat_v(1), u_unsat_v(2));

    // State update for the next tick:  x_K[k+1] = A_K · x_K + B_K · e
    x_K_ = active->A_K * x_K_ + active->B_K * e;

    last_u_unsat_ = u_unsat;

    // Per-axis moment saturation — same convention as LQR / MPC / SMC.
    Vector3 u = u_unsat;
    ControlCmd out;
    out.force_body = Vector3::Zero();
    out.saturated = false;
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = active->moment_max(i);
        if (u(i) > lim) {
            u(i) = lim;
            out.saturated = true;
        } else if (u(i) < -lim) {
            u(i) = -lim;
            out.saturated = true;
        }
    }
    out.moment_body = u;
    return out;
}

}  // namespace jihad::gnc
