/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/l1_adaptive_controller.hpp — L1-Adaptive controller per
// Hovakimyan & Cao (2010) ch. 2 (single-input scalar form, suitable
// for tactical-rocket inner loops where the dominant uncertainty is
// the (mass-changing, Mach-varying) control gain on each axis).
//
// The plant model
// ---------------
//
//     ẋ(t)  =  A_m·x(t)  +  b·( ω·u(t)  +  σ(t) )
//     y(t)  =  cᵀ·x(t)
//
// where
//
//   * `A_m` is a Hurwitz reference model the closed loop is asked to
//     match.
//   * `b`   is a known input direction.
//   * `ω`   is an unknown control gain in `[ω_lo, ω_hi]`, both > 0.
//   * `σ(t)` is a slowly-varying matched disturbance (any function in
//     `L_∞` with bounded slope).
//
// L1 control law (Hovakimyan §2.3)
// --------------------------------
//
//     1. State predictor:
//          x̂̇(t) = A_m·x̂(t) + b·( ω̂(t)·u(t) + σ̂(t) ) − a_s · (x̂ − x)
//
//        with a Hurwitz `a_s · I` term that decays the prediction
//        error.
//
//     2. Adaptation laws (projection to bound estimates):
//          ω̂̇(t)  = Γ_ω · Proj( ω̂,  −u·bᵀ·P·(x̂ − x), ω_lo, ω_hi )
//          σ̂̇(t)  = Γ_σ · Proj( σ̂,  −bᵀ·P·(x̂ − x),     σ_max, ... )
//
//        `P` solves the Lyapunov equation `A_mᵀ·P + P·A_m = −Q` for
//        any Q ≻ 0 — handed in by the caller (or default identity).
//
//     3. Low-pass filter on the control:
//          u(s)  =  − C(s) · ( ω̂(s) · u(s) + σ̂(s)  −  k_g · r(s) )
//
//        where `C(s)` is a stable strictly-proper low-pass and
//        `k_g = −1 / (cᵀ · A_m⁻¹ · b)` enforces unit DC gain to the
//        reference `r(t)`.  The filter bandwidth `ω_c` is the single
//        knob controlling the speed-vs-robustness trade-off — the
//        defining feature of L1 adaptive control.
//
// Discrete-time implementation
// ----------------------------
// We discretize all dynamics with explicit Euler at the autopilot's
// sample rate `dt`.  Stevens-grade fixed-step deterministic integration
// (no sub-stepping) keeps WCET predictable.
//
// Scope of v1
// -----------
// **Single-input, n-state plant (scalar `u`).**  Three-axis body-rate
// regulation can be handled by three L1 instances — one per axis — when
// the cross-axis coupling is weak (typical tactical missile in the
// linear regime).  Multi-input MIMO L1 is deferred to a follow-up.
//
// Vaporware status
// ----------------
// Closes the `adaptive` controller flag previously marked
// `availability="experimental"` in `algorithms_meta.py`.
//
// @req SR-CTL-L1A-001, SR-CTL-L1A-002, SR-CTL-L1A-003, SR-CTL-L1A-004

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"  // Rule #46 — IGainScheduler
#include "jihad/gnc/l1_adaptive_scheduler_2d.hpp"  // J-R-CTRL-1-WIRE-adaptive-l1

#include <Eigen/Core>

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Tunable parameters.
// ---------------------------------------------------------------------------
struct L1AdaptiveParams {
    Eigen::MatrixXd A_m;          // (n × n) Hurwitz reference dynamics
    Eigen::VectorXd b;            // (n)     input direction (known)
    Eigen::VectorXd c;            // (n)     output direction (cᵀ x = y)

    Scalar omega_lo = 0.1;        // lower bound on control gain ω
    Scalar omega_hi = 10.0;       // upper bound on control gain ω
    Scalar sigma_max = 100.0;     // bound on |σ̂|

    Scalar gamma_omega = 1.0e3;   // adaptation gain for ω̂  (Γ_ω)
    Scalar gamma_sigma = 1.0e3;   // adaptation gain for σ̂  (Γ_σ)

    Scalar a_s = 10.0;            // predictor decay rate (Hurwitz)

    Scalar omega_c_filter = 50.0; // low-pass bandwidth on u (rad/s)

    Scalar u_max = 100.0;         // saturation on |u|
    Scalar default_dt = 0.001;    // fallback when nav.t is absent
};

// ---------------------------------------------------------------------------
// Errors.
// ---------------------------------------------------------------------------
class L1AdaptiveError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// L1AdaptiveController — single-input adaptive regulator.
// ---------------------------------------------------------------------------
class L1AdaptiveController {
   public:
    explicit L1AdaptiveController(L1AdaptiveParams params);

    // Tick: takes the *measured* plant state `x` and the reference
    // signal `r`.  Returns the filtered control `u(t)`.
    Scalar update(const Eigen::VectorXd& x, Scalar r, Scalar t);

    void reset();

    // Diagnostics.
    Scalar omega_hat()       const noexcept { return omega_hat_; }
    Scalar sigma_hat()       const noexcept { return sigma_hat_; }
    const Eigen::VectorXd& x_hat() const noexcept { return x_hat_; }
    Scalar u_filtered()      const noexcept { return u_filt_; }

    const L1AdaptiveParams& params() const noexcept { return p_; }

    // ---------------------------------------------------------------------
    // J-R-CTRL-1 (Rule #46) — uniform set_schedule interface.
    //
    // Status: **declared_but_scalar** (`MDB.yaml::adaptive::
    // supports_scheduling = declared_but_scalar`). The L1 controller's
    // structural gains (`A_m`, `gamma_omega`, `gamma_sigma`,
    // `omega_c_filter`) can be Mach × altitude scheduled even though
    // the WHOLE POINT of L1 is to adapt ω̂, σ̂ ONLINE — the schedule
    // would provide bounded initial guesses + envelope-aware
    // projection limits (`omega_lo`, `omega_hi`). The wiring lives
    // in J-R-CTRL-1-WIRE-adaptive-l1 (see
    // MOCK_DEBT::controller-scheduling-adaptive-l1-wire-pending).
    //
    // Identical stash-and-warn contract as the 4 other declared_but_scalar
    // controllers. Diagnostic name `"adaptive-l1"` (matches `MDB.yaml`).
    //
    // NOTE: `L1AdaptiveController` is NOT an `AutopilotBackend` (it is a
    // SISO design-time tool — see registry note at
    // `core_cpp/src/gnc/algorithm_registrations.cpp:393`). Its
    // `set_schedule` lives on the class directly.
    void set_schedule(const IGainScheduler& schedule) noexcept;

    // J-R-CTRL-1-WIRE-adaptive-l1 (2026-06-03) — per-family overload
    // that replaces the stash slot with a live scheduler `update()`
    // queries each tick. Mirror of `PIDCascadeAutopilot::set_schedule
    // (PidCascadeScheduler2D)` + `SlidingModeController::set_schedule
    // (SmcScheduler2D)` + `LinearMpcController::set_schedule
    // (LinearMpcScheduler2D)`.
    //
    // Empty `L1AdaptiveScheduler2D{}` = the "disable" idiom (reverts
    // to static `p_` operator-tunable subset bit-exact). The 6-field
    // payload covers omega_lo/omega_hi (projection bounds) + sigma_max
    // + gamma_omega/gamma_sigma (adaptation rates) + omega_c_filter
    // (low-pass bandwidth). A_m/b/c/a_s stay on the static
    // L1AdaptiveParams (cached P_ + k_g_ depend on them — deferred).
    //
    // Operator note: `update()` needs nav state to compute (Mach,
    // altitude) for the scheduler query, but the existing
    // `update(x, r, t)` signature doesn't carry it. The scheduler
    // query uses the OVERLOAD `update(x, r, t, mach, altitude_m)`
    // added below. The legacy 3-arg `update(x, r, t)` continues to
    // use the static `p_` even when a scheduler is installed (Rule
    // #20 backward compat for existing callers).
    void set_schedule(L1AdaptiveScheduler2D scheduler) noexcept;

    // J-R-CTRL-1-WIRE-adaptive-l1 (2026-06-03) — 5-arg overload that
    // carries the (mach, altitude_m) needed for scheduler queries.
    // When `scheduling_active()` returns true, queries the live
    // scheduler each tick for the 6-field operator-tunable subset.
    // When false (or when called via the 3-arg legacy overload), uses
    // the static `p_` bit-exact (Rule #20).
    Scalar update(const Eigen::VectorXd& x, Scalar r, Scalar t,
                   Scalar mach, Scalar altitude_m);

    bool scheduling_stashed() const noexcept { return stash_anchor_count_ > 0; }
    const char* stashed_scheduler_kind() const noexcept {
        return stash_kind_;
    }
    int stashed_anchor_count() const noexcept { return stash_anchor_count_; }

    // True iff the per-family overload was called with a non-empty
    // scheduler. When true, `update(...)` queries the scheduler when
    // called via the 5-arg overload.
    bool scheduling_active() const noexcept {
        return scheduler_.anchor_count() > 0;
    }
    const L1AdaptiveScheduler2D& scheduler() const noexcept { return scheduler_; }

    // Diagnostic name used by `set_schedule` and `MDB.yaml`. Matches
    // the registry id `"adaptive"` (`algorithm_registrations.cpp:386`)
    // for parity, but tagged with "-l1" suffix so error messages
    // surface the algorithm family.
    const char* name() const noexcept { return "adaptive-l1"; }

   private:
    L1AdaptiveParams p_;

    // Adaptive estimates.
    Scalar omega_hat_;
    Scalar sigma_hat_;

    // Predictor + filter state.
    Eigen::VectorXd x_hat_;
    Scalar u_filt_;
    Scalar k_g_;                       // DC-gain feedforward

    // Lyapunov solution P (n × n) used by the projection step.
    Eigen::MatrixXd P_;

    // Time tracking for finite differencing.
    Scalar last_t_;
    bool   last_t_valid_ = false;

    // Validation (called from the constructor).
    void validate_params() const;
    void compute_lyapunov_P();

    // Scalar-projection update — keeps `theta` inside [lo, hi] when
    // the gradient would drive it past the boundary.
    static Scalar projection(Scalar theta, Scalar grad, Scalar lo,
                              Scalar hi);

    // J-R-CTRL-1 (Rule #46) — declared_but_scalar stash slot.
    const char* stash_kind_ = "";
    int stash_anchor_count_ = 0;
    bool stash_warning_emitted_ = false;

    // J-R-CTRL-1-WIRE-adaptive-l1 (2026-06-03) — live operator-tunable
    // subset scheduler. Default-constructed empty; `set_schedule(
    // L1AdaptiveScheduler2D)` installs a live grid + activates the
    // tick-body query path via the 5-arg `update(x, r, t, mach, alt)`
    // overload.
    L1AdaptiveScheduler2D scheduler_;
};

}  // namespace jihad::gnc
