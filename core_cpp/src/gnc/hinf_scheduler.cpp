/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of HinfScheduler. See hinf_scheduler.hpp for the
// contract, the bilinear-on-LTI approximation note (Rule #34), and
// the rationale for reusing LqrError as the noexcept return enum
// (Rule #23 — every failure mode here is a 1-D LQR scheduler sibling).
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Companion to HInfController — ships only on
// missions that pick h-infinity. Pure linear algebra at run-time
// (bilinear blend of pre-synthesised anchors), no allocation in the
// hot path beyond the Eigen evaluations that match LqrScheduler /
// HInfController themselves (Rule #26).
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons (`mach <= front()`, …) are NaN-safe
//     because the constructor + try_from_points reject non-finite
//     axes; the only path that can see NaN is `query` itself, which
//     fail-stops via JIHAD_THROW_OR_TRAP before any compare.
//   * Bilinear blend weights are convex (w_ij ≥ 0, Σ = 1) by
//     construction — alpha is clamped to [0, 1] in the bracket
//     branch, and equals 0 on every clamp branch — so the
//     interpolated matrices stay in the convex hull of the four
//     bracketing anchors. No matrix solve happens (no LDLT, no
//     inverse) — the blend is element-wise scalar arithmetic only.
//   * `moment_max > 0` is enforced at construction; convex blend
//     of positives stays positive (no zero-denominator risk for
//     the saturator that consumes it).
//   * Inline assertion density (Holzmann Rule 5): the index
//     accesses go through ordinary `operator[]`, and the bounds
//     are inherited from the bracket-finder logic (every branch
//     sets i_lo, i_hi ∈ [0, mach_count) and j_lo, j_hi ∈ [0,
//     altitude_count)). Adding redundant JIHAD_ASSERTs inside the
//     hot loop would inflate WCET without adding cover — the
//     `query` entry-point asserts (via require_finite) the only
//     external invariants that aren't already enforced by the ctor.
//
// @req SR-CTL-HSCHED-001

#include "jihad/gnc/hinf_scheduler.hpp"

#include "jihad/common/no_exceptions.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>
#include <utility>

namespace jihad::gnc {

namespace {

// -------------------------------------------------------------------------
// Throw / trap helper for the host throwing constructor + the `query`
// fail-loud path. Same idiom as LqrScheduler — a small ostream-formatted
// message lets host tests pin the rejection reason without compiling a
// std::string into the freestanding image (the macro routes to a trap
// on `-fno-exceptions`).
// -------------------------------------------------------------------------
void throw_hinf_scheduler_error(const std::string& msg) {
    JIHAD_THROW_OR_TRAP(HinfScheduleError(msg));
}

// -------------------------------------------------------------------------
// Validation helper — shared between the throwing constructor and the
// noexcept `try_from_points` factory (Rule #23: one validator, two
// API surfaces). Returns LqrError::Ok on success; otherwise the first
// violation found (the caller maps it to either an exception with a
// readable message or an enum return).
// -------------------------------------------------------------------------
LqrError validate_axes_and_anchors(
    const std::vector<Scalar>& mach_axis,
    const std::vector<Scalar>& altitude_axis,
    const std::vector<HinfSchedulePoint>& anchors) noexcept {

    if (mach_axis.empty())     return LqrError::ScheduleEmpty;
    if (altitude_axis.empty()) return LqrError::ScheduleEmpty;
    if (anchors.empty())       return LqrError::ScheduleEmpty;

    // Anchor count must match the grid (Rule #13 fail-loud — a silent
    // truncation here would mis-index every query).
    if (anchors.size() != mach_axis.size() * altitude_axis.size()) {
        return LqrError::BadKShape;
    }

    // Mach axis: every element finite, strictly ascending. We reject
    // unsorted / duplicate (both routed to DuplicateMach — Rule #23
    // single-vocabulary; the operator audit log carries the enum
    // value, not the test path that caught it).
    for (std::size_t i = 0; i < mach_axis.size(); ++i) {
        if (!std::isfinite(mach_axis[i])) {
            return LqrError::NonFiniteAnchor;
        }
        if (i > 0 && !(mach_axis[i] > mach_axis[i - 1])) {
            return LqrError::DuplicateMach;
        }
    }

    // Altitude axis: same contract.
    for (std::size_t j = 0; j < altitude_axis.size(); ++j) {
        if (!std::isfinite(altitude_axis[j])) {
            return LqrError::NonFiniteAnchor;
        }
        if (j > 0 && !(altitude_axis[j] > altitude_axis[j - 1])) {
            return LqrError::DuplicateMach;
        }
    }

    // Reference shape from anchors[0] (anchors is non-empty here).
    const auto& ref = anchors[0];
    const Eigen::Index n_K = ref.A_K.rows();
    if (n_K <= 0)                       return LqrError::BadKShape;
    if (ref.A_K.cols() != n_K)          return LqrError::BadKShape;
    if (ref.B_K.rows() != n_K)          return LqrError::BadKShape;
    if (ref.B_K.cols() != 6)            return LqrError::BadKShape;
    if (ref.C_K.rows() != 3)            return LqrError::BadKShape;
    if (ref.C_K.cols() != n_K)          return LqrError::BadKShape;
    if (ref.D_K.rows() != 3)            return LqrError::BadKShape;
    if (ref.D_K.cols() != 6)            return LqrError::BadKShape;

    // Every anchor must conform to the reference shape AND be finite.
    for (std::size_t k = 0; k < anchors.size(); ++k) {
        const auto& p = anchors[k];

        if (p.A_K.rows() != n_K || p.A_K.cols() != n_K) {
            return LqrError::BadKShape;
        }
        if (p.B_K.rows() != n_K || p.B_K.cols() != 6) {
            return LqrError::BadKShape;
        }
        if (p.C_K.rows() != 3 || p.C_K.cols() != n_K) {
            return LqrError::BadKShape;
        }
        if (p.D_K.rows() != 3 || p.D_K.cols() != 6) {
            return LqrError::BadKShape;
        }

        if (!p.A_K.allFinite()) return LqrError::NonFiniteAnchor;
        if (!p.B_K.allFinite()) return LqrError::NonFiniteAnchor;
        if (!p.C_K.allFinite()) return LqrError::NonFiniteAnchor;
        if (!p.D_K.allFinite()) return LqrError::NonFiniteAnchor;

        if (!p.moment_max.allFinite()) return LqrError::NonFiniteAnchor;
        // Saturation bound must be strictly positive component-wise —
        // a zero / negative value would silently disable the saturator
        // for that anchor and the bilinear blend would propagate the
        // gap into every query whose bracket touched it.
        for (int c = 0; c < 3; ++c) {
            if (!(p.moment_max(c) > Scalar{0})) {
                return LqrError::BadKShape;
            }
        }

        // Anchor metadata — we don't require it to match the axis
        // exactly (the canonical grid is the axes), but a NaN /
        // Inf here is still a poisoned input.
        if (!std::isfinite(p.mach))       return LqrError::NonFiniteAnchor;
        if (!std::isfinite(p.altitude_m)) return LqrError::NonFiniteAnchor;
    }

    return LqrError::Ok;
}

}  // namespace

// ---------------------------------------------------------------------------
// Throwing constructor — validates and stores. On any validation
// failure routes the LqrError name through HinfScheduleError so the
// host-side test boundary can pin the rejection reason without a
// hand-maintained string-message duplication (Rule #23).
// ---------------------------------------------------------------------------
HinfScheduler::HinfScheduler(std::vector<Scalar> mach_axis,
                              std::vector<Scalar> altitude_axis,
                              std::vector<HinfSchedulePoint> anchors)
    : mach_axis_(std::move(mach_axis)),
      altitude_axis_(std::move(altitude_axis)),
      anchors_(std::move(anchors)) {
    const LqrError err =
        validate_axes_and_anchors(mach_axis_, altitude_axis_, anchors_);
    if (err != LqrError::Ok) {
        std::ostringstream oss;
        oss << "HinfScheduler: validation failed ("
            << lqr_error_name(err) << ")";
        throw_hinf_scheduler_error(oss.str());
    }
}

// ---------------------------------------------------------------------------
// Noexcept factory — same validation routed through LqrError. The
// caller stack-allocates the target; on failure we leave it untouched
// so the caller cannot consume partial state (mirrors
// LqrScheduler::try_from_points).
// ---------------------------------------------------------------------------
LqrError HinfScheduler::try_from_points(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<HinfSchedulePoint> anchors,
    HinfScheduler* out) noexcept {

    if (out == nullptr) {
        return LqrError::NullOutput;
    }

    const LqrError err = validate_axes_and_anchors(mach_axis, altitude_axis, anchors);
    if (err != LqrError::Ok) {
        return err;
    }

    out->mach_axis_     = std::move(mach_axis);
    out->altitude_axis_ = std::move(altitude_axis);
    out->anchors_       = std::move(anchors);
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// query — bracket-find on each axis, then bilinear blend.
//
// We compute the four convex weights once and apply them to every
// matrix / vector field. The closed-form blend (w00, w10, w01, w11)
// reads as well as the textbook bilinear-interpolation formula
// (Stevens-Lewis §4.7 — fixed for two parameters) and avoids the
// nested-1D-blend lambda pattern, which carries Eigen-expression
// dangling-reference hazards we don't want in flight code.
// ---------------------------------------------------------------------------
HinfScheduler::Query HinfScheduler::query(Scalar mach,
                                            Scalar altitude_m) const {
    if (!std::isfinite(mach)) {
        throw_hinf_scheduler_error(
            "HinfScheduler: query mach is not finite");
    }
    if (!std::isfinite(altitude_m)) {
        throw_hinf_scheduler_error(
            "HinfScheduler: query altitude_m is not finite");
    }

    Query q;

    // ---- Mach bracket -----------------------------------------------------
    int i_lo = 0;
    int i_hi = 0;
    Scalar alpha_mach = 0;
    if (mach <= mach_axis_.front()) {
        i_lo = 0;
        i_hi = 0;
        q.clamped_mach_low = (mach < mach_axis_.front());
    } else if (mach >= mach_axis_.back()) {
        i_lo = static_cast<int>(mach_axis_.size()) - 1;
        i_hi = i_lo;
        q.clamped_mach_high = (mach > mach_axis_.back());
    } else {
        auto it = std::upper_bound(mach_axis_.begin(), mach_axis_.end(), mach);
        i_hi = static_cast<int>(it - mach_axis_.begin());
        i_lo = i_hi - 1;
        const Scalar m_lo = mach_axis_[static_cast<std::size_t>(i_lo)];
        const Scalar m_hi = mach_axis_[static_cast<std::size_t>(i_hi)];
        alpha_mach = (mach - m_lo) / (m_hi - m_lo);
        if (alpha_mach < 0) alpha_mach = 0;
        if (alpha_mach > 1) alpha_mach = 1;
    }

    // ---- Altitude bracket — same logic ------------------------------------
    int j_lo = 0;
    int j_hi = 0;
    Scalar alpha_alt = 0;
    if (altitude_m <= altitude_axis_.front()) {
        j_lo = 0;
        j_hi = 0;
        q.clamped_alt_low = (altitude_m < altitude_axis_.front());
    } else if (altitude_m >= altitude_axis_.back()) {
        j_lo = static_cast<int>(altitude_axis_.size()) - 1;
        j_hi = j_lo;
        q.clamped_alt_high = (altitude_m > altitude_axis_.back());
    } else {
        auto it = std::upper_bound(altitude_axis_.begin(),
                                    altitude_axis_.end(), altitude_m);
        j_hi = static_cast<int>(it - altitude_axis_.begin());
        j_lo = j_hi - 1;
        const Scalar h_lo = altitude_axis_[static_cast<std::size_t>(j_lo)];
        const Scalar h_hi = altitude_axis_[static_cast<std::size_t>(j_hi)];
        alpha_alt = (altitude_m - h_lo) / (h_hi - h_lo);
        if (alpha_alt < 0) alpha_alt = 0;
        if (alpha_alt > 1) alpha_alt = 1;
    }

    q.mach_lo_index = i_lo;
    q.mach_hi_index = i_hi;
    q.alt_lo_index  = j_lo;
    q.alt_hi_index  = j_hi;
    q.alpha_mach    = alpha_mach;
    q.alpha_alt     = alpha_alt;

    // ---- Bilinear blend ---------------------------------------------------
    // Row-major index — matches GainTableHeader (Rule #23).
    const int alt_count = static_cast<int>(altitude_axis_.size());
    const std::size_t idx00 =
        static_cast<std::size_t>(i_lo * alt_count + j_lo);
    const std::size_t idx10 =
        static_cast<std::size_t>(i_hi * alt_count + j_lo);
    const std::size_t idx01 =
        static_cast<std::size_t>(i_lo * alt_count + j_hi);
    const std::size_t idx11 =
        static_cast<std::size_t>(i_hi * alt_count + j_hi);

    const HinfSchedulePoint& p00 = anchors_[idx00];
    const HinfSchedulePoint& p10 = anchors_[idx10];
    const HinfSchedulePoint& p01 = anchors_[idx01];
    const HinfSchedulePoint& p11 = anchors_[idx11];

    const Scalar w00 = (Scalar{1} - alpha_mach) * (Scalar{1} - alpha_alt);
    const Scalar w10 = alpha_mach              * (Scalar{1} - alpha_alt);
    const Scalar w01 = (Scalar{1} - alpha_mach) * alpha_alt;
    const Scalar w11 = alpha_mach              * alpha_alt;

    q.params.A_K = w00 * p00.A_K + w10 * p10.A_K
                  + w01 * p01.A_K + w11 * p11.A_K;
    q.params.B_K = w00 * p00.B_K + w10 * p10.B_K
                  + w01 * p01.B_K + w11 * p11.B_K;
    q.params.C_K = w00 * p00.C_K + w10 * p10.C_K
                  + w01 * p01.C_K + w11 * p11.C_K;
    q.params.D_K = w00 * p00.D_K + w10 * p10.D_K
                  + w01 * p01.D_K + w11 * p11.D_K;
    q.params.moment_max = w00 * p00.moment_max + w10 * p10.moment_max
                         + w01 * p01.moment_max + w11 * p11.moment_max;

    return q;
}

// ---------------------------------------------------------------------------
// params_at — convenience wrapper that drops the diagnostic envelope.
// ---------------------------------------------------------------------------
HInfControllerParams HinfScheduler::params_at(Scalar mach,
                                                Scalar altitude_m) const {
    return query(mach, altitude_m).params;
}

}  // namespace jihad::gnc
