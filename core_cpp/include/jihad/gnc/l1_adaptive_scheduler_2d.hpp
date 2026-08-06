/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/l1_adaptive_scheduler_2d.hpp — Mach × altitude bilinear
// gain scheduler for the L1-Adaptive controller (Hovakimyan-Cao
// 2010 ch. 2) operator-tunable subset (J-R-CTRL-1-WIRE-adaptive-l1
// closure of MOCK_DEBT::controller-scheduling-adaptive-l1-wire-pending).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS CLASS EXISTS (+ what it deliberately does NOT schedule)
// ─────────────────────────────────────────────────────────────────────────
//
// J-R-CTRL-1 (2026-06-02) added the uniform `set_schedule(const
// IGainScheduler&)` API to L1AdaptiveController, but the controller
// was `declared_but_scalar` — it stashed `kind()` + `anchor_count()`
// and emitted a one-time warn, but `update()` continued to use the
// static `L1AdaptiveParams` bit-exact pre-J-R-CTRL-1 (Rule #20). A
// user-authored `gain_table.bin` for the L1 controller was therefore
// silently orphaned (Rule #16 F12 instance, tracked in
// MOCK_DEBT::controller-scheduling-adaptive-l1-wire-pending).
//
// `L1AdaptiveScheduler2D` closes that gap for the **operator-tunable
// envelope subset** (6 scalars per anchor):
//
//   col 0: omega_lo           (projection lower bound on ω̂)
//   col 1: omega_hi           (projection upper bound on ω̂)
//   col 2: sigma_max          (projection bound on |σ̂|)
//   col 3: gamma_omega        (adaptation gain for ω̂)
//   col 4: gamma_sigma        (adaptation gain for σ̂)
//   col 5: omega_c_filter     (low-pass filter bandwidth, rad/s)
//
// These are the envelope-tunable knobs — control effectiveness ω
// varies with q_dyn (Mach² × ρ(h)), so the projection bounds
// [omega_lo, omega_hi] naturally follow Mach × altitude. The
// adaptation rates + filter bandwidth track plant time-constants
// that also drift with operating point.
//
// **Excluded from the schedule (intentional)**:
//   * `A_m`, `b`, `c` (reference model + input/output directions) —
//     design-time per plant build (Rule #6). Same convention as
//     SmcScheduler2D's Λ exclusion + LinearMpcScheduler2D's A/B/Q/R
//     exclusion. Critically, the cached Lyapunov P_ and DC-gain
//     feedforward k_g_ both depend on (A_m, b, c) — touching these
//     would invalidate the caches and require re-running
//     `solve_continuous_lyapunov(A_mᵀ, Q)` + `A_m.fullPivLu().solve(b)`
//     each cell transition. Deferred to a future session.
//   * `a_s` (predictor decay rate) — design-time per Hovakimyan
//     §2.3.1 (Hurwitz placement, not envelope-tunable).
//   * `u_max` — static saturation policy (Rule #20 hidden-knob
//     discipline; same convention as moment_max in the other
//     controllers).
//   * `default_dt` — fallback when nav.t is absent; static.
//
// **Online-adaptation interaction**: the WHOLE POINT of L1 is to
// adapt ω̂ + σ̂ online via projection. Scheduling [omega_lo, omega_hi]
// + sigma_max changes the projection bounds — the existing hard-clamp
// at the end of the adaptation step (l1_adaptive_controller.cpp:185-188)
// pulls ω̂/σ̂ into the new range on the next tick, no special handling
// required. Smooth transitions are the operator's responsibility
// (anchor authoring discipline + Rule #32 envelope checks). The
// projection is robust to bound changes between ticks because the
// continuous-time projection guarantees invariance only in the dt → 0
// limit anyway (per the existing hard-clamp comment).
//
// **Saturation outside the grid + NaN handling**: identical to
// LqrScheduler2D (single source of truth via wrapping, Rule #23).
//
// **Bit-exact backward compat**: when `L1AdaptiveController` is
// constructed without `set_schedule` (or with an empty
// `L1AdaptiveScheduler2D{}`), `update()` continues to read these 6
// fields from the static `p_` — every existing L1 parity test stays
// green (Rule #20).
//
// @req SR-CTL-L1A-SCHED2D-001 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   bilinear (Mach × altitude) L1 operator-tunable subset
//   interpolation contract with edge clamping (no extrapolation).
// @req SR-CTL-L1A-SCHED2D-002 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   IGainScheduler-compatible installation surface.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"

#include <Eigen/Dense>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// L1AdaptiveGainSet — the 6 per-anchor L1 operator-tunable gains.
// Field defaults mirror `L1AdaptiveParams` C++ defaults bit-exact.
// ---------------------------------------------------------------------------
struct L1AdaptiveGainSet {
    Scalar omega_lo = 0.1;
    Scalar omega_hi = 10.0;
    Scalar sigma_max = 100.0;
    Scalar gamma_omega = 1.0e3;
    Scalar gamma_sigma = 1.0e3;
    Scalar omega_c_filter = 50.0;
};

// ---------------------------------------------------------------------------
// Anchor point in the 2-D Mach × altitude L1 operator-tunable grid.
// ---------------------------------------------------------------------------
struct L1AdaptiveSchedule2DPoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    L1AdaptiveGainSet gains;
};

// ---------------------------------------------------------------------------
// L1AdaptiveScheduler2D — owns the (Mach × altitude) operator-tunable
// grid + serves gain_at(mach, altitude_m) queries.
//
// Mirrors PidCascadeScheduler2D + SmcScheduler2D + LinearMpcScheduler2D:
//   * Construction throws `LqrSchedule2DError` on the same rejection
//     modes as `LqrScheduler2D` (empty axis, non-finite anchor,
//     unsorted axis, row-major shape mismatch).
//   * Implements `IGainScheduler` so the uniform set_schedule API on
//     `L1AdaptiveController` routes through it.
//   * The per-family `set_schedule(L1AdaptiveScheduler2D)` overload
//     (defined on the controller, NOT here) replaces the stash slot
//     with a live scheduler.
// ---------------------------------------------------------------------------
class L1AdaptiveScheduler2D : public IGainScheduler {
   public:
    // Build from caller-owned axes + anchors. Validates by packing
    // each `L1AdaptiveGainSet` into a (1 × 6) row matrix and
    // delegating to `LqrScheduler2D::try_from_points` (single source
    // of truth, Rule #23). Throws `LqrSchedule2DError` on any
    // rejection mode.
    explicit L1AdaptiveScheduler2D(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<L1AdaptiveSchedule2DPoint> anchors);

    // noexcept default ctor — empty scheduler, `anchor_count() == 0`.
    // Used as the "disable" idiom by
    // `L1AdaptiveController::set_schedule(L1AdaptiveScheduler2D{})`.
    L1AdaptiveScheduler2D() noexcept = default;

    // ----- IGainScheduler --------------------------------------------------
    const char* kind() const noexcept override { return "l1-adaptive-2d-grid"; }
    int anchor_count() const noexcept override {
        return inner_.mach_count() * inner_.altitude_count();
    }

    // ----- Queries ---------------------------------------------------------

    // Look up the 6 L1 operator-tunable gains at (mach, altitude_m).
    // Throws `LqrSchedule2DError` on NaN; ±Inf clamps to the edge.
    L1AdaptiveGainSet gain_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — same gains as `gain_at`, plus bracket indices
    // + interpolation weights + edge-clamp flags.
    struct GainQuery {
        L1AdaptiveGainSet gains;
        int mach_lo_index = 0;
        int mach_hi_index = 0;
        int alt_lo_index = 0;
        int alt_hi_index = 0;
        Scalar alpha_mach = 0;
        Scalar alpha_alt = 0;
        bool clamped_mach_low = false;
        bool clamped_mach_high = false;
        bool clamped_alt_low = false;
        bool clamped_alt_high = false;
    };
    GainQuery query(Scalar mach, Scalar altitude_m) const;

    // ----- Read-only accessors --------------------------------------------

    const std::vector<Scalar>& mach_axis() const noexcept {
        return inner_.mach_axis();
    }
    const std::vector<Scalar>& altitude_axis() const noexcept {
        return inner_.altitude_axis();
    }
    int mach_count() const noexcept { return inner_.mach_count(); }
    int altitude_count() const noexcept { return inner_.altitude_count(); }
    Scalar mach_min() const noexcept { return inner_.mach_min(); }
    Scalar mach_max() const noexcept { return inner_.mach_max(); }
    Scalar altitude_min_m() const noexcept { return inner_.altitude_min_m(); }
    Scalar altitude_max_m() const noexcept { return inner_.altitude_max_m(); }

    const LqrScheduler2D& inner() const noexcept { return inner_; }

   private:
    LqrScheduler2D inner_;

    // Decode a (1 × 6) row matrix from `inner_.gain_at(...)` into the
    // 6-field `L1AdaptiveGainSet`. Static so it can be reused by tests.
    static L1AdaptiveGainSet decode_row(const Eigen::MatrixXd& row);
};

}  // namespace jihad::gnc
