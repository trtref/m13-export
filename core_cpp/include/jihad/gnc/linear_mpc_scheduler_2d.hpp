/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/linear_mpc_scheduler_2d.hpp — Mach × altitude bilinear
// gain scheduler for the Linear-MPC attitude controller's
// integral-output-correction trio (J-R-CTRL-1-WIRE-linear-mpc
// closure of MOCK_DEBT::controller-scheduling-linear-mpc-wire-pending).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS CLASS EXISTS (+ what it deliberately does NOT schedule)
// ─────────────────────────────────────────────────────────────────────────
//
// J-R-CTRL-1 (2026-06-02) added the uniform `set_schedule(const
// IGainScheduler&)` API to LinearMpcController, but the controller
// was `declared_but_scalar` — it stashed `kind()` + `anchor_count()`
// and emitted a one-time warn, but `compute()` continued to use the
// static `LinearMpcParams` bit-exact pre-J-R-CTRL-1 (Rule #20). A
// user-authored `gain_table.bin` for the LMPC controller was
// therefore silently orphaned (Rule #16 F12 instance, tracked in
// MOCK_DEBT::controller-scheduling-linear-mpc-wire-pending).
//
// `LinearMpcScheduler2D` closes that gap for the **integral-output-
// correction trio** (J-R7.10.2-INTEGRAL-ARCH-UNIFIED, 2026-06-02):
//
//   col 0: attitude_integral_gain          (scalar)
//   col 1: attitude_integral_clamp_roll    (scalar)
//   col 2: attitude_integral_clamp_pitch   (scalar)
//   col 3: attitude_integral_clamp_yaw     (scalar)
//   col 4: attitude_integral_leak_hz       (scalar)
//
// = 5 scalars per anchor. These are the SS-error-closure knobs from
// Maciejowski 2002 §3.5 / Camacho-Bordons 2007 §4.5 — the standard
// LMPC formulation minimises deviation from the ORIGIN (not the
// REFERENCE), so under plant damping the closed-loop equilibrium
// attitude error is non-zero (~94% SS on canonical pitch plant);
// the integral output correction fixes that. Plant damping varies
// strongly with q_dyn ⇒ Mach × altitude ⇒ the integral trio is the
// natural envelope-tunable knob.
//
// **Excluded from the schedule (intentional)**:
//   * `A`, `B` (plant linearisation, 6×6 + 6×3) — design-time per
//     plant build (Rule #6). Same convention as Λ in
//     `SmcScheduler2D`.
//   * `Q`, `R`, `Q_terminal` (cost matrices) — touching these would
//     require `rebuild_prediction()` to run on every cell-boundary
//     crossing (recomputes the (mN × mN) Hessian H_ + (mN × n)
//     gradient map F_ — non-trivial WCET hit). Deferred to a future
//     session that adds lazy-rebuild detection (cached cell index +
//     dirty-bit + WCET measurement). Tracked separately when the
//     need arises.
//   * `horizon`, `moment_max`, `qp_opts` — architectural knobs, not
//     envelope-dependent (Rule #20 hidden-knob discipline).
//
// **Saturation outside the grid + NaN handling**: identical to
// `LqrScheduler2D` (single source of truth via wrapping, Rule #23).
//
// **Bit-exact backward compat**: when `LinearMpcController` is
// constructed without `set_schedule` (or with an empty
// `LinearMpcScheduler2D{}`), `compute()` continues to read the
// integral trio from the static `p_` — every existing LMPC parity
// test stays green (Rule #20).
//
// @req SR-CTL-LMPC-SCHED2D-001 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   bilinear (Mach × altitude) LMPC integral-trio interpolation
//   contract with edge clamping (no extrapolation).
// @req SR-CTL-LMPC-SCHED2D-002 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   IGainScheduler-compatible installation surface.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"

#include <Eigen/Dense>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// LinearMpcGainSet — the 5 per-anchor LMPC integral-trio gains.
// Field defaults mirror `LinearMpcParams` C++ defaults bit-exact
// (gain=0 disables the correction — bit-exact legacy path).
// ---------------------------------------------------------------------------
struct LinearMpcGainSet {
    Scalar attitude_integral_gain = 0.0;          // (J-R7.10.2: 0 = bypass)
    Scalar attitude_integral_clamp_roll  = 1.0;   // rad·s
    Scalar attitude_integral_clamp_pitch = 1.0;
    Scalar attitude_integral_clamp_yaw   = 1.0;
    Scalar attitude_integral_leak_hz = 0.0;       // 0 = pure integrator
};

// ---------------------------------------------------------------------------
// Anchor point in the 2-D Mach × altitude LMPC integral-trio grid.
// ---------------------------------------------------------------------------
struct LinearMpcSchedule2DPoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    LinearMpcGainSet gains;
};

// ---------------------------------------------------------------------------
// LinearMpcScheduler2D — owns the (Mach × altitude) integral-trio
// grid + serves gain_at(mach, altitude_m) queries.
//
// Mirrors `PidCascadeScheduler2D` + `SmcScheduler2D`:
//   * Construction throws `LqrSchedule2DError` on the same rejection
//     modes as `LqrScheduler2D` (empty axis, non-finite anchor,
//     unsorted axis, row-major shape mismatch).
//   * Implements `IGainScheduler` so the uniform set_schedule API on
//     `LinearMpcController` routes through it.
//   * The per-family `set_schedule(LinearMpcScheduler2D)` overload
//     (defined on the controller, NOT here) replaces the stash slot
//     with a live scheduler.
// ---------------------------------------------------------------------------
class LinearMpcScheduler2D : public IGainScheduler {
   public:
    // Build from caller-owned axes + anchors. Validates by packing
    // each `LinearMpcGainSet` into a (1 × 5) row matrix and
    // delegating to `LqrScheduler2D::try_from_points` (single source
    // of truth, Rule #23). Throws `LqrSchedule2DError` on any
    // rejection mode.
    explicit LinearMpcScheduler2D(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<LinearMpcSchedule2DPoint> anchors);

    // noexcept default ctor — empty scheduler, `anchor_count() == 0`.
    // Used as the "disable" idiom by
    // `LinearMpcController::set_schedule(LinearMpcScheduler2D{})`.
    LinearMpcScheduler2D() noexcept = default;

    // ----- IGainScheduler --------------------------------------------------
    const char* kind() const noexcept override { return "linear-mpc-2d-grid"; }
    int anchor_count() const noexcept override {
        return inner_.mach_count() * inner_.altitude_count();
    }

    // ----- Queries ---------------------------------------------------------

    // Look up the 5 LMPC integral-trio gains at (mach, altitude_m).
    // Throws `LqrSchedule2DError` on NaN; ±Inf clamps to the edge.
    LinearMpcGainSet gain_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — same gains as `gain_at`, plus bracket indices
    // + interpolation weights + edge-clamp flags.
    struct GainQuery {
        LinearMpcGainSet gains;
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

    // Decode a (1 × 5) row matrix from `inner_.gain_at(...)` into
    // the 5-field `LinearMpcGainSet`. Static so it can be reused
    // by tests.
    static LinearMpcGainSet decode_row(const Eigen::MatrixXd& row);
};

}  // namespace jihad::gnc
