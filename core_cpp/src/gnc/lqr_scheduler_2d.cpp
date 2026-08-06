/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of jihad::gnc::LqrScheduler2D — bilinear gain
// scheduler over a (Mach × altitude) product grid. See
// lqr_scheduler_2d.hpp for the contract and the rationale for
// bilinear-only interpolation + edge clamping (no extrapolation).
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Ships only on missions that pick the LQR
// autopilot AND request a 2-D gain table — typically tactical
// airframes whose flight envelope spans enough Mach AND altitude
// that the 1-D `LqrScheduler` (Mach-only) leaves stability-margin
// holes the operator can quantify.
//
// Design notes:
//
//   * The legacy throwing constructor and `try_from_points` share a
//     pair of `validate_axis` + `validate_grid` helpers, so the two
//     code paths can NEVER disagree on what counts as a bad grid.
//     This is the lesson the 1-D scheduler captured in R7.3.3b
//     (drift between the throwing path's validator and the noexcept
//     factory was the root cause of one accepted/one rejected
//     identical input).
//   * Per-axis binary search via `std::upper_bound` is O(log N); the
//     bilinear blend is 4 matrix scalings + 3 adds. No allocation
//     happens after the result `Eigen::MatrixXd` is sized (the
//     J-GS.1.6 controller integration will pin a member-owned
//     buffer to keep the hot path zero-alloc per Rule #26).
//   * NaN inputs throw / trap via `require_not_nan` (fail-loud,
//     Rule #13). ±Inf inputs are NOT rejected — they naturally
//     clamp to the corresponding edge because the saturation
//     branches use `<=` / `>=` (Rule #15 — fail reproducibly, never
//     silently). This intentionally diverges from the 1-D scheduler
//     which rejects both via `require_finite`.
//
// @req SR-CTL-LQR-SCHED2D-001, SR-CTL-LQR-SCHED2D-002

#include "jihad/gnc/lqr_scheduler_2d.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <sstream>
#include <utility>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// validate_axis — strict-ascending + finite check on a single axis.
//
// Returns Ok on success, the matching LqrError on first failure.
// noexcept so it can be reused by `try_from_points` without forcing
// a try/catch wrapper.
//
// The strict-ascending test `!(axis[i] > axis[i-1])` catches both
// duplicates (axis[i] == axis[i-1]) AND descending order
// (axis[i] < axis[i-1]) with one comparison. NaN cannot reach this
// branch because `std::isfinite(axis[i])` is checked first; NaN at
// `axis[i-1]` would also have returned NonFiniteAnchor in the
// previous iteration.
// ---------------------------------------------------------------------------
LqrError validate_axis(const std::vector<Scalar>& axis) noexcept {
    if (axis.empty()) {
        return LqrError::ScheduleEmpty;
    }
    for (std::size_t i = 0; i < axis.size(); ++i) {
        if (!std::isfinite(axis[i])) {
            return LqrError::NonFiniteAnchor;
        }
        if (i > 0 && !(axis[i] > axis[i - 1])) {
            // Reused error code: DuplicateMach covers both axes (see
            // header comment on the throwing ctor for diagnostic
            // disambiguation). Rule #20 — deterministic binary
            // search requires strict monotonicity; reject anything
            // weaker.
            return LqrError::DuplicateMach;
        }
    }
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// validate_grid — anchor count + row-major self-consistency + K
// shape + finite-entry checks on the anchor list.
//
// Pre-condition: caller has already passed both axes through
// `validate_axis`, so they are non-empty, strictly ascending, and
// finite. The defensive `anchors.empty()` check stays because a
// downstream refactor could change the axis order; better an extra
// branch than a silent out-of-range read.
// ---------------------------------------------------------------------------
LqrError validate_grid(const std::vector<Scalar>& mach_axis,
                       const std::vector<Scalar>& altitude_axis,
                       const std::vector<LqrSchedule2DPoint>& anchors) noexcept {
    const std::size_t expected_count = mach_axis.size() * altitude_axis.size();
    if (anchors.size() != expected_count) {
        return LqrError::BadKShape;
    }
    if (anchors.empty()) {
        // Defensive — unreachable if validate_axis has run on both
        // axes, but cheap to keep as a guard against future
        // refactors changing the validation order. Rule #15 — fail
        // loud on contract violations.
        return LqrError::BadKShape;
    }

    const auto rows = anchors.front().K.rows();
    const auto cols = anchors.front().K.cols();
    if (rows == 0 || cols == 0) {
        return LqrError::BadKShape;
    }

    for (std::size_t i_mach = 0; i_mach < mach_axis.size(); ++i_mach) {
        for (std::size_t i_alt = 0; i_alt < altitude_axis.size(); ++i_alt) {
            const std::size_t k = i_mach * altitude_axis.size() + i_alt;
            const auto& p = anchors[k];

            if (!std::isfinite(p.mach) || !std::isfinite(p.altitude_m)) {
                return LqrError::NonFiniteAnchor;
            }
            // Row-major self-consistency check. A bilinear interp
            // that reads K from row-major position (i_mach, i_alt)
            // while the anchor metadata claims a different (mach,
            // altitude_m) is the worst kind of silent layout drift —
            // every lookup returns a finite, plausible-looking gain
            // for an offset cell (Rule #14 + Rule #36).
            if (p.mach != mach_axis[i_mach]
                || p.altitude_m != altitude_axis[i_alt]) {
                return LqrError::BadKShape;
            }
            if (p.K.rows() != rows || p.K.cols() != cols) {
                return LqrError::BadKShape;
            }
            if (!p.K.allFinite()) {
                return LqrError::NonFiniteAnchor;
            }
            if (!p.moment_max.allFinite() ||
                (p.moment_max.array() <= Scalar{0}).any()) {
                return LqrError::BadMomentLimit;
            }
            // P is optional — only validate when the caller chose
            // to populate it. Size 0 is treated as "not provided"
            // and skipped; any other size proceeds to a finiteness
            // check (shape is not enforced because the design-time
            // P is diagnostic only and the run loop never reads it).
            if (p.P.size() > 0 && !p.P.allFinite()) {
                return LqrError::NonFiniteAnchor;
            }
        }
    }
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// require_not_nan — fail-loud on NaN, allow Inf through.
//
// The NaN branch is the only one we trap: a NaN Mach or altitude in
// a flight-time gain query is a programming error that has to halt
// the core so the watchdog drives the vehicle to a safe state
// (Rule #13). Inf inputs are a graceful-degradation case (an
// air-data Mach computation diverged) and are handled by the
// saturation branches in `query` (Rule #15).
// ---------------------------------------------------------------------------
void require_not_nan(Scalar v, const std::string& ctx) {
    if (std::isnan(v)) {
        JIHAD_THROW_OR_TRAP(LqrSchedule2DError(
            "LqrScheduler2D: " + ctx + " is NaN"));
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// Throwing constructor — delegates validation to the noexcept
// helpers, then converts the error code into a thrown
// LqrScheduleError on the host (or a trap on -fno-exceptions
// targets) so existing host tests can keep their throw-on-bad-input
// ergonomics.
// ---------------------------------------------------------------------------
LqrScheduler2D::LqrScheduler2D(std::vector<Scalar> mach_axis,
                                 std::vector<Scalar> altitude_axis,
                                 std::vector<LqrSchedule2DPoint> anchors)
    : mach_axis_(std::move(mach_axis)),
      altitude_axis_(std::move(altitude_axis)),
      anchors_(std::move(anchors)) {

    const LqrError mach_err = validate_axis(mach_axis_);
    if (mach_err != LqrError::Ok) {
        std::ostringstream oss;
        oss << "LqrScheduler2D: mach_axis invalid ("
            << lqr_error_name(mach_err) << ")";
        JIHAD_THROW_OR_TRAP(LqrSchedule2DError(oss.str()));
    }
    const LqrError alt_err = validate_axis(altitude_axis_);
    if (alt_err != LqrError::Ok) {
        std::ostringstream oss;
        oss << "LqrScheduler2D: altitude_axis invalid ("
            << lqr_error_name(alt_err) << ")";
        JIHAD_THROW_OR_TRAP(LqrSchedule2DError(oss.str()));
    }
    const LqrError grid_err =
        validate_grid(mach_axis_, altitude_axis_, anchors_);
    if (grid_err != LqrError::Ok) {
        std::ostringstream oss;
        oss << "LqrScheduler2D: anchors invalid ("
            << lqr_error_name(grid_err)
            << "; expected " << mach_axis_.size() * altitude_axis_.size()
            << " anchors, got " << anchors_.size() << ")";
        JIHAD_THROW_OR_TRAP(LqrSchedule2DError(oss.str()));
    }
}

// ---------------------------------------------------------------------------
// try_from_points — noexcept factory.
//
// Same validation as the throwing constructor, routed through the
// `LqrError` enum so the mcu profile can use the scheduler without
// `-fexceptions`. On failure `*out` is left untouched (caller cannot
// consume partial state — Rule #13).
//
// Note: the inputs are taken by value AFTER validation succeeds we
// move them into `*out`. This means on the failure path the local
// vectors are destroyed without ever touching `*out`, preserving the
// "no partial state" guarantee even under move semantics.
// ---------------------------------------------------------------------------
LqrError LqrScheduler2D::try_from_points(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<LqrSchedule2DPoint> anchors,
    LqrScheduler2D* out) noexcept {

    if (out == nullptr) {
        return LqrError::NullOutput;
    }

    const LqrError mach_err = validate_axis(mach_axis);
    if (mach_err != LqrError::Ok) {
        return mach_err;
    }
    const LqrError alt_err = validate_axis(altitude_axis);
    if (alt_err != LqrError::Ok) {
        return alt_err;
    }
    const LqrError grid_err = validate_grid(mach_axis, altitude_axis, anchors);
    if (grid_err != LqrError::Ok) {
        return grid_err;
    }

    // All validation passed — commit to `*out`. Eigen::MatrixXd's
    // move constructor is noexcept (verified by Eigen's own
    // static_asserts), so the whole assignment chain is noexcept.
    out->mach_axis_ = std::move(mach_axis);
    out->altitude_axis_ = std::move(altitude_axis);
    out->anchors_ = std::move(anchors);
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// query — locate the bracketing 4-cell + bilinear-interpolate.
//
// Layout of the helper logic:
//   1. Reject NaN inputs (Inf is allowed; it clamps naturally).
//   2. Per-axis bracket: snap when the axis is single-point or the
//      query is outside the range; otherwise binary-search via
//      `std::upper_bound` and compute the in-cell weight α.
//   3. Read the 4 corner K matrices and combine them with the
//      bilinear formula. When axes degenerate (single point or
//      clamped query) the 4 corner reads collapse to 1-2 unique
//      anchors but the formula still produces them bit-exactly
//      because (1-α)·X + α·X == X for any α (Rule #20 — one code
//      path, deterministic across single/multi-point cases).
// ---------------------------------------------------------------------------
LqrScheduler2D::GainQuery2D LqrScheduler2D::query(Scalar mach,
                                                   Scalar altitude_m) const {
    GainQuery2D out;
    require_not_nan(mach, "query mach");
    require_not_nan(altitude_m, "query altitude_m");

    const int n_mach = static_cast<int>(mach_axis_.size());
    const int n_alt = static_cast<int>(altitude_axis_.size());

    // ---- Mach bracket --------------------------------------------------
    int mach_lo = 0;
    int mach_hi = 0;
    Scalar alpha_mach = 0;
    bool clamp_mach_low = false;
    bool clamp_mach_high = false;
    if (n_mach == 1) {
        // Single-point Mach axis — snap unconditionally; clamp flag
        // tracks whether the query was outside (for the run-loop
        // logger to surface envelope excursions per Rule #33).
        clamp_mach_low = (mach < mach_axis_[0]);
        clamp_mach_high = (mach > mach_axis_[0]);
    } else if (mach <= mach_axis_.front()) {
        // Below or at the bottom edge — snap to the first column.
        // `clamp_low` distinguishes strictly-below (outside envelope)
        // from exact match (on-edge query).
        mach_lo = 0;
        mach_hi = 0;
        clamp_mach_low = (mach < mach_axis_.front());
    } else if (mach >= mach_axis_.back()) {
        // Above or at the top edge — snap to the last column.
        mach_lo = n_mach - 1;
        mach_hi = mach_lo;
        clamp_mach_high = (mach > mach_axis_.back());
    } else {
        // Strict interior — binary search for the upper bracket.
        // `upper_bound` returns the first element > mach, so
        // `it - begin()` is the high index; the low index is one
        // behind.
        const auto it = std::upper_bound(mach_axis_.begin(),
                                          mach_axis_.end(), mach);
        mach_hi = static_cast<int>(it - mach_axis_.begin());
        mach_lo = mach_hi - 1;
        const Scalar m_lo = mach_axis_[mach_lo];
        const Scalar m_hi = mach_axis_[mach_hi];
        alpha_mach = (mach - m_lo) / (m_hi - m_lo);
        // Belt-and-suspenders α clamp (Rule #12) — strictly the
        // bracket guarantees α ∈ (0, 1) here, but FP round-off
        // could nudge it past the edge on exact-match queries.
        if (alpha_mach < 0) alpha_mach = 0;
        if (alpha_mach > 1) alpha_mach = 1;
    }

    // ---- Altitude bracket (mirror image of the Mach branch) -----------
    int alt_lo = 0;
    int alt_hi = 0;
    Scalar alpha_alt = 0;
    bool clamp_alt_low = false;
    bool clamp_alt_high = false;
    if (n_alt == 1) {
        clamp_alt_low = (altitude_m < altitude_axis_[0]);
        clamp_alt_high = (altitude_m > altitude_axis_[0]);
    } else if (altitude_m <= altitude_axis_.front()) {
        alt_lo = 0;
        alt_hi = 0;
        clamp_alt_low = (altitude_m < altitude_axis_.front());
    } else if (altitude_m >= altitude_axis_.back()) {
        alt_lo = n_alt - 1;
        alt_hi = alt_lo;
        clamp_alt_high = (altitude_m > altitude_axis_.back());
    } else {
        const auto it = std::upper_bound(altitude_axis_.begin(),
                                          altitude_axis_.end(), altitude_m);
        alt_hi = static_cast<int>(it - altitude_axis_.begin());
        alt_lo = alt_hi - 1;
        const Scalar h_lo = altitude_axis_[alt_lo];
        const Scalar h_hi = altitude_axis_[alt_hi];
        alpha_alt = (altitude_m - h_lo) / (h_hi - h_lo);
        if (alpha_alt < 0) alpha_alt = 0;
        if (alpha_alt > 1) alpha_alt = 1;
    }

    out.mach_lo_index = mach_lo;
    out.mach_hi_index = mach_hi;
    out.alt_lo_index = alt_lo;
    out.alt_hi_index = alt_hi;
    out.alpha_mach = alpha_mach;
    out.alpha_alt = alpha_alt;
    out.clamped_mach_low = clamp_mach_low;
    out.clamped_mach_high = clamp_mach_high;
    out.clamped_alt_low = clamp_alt_low;
    out.clamped_alt_high = clamp_alt_high;

    // ---- Bilinear interpolation over the 4 corner K matrices --------
    //
    // Row-major addressing: anchor index = i_mach * altitude_count + i_alt.
    // The four corner reads (K00, K10, K01, K11) collapse to 1-2 unique
    // anchors when the query is at a grid line / clamped / single-point
    // axis, but the bilinear formula reproduces them bit-exactly because
    // (1-α)·X + α·X == X (Rule #20).
    const std::size_t n_alt_sz = altitude_axis_.size();
    const std::size_t mlo = static_cast<std::size_t>(mach_lo);
    const std::size_t mhi = static_cast<std::size_t>(mach_hi);
    const std::size_t alo = static_cast<std::size_t>(alt_lo);
    const std::size_t ahi = static_cast<std::size_t>(alt_hi);
    const auto& K00 = anchors_[mlo * n_alt_sz + alo].K;
    const auto& K10 = anchors_[mhi * n_alt_sz + alo].K;
    const auto& K01 = anchors_[mlo * n_alt_sz + ahi].K;
    const auto& K11 = anchors_[mhi * n_alt_sz + ahi].K;
    const auto& M00 = anchors_[mlo * n_alt_sz + alo].moment_max;
    const auto& M10 = anchors_[mhi * n_alt_sz + alo].moment_max;
    const auto& M01 = anchors_[mlo * n_alt_sz + ahi].moment_max;
    const auto& M11 = anchors_[mhi * n_alt_sz + ahi].moment_max;

    const Scalar wm_lo = Scalar{1} - alpha_mach;
    const Scalar wm_hi = alpha_mach;
    const Scalar wh_lo = Scalar{1} - alpha_alt;
    const Scalar wh_hi = alpha_alt;

    out.K = (wm_lo * wh_lo) * K00
          + (wm_hi * wh_lo) * K10
          + (wm_lo * wh_hi) * K01
          + (wm_hi * wh_hi) * K11;
    out.moment_max = (wm_lo * wh_lo) * M00
                   + (wm_hi * wh_lo) * M10
                   + (wm_lo * wh_hi) * M01
                   + (wm_hi * wh_hi) * M11;
    return out;
}

Eigen::MatrixXd LqrScheduler2D::gain_at(Scalar mach,
                                         Scalar altitude_m) const {
    return query(mach, altitude_m).K;
}

}  // namespace jihad::gnc
