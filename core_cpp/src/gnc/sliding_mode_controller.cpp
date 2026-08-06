/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of SlidingModeController.  See the header for the
// algorithmic + design rationale.
//
// @req SR-CTL-SMC-001, SR-CTL-SMC-002, SR-CTL-SMC-003
// @req SR-CTL-SMC-004, SR-CTL-SMC-005
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"  // J-R-CTRL-1-WIRE-smc — (mach, alt) helper
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46)
#include "jihad/gnc/sliding_mode_controller.hpp"

#include <Eigen/Dense>  // Eigen::LDLT — explicit, not via common/types.hpp (Rule #15)
#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

namespace {

// Saturation of a 3-vector with per-axis thresholds Phi.
//   sat_i(x) = clamp(x_i / Phi_i, -1, +1)
// Replaces the hard sign() function and turns the discontinuous SMC
// reaching law into a continuous high-gain feedback inside the
// boundary layer.  Phi_i must be > 0; the constructor enforces it.
Vector3 sat_box(const Vector3& s, const Vector3& Phi) {
    Vector3 out;
    for (int i = 0; i < 3; ++i) {
        const Scalar y = s(i) / Phi(i);
        out(i) = std::clamp(y, Scalar{-1}, Scalar{+1});
    }
    return out;
}

}  // namespace

// ---------------------------------------------------------------------------
// Default factory.
// ---------------------------------------------------------------------------
SlidingModeControllerParams SlidingModeControllerParams::make_default(Scalar /*dt*/) {
    SlidingModeControllerParams p;
    // Constructor field initialisers already set the canonical values;
    // we override Lambda explicitly here so a `make_default()` call
    // returns a value that is independent of the field-initialiser
    // order (defends against future header edits silently changing
    // the default).
    p.Lambda = Eigen::Matrix3d::Identity() * 5.0;
    p.K = Vector3(5.0, 5.0, 5.0);
    p.Phi = Vector3(0.1, 0.1, 0.1);
    p.eta = Scalar{5.0};
    p.moment_max = Vector3(0.5, 5.0, 5.0);
    return p;
}

// ---------------------------------------------------------------------------
// Constructor.
// ---------------------------------------------------------------------------
SlidingModeController::SlidingModeController(SlidingModeControllerParams params)
    : p_(std::move(params)) {
    if (p_.Lambda.rows() != 3 || p_.Lambda.cols() != 3) {
        std::ostringstream oss;
        oss << "SlidingModeController: Lambda must be 3x3; got "
            << p_.Lambda.rows() << "x" << p_.Lambda.cols();
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(oss.str()));
    }
    if (!p_.Lambda.allFinite()) {
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(
            "SlidingModeController: Lambda contains non-finite entries"));
    }
    // Symmetric positive-definite check via LDLT info — strict, but
    // matches the Lyapunov derivation that requires Λ > 0.
    const Eigen::Matrix3d Lsym =
        Scalar{0.5} * (p_.Lambda + p_.Lambda.transpose());
    Eigen::LDLT<Eigen::Matrix3d> ldlt(Lsym);
    if (ldlt.info() != Eigen::Success || !ldlt.isPositive()) {
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(
            "SlidingModeController: Lambda must be symmetric "
            "positive-definite"));
    }

    for (int i = 0; i < 3; ++i) {
        if (p_.K(i) <= 0.0) {
            std::ostringstream oss;
            oss << "SlidingModeController: K(" << i
                << ") must be positive; got " << p_.K(i);
            JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(oss.str()));
        }
        if (p_.Phi(i) <= 0.0) {
            std::ostringstream oss;
            oss << "SlidingModeController: Phi(" << i
                << ") must be positive; got " << p_.Phi(i);
            JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(oss.str()));
        }
        if (p_.moment_max(i) <= 0.0) {
            std::ostringstream oss;
            oss << "SlidingModeController: moment_max(" << i
                << ") must be positive; got " << p_.moment_max(i);
            JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(oss.str()));
        }
    }
    if (p_.eta < 0.0) {
        std::ostringstream oss;
        oss << "SlidingModeController: eta must be ≥ 0; got " << p_.eta;
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(oss.str()));
    }
    if (p_.J.rows() != 3 || p_.J.cols() != 3) {
        std::ostringstream oss;
        oss << "SlidingModeController: J must be 3x3; got "
            << p_.J.rows() << "x" << p_.J.cols();
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(oss.str()));
    }
    if (!p_.J.allFinite()) {
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(
            "SlidingModeController: J contains non-finite entries"));
    }
    // Symmetric positive-definite check via LDLT (matches the Λ guard) — the
    // gyroscopic-cancel equivalent control is invalid for a non-PD J.
    const Eigen::Matrix3d Jsym =
        Scalar{0.5} * (p_.J + p_.J.transpose());
    Eigen::LDLT<Eigen::Matrix3d> jldlt(Jsym);
    if (jldlt.info() != Eigen::Success || !jldlt.isPositive()) {
        JIHAD_THROW_OR_TRAP(SlidingModeControllerConfigError(
            "SlidingModeController: J must be symmetric positive-definite"));
    }
}

// ---------------------------------------------------------------------------
// State-error builder — same convention as LqrController +
// LinearMpcController.
// ---------------------------------------------------------------------------
Eigen::VectorXd SlidingModeController::build_state_error(
        const NavState& nav, const GuidanceCmd& cmd) const {
    Eigen::VectorXd x(6);
    Vector3 dtheta = Vector3::Zero();
    if (cmd.has_quat_cmd) {
        // δθ = q_meas − q_cmd so that δθ̇ = +ω matches the sliding-surface model
        // s = Λ·δθ + ω (sliding ⇒ ω = −Λ·δθ ⇒ δθ̇ = −Λ·δθ, decays). Feeding
        // q_cmd − q_meas (δθ̇ = −ω) inverts the surface and diverges
        // (J-R7.72; test_attitude_regulation_signs.cpp).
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

// J-R-CTRL-1 (Rule #46) — legacy abstract path still warns + stashes
// when an UNKNOWN scheduler type is installed. The per-family overload
// `set_schedule(SmcScheduler2D)` (added J-R-CTRL-1-WIRE-smc) writes
// `scheduler_` below instead, which IS consumed each tick.
void SlidingModeController::set_schedule(const IGainScheduler& schedule) noexcept {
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

// J-R-CTRL-1-WIRE-smc (2026-06-03) — per-family overload. Mirror of
// `PIDCascadeAutopilot::set_schedule(PidCascadeScheduler2D)`. Empty
// scheduler = the "disable" idiom (reverts to static `p_` bit-exact).
void SlidingModeController::set_schedule(SmcScheduler2D scheduler) noexcept {
    scheduler_ = std::move(scheduler);
}

// ---------------------------------------------------------------------------
// compute — hot-path call.
// ---------------------------------------------------------------------------
ControlCmd SlidingModeController::compute(const NavState& nav,
                                            const GuidanceCmd& cmd,
                                            int /*flight_phase*/) {
    const Eigen::VectorXd x = build_state_error(nav, cmd);
    const Vector3 dtheta = x.segment<3>(0);
    const Vector3 omega = x.segment<3>(3);

    // J-R-CTRL-1-WIRE-smc (2026-06-03) — query the live scheduler ONCE
    // per tick when active. Inactive path mirrors static `p_` bit-
    // exact into the local `gains` so the downstream code is uniform
    // (no per-axis if/else inside the hot loop — Rule #26 RT-bounded).
    // The branch is predictable (`scheduling_active()` never changes
    // inside compute), one mispredict at install boundary.
    //
    // `derive_scheduler_air_data(nav)` mirrors the LQR/three-loop/H∞/
    // pid-cascade controllers' query helper. NaN inputs throw via the
    // scheduler's gain_at — derive_scheduler_air_data clamps non-
    // finite NavState fields before the call so the only NaN path is
    // a poisoned schedule (Rule #13 fail-loud).
    SmcGainSet gains;
    if (scheduling_active()) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        gains = scheduler_.gain_at(air.mach, air.altitude_m);
    } else {
        gains.K_roll    = p_.K(0);
        gains.K_pitch   = p_.K(1);
        gains.K_yaw     = p_.K(2);
        gains.Phi_roll  = p_.Phi(0);
        gains.Phi_pitch = p_.Phi(1);
        gains.Phi_yaw   = p_.Phi(2);
        gains.eta       = p_.eta;
    }

    // Sliding surface  s = Λ · δθ + ω. Λ stays on `p_` (design-time
    // per plan — built from aero, not envelope-dependent).
    const Vector3 s = p_.Lambda * dtheta + omega;

    // Boundary-layer saturated reaching action. Phi comes from `gains`
    // (scheduled or static — uniform shape).
    const Vector3 Phi(gains.Phi_roll, gains.Phi_pitch, gains.Phi_yaw);
    const Vector3 sat_s = sat_box(s, Phi);

    // Equivalent control on the nominal plant  ω̇ = v, with the desired body
    // angular acceleration v = −Λ·ω − K ⊙ sat(s/Φ) − η · s (rad/s²). K + eta
    // come from `gains`; Λ stays on `p_` (design-time). The result v is a
    // rate-space command INDEPENDENT of the airframe's inertia — the same
    // gains reach the surface on a 0.04 kg·m² roll axis and a 1.2 kg·m²
    // pitch axis. The runner expects a body MOMENT, so the controller
    // multiplies v by J and adds the gyroscopic coupling ω×(J·ω) the Euler
    // equation in equations_of_motion.cpp subtracts: that cancels to ω̇ = v
    // on the real plant. Slotine-Li §7.5; Sanner & Slotine 1992.
    const Vector3 K(gains.K_roll, gains.K_pitch, gains.K_yaw);
    Vector3 v_accel;
    for (int i = 0; i < 3; ++i) {
        v_accel(i) = -(p_.Lambda * omega)(i)
                     - K(i) * sat_s(i)
                     - gains.eta * s(i);
    }
    const Vector3 Jw = p_.J * omega;
    Vector3 u_unsat = p_.J * v_accel + omega.cross(Jw);

    last_s_ = s;
    last_u_unsat_ = u_unsat;

    // Per-axis moment saturation — same convention as LQR / MPC.
    Vector3 u = u_unsat;
    ControlCmd out;
    out.force_body = Vector3::Zero();
    out.saturated = false;
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = p_.moment_max(i);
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
