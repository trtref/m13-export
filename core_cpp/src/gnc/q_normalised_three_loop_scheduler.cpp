/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Implementation of QNormalisedThreeLoopScheduler. See the header for
// the contract; the design doc `docs/Q_NORMALISED_SCHEDULER_DESIGN.md`
// for the theoretical foundation + Lipschitz projection.
//
// CATEGORY: flight_optional
// Rule #6 (AGENTS.md §1): Companion to ThreeLoopAutopilot — ships only
// on missions that pick the q-normalised three-loop as the controller
// (none today; this is the J-GS.5.2-CRUISE-FOLLOWUP H2 POC).
//
// IEEE 754 audit (Rule #12):
// - All scalar comparisons handle NaN: rejection on NaN, not
//   acceptance. `validate_axis_sorted_finite` + `validate_anchors_finite`
//   screen out NaN/Inf at construction time so the query path can assume
//   finite anchors. The `params_at` JIHAD_ASSERTs catch NaN/Inf query
//   arguments AND non-finite / negative `q_dynamic_pa`.
// - All divisions check denominator: bracket selection guarantees
//   `axis[hi] > axis[lo]` (strictly increasing, validated up front);
//   the runtime `/ q_dynamic_pa` is guarded by a floor of `q_floor_pa`
//   so a launch-pad `q ≈ 0` produces a large but finite gain rather
//   than ÷0 (Inf) or 0/0 (NaN).
// - No matrix solves on this path — bilinear interp is four
//   multiply-adds per scalar gain, identical to the classical scheduler.
// - Inline assertion density ≥ 1 per function (Holzmann Rule 5):
//   `params_at` asserts axis non-emptiness + finite query args + finite
//   non-negative `q_dynamic_pa`; `try_from_points` emits ≥ 1 fail-loud
//   rejection per validation branch (Rule #13).
//
// Rule #25 named constants: `kQFloorPa` documents the divide-by-zero
// guard with a physical justification (1 Pa is well below the threshold
// at which a three-loop autopilot has useful authority; the missile is
// effectively on the launch pad).
//
// Rule #45 encapsulated state: this TU declares ONE file-scope
// `constexpr` (immutable, allowed under Rule #45). No mutable globals.
//
// @req SR-CTL-Q-NORMALISED-SCHED-001

#include "jihad/gnc/q_normalised_three_loop_scheduler.hpp"

#include "jihad/common/assert.hpp"          // JIHAD_ASSERT — Rule #12 fail-stop

#include <algorithm>  // std::upper_bound
#include <cmath>      // std::isfinite
#include <utility>

namespace jihad::gnc {

namespace {

// ---------------------------------------------------------------------------
// Named physical constant (Rule #25). Floor below which `q_dynamic_pa`
// is clamped to avoid divide-by-zero in `params_at`. 1.0 Pa corresponds
// to roughly 1.3 m/s at sea-level density — well below the speed at
// which a three-loop autopilot has useful aerodynamic authority. At
// `q < 1 Pa` the missile is effectively on the launch pad: the
// resulting `K = k* / 1 Pa = k*` is large, the autopilot will saturate,
// and the moment_max gate will reject any meaningful command — matching
// the classical scheduler's launch-pad behaviour.
// ---------------------------------------------------------------------------
constexpr Scalar kQFloorPa = Scalar{1.0};

// ---------------------------------------------------------------------------
// Shared noexcept validators (mirror `three_loop_scheduler.cpp`,
// Rule #23 — same validation matrix, same error semantics, same
// `LqrError` enum). Kept verbatim to make the parallel between the two
// schedulers obvious to reviewers.
//
// `validate_axis_sorted_finite`:
//   * empty axis           → ScheduleEmpty
//   * NaN / Inf value      → NonFiniteAnchor
//   * adjacent equal       → DuplicateMach
//   * out of order         → BadKShape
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
                return LqrError::DuplicateMach;
            }
            if (axis[i] < axis[i - 1]) {
                return LqrError::BadKShape;
            }
        }
    }
    return LqrError::Ok;
}

// Validate every anchor's four q-invariant factors + moment_max_star.
LqrError validate_anchors_finite(
    const std::vector<QNormalisedThreeLoopAnchor>& anchors) noexcept {
    for (const auto& a : anchors) {
        if (!std::isfinite(a.k_a_star) || !std::isfinite(a.k_q_star) ||
            !std::isfinite(a.k_d_star) || !std::isfinite(a.k_roll_star)) {
            return LqrError::NonFiniteAnchor;
        }
        if (!a.moment_max_star.allFinite()) {
            return LqrError::NonFiniteAnchor;
        }
    }
    return LqrError::Ok;
}

LqrError validate_all(
    const std::vector<Scalar>& mach_axis,
    const std::vector<Scalar>& altitude_axis,
    const std::vector<QNormalisedThreeLoopAnchor>& anchors) noexcept {
    if (auto e = validate_axis_sorted_finite(mach_axis); e != LqrError::Ok) {
        return e;
    }
    if (auto e = validate_axis_sorted_finite(altitude_axis); e != LqrError::Ok) {
        return e;
    }
    const std::size_t expected = mach_axis.size() * altitude_axis.size();
    if (anchors.size() != expected) {
        return LqrError::BadKShape;
    }
    if (auto e = validate_anchors_finite(anchors); e != LqrError::Ok) {
        return e;
    }
    return LqrError::Ok;
}

// ---------------------------------------------------------------------------
// Bracket finder — verbatim copy of the classical scheduler's helper
// (Rule #23 reuse via duplication is acceptable here because the
// helper is `static` to its TU; a shared library would create an
// inverted dependency). Returns the lower index, the alpha in [0, 1],
// and per-side clamp flags.
//
// Pre-condition: axis is non-empty + strictly increasing (validated at
// construction time). Caller has screened `x` for finite-ness via
// JIHAD_ASSERT in `params_at`.
// ---------------------------------------------------------------------------
struct BracketResult {
    int lo_index;
    int hi_index;
    Scalar alpha;
};

BracketResult bracket(const std::vector<Scalar>& axis, Scalar x) {
    BracketResult out{};
    JIHAD_ASSERT(!axis.empty());

    if (axis.size() == 1) {
        out.lo_index = 0;
        out.hi_index = 0;
        out.alpha = 0;
        return out;
    }
    if (x <= axis.front()) {
        out.lo_index = 0;
        out.hi_index = 0;
        out.alpha = 0;
        return out;
    }
    if (x >= axis.back()) {
        const int last = static_cast<int>(axis.size()) - 1;
        out.lo_index = last;
        out.hi_index = last;
        out.alpha = 0;
        return out;
    }

    auto it = std::upper_bound(axis.begin(), axis.end(), x);
    const int hi = static_cast<int>(it - axis.begin());
    const int lo = hi - 1;
    JIHAD_ASSERT(lo >= 0);
    JIHAD_ASSERT(hi < static_cast<int>(axis.size()));

    const Scalar lo_v = axis[lo];
    const Scalar hi_v = axis[hi];
    // Strictly increasing guarantees hi_v > lo_v.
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
// try_from_points — noexcept factory.
//
// Single pass: validate, then commit. On failure `*out` is left
// untouched (the caller cannot read partial state — same contract as
// LqrScheduler::try_from_points / ThreeLoopScheduler::try_from_points).
// ---------------------------------------------------------------------------
LqrError QNormalisedThreeLoopScheduler::try_from_points(
    std::vector<Scalar> mach_axis,
    std::vector<Scalar> altitude_axis,
    std::vector<QNormalisedThreeLoopAnchor> anchors,
    QNormalisedThreeLoopScheduler* out) noexcept {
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
// params_at — bilinear interpolation over (mach, altitude) of the
// q-invariant factors, then per-gain divide by `max(q_dynamic_pa, q_floor)`.
//
// The bilinear blend runs in the `k_*_star` domain (Rule #23 — same
// math as the classical scheduler), then a single divide recovers the
// physical gain. This keeps the interpolation on the smooth side of
// the discontinuity that the original q-scaling created.
// ---------------------------------------------------------------------------
ThreeLoopAutopilotParams QNormalisedThreeLoopScheduler::params_at(
    Scalar mach, Scalar altitude_m, Scalar q_dynamic_pa) const {
    // Logic invariants — fail-stop on programming errors (Rule #12).
    JIHAD_ASSERT(!mach_axis_.empty());
    JIHAD_ASSERT(!altitude_axis_.empty());
    JIHAD_ASSERT(std::isfinite(mach));
    JIHAD_ASSERT(std::isfinite(altitude_m));
    // Q-specific adversarial guards (Rule #12).
    JIHAD_ASSERT(std::isfinite(q_dynamic_pa));
    JIHAD_ASSERT(q_dynamic_pa >= Scalar{0});

    // Clamp to the launch-pad floor — see kQFloorPa rationale above.
    const Scalar q_eff = (q_dynamic_pa < kQFloorPa) ? kQFloorPa : q_dynamic_pa;

    const BracketResult bm = bracket(mach_axis_, mach);
    const BracketResult bh = bracket(altitude_axis_, altitude_m);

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

    auto blerp = [&](Scalar v00, Scalar v10, Scalar v01, Scalar v11) {
        return w00 * v00 + w10 * v10 + w01 * v01 + w11 * v11;
    };

    // Bilinear in the q-invariant `k*` domain.
    const Scalar k_a_star_interp    = blerp(a00.k_a_star,    a10.k_a_star,
                                             a01.k_a_star,    a11.k_a_star);
    const Scalar k_q_star_interp    = blerp(a00.k_q_star,    a10.k_q_star,
                                             a01.k_q_star,    a11.k_q_star);
    const Scalar k_d_star_interp    = blerp(a00.k_d_star,    a10.k_d_star,
                                             a01.k_d_star,    a11.k_d_star);
    const Scalar k_roll_star_interp = blerp(a00.k_roll_star, a10.k_roll_star,
                                             a01.k_roll_star, a11.k_roll_star);

    // Single divide per gain to recover the physical value.
    ThreeLoopAutopilotParams p{};
    p.K_a    = k_a_star_interp    / q_eff;
    p.K_q    = k_q_star_interp    / q_eff;
    p.K_d    = k_d_star_interp    / q_eff;
    p.K_roll = k_roll_star_interp / q_eff;

    // moment_max — bilinear interpolation WITHOUT dividing by q.
    // Physical rationale: moment_max = q·S·d·|Cm_δ|·δ_max is the
    // maximum moment the fins can physically produce. It scales WITH q
    // (more dynamic pressure = more authority). Dividing by q would
    // shrink the saturation limit at the terminal phase (high q) when
    // authority is GREATEST — the exact opposite of reality. The anchor
    // stores the design-point moment_max directly (NOT multiplied by
    // q_design); at runtime we interpolate bilinearly like the classical
    // scheduler does, preserving the true physical authority envelope.
    for (int axis = 0; axis < 3; ++axis) {
        p.moment_max[axis] = blerp(a00.moment_max_star[axis],
                                    a10.moment_max_star[axis],
                                    a01.moment_max_star[axis],
                                    a11.moment_max_star[axis]);
    }
    // Non-scheduled fields (T_a, K_i_a, accel_int_clamp, default_dt)
    // inherit ThreeLoopAutopilotParams defaults — same convention as
    // the classical scheduler.

    return p;
}

}  // namespace jihad::gnc
