/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/pid_cascade_scheduler_2d.hpp — Mach × altitude bilinear
// gain scheduler for the PID-cascade autopilot (J-R-CTRL-1-WIRE-pid-
// cascade closure of MOCK_DEBT::controller-scheduling-pid-cascade-
// wire-pending).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS CLASS EXISTS
// ─────────────────────────────────────────────────────────────────────────
//
// J-R-CTRL-1 (2026-06-02) added the uniform `set_schedule(const
// IGainScheduler&)` API to PIDCascadeAutopilot, but the controller was
// `declared_but_scalar` — it stashed `kind()` + `anchor_count()` and
// emitted a one-time warn, but `compute()` continued to use the static
// scalar `PIDCascadeParams::{Kp,Ki,Kd}_rate_<axis>` + `K_att_<axis>`
// gains bit-exact pre-J-R-CTRL-1 (Rule #20). A user-authored
// `gain_table.bin` for pid-cascade was therefore silently orphaned
// (Rule #16 F12 instance, tracked in MOCK_DEBT::controller-scheduling-
// pid-cascade-wire-pending).
//
// `PidCascadeScheduler2D` closes that gap by:
//
//   1. Holding a (Mach × altitude) row-major grid of `PidCascadeGainSet`
//      anchors (each anchor is the 12 PID-cascade scalar gains).
//   2. Inheriting `IGainScheduler` so `set_schedule(const IGainScheduler&)`
//      still works for diagnostic stash + warn.
//   3. Providing a per-family `set_schedule(PidCascadeScheduler2D)`
//      overload on `PIDCascadeAutopilot` that REPLACES the stash slot
//      with a live scheduler.
//   4. `PIDCascadeAutopilot::compute()` queries
//      `scheduler_->gain_at(mach, alt)` on every tick when active +
//      uses those gains instead of the static `p_` members.
//
// ─────────────────────────────────────────────────────────────────────────
// STORAGE & INTERPOLATION
// ─────────────────────────────────────────────────────────────────────────
//
// Storage reuses the canonical `LqrScheduler2D` engine — each anchor's
// 12 gains pack into a (1 × 12) Eigen row matrix, so we inherit the
// validated bilinear interpolation + edge-clamping + NaN-fail-loud
// behaviour from `LqrScheduler2D` instead of reinventing 300 LOC
// (Rule #23 — one engine, two consumers). The column layout is:
//
//   col 0:  Kp_rate_pitch
//   col 1:  Ki_rate_pitch
//   col 2:  Kd_rate_pitch
//   col 3:  Kp_rate_yaw
//   col 4:  Ki_rate_yaw
//   col 5:  Kd_rate_yaw
//   col 6:  Kp_rate_roll
//   col 7:  Ki_rate_roll
//   col 8:  Kd_rate_roll
//   col 9:  K_att_pitch       (J-UI-REACH-PH2.1)
//   col 10: K_att_yaw         (J-UI-REACH-PH2.1)
//   col 11: K_att_roll        (J-UI-REACH-PH2.1)
//
// This is the SAME 12-tuple the operator authors per-axis on Page 3.4
// (PH1.2 + PH2.1), so a gain table imported from `tools/build_pid_
// schedule.py` round-trips byte-for-byte through the wizard + back into
// the controller via this scheduler.
//
// ─────────────────────────────────────────────────────────────────────────
// SATURATION / NaN
// ─────────────────────────────────────────────────────────────────────────
//
// Inherited from `LqrScheduler2D`:
//   * Queries outside the (Mach, altitude) bounds clamp to the nearest
//     edge anchor (no extrapolation — Rule #15 fail reproducibly).
//   * NaN inputs throw `LqrSchedule2DError` (fail-loud, Rule #13).
//   * ±Inf inputs naturally clamp via the saturation branches.
//
// The `clamped_*` flags on `GainQuery2D` propagate through the per-
// family `query()` so the run loop can log envelope excursions via
// Rule #33 structured events.
//
// ─────────────────────────────────────────────────────────────────────────
// BIT-EXACT BACKWARD COMPAT
// ─────────────────────────────────────────────────────────────────────────
//
// When `PIDCascadeAutopilot` is constructed without `set_schedule`
// (or with an empty `PidCascadeScheduler2D{}`), `compute()` continues
// to use the static `p_` gains bit-exact — every existing pid-cascade
// parity test stays green (Rule #20). The scheduler activates only
// after a non-empty `set_schedule(PidCascadeScheduler2D{...})` install.
//
// @req SR-CTL-PID-SCHED2D-001 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   bilinear (Mach × altitude) PID gain interpolation contract with
//   edge clamping (no extrapolation).
// @req SR-CTL-PID-SCHED2D-002 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   IGainScheduler-compatible installation surface.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"

#include <Eigen/Dense>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// PidCascadeGainSet — the 12 per-anchor PID-cascade gains.
//
// Field order mirrors the column layout documented in the header
// rationale. Default values match `PIDCascadeParams` C++ defaults so
// an unset anchor is bit-exact with the legacy static path.
// ---------------------------------------------------------------------------
struct PidCascadeGainSet {
    Scalar Kp_rate_pitch = 0.30;
    Scalar Ki_rate_pitch = 0.05;
    Scalar Kd_rate_pitch = 0.005;
    Scalar Kp_rate_yaw   = 0.30;
    Scalar Ki_rate_yaw   = 0.05;
    Scalar Kd_rate_yaw   = 0.005;
    Scalar Kp_rate_roll  = 0.05;
    Scalar Ki_rate_roll  = 0.005;
    Scalar Kd_rate_roll  = 0.001;
    Scalar K_att_pitch   = 4.0;
    Scalar K_att_yaw     = 4.0;
    Scalar K_att_roll    = 4.0;
};

// ---------------------------------------------------------------------------
// Anchor point in the 2-D Mach × altitude PID-cascade gain grid.
// ---------------------------------------------------------------------------
struct PidCascadeSchedule2DPoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    PidCascadeGainSet gains;
};

// ---------------------------------------------------------------------------
// PidCascadeScheduler2D — owns the (Mach × altitude) PID gain grid +
// serves gain_at(mach, altitude_m) queries.
//
// Implements `IGainScheduler` so the uniform set_schedule API on
// PIDCascadeAutopilot routes through it; the per-family
// `set_schedule(PidCascadeScheduler2D)` overload (defined on the
// controller, not here) replaces the stash slot with a live scheduler.
//
// Construction throws `LqrSchedule2DError` on the same rejection modes
// as `LqrScheduler2D` (empty axis, non-finite anchor, unsorted axis,
// row-major shape mismatch, etc.). Storage is row-major (mach outer,
// altitude inner) to match `LqrScheduler2D` byte-for-byte.
// ---------------------------------------------------------------------------
class PidCascadeScheduler2D : public IGainScheduler {
   public:
    // Build from caller-owned axes + anchors. Validates by packing
    // each `PidCascadeGainSet` into a (1 × 12) row matrix and
    // delegating to `LqrScheduler2D::try_from_points` (so the
    // validation passes — single source of truth, Rule #23).
    //
    // Throws `LqrSchedule2DError` on any rejection mode.
    explicit PidCascadeScheduler2D(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<PidCascadeSchedule2DPoint> anchors);

    // noexcept default ctor — empty scheduler, `anchor_count() == 0`.
    // Used by `PIDCascadeAutopilot::set_schedule(PidCascadeScheduler2D{})`
    // as the "disable" idiom — clears the live scheduler + returns to
    // the static `p_` path (mirror of `LqrController::set_schedule
    // (LqrScheduler2D{})` semantics).
    PidCascadeScheduler2D() noexcept = default;

    // ----- IGainScheduler --------------------------------------------------
    const char* kind() const noexcept override { return "pid-cascade-2d-grid"; }
    int anchor_count() const noexcept override {
        return inner_.mach_count() * inner_.altitude_count();
    }

    // ----- Queries ---------------------------------------------------------

    // Look up the 12 PID gains at (mach, altitude_m). Throws
    // `LqrSchedule2DError` on NaN; ±Inf clamps to the edge.
    PidCascadeGainSet gain_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — same gains as `gain_at`, plus the bracket
    // indices + interpolation weights + edge-clamp flags. The run loop
    // logs these via Rule #33 events when the operator wants to see
    // whether the controller is sitting near an envelope edge.
    struct GainQuery {
        PidCascadeGainSet gains;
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

    // The underlying LqrScheduler2D is exposed for tests + diagnostics
    // that need direct access to the (1×12) row matrices (e.g. parity
    // tests asserting the on-disk binary layout matches the live grid).
    // Read-only — mutating it would break the per-family decode layer.
    const LqrScheduler2D& inner() const noexcept { return inner_; }

   private:
    LqrScheduler2D inner_;

    // Decode a (1 × 12) row matrix from `inner_.gain_at(...)` into the
    // 12-field `PidCascadeGainSet` (column order documented in the
    // header). Static so it can be reused by tests.
    static PidCascadeGainSet decode_row(const Eigen::MatrixXd& row);
};

}  // namespace jihad::gnc
