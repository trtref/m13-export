/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/gnc/hinf_scheduler.hpp — Mach × altitude scheduler for the
// generic LTI H∞ controller realisation.
//
// HinfScheduler answers a single question: given (Mach, altitude),
// which LTI controller realisation (A_K, B_K, C_K, D_K, moment_max)
// should the H∞ autopilot use right now?
//
// The schedule is a 2-D grid of `HinfSchedulePoint` anchors, one per
// (Mach_i, altitude_j) cell. Each anchor carries the SAME-shape LTI
// realisation (the controller order n_K is fixed across the whole
// table — see the validation contract below). At runtime the
// scheduler picks the bracketing pair on each axis and BILINEARLY
// interpolates **every element** of (A_K, B_K, C_K, D_K, moment_max):
//
//     w00 = (1 - α_M)·(1 - α_h)        // (M_lo, h_lo) weight
//     w10 = α_M    ·(1 - α_h)          // (M_hi, h_lo) weight
//     w01 = (1 - α_M)·  α_h            // (M_lo, h_hi) weight
//     w11 = α_M    ·  α_h              // (M_hi, h_hi) weight
//     M(M, h) = w00·M00 + w10·M10 + w01·M01 + w11·M11        ∀M ∈ {A,B,C,D}
//
// where α_M = (M − M_lo) / (M_hi − M_lo) and α_h is the altitude
// analogue. Queries outside the grid CLAMP to the nearest edge — we
// refuse to extrapolate, identical policy to the 1-D LqrScheduler
// (cf. NASA TM-104780 §4.3 on extrapolated LQ-class gains).
//
// CAVEAT — bilinear interp on LTI realisations is an APPROXIMATION
// (AGENTS.md Rule #34). The pointwise convex combination of two
// stable controllers is NOT guaranteed to preserve closed-loop
// stability margins, because the bilinear blend changes the pole
// and zero locations of the controller transfer function in a
// non-linear way. The intended use is SMALL-CELL grids whose
// adjacent anchors share similar pole/zero structure (the offline
// synthesis tool should validate this when designing the grid). At
// runtime the scheduler clamps to the bracketing anchor pair on
// each axis to bound the deviation; the only way to get a
// guaranteed-stable controller at every (M, h) is to lay the grid
// dense enough that the synthesis verifies the neighbourhood. The
// approximation contract belongs in `APPROXIMATION_REGISTRY.yaml`
// once the consumer side ships (Stevens-Lewis 3rd ed. §6.6 on the
// general issue; the precise per-anchor proof obligation lives on
// the synthesis tool, not on this run-time scheduler).
//
// **What this class does NOT do:**
//   * Compute Mach / altitude from NavState — that lives in the run
//     loop, which owns the atmosphere model. The scheduler takes
//     both as arguments so the caller can choose any proxy
//     (air-data, table look-up, truth in SIL, …).
//   * Re-synthesise H∞ at run-time — the anchors are produced
//     offline (any synthesis, see h_infinity_controller.hpp). The
//     scheduler is pure look-up + linear algebra (Rule #26).
//
// Anchor ordering
// ---------------
// Row-major over (Mach outer, altitude inner) — identical to the
// packed GainTableHeader in jihad/control/gain_table.hpp:
//
//     anchors[i_mach * altitude_count + i_alt]
//
// retrieves a single design point in O(1). This is the same layout
// that LqrScheduler2D and ThreeLoopScheduler use (Rule #23) so a
// future binary-format header can serve all three from the same
// loader.
//
// Validation contract (enforced by the constructor + `try_from_points`)
// ---------------------------------------------------------------------
// * `mach_axis` non-empty, every element finite, strictly ascending.
// * `altitude_axis` non-empty, every element finite, strictly ascending.
// * `anchors.size() == mach_axis.size() * altitude_axis.size()`.
// * Every anchor uses the SAME shapes:
//     - A_K is square (n_K × n_K, n_K ≥ 1);
//     - B_K is n_K × 6;
//     - C_K is 3 × n_K;
//     - D_K is 3 × 6.
// * Every entry of A_K, B_K, C_K, D_K is finite (no NaN / Inf).
// * `moment_max` is finite AND strictly positive component-wise
//   (saturation bound, not a controller pole — a zero or negative
//   value would silently disable the saturator at that anchor).
// * Anchor metadata `mach`, `altitude_m` are finite (not required to
//   match the corresponding axis value — the canonical grid is the
//   axes, the anchor's mach/alt are metadata for diagnostics).
//
// Failures surface as:
//   * `HinfScheduleError` (host throwing constructor — matches the
//     LqrScheduleError pattern for symmetry);
//   * `LqrError` enum value (noexcept `try_from_points` factory).
//     We REUSE `LqrError` rather than invent a parallel enum — every
//     failure mode here has an exact counterpart in the 1-D LQR
//     scheduler, and a single error vocabulary keeps the operator
//     audit logs uniform (Rule #23).
//
// @req SR-CTL-HSCHED-001   (registered in docs/system/SRS.yaml —
//                            J-R7.SR-BACKFILL-2) — Mach × altitude
//                            scheduling for the H∞ autopilot.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/h_infinity_controller_params.hpp" // HInfControllerParams (J-GS.1.6 — extracted from
                                                       // h_infinity_controller.hpp to break the cycle
                                                       // that appeared when the controller gained
                                                       // set_schedule() — see the params header for the
                                                       // dep graph)
#include "jihad/gnc/lqr_error.hpp"

#include <Eigen/Dense>
#include <stdexcept>
#include <string>
#include <vector>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// HinfSchedulePoint — one design point in the (Mach, altitude) grid.
//
// `mach` / `altitude_m` are metadata only (the canonical grid is the
// axes passed to the scheduler). The four matrices form the
// discrete-time LTI realisation expected by HInfController (see
// h_infinity_controller.hpp eqn (1)). `moment_max` is the per-axis
// saturation bound the controller applies after C_K·x_K + D_K·e.
// `label` is a free-text design tag (e.g. "Mach3_h10km_LTR_rho100").
// ---------------------------------------------------------------------------
struct HinfSchedulePoint {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    Eigen::MatrixXd A_K;                        // n_K × n_K
    Eigen::MatrixXd B_K;                        // n_K × 6
    Eigen::MatrixXd C_K;                        // 3   × n_K
    Eigen::MatrixXd D_K;                        // 3   × 6
    Vector3 moment_max{0.5, 5.0, 5.0};
    std::string label;
};

// ---------------------------------------------------------------------------
// HinfScheduleError — thrown by the legacy host constructor on any
// validation failure (matches the LqrScheduleError pattern).
// ---------------------------------------------------------------------------
class HinfScheduleError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// HinfScheduler — owns a 2-D anchor grid + serves `params_at(M, h)` /
// `query(M, h)` look-ups.
//
// The default constructor produces an EMPTY scheduler — the only
// legal operations on such an instance are assignment to a value
// returned (or populated) by `try_from_points`. Calling `query` /
// `params_at` / shape accessors on a default-constructed scheduler
// is undefined behaviour (matches LqrScheduler's contract).
// ---------------------------------------------------------------------------
class HinfScheduler {
   public:
    // ---------------------------------------------------------------------
    // Default ctor — produces an empty scheduler. Used together with
    // `try_from_points` so callers can stack-allocate a target without
    // having to build the anchors twice.
    // ---------------------------------------------------------------------
    HinfScheduler() noexcept = default;

    // ---------------------------------------------------------------------
    // Throwing constructor. Validates the inputs against the contract
    // documented above and stores them. On any validation failure it
    // throws HinfScheduleError carrying the LqrError name so the
    // host-side test boundary can pin the rejection reason.
    // ---------------------------------------------------------------------
    explicit HinfScheduler(std::vector<Scalar> mach_axis,
                           std::vector<Scalar> altitude_axis,
                           std::vector<HinfSchedulePoint> anchors);

    // ---------------------------------------------------------------------
    // Noexcept factory — same validation, but routed through the
    // LqrError enum (no throw). On success, `*out` is populated;
    // on failure, `*out` is left untouched (the caller cannot consume
    // partial state).
    //
    // Reuses LqrError — every failure mode here has a 1-D LQR sibling
    // (Rule #23). Mapping:
    //   * NullOutput        — out == nullptr
    //   * ScheduleEmpty     — empty mach_axis / altitude_axis / anchors
    //   * BadKShape         — anchor-count mismatch, non-square A_K,
    //                          wrong B/C/D dims, A_K dimension drift
    //                          across anchors, or non-positive
    //                          moment_max (saturation must be active)
    //   * NonFiniteAnchor   — NaN / Inf anywhere in (axis, A_K, B_K,
    //                          C_K, D_K, moment_max, anchor.mach,
    //                          anchor.altitude_m)
    //   * DuplicateMach     — mach_axis OR altitude_axis not strictly
    //                          ascending (the LqrError name is
    //                          historical; we reuse it for both axes
    //                          per Rule #23, the enum value is what
    //                          operators pin against in audit logs)
    // ---------------------------------------------------------------------
    static LqrError try_from_points(std::vector<Scalar> mach_axis,
                                     std::vector<Scalar> altitude_axis,
                                     std::vector<HinfSchedulePoint> anchors,
                                     HinfScheduler* out) noexcept;

    // ---------------------------------------------------------------------
    // Convenience wrapper — return the interpolated controller params
    // without the diagnostic envelope. Calls `query` internally.
    // ---------------------------------------------------------------------
    HInfControllerParams params_at(Scalar mach, Scalar altitude_m) const;

    // ---------------------------------------------------------------------
    // Full query — returns the interpolated params PLUS the
    // diagnostic context (bracket indices, blend weights, clamp
    // flags) so the caller can telemeter the schedule's decision.
    //
    // Throws HinfScheduleError on non-finite query inputs (NaN / Inf)
    // — matches LqrScheduler::query and the Rule #12/#13 fail-loud
    // contract: a poisoned schedule input MUST halt the host test /
    // factory boundary, never silently return a default.
    // ---------------------------------------------------------------------
    struct Query {
        HInfControllerParams params;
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

    // ---------------------------------------------------------------------
    // Read-only accessors. mach_axis() / altitude_axis() are sorted
    // strictly ascending; anchors() is row-major (Mach outer,
    // altitude inner) so anchors()[i*altitude_count() + j] is the
    // (Mach_i, altitude_j) design point.
    // ---------------------------------------------------------------------
    const std::vector<Scalar>& mach_axis() const noexcept { return mach_axis_; }
    const std::vector<Scalar>& altitude_axis() const noexcept { return altitude_axis_; }
    const std::vector<HinfSchedulePoint>& anchors() const noexcept { return anchors_; }

    int mach_count() const noexcept {
        return static_cast<int>(mach_axis_.size());
    }
    int altitude_count() const noexcept {
        return static_cast<int>(altitude_axis_.size());
    }

    // ---------------------------------------------------------------------
    // Controller order n_K from anchors[0]. UB on a default-constructed
    // (empty) scheduler — matches LqrScheduler::gain_rows().
    // ---------------------------------------------------------------------
    int controller_order() const noexcept {
        return static_cast<int>(anchors_.front().A_K.rows());
    }

   private:
    std::vector<Scalar> mach_axis_;
    std::vector<Scalar> altitude_axis_;
    std::vector<HinfSchedulePoint> anchors_;
};

}  // namespace jihad::gnc
