/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::PidCascadeScheduler2D — see header
// docstring for the storage layout, interpolation contract, and the
// reuse-of-LqrScheduler2D rationale (Rule #23, J-R-CTRL-1-WIRE-pid-
// cascade closure).
//
// CATEGORY: flight_optional
// @req SR-CTL-PID-SCHED2D-001, SR-CTL-PID-SCHED2D-002

#include "jihad/gnc/pid_cascade_scheduler_2d.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <stdexcept>
#include <string>
#include <utility>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// Pack a `PidCascadeGainSet` into the 12-column row layout documented
// in the header. Pulled out so the constructor + (future) export tools
// share one column-order definition.
// ---------------------------------------------------------------------------
Eigen::MatrixXd encode_row(const PidCascadeGainSet& g) {
    Eigen::MatrixXd row(1, 12);
    row(0, 0)  = g.Kp_rate_pitch;
    row(0, 1)  = g.Ki_rate_pitch;
    row(0, 2)  = g.Kd_rate_pitch;
    row(0, 3)  = g.Kp_rate_yaw;
    row(0, 4)  = g.Ki_rate_yaw;
    row(0, 5)  = g.Kd_rate_yaw;
    row(0, 6)  = g.Kp_rate_roll;
    row(0, 7)  = g.Ki_rate_roll;
    row(0, 8)  = g.Kd_rate_roll;
    row(0, 9)  = g.K_att_pitch;
    row(0, 10) = g.K_att_yaw;
    row(0, 11) = g.K_att_roll;
    return row;
}

}  // namespace

// ---------------------------------------------------------------------------
// decode_row — split a (1 × 12) query result back into the 12 named
// fields. Symmetric with `encode_row` above.
// ---------------------------------------------------------------------------
PidCascadeGainSet PidCascadeScheduler2D::decode_row(
    const Eigen::MatrixXd& row) {
    // Defensive — the inner LqrScheduler2D guarantees the shape via
    // its validator + the encode_row above always emits 1×12, so this
    // is belt-and-suspenders for direct callers of `decode_row` from
    // tests that might build a non-validated row by accident.
    if (row.rows() != 1 || row.cols() != 12) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "PidCascadeScheduler2D::decode_row: expected (1 × 12), got ("
            + std::to_string(row.rows()) + " × "
            + std::to_string(row.cols()) + ")"));
    }
    PidCascadeGainSet g;
    g.Kp_rate_pitch = row(0, 0);
    g.Ki_rate_pitch = row(0, 1);
    g.Kd_rate_pitch = row(0, 2);
    g.Kp_rate_yaw   = row(0, 3);
    g.Ki_rate_yaw   = row(0, 4);
    g.Kd_rate_yaw   = row(0, 5);
    g.Kp_rate_roll  = row(0, 6);
    g.Ki_rate_roll  = row(0, 7);
    g.Kd_rate_roll  = row(0, 8);
    g.K_att_pitch   = row(0, 9);
    g.K_att_yaw     = row(0, 10);
    g.K_att_roll    = row(0, 11);
    return g;
}

// ---------------------------------------------------------------------------
// Throwing constructor — encode every anchor's 12 gains into a (1 × 12)
// row matrix, delegate validation to LqrScheduler2D so the rejection
// modes match byte-for-byte (single source of truth, Rule #23).
// ---------------------------------------------------------------------------
PidCascadeScheduler2D::PidCascadeScheduler2D(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<PidCascadeSchedule2DPoint> anchors) {
    std::vector<LqrSchedule2DPoint> inner_anchors;
    inner_anchors.reserve(anchors.size());
    for (const auto& a : anchors) {
        LqrSchedule2DPoint p;
        p.mach = a.mach;
        p.altitude_m = a.altitude_m;
        p.K = encode_row(a.gains);
        // P + dynamic_pressure_pa + label intentionally left at their
        // LqrSchedule2DPoint defaults (empty / 0 / ""): pid-cascade
        // does not have a Riccati cost-to-go to preserve, and the
        // diagnostic metadata is the operator's concern.
        inner_anchors.push_back(std::move(p));
    }
    // Delegate to the throwing LqrScheduler2D ctor — same rejection
    // contract (NaN anchor, unsorted axis, row-major shape mismatch,
    // empty axis, etc.). Exception type LqrSchedule2DError propagates
    // up unchanged so callers catch ONE error class.
    inner_ = LqrScheduler2D(std::move(mach_axis),
                            std::move(altitude_axis),
                            std::move(inner_anchors));
}

// ---------------------------------------------------------------------------
// gain_at — bilinear interpolation via the inner LqrScheduler2D, then
// decode the 12 fields. Cheap wrapper, no new validation needed.
// ---------------------------------------------------------------------------
PidCascadeGainSet PidCascadeScheduler2D::gain_at(Scalar mach,
                                                  Scalar altitude_m) const {
    return decode_row(inner_.gain_at(mach, altitude_m));
}

// ---------------------------------------------------------------------------
// query — propagate the GainQuery2D bracket + clamp flags so the run
// loop can surface envelope excursions via Rule #33 structured events.
// ---------------------------------------------------------------------------
PidCascadeScheduler2D::GainQuery PidCascadeScheduler2D::query(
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
