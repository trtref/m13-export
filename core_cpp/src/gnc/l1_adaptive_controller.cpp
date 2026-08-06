/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of `L1AdaptiveController` (Hovakimyan & Cao 2010 ch. 2).
//
// @req SR-CTL-L1A-001, SR-CTL-L1A-002, SR-CTL-L1A-003, SR-CTL-L1A-004
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/l1_adaptive_controller.hpp"
#include "jihad/gnc/scheduler_stash.hpp"  // J-R-CTRL-1 (Rule #46)

#include "jihad/math/lyap_eq.hpp"

#include <Eigen/Dense>

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

L1AdaptiveController::L1AdaptiveController(L1AdaptiveParams params)
    : p_(std::move(params)),
      omega_hat_(0),
      sigma_hat_(0),
      u_filt_(0),
      k_g_(0),
      last_t_(0),
      last_t_valid_(false) {
    validate_params();
    compute_lyapunov_P();

    // Initial estimate: midpoint of the bound on ω, zero on σ.
    omega_hat_ = Scalar{0.5} * (p_.omega_lo + p_.omega_hi);
    sigma_hat_ = 0;

    x_hat_ = Eigen::VectorXd::Zero(p_.A_m.rows());

    // Feedforward gain k_g = -1 / (cᵀ · A_m⁻¹ · b).
    const Eigen::VectorXd ainv_b = p_.A_m.fullPivLu().solve(p_.b);
    const Scalar denom = p_.c.dot(ainv_b);
    if (std::abs(denom) < Scalar{1e-12}) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: cᵀ · A_m⁻¹ · b is zero — pick a "
            "different output direction or reference model"));
    }
    k_g_ = -Scalar{1} / denom;
}

void L1AdaptiveController::validate_params() const {
    const Eigen::Index n = p_.A_m.rows();
    if (p_.A_m.cols() != n) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: A_m must be square"));
    }
    if (p_.b.size() != n) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: b must have A_m.rows() entries"));
    }
    if (p_.c.size() != n) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: c must have A_m.rows() entries"));
    }
    if (!(p_.omega_lo > 0) || !(p_.omega_hi > p_.omega_lo)) {
        std::ostringstream oss;
        oss << "L1AdaptiveController: require 0 < omega_lo < omega_hi "
               "(got "
            << p_.omega_lo << ", " << p_.omega_hi << ")";
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(oss.str()));
    }
    if (!(p_.sigma_max > 0)) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: sigma_max must be > 0"));
    }
    if (!(p_.gamma_omega > 0) || !(p_.gamma_sigma > 0)) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: gamma_omega and gamma_sigma must be > 0"));
    }
    if (!(p_.a_s > 0)) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: a_s must be > 0 (predictor must decay)"));
    }
    if (!(p_.omega_c_filter > 0)) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: omega_c_filter must be > 0"));
    }
    if (!(p_.u_max > 0)) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController: u_max must be > 0"));
    }
}

void L1AdaptiveController::compute_lyapunov_P() {
    // Solve  A_mᵀ·P + P·A_m + Q = 0   with Q = I (default).
    // The helper expects   A·X + X·Aᵀ + Q = 0   i.e. left-multiplied
    // by A.  We feed `A_mᵀ` to make  A_mᵀ·P + P·A_m + I = 0.
    const Eigen::Index n = p_.A_m.rows();
    const Eigen::MatrixXd Q = Eigen::MatrixXd::Identity(n, n);
#if defined(__cpp_exceptions) && __cpp_exceptions
    try {
        P_ = jihad::math::solve_continuous_lyapunov(p_.A_m.transpose(), Q);
    } catch (const jihad::math::LyapunovError& e) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            std::string("L1AdaptiveController: A_m must be Hurwitz — "
                        "Lyapunov solve failed: ") + e.what()));
    }
#else
    P_ = jihad::math::solve_continuous_lyapunov(p_.A_m.transpose(), Q);
#endif
}

Scalar L1AdaptiveController::projection(Scalar theta, Scalar grad,
                                          Scalar lo, Scalar hi) {
    // Standard scalar smooth projection: zero out the gradient
    // component pushing past the boundary.
    if (theta >= hi && grad > 0) return 0;
    if (theta <= lo && grad < 0) return 0;
    return grad;
}

void L1AdaptiveController::reset() {
    omega_hat_    = Scalar{0.5} * (p_.omega_lo + p_.omega_hi);
    sigma_hat_    = 0;
    u_filt_       = 0;
    x_hat_.setZero();
    last_t_valid_ = false;
}

// J-R-CTRL-1 (Rule #46) — legacy abstract path still warns + stashes
// when an UNKNOWN scheduler type is installed. The per-family overload
// `set_schedule(L1AdaptiveScheduler2D)` (added J-R-CTRL-1-WIRE-adaptive-l1)
// writes `scheduler_` below instead, which IS consumed each tick via
// the 5-arg `update(x, r, t, mach, altitude_m)` overload.
void L1AdaptiveController::set_schedule(const IGainScheduler& schedule) noexcept {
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

// J-R-CTRL-1-WIRE-adaptive-l1 (2026-06-03) — per-family overload.
// Mirror of the smc/lmpc/pid-cascade pattern. Empty scheduler = the
// "disable" idiom (reverts to static `p_` bit-exact for both
// `update(x, r, t)` and `update(x, r, t, mach, altitude_m)`).
void L1AdaptiveController::set_schedule(L1AdaptiveScheduler2D scheduler) noexcept {
    scheduler_ = std::move(scheduler);
}

// J-R-CTRL-1-WIRE-adaptive-l1 (2026-06-03) — 5-arg overload carrying
// (mach, altitude_m). When `scheduling_active()`, queries the live
// scheduler once per tick and overrides the local copy of the 6-field
// operator-tunable subset. Otherwise delegates to the 3-arg legacy
// path. Rule #20 backward compat: empty scheduler ⇒ bit-exact same
// output as 3-arg path.
Scalar L1AdaptiveController::update(const Eigen::VectorXd& x, Scalar r,
                                      Scalar t, Scalar mach,
                                      Scalar altitude_m) {
    if (scheduling_active()) {
        const auto gains = scheduler_.gain_at(mach, altitude_m);
        // Hot-swap the scheduled 6 fields into `p_` for this tick.
        // (The other p_ fields — A_m/b/c/a_s/u_max/default_dt — stay
        // bit-exact; they're design-time and feed the cached P_/k_g_.)
        // We restore the previous values at the end so external
        // observers see the static defaults between ticks, matching
        // the "the schedule is operator's runtime knob, not a
        // permanent mutation" contract.
        const Scalar prev_omega_lo       = p_.omega_lo;
        const Scalar prev_omega_hi       = p_.omega_hi;
        const Scalar prev_sigma_max      = p_.sigma_max;
        const Scalar prev_gamma_omega    = p_.gamma_omega;
        const Scalar prev_gamma_sigma    = p_.gamma_sigma;
        const Scalar prev_omega_c_filter = p_.omega_c_filter;
        p_.omega_lo       = gains.omega_lo;
        p_.omega_hi       = gains.omega_hi;
        p_.sigma_max      = gains.sigma_max;
        p_.gamma_omega    = gains.gamma_omega;
        p_.gamma_sigma    = gains.gamma_sigma;
        p_.omega_c_filter = gains.omega_c_filter;
        const Scalar out = update(x, r, t);  // 3-arg path uses scheduled p_
        p_.omega_lo       = prev_omega_lo;
        p_.omega_hi       = prev_omega_hi;
        p_.sigma_max      = prev_sigma_max;
        p_.gamma_omega    = prev_gamma_omega;
        p_.gamma_sigma    = prev_gamma_sigma;
        p_.omega_c_filter = prev_omega_c_filter;
        return out;
    }
    // Inactive scheduler ⇒ legacy 3-arg path bit-exact (Rule #20).
    return update(x, r, t);
}

Scalar L1AdaptiveController::update(const Eigen::VectorXd& x, Scalar r,
                                      Scalar t) {
    if (x.size() != p_.A_m.rows()) {
        JIHAD_THROW_OR_TRAP(L1AdaptiveError(
            "L1AdaptiveController::update: x.size() must match A_m.rows()"));
    }

    // dt bookkeeping.
    Scalar dt = p_.default_dt;
    if (last_t_valid_) {
        const Scalar candidate = t - last_t_;
        if (std::isfinite(candidate) && candidate > 0) {
            dt = candidate;
        }
    }
    last_t_ = t;
    last_t_valid_ = true;

    // ── 1. Prediction error  e = x̂ − x  ─────────────────────────
    const Eigen::VectorXd e = x_hat_ - x;

    // ── 2. Adaptation laws (projection) ────────────────────────
    // Gradient direction from the Lyapunov derivative. The negative
    // sign in front of `bᵀ·P·e` ensures stability of the predictor.
    const Eigen::VectorXd b_P_e = p_.b.transpose() * P_;
    const Scalar bPe = b_P_e.dot(e);    // scalar bᵀ · P · e

    const Scalar grad_omega = -u_filt_ * bPe;
    const Scalar grad_sigma = -bPe;

    omega_hat_ += dt * p_.gamma_omega *
                   projection(omega_hat_, grad_omega,
                              p_.omega_lo, p_.omega_hi);
    sigma_hat_ += dt * p_.gamma_sigma *
                   projection(sigma_hat_, grad_sigma,
                              -p_.sigma_max, p_.sigma_max);
    // Hard-clamp safety net: explicit Euler with a large gain can
    // overshoot the projection boundary in a single tick.  The
    // continuous-time projection guarantees invariance only in the
    // limit dt → 0.  Clamp here to guarantee invariance in discrete
    // time as well.
    if (omega_hat_ < p_.omega_lo) omega_hat_ = p_.omega_lo;
    if (omega_hat_ > p_.omega_hi) omega_hat_ = p_.omega_hi;
    if (sigma_hat_ < -p_.sigma_max) sigma_hat_ = -p_.sigma_max;
    if (sigma_hat_ >  p_.sigma_max) sigma_hat_ =  p_.sigma_max;

    // ── 3. Predictor update (explicit Euler) ───────────────────
    const Eigen::VectorXd x_hat_dot =
        p_.A_m * x_hat_ +
        p_.b * (omega_hat_ * u_filt_ + sigma_hat_) -
        p_.a_s * e;
    x_hat_ += dt * x_hat_dot;

    // ── 4. Low-pass filter on the control ─────────────────────
    // First-order: u_filt += ω_c · dt · (u_target − u_filt)
    //
    // Target: u* = (k_g · r − ω̂ · u_filt − σ̂) / max(ω̂, ε)
    //
    // We avoid the singular `ω̂ → 0` case by using `max(ω̂, ω_lo)`.
    const Scalar omega_safe = std::max(omega_hat_, p_.omega_lo);
    const Scalar u_target =
        (k_g_ * r - sigma_hat_) / omega_safe;

    const Scalar alpha = Scalar{1} - std::exp(-p_.omega_c_filter * dt);
    u_filt_ += alpha * (u_target - u_filt_);

    // ── 5. Saturation ─────────────────────────────────────────
    if (u_filt_ >  p_.u_max) u_filt_ =  p_.u_max;
    if (u_filt_ < -p_.u_max) u_filt_ = -p_.u_max;

    return u_filt_;
}

}  // namespace jihad::gnc
