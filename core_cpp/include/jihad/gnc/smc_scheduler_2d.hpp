/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/smc_scheduler_2d.hpp — Mach × altitude bilinear gain
// scheduler for the Sliding-Mode Control attitude controller
// (J-R-CTRL-1-WIRE-smc closure of MOCK_DEBT::controller-scheduling-
// smc-wire-pending).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS CLASS EXISTS
// ─────────────────────────────────────────────────────────────────────────
//
// J-R-CTRL-1 (2026-06-02) added the uniform `set_schedule(const
// IGainScheduler&)` API to SlidingModeController, but the controller
// was `declared_but_scalar` — it stashed `kind()` + `anchor_count()`
// and emitted a one-time warn, but `compute()` continued to use the
// static scalar `SlidingModeControllerParams::{K,Phi,eta}` bit-exact
// pre-J-R-CTRL-1 (Rule #20). A user-authored `gain_table.bin` for
// the SMC controller was therefore silently orphaned (Rule #16 F12
// instance, tracked in MOCK_DEBT::controller-scheduling-smc-wire-
// pending).
//
// `SmcScheduler2D` closes that gap by mirroring the
// `PidCascadeScheduler2D` pattern (J-R-CTRL-1-WIRE-pid-cascade,
// 2026-06-03): wrap `LqrScheduler2D` as the inner engine + pack each
// anchor's gains into a row matrix. The SMC payload is smaller — 7
// scalars vs 12 for pid-cascade — so the column layout is:
//
//   col 0: K_roll
//   col 1: K_pitch
//   col 2: K_yaw
//   col 3: Phi_roll
//   col 4: Phi_pitch
//   col 5: Phi_yaw
//   col 6: eta
//
// **Excluded from the schedule (intentional)**:
//   * `Lambda` (3×3 sliding-manifold matrix) — design-time per plan
//     (built from aero, NOT envelope-dependent); ships from the
//     static `SlidingModeControllerParams`.
//   * `moment_max` (Vector3 saturation) — static tuning policy, not
//     envelope-dependent (same convention as `PidCascadeScheduler2D`
//     and the J-GS.1.6 `LqrScheduler2D`).
//
// **Saturation outside the grid + NaN handling**: identical to
// `LqrScheduler2D` (see `lqr_scheduler_2d.hpp` for the full contract).
// Edge clamping + NaN-throw + ±Inf-clamp inherit byte-for-byte from
// the inner engine (Rule #23 — one validator, two consumers).
//
// **Bit-exact backward compat**: when `SlidingModeController` is
// constructed without `set_schedule` (or with an empty
// `SmcScheduler2D{}`), `compute()` continues to use the static `p_`
// gains bit-exact — every existing SMC parity test stays green
// (Rule #20). The scheduler activates only after a non-empty
// `set_schedule(SmcScheduler2D{...})` install.
//
// @req SR-CTL-SMC-SCHED2D-001 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   bilinear (Mach × altitude) SMC gain interpolation contract with
//   edge clamping (no extrapolation).
// @req SR-CTL-SMC-SCHED2D-002 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   IGainScheduler-compatible installation surface.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"

#include <Eigen/Dense>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// SmcGainSet — the 7 per-anchor SMC gains. Field defaults mirror
// `SlidingModeControllerParams` C++ defaults so an unset anchor is
// bit-exact with the legacy static path.
// ---------------------------------------------------------------------------
struct SmcGainSet {
    Scalar K_roll  = 5.0;
    Scalar K_pitch = 5.0;
    Scalar K_yaw   = 5.0;
    Scalar Phi_roll  = 0.1;
    Scalar Phi_pitch = 0.1;
    Scalar Phi_yaw   = 0.1;
    Scalar eta = 5.0;
};

// ---------------------------------------------------------------------------
// Anchor point in the 2-D Mach × altitude SMC gain grid.
// ---------------------------------------------------------------------------
struct SmcSchedule2DPoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    SmcGainSet gains;
};

// ---------------------------------------------------------------------------
// SmcScheduler2D — owns the (Mach × altitude) SMC gain grid + serves
// gain_at(mach, altitude_m) queries.
//
// Mirrors `PidCascadeScheduler2D` from J-R-CTRL-1-WIRE-pid-cascade:
//   * Construction throws `LqrSchedule2DError` on the same rejection
//     modes as `LqrScheduler2D` (empty axis, non-finite anchor,
//     unsorted axis, row-major shape mismatch).
//   * Implements `IGainScheduler` so the uniform set_schedule API on
//     `SlidingModeController` routes through it.
//   * The per-family `set_schedule(SmcScheduler2D)` overload (defined
//     on the controller, NOT here) replaces the stash slot with a
//     live scheduler.
// ---------------------------------------------------------------------------
class SmcScheduler2D : public IGainScheduler {
   public:
    // Build from caller-owned axes + anchors. Validates by packing
    // each `SmcGainSet` into a (1 × 7) row matrix and delegating to
    // `LqrScheduler2D::try_from_points` (single source of truth,
    // Rule #23). Throws `LqrSchedule2DError` on any rejection mode.
    explicit SmcScheduler2D(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<SmcSchedule2DPoint> anchors);

    // noexcept default ctor — empty scheduler, `anchor_count() == 0`.
    // Used as the "disable" idiom by
    // `SlidingModeController::set_schedule(SmcScheduler2D{})`.
    SmcScheduler2D() noexcept = default;

    // ----- IGainScheduler --------------------------------------------------
    const char* kind() const noexcept override { return "smc-2d-grid"; }
    int anchor_count() const noexcept override {
        return inner_.mach_count() * inner_.altitude_count();
    }

    // ----- Queries ---------------------------------------------------------

    // Look up the 7 SMC gains at (mach, altitude_m). Throws
    // `LqrSchedule2DError` on NaN; ±Inf clamps to the edge.
    SmcGainSet gain_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — same gains as `gain_at`, plus the bracket
    // indices + interpolation weights + edge-clamp flags.
    struct GainQuery {
        SmcGainSet gains;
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

    // Decode a (1 × 7) row matrix from `inner_.gain_at(...)` into the
    // 7-field `SmcGainSet`. Static so it can be reused by tests.
    static SmcGainSet decode_row(const Eigen::MatrixXd& row);
};

}  // namespace jihad::gnc
