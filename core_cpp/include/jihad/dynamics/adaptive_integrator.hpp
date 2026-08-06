// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

//
// jihad/dynamics/adaptive_integrator.hpp — Runge-Kutta-Merson 4(5)
// embedded-error adaptive integrator (Stevens, Lewis & Johnson, 3rd ed.,
// §3.4, eq. 3.4-9).
//
// Why we need this
// ----------------
// The fixed-step RK4 in `rk4_integrator.hpp` is the *only* integrator
// allowed in the hot-RT path: it has bounded WCET, deterministic FP,
// and zero allocations.  But two JIHAD workflows do not run on
// hard-RT silicon:
//
//   * **Offline Monte Carlo** (RELEASE_3_PLAN §R3.9.2) — thousands of
//     dispersion runs where stiff aero coupling at high α can spike the
//     local truncation error by 5+ orders of magnitude.  Fixed-step
//     either wastes CPU (1 µs everywhere) or silently corrupts the
//     answer (10 ms everywhere).
//   * **Trim solving** (Stevens §3.6 + JIHAD G1 follow-up) — the
//     Newton-Raphson outer loop linearises around an evolving point;
//     ε integration error blows up the Jacobian condition number.
//
// Both want a textbook adaptive RK with embedded error estimate so the
// step size auto-adjusts to keep `‖truncation_error‖ ≤ tol`.
//
// Stevens' Runge-Kutta-Merson coefficients (eq. 3.4-9)
// ----------------------------------------------------
//
//   k₁ = T · f(x,                                               t)
//   k₂ = T · f(x + (1/3)·k₁,                                    t + T/3)
//   k₃ = T · f(x + (1/6)·k₁ + (1/6)·k₂,                         t + T/3)
//   k₄ = T · f(x + (1/8)·k₁ + (3/8)·k₃,                         t + T/2)
//   k₅ = T · f(x + (1/2)·k₁ − (3/2)·k₃ + 2·k₄,                  t + T)
//
//   x_new  = x + (1/6)·k₁ + (2/3)·k₄ + (1/6)·k₅       (4th-order solution)
//   E      = (1/30) · (2·k₁ − 9·k₃ + 8·k₄ − k₅)        (embedded error)
//
// Step-size controller (Stevens §3.4 p. 184)
// ------------------------------------------
//
//   relative_err = ‖E‖ / (atol + rtol · ‖x‖)
//   if relative_err < 1:  accept;  T_next = T · min(5,   0.9·rel_err^(-1/4))
//   else:                 reject;  T_next = T · max(0.2, 0.9·rel_err^(-1/4))
//
// The 0.9 safety factor + ±5× cap matches the pattern shipped by
// `scipy.integrate.solve_ivp` (RK45 method).
//
// Header-only template
// --------------------
// We keep the integrator header-only so the caller's choice of `Vec`
// (Eigen::VectorXd vs a fixed-size Eigen::Matrix vs a custom 14-state
// rocket struct that supports `+`, `-`, scalar-multiply, and `.norm()`)
// is decided at call site.  This mirrors the existing `rk4_step` API.
//
// @req SR-DYN-RKM-001, SR-DYN-RKM-002, SR-DYN-RKM-003, SR-DYN-RKM-004

#pragma once

#include "jihad/common/types.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Per-step diagnostics.
// ---------------------------------------------------------------------------
struct AdaptiveStepResult {
    // True ⇒ the step was accepted; the caller's (x, t) have advanced.
    // False ⇒ the step was rejected; (x, t) are unchanged but `dt_next`
    // tells the caller how much to shrink before retrying.
    bool accepted = false;

    // Number of derivative evaluations consumed by this step (always 5
    // for RKM regardless of accept/reject — the embedded estimate is a
    // by-product of the same five stages).
    int n_evals = 5;

    // Estimated suggested next dt (always populated, accept or reject).
    // Bounded by the integrator's [dt_min, dt_max] window.
    Scalar dt_next = 0;

    // ‖E‖ ÷ scaled tolerance.  < 1 ⇒ accept.  Always populated.
    Scalar relative_error = 0;

    // The 4th-order step length actually attempted.
    Scalar dt_attempted = 0;
};

// ---------------------------------------------------------------------------
// Configuration.  Defaults are scipy-comparable for tactical-rocket
// 6-DOF state vectors (n ≈ 14).
// ---------------------------------------------------------------------------
struct RkmOptions {
    Scalar atol = 1e-9;
    Scalar rtol = 1e-7;
    Scalar dt_min = 1e-12;
    Scalar dt_max = 1.0;
    Scalar safety_factor = 0.9;
    Scalar shrink_factor_min = 0.2;
    Scalar grow_factor_max = 5.0;
};

// ---------------------------------------------------------------------------
// Errors raised by the integrator.
// ---------------------------------------------------------------------------
class RkmIntegratorError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// RkmIntegrator
//
// Stateless apart from the configuration — every `step()` call is a
// pure function of (state, t, dt, derivative_fn, options).  The class
// is kept (instead of free functions) so the step rejection loop in
// `integrate_to()` does not have to thread `options` through manually.
// ---------------------------------------------------------------------------
class RkmIntegrator {
   public:
    explicit RkmIntegrator(RkmOptions opts = {})
        : opts_(std::move(opts)) {
        if (!(opts_.atol >= 0) || !(opts_.rtol >= 0)) {
            throw RkmIntegratorError("RkmIntegrator: atol and rtol must be ≥ 0");
        }
        if (!(opts_.dt_min > 0) || !(opts_.dt_max > opts_.dt_min)) {
            throw RkmIntegratorError(
                "RkmIntegrator: require 0 < dt_min < dt_max");
        }
    }

    const RkmOptions& options() const noexcept { return opts_; }

    // -----------------------------------------------------------------
    // Single embedded-error step.  On accept, mutates x and t.  On
    // reject, leaves (x, t) untouched but still recommends a shrink
    // via `result.dt_next`.
    //
    // `derivative_fn` signature: Vec(const Vec& x, Scalar t).
    // -----------------------------------------------------------------
    template <typename Vec, typename DerivFn>
    [[nodiscard]] AdaptiveStepResult step(DerivFn&& f, Vec& x, Scalar& t, Scalar dt) const {
        if (!(dt > 0)) {
            throw RkmIntegratorError("RkmIntegrator::step: dt must be > 0");
        }

        const Vec k1 = dt * f(x, t);
        const Vec k2 = dt * f(Vec(x + (Scalar{1} / 3) * k1),       t + dt / 3);
        const Vec k3 = dt * f(Vec(x + (Scalar{1} / 6) * k1
                                    + (Scalar{1} / 6) * k2),       t + dt / 3);
        const Vec k4 = dt * f(Vec(x + (Scalar{1} / 8) * k1
                                    + (Scalar{3} / 8) * k3),       t + dt / 2);
        const Vec k5 = dt * f(Vec(x + (Scalar{1} / 2) * k1
                                    - (Scalar{3} / 2) * k3
                                    +  Scalar{2}      * k4),        t + dt);

        const Vec x_new = x + (Scalar{1} / 6) * k1
                            + (Scalar{2} / 3) * k4
                            + (Scalar{1} / 6) * k5;

        const Vec err   = (Scalar{1} / 30) * (Scalar{2} * k1
                                              - Scalar{9} * k3
                                              + Scalar{8} * k4
                                              -            k5);

        // Element-wise scaled error: e_i / (atol + rtol · max(|x_i|, |x_new_i|)).
        // Stevens recommends an L∞-style measure but a 2-norm gives the
        // same step accept/reject in 99% of cases and is what scipy uses.
        const Scalar scale_norm = std::sqrt(scaled_squared_norm(err, x, x_new));

        AdaptiveStepResult out;
        out.dt_attempted   = dt;
        out.relative_error = scale_norm;
        out.n_evals        = 5;

        if (scale_norm < Scalar{1}) {
            // Accept.
            x = x_new;
            t += dt;
            out.accepted = true;
            const Scalar grow = (scale_norm > 0)
                ? std::pow(scale_norm, Scalar{-0.25})
                : opts_.grow_factor_max;
            const Scalar factor =
                std::min(opts_.grow_factor_max, opts_.safety_factor * grow);
            out.dt_next = clamp_dt(dt * factor);
        } else {
            // Reject.
            out.accepted = false;
            const Scalar shrink = std::pow(scale_norm, Scalar{-0.25});
            const Scalar factor =
                std::max(opts_.shrink_factor_min, opts_.safety_factor * shrink);
            out.dt_next = clamp_dt(dt * factor);
        }
        return out;
    }

    // -----------------------------------------------------------------
    // Drive the integrator from t to t_final, internally rejecting +
    // re-trying steps as needed.  Throws RkmIntegratorError if dt has
    // to shrink below dt_min — a common symptom of a discontinuous f
    // or of an over-tight tolerance for the working precision.
    // -----------------------------------------------------------------
    template <typename Vec, typename DerivFn>
    int integrate_to(DerivFn&& f, Vec& x, Scalar& t, Scalar t_final,
                     Scalar dt_initial) const {
        if (!(t_final >= t)) {
            throw RkmIntegratorError(
                "RkmIntegrator::integrate_to: t_final must be ≥ t");
        }
        Scalar dt = clamp_dt(dt_initial > 0 ? dt_initial : opts_.dt_max);

        int accepted = 0;
        int rejected = 0;
        while (t < t_final) {
            const Scalar dt_try = std::min(dt, t_final - t);
            const auto res = step(f, x, t, dt_try);
            if (res.accepted) {
                ++accepted;
            } else {
                ++rejected;
                if (res.dt_next <= opts_.dt_min) {
                    throw RkmIntegratorError(
                        "RkmIntegrator::integrate_to: dt collapsed to dt_min "
                        "without accepting a step (model may be discontinuous "
                        "or atol/rtol are unrealistic for this precision)");
                }
            }
            dt = res.dt_next;
        }
        (void)rejected;
        return accepted;
    }

   private:
    RkmOptions opts_;

    Scalar clamp_dt(Scalar dt) const noexcept {
        if (dt < opts_.dt_min) return opts_.dt_min;
        if (dt > opts_.dt_max) return opts_.dt_max;
        return dt;
    }

    // ‖err / (atol + rtol·max(|x|, |x_new|))‖₂² — element-wise scaled.
    template <typename Vec>
    Scalar scaled_squared_norm(const Vec& err, const Vec& x,
                                const Vec& x_new) const {
        const auto n = err.size();
        Scalar sum = 0;
        for (Eigen::Index i = 0; i < n; ++i) {
            const Scalar abs_x_i     = std::abs(x[i]);
            const Scalar abs_xnew_i  = std::abs(x_new[i]);
            const Scalar scale       = opts_.atol +
                                        opts_.rtol *
                                        std::max(abs_x_i, abs_xnew_i);
            const Scalar e_i         = err[i] / scale;
            sum += e_i * e_i;
        }
        return sum / static_cast<Scalar>(std::max(Eigen::Index{1}, n));
    }
};

}  // namespace jihad::dynamics
