/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::SmcScheduler2D — see header for the
// storage layout, interpolation contract, and the reuse-of-
// LqrScheduler2D rationale (Rule #23, J-R-CTRL-1-WIRE-smc closure).
//
// CATEGORY: flight_optional
// @req SR-CTL-SMC-SCHED2D-001, SR-CTL-SMC-SCHED2D-002

#include "jihad/gnc/smc_scheduler_2d.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <stdexcept>
#include <string>
#include <utility>

namespace jihad::gnc {

namespace {

// Pack a `SmcGainSet` into the 7-column row layout documented in the
// header. Pulled out so the constructor + (future) export tools share
// one column-order definition.
Eigen::MatrixXd encode_row(const SmcGainSet& g) {
    Eigen::MatrixXd row(1, 7);
    row(0, 0) = g.K_roll;
    row(0, 1) = g.K_pitch;
    row(0, 2) = g.K_yaw;
    row(0, 3) = g.Phi_roll;
    row(0, 4) = g.Phi_pitch;
    row(0, 5) = g.Phi_yaw;
    row(0, 6) = g.eta;
    return row;
}

}  // namespace

// ---------------------------------------------------------------------------
// decode_row — symmetric inverse of encode_row. Defensive shape check
// stays as belt-and-suspenders even though the inner engine guarantees
// the shape via its validator.
// ---------------------------------------------------------------------------
SmcGainSet SmcScheduler2D::decode_row(const Eigen::MatrixXd& row) {
    if (row.rows() != 1 || row.cols() != 7) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "SmcScheduler2D::decode_row: expected (1 × 7), got ("
            + std::to_string(row.rows()) + " × "
            + std::to_string(row.cols()) + ")"));
    }
    SmcGainSet g;
    g.K_roll    = row(0, 0);
    g.K_pitch   = row(0, 1);
    g.K_yaw     = row(0, 2);
    g.Phi_roll  = row(0, 3);
    g.Phi_pitch = row(0, 4);
    g.Phi_yaw   = row(0, 5);
    g.eta       = row(0, 6);
    return g;
}

// ---------------------------------------------------------------------------
// Throwing constructor — encode every anchor + delegate to LqrScheduler2D.
// Same rejection contract byte-for-byte (Rule #23).
//
// **Note**: LqrScheduler2D does NOT enforce SMC-specific positivity
// constraints (K > 0, Phi > 0). The `SlidingModeController` ctor
// validates positivity when the static `p_` is built; scheduled gains
// hit a similar guard at the consumer (the SMC compute() body uses
// Phi as a saturation denominator, so Phi ≤ 0 would produce NaN via
// 0/0 — caught by Rule #12 adversarial fixtures, not here).
// Documenting the gap honestly (Rule #38): operators who author a
// SMC schedule are responsible for keeping K + Phi positive at every
// anchor; the scheduler's bilinear interp is convex-hull-bounded, so
// positive corners imply positive interpolated values.
// ---------------------------------------------------------------------------
SmcScheduler2D::SmcScheduler2D(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<SmcSchedule2DPoint> anchors) {
    std::vector<LqrSchedule2DPoint> inner_anchors;
    inner_anchors.reserve(anchors.size());
    for (const auto& a : anchors) {
        LqrSchedule2DPoint p;
        p.mach = a.mach;
        p.altitude_m = a.altitude_m;
        p.K = encode_row(a.gains);
        inner_anchors.push_back(std::move(p));
    }
    inner_ = LqrScheduler2D(std::move(mach_axis),
                            std::move(altitude_axis),
                            std::move(inner_anchors));
}

// ---------------------------------------------------------------------------
// gain_at — bilinear interpolation via the inner engine, then decode.
// ---------------------------------------------------------------------------
SmcGainSet SmcScheduler2D::gain_at(Scalar mach,
                                    Scalar altitude_m) const {
    return decode_row(inner_.gain_at(mach, altitude_m));
}

// ---------------------------------------------------------------------------
// query — propagate the GainQuery2D bracket + clamp flags so the run
// loop can surface envelope excursions via Rule #33 structured events.
// ---------------------------------------------------------------------------
SmcScheduler2D::GainQuery SmcScheduler2D::query(
    Scalar mach, Scalar altitude_m) const {
    const auto inner_q = inner_.query(mach, altitude_m);
    GainQuery q;
    q.gains = decode_row(inner_q.K);
    q.mach_lo_index = inner_q.mach_lo_index;
    q.mach_hi_index = inner_q.mach_hi_index;
    q.alt_lo_index = inner_q.alt_lo_index;
    q.alt_hi_index = inner_q.alt_hi_index;
    q.alpha_mach = inner_q.alpha_mach;
    q.alpha_alt = inner_q.alpha_alt;
    q.clamped_mach_low = inner_q.clamped_mach_low;
    q.clamped_mach_high = inner_q.clamped_mach_high;
    q.clamped_alt_low = inner_q.clamped_alt_low;
    q.clamped_alt_high = inner_q.clamped_alt_high;
    return q;
}

}  // namespace jihad::gnc
