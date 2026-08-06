/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::IndiScheduler2D — see header for the
// storage layout, interpolation contract, and the reuse-of-
// LqrScheduler2D rationale (Rule #23, J-R-CTRL-1-WIRE-indi).
//
// CATEGORY: flight_optional
// @req SR-CTL-INDI-SCHED2D-001, SR-CTL-INDI-SCHED2D-002

#include "jihad/gnc/indi_scheduler_2d.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <stdexcept>
#include <string>
#include <utility>

namespace jihad::gnc {

namespace {

// Pack an `IndiGainSet` into the 11-column row layout documented in
// the header. Pulled out so the constructor + (future) export tools
// share one column-order definition.
//
// Row-major order for the G matrix is the canonical convention for
// Mach × altitude × G tables (matches the row-major .csv layout the
// gain_table tools will eventually use). Storing column-by-column
// would be inconsistent with the wizard's matrix-grid input.
Eigen::MatrixXd encode_row(const IndiGainSet& g) {
    Eigen::MatrixXd row(1, 11);
    // Row-major G: [0,0], [0,1], [0,2], [1,0], [1,1], [1,2], [2,0], [2,1], [2,2]
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            row(0, i * 3 + j) = g.control_effectiveness(i, j);
        }
    }
    row(0, 9)  = g.g_pinv_damping;
    row(0, 10) = g.omega_dot_cutoff_hz;
    return row;
}

}  // namespace

// ---------------------------------------------------------------------------
// decode_row — symmetric inverse of encode_row. Defensive shape check
// stays as belt-and-suspenders even though the inner engine guarantees
// the shape via its validator.
// ---------------------------------------------------------------------------
IndiGainSet IndiScheduler2D::decode_row(const Eigen::MatrixXd& row) {
    if (row.rows() != 1 || row.cols() != 11) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "IndiScheduler2D::decode_row: expected (1 × 11), got ("
            + std::to_string(row.rows()) + " × "
            + std::to_string(row.cols()) + ")"));
    }
    IndiGainSet g;
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j) {
            g.control_effectiveness(i, j) = row(0, i * 3 + j);
        }
    }
    g.g_pinv_damping      = row(0, 9);
    g.omega_dot_cutoff_hz = row(0, 10);
    return g;
}

// ---------------------------------------------------------------------------
// Throwing constructor — encode every anchor + delegate to
// LqrScheduler2D. Same rejection contract byte-for-byte (Rule #23).
//
// Operator note: the INDI controller hot path calls
// `damped_pinv(G, g_pinv_damping)` to invert G — if an interpolated G
// happens to be exactly singular at a non-anchor cell, the damping
// term provides the fallback. The `throw_on_singular_g` flag on the
// controller is RESPECTED — DAL-B units that prefer fail-loud on
// singular interpolated G still get the throw. For scheduled gains,
// the operator is responsible for keeping every anchor's G invertible
// (the bilinear interp is convex-hull-bounded, so well-conditioned
// corners imply at-worst-equally-conditioned interior). The operator-
// owns-anchor-G-invertibility contract is part of SR-CTL-INDI-SCHED2D-001
// (registered in docs/system/SRS.yaml).
// ---------------------------------------------------------------------------
IndiScheduler2D::IndiScheduler2D(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<IndiSchedule2DPoint> anchors) {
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
IndiGainSet IndiScheduler2D::gain_at(Scalar mach,
                                       Scalar altitude_m) const {
    return decode_row(inner_.gain_at(mach, altitude_m));
}

// ---------------------------------------------------------------------------
// query — propagate the GainQuery2D bracket + clamp flags so the run
// loop can surface envelope excursions via Rule #33 structured events.
// ---------------------------------------------------------------------------
IndiScheduler2D::GainQuery IndiScheduler2D::query(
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
