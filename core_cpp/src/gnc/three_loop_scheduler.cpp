/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of ThreeLoopScheduler. See header for the contract
// + the rationale for bilinear-only interpolation + the LqrError
// mapping table.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Companion to ThreeLoopAutopilot — ships only
// on missions that pick three-loop as the controller. Bilinear
// interpolation across (Mach × altitude) anchors, noexcept factory
// suitable for the mcu profile (Rule #8).
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   `require_finite` returns LqrError::NonFiniteAnchor; the throwing
//   constructor converts that to ThreeLoopScheduleError. The
//   `validate_axis_sorted_finite` helper screens out NaN/Inf at
//   construction time so the query path can assume finite anchors.
// - All divisions check denominator: bracket selection guarantees
//   `axis[hi] > axis[lo]` (strictly increasing, validated up front), so
//   the alpha computation `(x - lo) / (hi - lo)` is never 0/0. Caller-
//   supplied (mach, alt) are screened by `require_finite_scalar` (or
//   trapped via JIHAD_ASSERT in the noexcept-facing paths) so a NaN
//   query cannot smuggle through.
// - No matrix solves on this path — bilinear interp is four
//   multiply-adds per scalar gain.
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//   `query()` asserts axis non-emptiness + bracket bounds; the
//   throwing constructor + try_from_points each emit ≥ 1 fail-loud
//   rejection (Rule #13).
//
// @req SR-CTL-TLSCHED-001

#include "jihad/gnc/three_loop_scheduler.hpp"

#include "jihad/common/assert.hpp"          // JIHAD_ASSERT — Rule #12 fail-stop
#include "jihad/common/no_exceptions.hpp"   // JIHAD_THROW_OR_TRAP — Rule #13

#include <algorithm>  // std::upper_bound, std::is_sorted
#include <cmath>      // std::isfinite
#include <sstream>
#include <utility>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// Throwing-constructor helpers. Mirror the lqr_scheduler.cpp shape so
// the legacy host tests (which match on substrings) stay ergonomic.
// ---------------------------------------------------------------------------

void require_finite_scalar(Scalar v, const std::string& ctx) {
    if (!std::isfinite(v)) {
        JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(
            "ThreeLoopScheduler: " + ctx + " is not finite"));
    }
}

// ---------------------------------------------------------------------------
// Shared noexcept validators consumed by BOTH the throwing
// constructor and the noexcept factory. Returning LqrError keeps the
// failure-mode shape identical to LqrScheduler::try_from_points
// (Rule #23 — reuse the existing enum, do not invent a parallel
// one).
//
// `validate_axis_sorted_finite`:
//   * empty axis           → ScheduleEmpty
//   * NaN / Inf value      → NonFiniteAnchor
//   * adjacent equal       → DuplicateMach
//   * out of order         → BadKShape (treat as "shape violation")
// ---------------------------------------------------------------------------
LqrError validate_axis_sorted_finite(const std::vector<Scalar>& axis) noexcept {
    if (axis.empty()) {
        return LqrError::ScheduleEmpty;
    }
    for (std::size_t i = 0; i < axis.size(); ++i) {
        if (!std::isfinite(axis[i])) {
            return LqrError::NonFiniteAnchor;
        }
        if (i > 0) {
            if (axis[i] == axis[i - 1]) {
                // DuplicateMach is reused as "duplicate axis value" — the
                // enum is documented to cover this case at the header.
                return LqrError::DuplicateMach;
            }
            if (axis[i] < axis[i - 1]) {
                // Auto-sorting would require permuting the anchors too;
                // for v1 we ask the caller to provide a sorted axis.
                // Tools that build schedules (build_gain_schedule.py
                // — J-GS.1.5) naturally emit sorted axes.
                return LqrError::BadKShape;
            }
        }
    }
    return LqrError::Ok;
}

// Validate every anchor gain + moment_max is finite. Anchors that
// fail surface as NonFiniteAnchor (consistent with the LQR family).
LqrError validate_anchors_finite(
    const std::vector<ThreeLoopSchedulePoint>& anchors) noexcept {
    for (const auto& a : anchors) {
        if (!std::isfinite(a.k_a) || !std::isfinite(a.k_q) ||
            !std::isfinite(a.k_d) || !std::isfinite(a.k_roll)) {
            return LqrError::NonFiniteAnchor;
        }
        // Vector3::allFinite tests all three components in a single
        // SIMD-friendly pass (Eigen vectorisation aside, this is the
        // canonical Eigen idiom — same as lqr_scheduler.cpp uses for
        // its K matrices).
        if (!a.moment_max.allFinite()) {
            return LqrError::NonFiniteAnchor;
        }
        // The label/mach/altitude_m fields are informational and
        // explicitly NOT validated against the axes (header
        // documents this).
    }
    return LqrError::Ok;
}

// Composite validator used by the noexcept factory.
LqrError validate_all(const std::vector<Scalar>& mach_axis,
                       const std::vector<Scalar>& altitude_axis,
                       const std::vector<ThreeLoopSchedulePoint>& anchors) noexcept {
    if (auto e = validate_axis_sorted_finite(mach_axis); e != LqrError::Ok) {
        return e;
    }
    if (auto e = validate_axis_sorted_finite(altitude_axis); e != LqrError::Ok) {
        return e;
    }
    const std::size_t expected =
        mach_axis.size() * altitude_axis.size();
    if (anchors.size() != expected) {
        return LqrError::BadKShape;
    }
    if (auto e = validate_anchors_finite(anchors); e != LqrError::Ok) {
        return e;
    }
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// Bracket finder shared by query(). Returns the lower index;
// `alpha` is the interpolation weight in [0, 1]. The four `clamp_*`
// out-params are set ONLY when the input lies strictly outside the
// axis range (touching the endpoint is not a clamp).
//
// Pre-condition: axis is non-empty + strictly increasing (validated
// at construction time). Caller has already screened `x` for finite-
// ness (legacy throwing path) or trapped via JIHAD_ASSERT (noexcept
// path).
// ---------------------------------------------------------------------------
struct BracketResult {
    int lo_index;
    int hi_index;
    Scalar alpha;
    bool clamped_low;
    bool clamped_high;
};

BracketResult bracket(const std::vector<Scalar>& axis, Scalar x) {
    BracketResult out{};
    JIHAD_ASSERT(!axis.empty());

    // Single-point axis ⇒ snap unconditionally.
    if (axis.size() == 1) {
        out.lo_index = 0;
        out.hi_index = 0;
        out.alpha = 0;
        out.clamped_low = (x < axis.front());
        out.clamped_high = (x > axis.front());
        return out;
    }

    // Saturation — refuse to extrapolate.
    if (x <= axis.front()) {
        out.lo_index = 0;
        out.hi_index = 0;
        out.alpha = 0;
        out.clamped_low = (x < axis.front());
        return out;
    }
    if (x >= axis.back()) {
        const int last = static_cast<int>(axis.size()) - 1;
        out.lo_index = last;
        out.hi_index = last;
        out.alpha = 0;
        out.clamped_high = (x > axis.back());
        return out;
    }

    // upper_bound returns the first element strictly greater than x;
    // bracket = [it-1, it]. Both indices are now guaranteed valid
    // because we handled the boundary cases above.
    auto it = std::upper_bound(axis.begin(), axis.end(), x);
    const int hi = static_cast<int>(it - axis.begin());
    const int lo = hi - 1;
    JIHAD_ASSERT(lo >= 0);
    JIHAD_ASSERT(hi < static_cast<int>(axis.size()));

    const Scalar lo_v = axis[lo];
    const Scalar hi_v = axis[hi];
    // Denominator > 0 because the axis is strictly increasing
    // (validated at construction; here it's a logic invariant).
    Scalar alpha = (x - lo_v) / (hi_v - lo_v);
    if (alpha < 0) alpha = 0;
    if (alpha > 1) alpha = 1;

    out.lo_index = lo;
    out.hi_index = hi;
    out.alpha = alpha;
    return out;
}

}  // namespace

// ---------------------------------------------------------------------------
// Throwing constructor — convenience for legacy host tests.
//
// Performs the same validation as `try_from_points` but rethrows
// the failure as a ThreeLoopScheduleError carrying a substring-rich
// message. Does NOT compile under `-fno-exceptions` (Rule #8) — code
// that ships to ARM must use the noexcept factory instead.
// ---------------------------------------------------------------------------
ThreeLoopScheduler::ThreeLoopScheduler(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<ThreeLoopSchedulePoint> anchors)
    : mach_axis_(std::move(mach_axis)),
      altitude_axis_(std::move(altitude_axis)),
      anchors_(std::move(anchors)) {
    // Empty + finiteness + monotone axis checks.
    if (mach_axis_.empty()) {
        JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(
            "ThreeLoopScheduler: mach axis is empty"));
    }
    if (altitude_axis_.empty()) {
        JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(
            "ThreeLoopScheduler: altitude axis is empty"));
    }

    for (std::size_t i = 0; i < mach_axis_.size(); ++i) {
        std::ostringstream ctx;
        ctx << "mach_axis[" << i << "]";
        require_finite_scalar(mach_axis_[i], ctx.str());
        if (i > 0 && mach_axis_[i] == mach_axis_[i - 1]) {
            std::ostringstream oss;
            oss << "ThreeLoopScheduler: duplicate mach " << mach_axis_[i]
                << " at mach_axis[" << (i - 1) << "] and [" << i << "]";
            JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(oss.str()));
        }
        if (i > 0 && mach_axis_[i] < mach_axis_[i - 1]) {
            std::ostringstream oss;
            oss << "ThreeLoopScheduler: mach axis is not sorted at index " << i
                << " (value " << mach_axis_[i] << " < previous "
                << mach_axis_[i - 1] << ")";
            JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(oss.str()));
        }
    }
    for (std::size_t j = 0; j < altitude_axis_.size(); ++j) {
        std::ostringstream ctx;
        ctx << "altitude_axis[" << j << "]";
        require_finite_scalar(altitude_axis_[j], ctx.str());
        if (j > 0 && altitude_axis_[j] == altitude_axis_[j - 1]) {
            std::ostringstream oss;
            oss << "ThreeLoopScheduler: duplicate altitude "
                << altitude_axis_[j] << " at altitude_axis[" << (j - 1)
                << "] and [" << j << "]";
            JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(oss.str()));
        }
        if (j > 0 && altitude_axis_[j] < altitude_axis_[j - 1]) {
            std::ostringstream oss;
            oss << "ThreeLoopScheduler: altitude axis is not sorted at index "
                << j << " (value " << altitude_axis_[j] << " < previous "
                << altitude_axis_[j - 1] << ")";
            JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(oss.str()));
        }
    }

    // Anchor count must match the grid cardinality.
    const std::size_t expected =
        mach_axis_.size() * altitude_axis_.size();
    if (anchors_.size() != expected) {
        std::ostringstream oss;
        oss << "ThreeLoopScheduler: expected " << expected
            << " anchors (mach " << mach_axis_.size() << " × alt "
            << altitude_axis_.size() << "), got " << anchors_.size();
        JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(oss.str()));
    }

    // Per-anchor finiteness on every scheduled scalar + the 3-axis
    // saturation vector.
    for (std::size_t k = 0; k < anchors_.size(); ++k) {
        const auto& a = anchors_[k];
        std::ostringstream ctx;
        ctx << "anchors[" << k << "]";
        require_finite_scalar(a.k_a, ctx.str() + ".k_a");
        require_finite_scalar(a.k_q, ctx.str() + ".k_q");
        require_finite_scalar(a.k_d, ctx.str() + ".k_d");
        require_finite_scalar(a.k_roll, ctx.str() + ".k_roll");
        if (!a.moment_max.allFinite()) {
            JIHAD_THROW_OR_TRAP(ThreeLoopScheduleError(
                "ThreeLoopScheduler: " + ctx.str() +
                ".moment_max has non-finite component"));
        }
    }
}

// ---------------------------------------------------------------------------
// try_from_points — noexcept factory.
//
// Single pass: validate, then commit. On failure `*out` is left
// untouched (the caller cannot read partial state). Same contract as
// LqrScheduler::try_from_points (Rule #23).
// ---------------------------------------------------------------------------
LqrError ThreeLoopScheduler::try_from_points(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<ThreeLoopSchedulePoint> anchors,
    ThreeLoopScheduler* out) noexcept {
    if (out == nullptr) {
        return LqrError::NullOutput;
    }
    const LqrError v = validate_all(mach_axis, altitude_axis, anchors);
    if (v != LqrError::Ok) {
        return v;
    }
    out->mach_axis_ = std::move(mach_axis);
    out->altitude_axis_ = std::move(altitude_axis);
    out->anchors_ = std::move(anchors);
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// query — bilinear interpolation over (mach, altitude).
//
// Each scheduled scalar (k_a, k_q, k_d, k_roll) plus the three
// components of moment_max is interpolated INDEPENDENTLY. The four
// non-scheduled ThreeLoopAutopilotParams fields (T_a, K_i_a,
// accel_int_clamp, default_dt) inherit the struct defaults — the
// caller is free to overwrite them after the query returns.
// ---------------------------------------------------------------------------
ThreeLoopScheduler::Query ThreeLoopScheduler::query(Scalar mach,
                                                      Scalar altitude_m) const {
    // Logic invariants: scheduler must be populated (else this is a
    // construction-time bug). Caller-supplied query arguments must
    // be finite (fail-stop — a NaN here is upstream sensor poisoning,
    // not a recoverable runtime condition).
    JIHAD_ASSERT(!mach_axis_.empty());
    JIHAD_ASSERT(!altitude_axis_.empty());
    JIHAD_ASSERT(std::isfinite(mach));
    JIHAD_ASSERT(std::isfinite(altitude_m));

    const BracketResult bm = bracket(mach_axis_, mach);
    const BracketResult bh = bracket(altitude_axis_, altitude_m);

    Query out;
    out.mach_lo_index = bm.lo_index;
    out.mach_hi_index = bm.hi_index;
    out.alt_lo_index = bh.lo_index;
    out.alt_hi_index = bh.hi_index;
    out.alpha_mach = bm.alpha;
    out.alpha_alt = bh.alpha;
    out.clamped_mach_low = bm.clamped_low;
    out.clamped_mach_high = bm.clamped_high;
    out.clamped_alt_low = bh.clamped_low;
    out.clamped_alt_high = bh.clamped_high;

    // Row-major: anchors[i_mach * altitude_count + i_alt].
    const std::size_t n_alt = altitude_axis_.size();
    const auto offset = [&](int i_m, int i_h) {
        return static_cast<std::size_t>(i_m) * n_alt +
               static_cast<std::size_t>(i_h);
    };

    const auto& a00 = anchors_[offset(bm.lo_index, bh.lo_index)];
    const auto& a10 = anchors_[offset(bm.hi_index, bh.lo_index)];
    const auto& a01 = anchors_[offset(bm.lo_index, bh.hi_index)];
    const auto& a11 = anchors_[offset(bm.hi_index, bh.hi_index)];

    const Scalar am = bm.alpha;
    const Scalar ah = bh.alpha;
    const Scalar w00 = (Scalar{1} - am) * (Scalar{1} - ah);
    const Scalar w10 = am * (Scalar{1} - ah);
    const Scalar w01 = (Scalar{1} - am) * ah;
    const Scalar w11 = am * ah;

    // Bilinear interp on each scalar gain.
    auto blerp = [&](Scalar v00, Scalar v10, Scalar v01, Scalar v11) {
        return w00 * v00 + w10 * v10 + w01 * v01 + w11 * v11;
    };

    // ThreeLoopAutopilotParams default-constructs the four non-
    // scheduled fields (T_a, K_i_a, accel_int_clamp, default_dt) to
    // their sensible defaults — see jihad/gnc/three_loop_autopilot.hpp.
    ThreeLoopAutopilotParams& p = out.params;
    p.K_a = blerp(a00.k_a, a10.k_a, a01.k_a, a11.k_a);
    p.K_q = blerp(a00.k_q, a10.k_q, a01.k_q, a11.k_q);
    p.K_d = blerp(a00.k_d, a10.k_d, a01.k_d, a11.k_d);
    p.K_roll = blerp(a00.k_roll, a10.k_roll, a01.k_roll, a11.k_roll);

    // Per-component bilinear on moment_max (roll/pitch/yaw saturation).
    for (int axis = 0; axis < 3; ++axis) {
        p.moment_max[axis] = blerp(a00.moment_max[axis],
                                    a10.moment_max[axis],
                                    a01.moment_max[axis],
                                    a11.moment_max[axis]);
    }

    return out;
}

ThreeLoopAutopilotParams ThreeLoopScheduler::params_at(
    Scalar mach, Scalar altitude_m) const {
    return query(mach, altitude_m).params;
}

}  // namespace jihad::gnc
