/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/three_loop_scheduler.hpp — Mach × altitude bilinear gain
// selector for the Garnell three-loop autopilot (J-GS.1.2).
//
// ThreeLoopScheduler answers a single question: given a Mach number
// AND an altitude, which ThreeLoopAutopilotParams should the
// controller use right now?
//
// The schedule is a 2-D rectangular grid: a sorted Mach axis crossed
// with a sorted altitude axis. Each (mach[i], alt[j]) intersection
// owns a ThreeLoopSchedulePoint with the four scalar gains
// (k_a, k_q, k_d, k_roll) plus the per-axis saturation vector
// (moment_max[3] = roll, pitch, yaw). Each scalar gain is interpolated
// independently:
//
//     k(M, h) = (1 - α_m)(1 - α_h)·k[i_lo,j_lo]
//             + α_m·(1 - α_h)·k[i_hi,j_lo]
//             + (1 - α_m)·α_h·k[i_lo,j_hi]
//             + α_m·α_h·k[i_hi,j_hi]
//
// where α_m = (M - M_lo) / (M_hi - M_lo) and α_h likewise on altitude.
//
// **Saturation outside the grid:** queries below the lowest axis
// value snap to the boundary anchor on that axis; queries above the
// highest snap to the upper boundary anchor. We refuse to extrapolate
// — same rationale as LqrScheduler (SR-CTL-LQR-007): extrapolated
// classical-autopilot gains have well-documented destabilisation
// modes outside the design envelope (e.g. Jackson "Overview of Missile
// Flight Control" §VI on gain-margin collapse at off-design Mach).
// `Query::clamped_*` flags surface the saturation event to telemetry.
//
// **Why bilinear, not bicubic?** Same justification as the 1-D LQR
// path: the underlying map (M, h) → gain is smooth but not guaranteed
// to be C². Bilinear interpolation always lies inside the convex hull
// of the four bracketing anchors — a critical safety property when
// each anchor's stability margins have been bounded offline. A
// spline can overshoot.
//
// **What this class does NOT do:**
//
//   * Compute Mach or altitude from NavState — that lives in the run
//     loop, which owns the atmosphere model. The scheduler takes both
//     as arguments so the caller may pick any consistent proxy (air
//     data, truth in SIL, table lookup in HIL).
//   * Schedule along dynamic pressure (Q) — Q ≈ ½ρV² is essentially
//     a derived consequence of (Mach, altitude) in standard
//     atmosphere; a Q-axis would be redundant.
//   * Refuse to interpolate when the underlying physics (e.g.
//     transonic regime) calls for a finer mesh — that responsibility
//     sits with the offline design tool (`tools/build_gain_schedule.py`,
//     J-GS.1.5), which is free to refuse to emit a schedule whose
//     adjacent anchors differ by more than a Lipschitz bound.
//
// Error reporting: the noexcept factory `try_from_points` returns the
// existing `jihad::gnc::LqrError` enum (AGENTS.md Rule #23 — reuse
// before extending; the failure semantics are byte-for-byte the same
// as the 1-D LqrScheduler).  Mapping (documented for callers):
//   * `ScheduleEmpty`     — mach_axis or altitude_axis is empty
//   * `NonFiniteAnchor`   — any axis value OR any anchor gain (k_a,
//                            k_q, k_d, k_roll, or any moment_max
//                            component) is NaN/Inf
//   * `DuplicateMach`     — duplicate value in EITHER axis (the
//                            DuplicateMach name is retained for ABI
//                            stability; "duplicate axis value" is the
//                            spirit)
//   * `BadKShape`         — anchors.size() ≠ mach.size() * alt.size(),
//                            or any axis is unsorted
//   * `NonFiniteQueryMach`— Mach or altitude argument to query() is
//                            NaN/Inf (the legacy enum name is
//                            retained; "non-finite query argument" is
//                            the spirit)
//   * `NullOutput`        — out_scheduler == nullptr
//
// @req SR-CTL-TLSCHED-001 — J-GS.1.2 / GAIN_SCHEDULING_PLAN §3

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/lqr_error.hpp"                  // Rule #23: reuse the noexcept-status enum
#include "jihad/gnc/three_loop_autopilot_params.hpp" // ThreeLoopAutopilotParams (J-GS.1.6 — extracted from
                                                     // three_loop_autopilot.hpp to break the cycle that
                                                     // appeared when the controller gained set_schedule()
                                                     // — see the params header for the dep graph)

#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// One anchor point in the 2-D schedule.
//
// `mach` and `altitude_m` are diagnostic labels — the active grid is
// the one supplied by the caller via the `mach_axis` and
// `altitude_axis` constructor arguments. The scheduler does not
// enforce that anchor.mach equals mach_axis[i_mach] (the binary loader
// will, when J-GS.1.9 wires the firmware loader); v1 keeps the in-
// memory API permissive so legacy callers and offline tools can
// experiment freely.
//
// Defaults for `moment_max` mirror ThreeLoopAutopilotParams so a
// caller can leave the field unset on every anchor and inherit the
// standard "roll < pitch ≈ yaw" tactical envelope (0.5 / 5.0 / 5.0
// N·m). `label` is propagated only for diagnostics — never consumed
// by the interpolator.
// ---------------------------------------------------------------------------
struct ThreeLoopSchedulePoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    Scalar k_a = 0;
    Scalar k_q = 0;
    Scalar k_d = 0;
    Scalar k_roll = 0;
    Vector3 moment_max{0.5, 5.0, 5.0};
    std::string label;
};

// ---------------------------------------------------------------------------
// Errors raised by the throwing constructor (legacy, host-only).
// The noexcept factory `try_from_points` uses LqrError instead and
// is the path the embedded build actually compiles (Rule #8).
// ---------------------------------------------------------------------------
class ThreeLoopScheduleError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// ThreeLoopScheduler — owns a sorted (mach × alt) grid + serves
// ThreeLoopAutopilotParams queries by bilinear interpolation.
//
// Construction takes the axes + anchors by value so the constructor
// can validate without aliasing the caller's vectors. Anchors are
// laid out row-major: `anchors[i_mach * altitude_count + i_alt]`
// (matches the JTLS binary format and the JGTB convention).
// ---------------------------------------------------------------------------
class ThreeLoopScheduler {
   public:
    // R7.3.3b — noexcept default constructor for use with
    // try_from_points (lets callers stack-allocate a target before
    // running the factory). Leaves the scheduler in a benign empty
    // state — `query()` on an empty scheduler is a Rule #28 logic-
    // error fail-stop.
    ThreeLoopScheduler() noexcept = default;

    // Throwing constructor — convenience for host tests that pre-date
    // the noexcept-status enum convention. Throws ThreeLoopScheduleError
    // on every condition that try_from_points reports as an LqrError.
    //
    // **NOT compilable** on the `mcu` profile (Rule #8 / canary STRICT
    // bans `throw`) — use `try_from_points` from any code that ships
    // to ARM.
    explicit ThreeLoopScheduler(std::vector<Scalar> mach_axis,
                                 std::vector<Scalar> altitude_axis,
                                 std::vector<ThreeLoopSchedulePoint> anchors);

    // R7.3.3b-style — noexcept factory. Validates axes + anchors
    // without throwing, returns LqrError on every failure mode the
    // throwing constructor used to throw on (mapping documented at
    // the top of this header).
    //
    // Contract:
    //   * `out != nullptr` (else NullOutput).
    //   * Both axes non-empty (else ScheduleEmpty).
    //   * `anchors.size() == mach_axis.size() * altitude_axis.size()`
    //     (else BadKShape).
    //   * Each axis is **strictly increasing** (else BadKShape for
    //     out-of-order, DuplicateMach for equal neighbours).
    //   * Every axis value is finite (else NonFiniteAnchor).
    //   * Every anchor's four scalar gains + 3-component moment_max
    //     are finite (else NonFiniteAnchor).
    //
    // On success the scheduler owns the moved-in axes and anchors.
    // On failure `*out` is left untouched (caller cannot consume
    // partial state — same contract as LqrScheduler::try_from_points).
    static LqrError try_from_points(std::vector<Scalar> mach_axis,
                                     std::vector<Scalar> altitude_axis,
                                     std::vector<ThreeLoopSchedulePoint> anchors,
                                     ThreeLoopScheduler* out) noexcept;

    // ---- Queries ---------------------------------------------------

    // Convenience wrapper — returns just the interpolated
    // ThreeLoopAutopilotParams. The non-scheduled fields
    // (T_a, K_i_a, accel_int_clamp, default_dt) are filled from the
    // ThreeLoopAutopilotParams default constructor; callers that
    // need custom values for those fields can mutate the returned
    // struct in place.
    ThreeLoopAutopilotParams params_at(Scalar mach, Scalar altitude_m) const;

    // Detailed query — returns the interpolated params PLUS the
    // bracket indices, the per-axis alphas, and the saturation flags.
    // Useful for telemetry, regression tests, and debugger walks.
    struct Query {
        ThreeLoopAutopilotParams params;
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
    Query query(Scalar mach, Scalar altitude_m) const;

    // ---- Read-only accessors --------------------------------------
    const std::vector<Scalar>& mach_axis() const noexcept { return mach_axis_; }
    const std::vector<Scalar>& altitude_axis() const noexcept {
        return altitude_axis_;
    }
    const std::vector<ThreeLoopSchedulePoint>& anchors() const noexcept {
        return anchors_;
    }
    int mach_count() const noexcept {
        return static_cast<int>(mach_axis_.size());
    }
    int altitude_count() const noexcept {
        return static_cast<int>(altitude_axis_.size());
    }
    bool empty() const noexcept { return mach_axis_.empty(); }

   private:
    std::vector<Scalar> mach_axis_;
    std::vector<Scalar> altitude_axis_;
    std::vector<ThreeLoopSchedulePoint> anchors_;  // row-major (mach outer, alt inner)
};

}  // namespace jihad::gnc
