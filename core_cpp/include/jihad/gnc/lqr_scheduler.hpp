// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/lqr_scheduler.hpp — Mach-scheduled gain selector for LQR.
//
// LqrScheduler answers a single question: given a Mach number, which
// (m × n) feedback gain matrix should the autopilot use right now?
//
// The schedule is a sorted, monotonic list of (mach, K) anchor points
// usually pre-computed offline (one DARE solve per design Mach).  At
// runtime the scheduler picks the bracketing pair and interpolates K
// linearly:
//
//     K(M) = (1 - α)·K_lo + α·K_hi          where α = (M − M_lo) / (M_hi − M_lo)
//
// **Saturation outside the schedule:** queries below the lowest Mach
// snap to K_lo, queries above the highest snap to K_hi.  We refuse to
// extrapolate — extrapolated LQR gains have been a recurring cause of
// flight failures (cf. NASA TM-104780, 1995, §4.3).
//
// **Why linear, not spline?**  K_i comes from solving the Riccati
// equation at design Mach M_i; the *map* M → K is smooth but not
// guaranteed to be C².  Linear interpolation always lies between
// adjacent designed gains — a critical safety property when the
// designer has bounded each anchor's stability margins offline.  A
// spline can overshoot.
//
// **What this class does NOT do:**
//
//   * Compute Mach from NavState — that lives in the run loop, which
//     owns the atmosphere model.  The scheduler takes Mach as an
//     argument so the caller can choose any Mach proxy
//     (Mach_air_data, Mach_truth in SIL, Mach_table_lookup, …).
//   * Schedule along dynamic pressure (Q) — that is a follow-up
//     session.  Mach is the dominant variable for atmosphere-driven
//     control derivatives; bilinear (Mach × Q) interpolation arrives
//     in R3.3.1.4 once we have flight data to size the Q axis.
//
// @req SR-CTL-LQR-006, SR-CTL-LQR-007

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/lqr_error.hpp"

#include <Eigen/Dense>
#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// One anchor point in the schedule.
//
// The Mach axis is required and must be unique across the table; K is
// the design feedback gain at that Mach.  Optional metadata (P, q, alt)
// is preserved so diagnostics can render the design point's source.
// ---------------------------------------------------------------------------
struct LqrSchedulePoint {
    Scalar mach = 0;
    Eigen::MatrixXd K;                                          // m × n
    Eigen::MatrixXd P;                                          // n × n (optional, may be empty)
    Scalar dynamic_pressure_pa = 0;                             // optional context
    Scalar altitude_m = 0;                                      // optional context
    std::string label;                                          // human-readable design label
};

// ---------------------------------------------------------------------------
// Errors raised by the scheduler.
// ---------------------------------------------------------------------------
class LqrScheduleError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// LqrScheduler — owns a sorted schedule + serves K(mach) queries.
//
// Construction takes a vector by value because the constructor sorts +
// validates it; we do not want a hidden alias to the caller's vector.
// ---------------------------------------------------------------------------
class LqrScheduler {
   public:
    // Build a scheduler from anchor points.  At least one point is
    // required.  Throws LqrScheduleError if:
    //   * the vector is empty;
    //   * any point has a non-finite Mach;
    //   * two points share the same Mach;
    //   * the K matrices have mismatched shapes;
    //   * any K matrix contains a non-finite entry.
    explicit LqrScheduler(std::vector<LqrSchedulePoint> points);

    // R7.3.3b — noexcept factory: validate the points list + sort
    // it without throwing. Returns LqrError on every failure mode
    // the legacy constructor used to throw on:
    //   * ScheduleEmpty       — points list is empty
    //   * NonFiniteAnchor     — Mach or K contains NaN/Inf
    //   * BadKShape           — points[i].K has 0 rows/cols or
    //                            mismatched dimensions vs points[0].K
    //   * DuplicateMach       — two anchors share the same Mach value
    // On success, `*out` is populated with the sorted schedule.
    // On failure, `*out` is left untouched (caller cannot consume
    // partial state).
    // The legacy constructor remains available for backward-compat
    // with host tests that still expect throws.
    // @req SR-CTL-LQR-LOADER-002 — R7.3.3b / P1c.3b
    static LqrError try_from_points(std::vector<LqrSchedulePoint> points,
                                     LqrScheduler* out) noexcept;

    // R7.3.3b — noexcept default constructor for use with
    // try_from_points (lets callers stack-allocate a target).
    LqrScheduler() noexcept = default;

    // Look up the gain at Mach `m`.  Outside the schedule range the
    // result is clamped to the endpoint gains (no extrapolation).
    Eigen::MatrixXd gain_at_mach(Scalar m) const;

    // Same query, but also return the interpolation weight α used so
    // callers can log it for telemetry.  α ∈ [0, 1].
    struct GainQuery {
        Eigen::MatrixXd K;
        int lo_index = 0;     // index of the lower bracket point
        int hi_index = 0;     // index of the upper bracket point (== lo for snap)
        Scalar alpha = 0;     // 0 ⇒ used K_lo, 1 ⇒ used K_hi
        bool clamped_low = false;
        bool clamped_high = false;
    };
    GainQuery query(Scalar m) const;

    // Read-only access to the underlying schedule (sorted by Mach).
    const std::vector<LqrSchedulePoint>& points() const noexcept {
        return points_;
    }
    int size() const noexcept { return static_cast<int>(points_.size()); }
    Scalar mach_min() const noexcept { return points_.front().mach; }
    Scalar mach_max() const noexcept { return points_.back().mach; }

    // Shape of every K matrix (rows, cols).  Useful for tests.
    int gain_rows() const noexcept { return static_cast<int>(points_.front().K.rows()); }
    int gain_cols() const noexcept { return static_cast<int>(points_.front().K.cols()); }

   private:
    std::vector<LqrSchedulePoint> points_;
};

}  // namespace jihad::gnc
