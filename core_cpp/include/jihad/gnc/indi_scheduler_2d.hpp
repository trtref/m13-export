/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/indi_scheduler_2d.hpp — Mach × altitude bilinear gain
// scheduler for the Incremental Nonlinear Dynamic Inversion (INDI)
// attitude controller (J-R-CTRL-1-WIRE-indi closure of
// MOCK_DEBT::controller-scheduling-indi-wire-pending).
//
//
// ─────────────────────────────────────────────────────────────────────────
// WHY THIS CLASS EXISTS (+ the heaviest payload of the 5 controllers)
// ─────────────────────────────────────────────────────────────────────────
//
// J-R-CTRL-1 (2026-06-02) added the uniform `set_schedule(const
// IGainScheduler&)` API to IndiAutopilot, but the controller was
// `declared_but_scalar` — it stashed `kind()` + `anchor_count()` and
// emitted a one-time warn, but `compute()` continued to use the static
// `IndiAutopilotParams` bit-exact pre-J-R-CTRL-1 (Rule #20). A user-
// authored `gain_table.bin` for the INDI controller was therefore
// silently orphaned (Rule #16 F12 instance, tracked in
// MOCK_DEBT::controller-scheduling-indi-wire-pending).
//
// `IndiScheduler2D` closes that gap for the **full envelope-tunable
// subset** — INDI's HEADLINE knob is the 3×3 control effectiveness
// matrix `G` (body roll/pitch/yaw → fin moment), which varies
// strongly with dynamic pressure (q_dyn = ½ρv² scales fin authority).
// The payload is the heaviest of the 5 P3.5 controllers:
//
//   col  0..8: control_effectiveness row-major (G[0][0], G[0][1],
//              G[0][2], G[1][0], ..., G[2][2])     (9 scalars)
//   col  9:    g_pinv_damping        (ill-conditioning fallback knob)
//   col 10:    omega_dot_cutoff_hz   (derivative low-pass bandwidth)
//
// = 11 scalars per anchor. The G matrix is the dominant envelope-
// tunable knob (per-axis fin authority changes with Mach + altitude),
// and `g_pinv_damping` + `omega_dot_cutoff_hz` round out the operator-
// tunable subset.
//
// **Excluded from the schedule (intentional)**:
//   * `moment_max` (Vector3 saturation) — static tuning policy, not
//     envelope-dependent (same convention as all the other 2-D
//     schedulers in the family — pid-cascade / smc / lmpc / l1).
//   * `default_dt` — fallback when nav.t is absent; static.
//   * `throw_on_singular_g` — DAL-level fail-loud policy; not a
//     numeric envelope knob.
//
// **Existing `set_control_effectiveness(...)` is NOT replaced**: the
// `IndiAutopilot` already has a direct `set_control_effectiveness(G)`
// setter for callers that want per-tick imperative control. That path
// continues to work — but if a scheduler is installed, `compute()`
// queries the scheduler each tick and OVERWRITES the static G + the
// previously-set value. The two paths are mutually exclusive — using
// both at once means "the scheduler wins". Documented at the call
// site.
//
// **Saturation outside the grid + NaN handling**: identical to
// `LqrScheduler2D` (single source of truth via wrapping, Rule #23).
//
// **Bit-exact backward compat**: when `IndiAutopilot` is constructed
// without `set_schedule` (or with an empty `IndiScheduler2D{}`),
// `compute()` continues to use the static `p_` G + filter cutoff +
// damping — every existing INDI parity test stays green (Rule #20).
//
// @req SR-CTL-INDI-SCHED2D-001 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   bilinear (Mach × altitude) INDI 11-scalar interpolation contract
//   with edge clamping (no extrapolation).
// @req SR-CTL-INDI-SCHED2D-002 (registered in docs/system/SRS.yaml — J-R7.SR-BACKFILL)
//   IGainScheduler-compatible installation surface.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/gain_scheduler.hpp"
#include "jihad/gnc/lqr_scheduler_2d.hpp"

#include <Eigen/Dense>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// IndiGainSet — the 11 per-anchor INDI envelope-tunable gains.
// Field defaults mirror `IndiAutopilotParams` C++ defaults bit-exact.
// ---------------------------------------------------------------------------
struct IndiGainSet {
    // 3×3 control effectiveness (row-major). Identity default = "all
    // axes contribute equally" placeholder (per the C++ header note
    // that the production user MUST override). Operator authoring is
    // responsible for invertibility at every anchor.
    Matrix3 control_effectiveness = Matrix3::Identity();
    Scalar g_pinv_damping = 1e-6;
    Scalar omega_dot_cutoff_hz = 50.0;
};

// ---------------------------------------------------------------------------
// Anchor point in the 2-D Mach × altitude INDI gain grid.
// ---------------------------------------------------------------------------
struct IndiSchedule2DPoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    IndiGainSet gains;
};

// ---------------------------------------------------------------------------
// IndiScheduler2D — owns the (Mach × altitude) INDI envelope-tunable
// grid + serves gain_at(mach, altitude_m) queries.
//
// Mirrors PidCascadeScheduler2D + SmcScheduler2D + LinearMpcScheduler2D
// + L1AdaptiveScheduler2D — single shared template + the heaviest
// payload (11 scalars):
//   * Construction throws `LqrSchedule2DError` on the same rejection
//     modes as `LqrScheduler2D` (empty axis, non-finite anchor,
//     unsorted axis, row-major shape mismatch).
//   * Implements `IGainScheduler` so the uniform set_schedule API on
//     `IndiAutopilot` routes through it.
//   * The per-family `set_schedule(IndiScheduler2D)` overload
//     (defined on the controller, NOT here) replaces the stash slot
//     with a live scheduler.
// ---------------------------------------------------------------------------
class IndiScheduler2D : public IGainScheduler {
   public:
    // Build from caller-owned axes + anchors. Validates by packing
    // each `IndiGainSet` into a (1 × 11) row matrix and delegating to
    // `LqrScheduler2D::try_from_points` (single source of truth,
    // Rule #23). Throws `LqrSchedule2DError` on any rejection mode.
    explicit IndiScheduler2D(
        std::vector<Scalar> mach_axis,
        std::vector<Scalar> altitude_axis,
        std::vector<IndiSchedule2DPoint> anchors);

    // noexcept default ctor — empty scheduler, `anchor_count() == 0`.
    // Used as the "disable" idiom by
    // `IndiAutopilot::set_schedule(IndiScheduler2D{})`.
    IndiScheduler2D() noexcept = default;

    // ----- IGainScheduler --------------------------------------------------
    const char* kind() const noexcept override { return "indi-2d-grid"; }
    int anchor_count() const noexcept override {
        return inner_.mach_count() * inner_.altitude_count();
    }

    // ----- Queries ---------------------------------------------------------

    // Look up the 11 INDI gains at (mach, altitude_m). Throws
    // `LqrSchedule2DError` on NaN; ±Inf clamps to the edge.
    IndiGainSet gain_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — same gains as `gain_at`, plus bracket indices
    // + interpolation weights + edge-clamp flags.
    struct GainQuery {
        IndiGainSet gains;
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

    // Decode a (1 × 11) row matrix from `inner_.gain_at(...)` into
    // the 11-field `IndiGainSet`. Static so it can be reused by tests.
    static IndiGainSet decode_row(const Eigen::MatrixXd& row);
};

}  // namespace jihad::gnc
