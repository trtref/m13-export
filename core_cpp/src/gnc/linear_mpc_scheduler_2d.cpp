/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::LinearMpcScheduler2D — see header for
// the storage layout, interpolation contract, and the reuse-of-
// LqrScheduler2D rationale (Rule #23, J-R-CTRL-1-WIRE-linear-mpc).
//
// CATEGORY: flight_optional
// @req SR-CTL-LMPC-SCHED2D-001, SR-CTL-LMPC-SCHED2D-002

#include "jihad/gnc/linear_mpc_scheduler_2d.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <stdexcept>
#include <string>
#include <utility>

namespace jihad::gnc {

namespace {

// Pack a `LinearMpcGainSet` into the 5-column row layout documented
// in the header. Pulled out so the constructor + (future) export
// tools share one column-order definition.
Eigen::MatrixXd encode_row(const LinearMpcGainSet& g) {
    Eigen::MatrixXd row(1, 5);
    row(0, 0) = g.attitude_integral_gain;
    row(0, 1) = g.attitude_integral_clamp_roll;
    row(0, 2) = g.attitude_integral_clamp_pitch;
    row(0, 3) = g.attitude_integral_clamp_yaw;
    row(0, 4) = g.attitude_integral_leak_hz;
    return row;
}

}  // namespace

// ---------------------------------------------------------------------------
// decode_row — symmetric inverse of encode_row. Defensive shape check
// stays as belt-and-suspenders even though the inner engine guarantees
// the shape via its validator.
// ---------------------------------------------------------------------------
LinearMpcGainSet LinearMpcScheduler2D::decode_row(const Eigen::MatrixXd& row) {
    if (row.rows() != 1 || row.cols() != 5) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "LinearMpcScheduler2D::decode_row: expected (1 × 5), got ("
            + std::to_string(row.rows()) + " × "
            + std::to_string(row.cols()) + ")"));
    }
    LinearMpcGainSet g;
    g.attitude_integral_gain        = row(0, 0);
    g.attitude_integral_clamp_roll  = row(0, 1);
    g.attitude_integral_clamp_pitch = row(0, 2);
    g.attitude_integral_clamp_yaw   = row(0, 3);
    g.attitude_integral_leak_hz     = row(0, 4);
    return g;
}

// ---------------------------------------------------------------------------
// Throwing constructor — encode every anchor + delegate to
// LqrScheduler2D. Same rejection contract byte-for-byte (Rule #23).
//
// Operator note: the integral-trio fields have natural physical
// bounds (gain ≥ 0, clamp ≥ 0, leak_hz ≥ 0) — the inner engine
// validates finiteness only, NOT positivity. Negative values would
// silently produce divergence (integral_gain<0 → positive feedback),
// so the LinearMpcController ctor's existing validation on the
// static `p_` catches this for non-scheduled paths. For scheduled
// gains, the contract is on the operator: "anchors must be
// non-negative" — part of SR-CTL-LMPC-SCHED2D-001 (registered in
// docs/system/SRS.yaml; a future session may codify a positivity
// gate in the gain_at path for DAL B).
// ---------------------------------------------------------------------------
LinearMpcScheduler2D::LinearMpcScheduler2D(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<LinearMpcSchedule2DPoint> anchors) {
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
LinearMpcGainSet LinearMpcScheduler2D::gain_at(Scalar mach,
                                                Scalar altitude_m) const {
    return decode_row(inner_.gain_at(mach, altitude_m));
}

// ---------------------------------------------------------------------------
// query — propagate the GainQuery2D bracket + clamp flags so the run
// loop can surface envelope excursions via Rule #33 structured events.
// ---------------------------------------------------------------------------
LinearMpcScheduler2D::GainQuery LinearMpcScheduler2D::query(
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
