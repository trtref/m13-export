/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::L1AdaptiveScheduler2D — see header
// for the storage layout, interpolation contract, and the reuse-of-
// LqrScheduler2D rationale (Rule #23, J-R-CTRL-1-WIRE-adaptive-l1).
//
// CATEGORY: flight_optional
// @req SR-CTL-L1A-SCHED2D-001, SR-CTL-L1A-SCHED2D-002

#include "jihad/gnc/l1_adaptive_scheduler_2d.hpp"

#include "jihad/common/no_exceptions.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <stdexcept>
#include <string>
#include <utility>

namespace jihad::gnc {

namespace {

// Pack a `L1AdaptiveGainSet` into the 6-column row layout documented
// in the header. Pulled out so the constructor + (future) export
// tools share one column-order definition.
Eigen::MatrixXd encode_row(const L1AdaptiveGainSet& g) {
    Eigen::MatrixXd row(1, 6);
    row(0, 0) = g.omega_lo;
    row(0, 1) = g.omega_hi;
    row(0, 2) = g.sigma_max;
    row(0, 3) = g.gamma_omega;
    row(0, 4) = g.gamma_sigma;
    row(0, 5) = g.omega_c_filter;
    return row;
}

}  // namespace

// ---------------------------------------------------------------------------
// decode_row — symmetric inverse of encode_row. Defensive shape check
// stays as belt-and-suspenders even though the inner engine guarantees
// the shape via its validator.
// ---------------------------------------------------------------------------
L1AdaptiveGainSet L1AdaptiveScheduler2D::decode_row(
    const Eigen::MatrixXd& row) {
    if (row.rows() != 1 || row.cols() != 6) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "L1AdaptiveScheduler2D::decode_row: expected (1 × 6), got ("
            + std::to_string(row.rows()) + " × "
            + std::to_string(row.cols()) + ")"));
    }
    L1AdaptiveGainSet g;
    g.omega_lo       = row(0, 0);
    g.omega_hi       = row(0, 1);
    g.sigma_max      = row(0, 2);
    g.gamma_omega    = row(0, 3);
    g.gamma_sigma    = row(0, 4);
    g.omega_c_filter = row(0, 5);
    return g;
}

// ---------------------------------------------------------------------------
// Throwing constructor — encode every anchor + delegate to
// LqrScheduler2D. Same rejection contract byte-for-byte (Rule #23).
//
// Operator note: like the SmcScheduler2D and LinearMpcScheduler2D, the
// inner engine validates finiteness only — NOT the L1-specific
// positivity + monotonicity constraints (omega_lo > 0, omega_hi >
// omega_lo, sigma_max > 0, all gammas > 0, omega_c_filter > 0). The
// `L1AdaptiveController::validate_params()` catches these at
// construction for non-scheduled paths; for scheduled gains, the
// operator owns anchor positivity (the SR-CTL-L1A-SCHED2D-001
// contract — registered in docs/system/SRS.yaml). The bilinear
// interp is convex-hull-bounded, so positive corners imply positive
// interpolated values. Order violation (omega_hi < omega_lo at an
// interpolated cell) would be a real hazard — but requires
// PATHOLOGICAL anchor combinations the operator should avoid, and
// the controller's `projection()` step + hard-clamp at
// l1_adaptive_controller.cpp:185-188 are robust to such edge cases
// (they just hold ω̂ at the last-valid bound).
// ---------------------------------------------------------------------------
L1AdaptiveScheduler2D::L1AdaptiveScheduler2D(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<L1AdaptiveSchedule2DPoint> anchors) {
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
L1AdaptiveGainSet L1AdaptiveScheduler2D::gain_at(
    Scalar mach, Scalar altitude_m) const {
    return decode_row(inner_.gain_at(mach, altitude_m));
}

// ---------------------------------------------------------------------------
// query — propagate the GainQuery2D bracket + clamp flags so the run
// loop can surface envelope excursions via Rule #33 structured events.
// ---------------------------------------------------------------------------
L1AdaptiveScheduler2D::GainQuery L1AdaptiveScheduler2D::query(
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
