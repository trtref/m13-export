/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of `IndiAutopilot` (Sieberling 2010 — Incremental
// Nonlinear Dynamic Inversion).
//
// @req SR-CTL-INDI-001, SR-CTL-INDI-002, SR-CTL-INDI-003
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/scheduler_air_data.hpp"  // J-R-CTRL-1-WIRE-indi
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46) — stash-and-warn helper

#include <Eigen/Dense>

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace jihad::gnc {

namespace {

// Damped pseudo-inverse for a 3×3 matrix via SVD.
Matrix3 damped_pinv(const Matrix3& G, Scalar damping) {
    Eigen::JacobiSVD<Matrix3> svd(G, Eigen::ComputeFullU |
                                       Eigen::ComputeFullV);
    Vector3 s = svd.singularValues();
    for (int i = 0; i < 3; ++i) {
        // Tikhonov regularisation: σ → σ / (σ² + damping²).
        const Scalar denom = s(i) * s(i) + damping * damping;
        s(i) = (denom > Scalar{0}) ? s(i) / denom : Scalar{0};
    }
    return svd.matrixV() * s.asDiagonal() * svd.matrixU().transpose();
}

}  // namespace

IndiAutopilot::IndiAutopilot(IndiAutopilotParams params)
    : p_(std::move(params)) {}

// J-R-CTRL-1 (Rule #46) — legacy abstract path still warns + stashes
// when an UNKNOWN scheduler type is installed. The per-family overload
// `set_schedule(IndiScheduler2D)` (added J-R-CTRL-1-WIRE-indi) writes
// `scheduler_` below instead, which IS consumed each tick.
void IndiAutopilot::set_schedule(const IGainScheduler& schedule) noexcept {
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

// J-R-CTRL-1-WIRE-indi (2026-06-03) — per-family overload. Mirror of
// the smc/lmpc/l1/pid-cascade pattern. Empty scheduler = the "disable"
// idiom (reverts to static `p_` bit-exact).
void IndiAutopilot::set_schedule(IndiScheduler2D scheduler) noexcept {
    scheduler_ = std::move(scheduler);
}

void IndiAutopilot::reset() {
    omega_filt_       = Vector3::Zero();
    omega_filt_init_  = false;
    last_moment_      = Vector3::Zero();
    omega_dot_meas_   = Vector3::Zero();
    last_t_.reset();
}

ControlCmd IndiAutopilot::compute(const NavState& nav,
                                    const GuidanceCmd& cmd,
                                    int /*flight_phase*/) {
    // J-R-CTRL-1-WIRE-indi (2026-06-03) — query the live scheduler
    // ONCE per tick when active and swap the 11 envelope-tunable
    // fields into `p_` for the duration of this call. Restore the
    // previous values on exit so external observers (params()) see
    // the static defaults between ticks — matches the "scheduler is
    // operator's runtime knob, not a permanent mutation" contract
    // established by L1AdaptiveController::update(... mach, alt).
    //
    // The swap covers control_effectiveness (3×3) + g_pinv_damping +
    // omega_dot_cutoff_hz. moment_max + default_dt +
    // throw_on_singular_g stay static (saturation + fallback
    // policies, Rule #20 hidden-knob discipline).
    Matrix3 prev_G;
    Scalar prev_g_pinv_damping = 0;
    Scalar prev_omega_dot_cutoff_hz = 0;
    const bool sched_active = scheduling_active();
    if (sched_active) {
        const SchedulerAirData air =
            derive_scheduler_air_data_at_boundary(
                nav, DynamicPressureSampleBoundary::CurrentSchedulerTick);
        const auto gains = scheduler_.gain_at(air.mach, air.altitude_m);
        prev_G                   = p_.control_effectiveness;
        prev_g_pinv_damping      = p_.g_pinv_damping;
        prev_omega_dot_cutoff_hz = p_.omega_dot_cutoff_hz;
        p_.control_effectiveness = gains.control_effectiveness;
        p_.g_pinv_damping        = gains.g_pinv_damping;
        p_.omega_dot_cutoff_hz   = gains.omega_dot_cutoff_hz;
    }
    // RAII-equivalent restore via a sentinel — clean even if the body
    // throws (e.g. throw_on_singular_g + singular interpolated G).
    struct ScopedRestore {
        IndiAutopilotParams* p;
        bool active;
        Matrix3 G;
        Scalar damping;
        Scalar cutoff;
        ~ScopedRestore() {
            if (active) {
                p->control_effectiveness = G;
                p->g_pinv_damping        = damping;
                p->omega_dot_cutoff_hz   = cutoff;
            }
        }
    } restore{&p_, sched_active, prev_G, prev_g_pinv_damping,
              prev_omega_dot_cutoff_hz};

    // ── 0. dt ─────────────────────────────────────────────────────
    Scalar dt = p_.default_dt;
    if (last_t_.has_value()) {
        const Scalar candidate = nav.t - *last_t_;
        if (std::isfinite(candidate) && candidate > 0) {
            dt = candidate;
        }
    }
    last_t_ = nav.t;

    const Vector3 omega(nav.omega_body);

    // ── 1. ω̇_meas via first-order low-pass + finite difference ───
    if (!omega_filt_init_) {
        omega_filt_      = omega;
        omega_dot_meas_  = Vector3::Zero();
        omega_filt_init_ = true;
    } else {
        const Scalar omega_c =
            Scalar{2} * constants::PI * p_.omega_dot_cutoff_hz;
        const Scalar alpha = Scalar{1} - std::exp(-omega_c * dt);
        const Vector3 omega_filt_new =
            omega_filt_ + alpha * (omega - omega_filt_);
        omega_dot_meas_ = (omega_filt_new - omega_filt_) / dt;
        omega_filt_     = omega_filt_new;
    }

    // ── 2. Virtual control ν_cmd from guidance ─────────────────────
    // The caller passes the desired body-frame angular acceleration in
    // `cmd.angular_accel_cmd_body` (when has_angular_accel_cmd is set).
    // Falls back to "ν_cmd = 0" (regulate to current ω) if absent.
    Vector3 nu_cmd = Vector3::Zero();
    if (cmd.has_angular_accel_cmd) {
        nu_cmd = Vector3(cmd.angular_accel_cmd_body);
    }

    // ── 3. Incremental dynamic inversion (Sieberling eq. 14) ──────
    //   u_cmd = u_prev + G⁺ · (ν_cmd − ω̇_meas)
    const Matrix3& G = p_.control_effectiveness;
    Eigen::FullPivLU<Matrix3> lu(G);
    Matrix3 G_inv;
    if (lu.isInvertible()) {
        G_inv = lu.solve(Matrix3::Identity());
    } else if (p_.throw_on_singular_g) {
        JIHAD_THROW_OR_TRAP(std::runtime_error(
            "IndiAutopilot::compute: control effectiveness G is singular"));
    } else {
        G_inv = damped_pinv(G, p_.g_pinv_damping);
    }

    const Vector3 delta_moment = G_inv * (nu_cmd - omega_dot_meas_);
    Vector3 moment = last_moment_ + delta_moment;

    // ── 4. Saturation per axis ─────────────────────────────────────
    bool saturated = false;
    for (int i = 0; i < 3; ++i) {
        const Scalar lim = p_.moment_max(i);
        if (moment(i) >  lim) { moment(i) =  lim; saturated = true; }
        if (moment(i) < -lim) { moment(i) = -lim; saturated = true; }
    }
    last_moment_ = moment;

    ControlCmd out;
    out.moment_body = moment;
    out.force_body  = Vector3::Zero();
    out.saturated   = saturated;
    return out;
}

}  // namespace jihad::gnc
