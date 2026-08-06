/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/dynamics/aero_interp.hpp — Bounded N-D regular-grid linear interpolation.
//
// Mirrors aerodynamics.py::BoundedGridInterpolator (which wraps
// scipy.interpolate.RegularGridInterpolator with clamping at the bounds).
//
// Supports 1-D, 2-D, and 3-D tables — covers all aero-coefficient lookups
// in the legacy code. Higher dimensions (4-D motor-on/off×Mach×α×Re) can be
// added later by extending the recursion in BoundedGridInterpolator::evaluate.

#pragma once

#include "jihad/common/types.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

#if defined(__cpp_exceptions) && __cpp_exceptions
#  include <stdexcept>
#  include <string>
#  define JIHAD_AERO_THROW(msg) throw std::invalid_argument(msg)
#  define JIHAD_AERO_THROW_OOR(msg) throw std::out_of_range(msg)
#  define JIHAD_AERO_THROW_RT(msg) throw std::runtime_error(msg)
#else
#  define JIHAD_AERO_THROW(msg) do { __builtin_trap(); } while(0)
#  define JIHAD_AERO_THROW_OOR(msg) do { __builtin_trap(); } while(0)
#  define JIHAD_AERO_THROW_RT(msg) do { __builtin_trap(); } while(0)
#endif

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// BoundedGridInterpolator — N-D linear interpolation with bounds clamping.
//
// `axes` holds N strictly-increasing axis vectors.  `values` is a row-major
// flattened tensor with shape (axes[0].size(), axes[1].size(), ...).  The
// total length must equal the product of axis sizes.
//
// Inputs are clamped to [axes[i].front(), axes[i].back()] before
// interpolation — matches scipy's `fill_value=None` + manual `np.clip`
// behaviour in the legacy Python class.
//
// ── F-AERO-1 (J-R-AERO-1) — out-of-range policy ──────────────────────────────
// The default policy `Clamp` preserves the legacy bit-exact silent edge-hold
// (Rule #20 determinism + frozen goldens). Two additional opt-in policies
// give operators the auditability that Rule #13 (fail-loud) and Rule #36
// (output provenance) require:
//
//   * `ClampAndCount`  — clamps to the axis edge (same value as `Clamp`,
//                        bit-exact) AND increments `out_of_range_count_`
//                        every time any axis input is out of range. The
//                        caller can scrape the counter via
//                        `out_of_range_count()` and surface it on a
//                        diagnostic UI / structured log without changing
//                        flight dynamics.
//   * `Reject`         — fail-loud: throws `std::out_of_range` (or traps on
//                        freestanding ARM) on the first out-of-range or
//                        non-finite axis input. Use this in cert pipelines
//                        and adversarial test fixtures to assert that the
//                        envelope is intact.
//
// The counter is a `mutable std::uint64_t`: the simulator tick loop is
// single-threaded (Rule #26), so atomicity is not required. Tests that
// share an interpolator across threads must serialise externally.
// ---------------------------------------------------------------------------
class BoundedGridInterpolator {
   public:
    // CLOSED-ENUM (Rule #24): adding a new policy requires:
    //   - aero_interp.hpp::clamp_axis branch
    //   - test_aero_envelope_exceeded.cpp (one test per policy)
    //   - pybind exposure (jihad_py_module.cpp::BoundedGridInterpolator)
    //   - operator opt-in path documentation (Rule #13 default = silent
    //     fallback is BLOCKED on flight; a new policy must declare which
    //     of these three positions it occupies).
    // Rationale: three modes (Clamp / ClampAndCount / Reject) exhaust the
    // policy taxonomy: silent legacy / count-and-keep-flying / fail-loud.
    // A fourth mode (e.g. "ClampAndLog") is intentionally NOT introduced
    // here — structured logging is deferred to the caller (Rule #33) so
    // the interpolator stays a pure compute primitive.
    enum class OutOfRangePolicy {
        Clamp = 0,          // legacy default — Rule #20 bit-exact preservation
        ClampAndCount = 1,  // clamps + counts (auditable, zero physics change)
        Reject = 2,         // throws std::out_of_range — fail-loud (Rule #13)
    };

    BoundedGridInterpolator() = default;

    BoundedGridInterpolator(std::vector<std::vector<Scalar>> axes,
                            std::vector<Scalar> values)
        : axes_(std::move(axes)), values_(std::move(values)) {
        validate();
    }

    bool is_valid() const noexcept { return !axes_.empty(); }
    std::size_t ndim() const noexcept { return axes_.size(); }
    const std::vector<std::vector<Scalar>>& axes() const noexcept { return axes_; }
    const std::vector<Scalar>& values() const noexcept { return values_; }

    // Evaluate at xi (length must equal ndim()).  Inputs outside bounds are
    // clamped silently — the legacy Python `BoundedGridInterpolator` warns on
    // first clamp; we omit warnings in the hot path for embedded use.
    Scalar operator()(const std::vector<Scalar>& xi) const {
        if (xi.size() != axes_.size()) {
            JIHAD_AERO_THROW("BoundedGridInterpolator: input dimension mismatch.");
        }
        return evaluate(xi);
    }

    // 1-D / 2-D / 3-D convenience overloads (avoid building std::vector each call).
    Scalar operator()(Scalar x0) const {
        if (axes_.size() != 1) {
            JIHAD_AERO_THROW("BoundedGridInterpolator: 1-D call on non-1-D table.");
        }
        return interp_1d(clamp_axis(0, x0));
    }
    Scalar operator()(Scalar x0, Scalar x1) const {
        if (axes_.size() != 2) {
            JIHAD_AERO_THROW("BoundedGridInterpolator: 2-D call on non-2-D table.");
        }
        return interp_2d(clamp_axis(0, x0), clamp_axis(1, x1));
    }
    Scalar operator()(Scalar x0, Scalar x1, Scalar x2) const {
        if (axes_.size() != 3) {
            JIHAD_AERO_THROW("BoundedGridInterpolator: 3-D call on non-3-D table.");
        }
        return interp_3d(clamp_axis(0, x0), clamp_axis(1, x1), clamp_axis(2, x2));
    }

    // Bounds for diagnostics.
    Scalar axis_min(std::size_t i) const { return axes_.at(i).front(); }
    Scalar axis_max(std::size_t i) const { return axes_.at(i).back(); }

    // ── F-AERO-1 (J-R-AERO-1) — out-of-range policy + counter ───────────────
    void set_out_of_range_policy(OutOfRangePolicy p) noexcept { policy_ = p; }
    OutOfRangePolicy out_of_range_policy() const noexcept { return policy_; }

    // Returns the number of out-of-range axis hits accumulated under the
    // `ClampAndCount` policy. Never increments under `Clamp` (legacy).
    // Always returns 0 immediately after construction.
    std::uint64_t out_of_range_count() const noexcept {
        return out_of_range_count_;
    }
    // Reset hook — exposed so tests / per-tick diagnostics can rebaseline
    // the counter without rebuilding the interpolator. `const` because the
    // counter is mutable diagnostic state, not part of the table identity.
    void reset_out_of_range_count() const noexcept {
        out_of_range_count_ = 0;
    }

   private:
    std::vector<std::vector<Scalar>> axes_;
    std::vector<Scalar> values_;
    OutOfRangePolicy policy_ = OutOfRangePolicy::Clamp;
    mutable std::uint64_t out_of_range_count_ = 0;

    void validate() const {
        if (axes_.empty()) {
            JIHAD_AERO_THROW("BoundedGridInterpolator: at least one axis required.");
        }
        std::size_t expected = 1;
        for (std::size_t d = 0; d < axes_.size(); ++d) {
            const auto& a = axes_[d];
            if (a.size() < 2) {
                JIHAD_AERO_THROW("BoundedGridInterpolator: each axis needs >= 2 points.");
            }
            for (std::size_t i = 1; i < a.size(); ++i) {
                if (a[i] <= a[i - 1]) {
                    JIHAD_AERO_THROW("BoundedGridInterpolator: axes must be strictly increasing.");
                }
            }
            expected *= a.size();
        }
        if (values_.size() != expected) {
            JIHAD_AERO_THROW("BoundedGridInterpolator: values size does not match axis sizes.");
        }
    }

    Scalar clamp_axis(std::size_t d, Scalar x) const {
        const auto& a = axes_[d];
        // ── F-AERO-1 (J-R-AERO-1) ───────────────────────────────────────────
        // Reject policy: fail-loud on non-finite OR out-of-range axis input.
        // The non-finite check is FIRST because NaN comparisons return false
        // for both `<` and `>` (IEEE 754) — a naive `if (x < min) ...` would
        // silently pass NaN through, defeating the whole point of Reject.
        // The Clamp / ClampAndCount paths intentionally preserve the legacy
        // NaN-propagation behaviour (Rule #20 bit-exactness): a NaN input
        // produces a NaN output downstream, observable as `rejected_inputs`
        // on the AeroState, exactly as before this session.
        if (policy_ == OutOfRangePolicy::Reject) {
            if (!std::isfinite(x)) {
                JIHAD_AERO_THROW_OOR(
                    "BoundedGridInterpolator: non-finite input under Reject policy.");
            }
            if (x < a.front()) {
                JIHAD_AERO_THROW_OOR(
                    "BoundedGridInterpolator: input below axis minimum under Reject policy.");
            }
            if (x > a.back()) {
                JIHAD_AERO_THROW_OOR(
                    "BoundedGridInterpolator: input above axis maximum under Reject policy.");
            }
            return x;
        }
        if (x < a.front()) {
            if (policy_ == OutOfRangePolicy::ClampAndCount) ++out_of_range_count_;
            return a.front();
        }
        if (x > a.back()) {
            if (policy_ == OutOfRangePolicy::ClampAndCount) ++out_of_range_count_;
            return a.back();
        }
        return x;
    }

    // Find lower index i such that axes_[d][i] ≤ x ≤ axes_[d][i+1], and the
    // local parameter t = (x - x_i) / (x_{i+1} - x_i) ∈ [0, 1].
    void locate(std::size_t d, Scalar x, std::size_t& i_lower, Scalar& t) const {
        const auto& a = axes_[d];
        auto it = std::upper_bound(a.begin(), a.end(), x);
        std::size_t i_upper = static_cast<std::size_t>(it - a.begin());
        if (i_upper == 0) {
            i_lower = 0;
            t = 0.0;
            return;
        }
        if (i_upper >= a.size()) {
            i_lower = a.size() - 2;
            t = 1.0;
            return;
        }
        i_lower = i_upper - 1;
        const Scalar dx = a[i_upper] - a[i_lower];
        t = (dx > 0.0) ? (x - a[i_lower]) / dx : 0.0;
    }

    // 1-D linear interpolation.
    Scalar interp_1d(Scalar x0) const {
        std::size_t i{};
        Scalar t{};
        locate(0, x0, i, t);
        const Scalar y0 = values_[i];
        const Scalar y1 = values_[i + 1];
        return y0 + t * (y1 - y0);
    }

    // 2-D bilinear interpolation: row-major (axis-0 outer, axis-1 inner).
    Scalar interp_2d(Scalar x0, Scalar x1) const {
        std::size_t i{};
        std::size_t j{};
        Scalar t0{};
        Scalar t1{};
        locate(0, x0, i, t0);
        locate(1, x1, j, t1);
        const std::size_t n1 = axes_[1].size();
        const Scalar v00 = values_[i * n1 + j];
        const Scalar v01 = values_[i * n1 + (j + 1)];
        const Scalar v10 = values_[(i + 1) * n1 + j];
        const Scalar v11 = values_[(i + 1) * n1 + (j + 1)];
        const Scalar v0 = v00 + t1 * (v01 - v00);
        const Scalar v1 = v10 + t1 * (v11 - v10);
        return v0 + t0 * (v1 - v0);
    }

    // 3-D trilinear interpolation: row-major (axis-0 outer, axis-2 inner).
    Scalar interp_3d(Scalar x0, Scalar x1, Scalar x2) const {
        std::size_t i{};
        std::size_t j{};
        std::size_t k{};
        Scalar t0{};
        Scalar t1{};
        Scalar t2{};
        locate(0, x0, i, t0);
        locate(1, x1, j, t1);
        locate(2, x2, k, t2);
        const std::size_t n1 = axes_[1].size();
        const std::size_t n2 = axes_[2].size();
        const std::size_t s0 = n1 * n2;
        const std::size_t s1 = n2;

        auto V = [&](std::size_t a, std::size_t b, std::size_t c) {
            return values_[a * s0 + b * s1 + c];
        };
        const Scalar c00 = V(i, j, k) + t2 * (V(i, j, k + 1) - V(i, j, k));
        const Scalar c01 =
            V(i, j + 1, k) + t2 * (V(i, j + 1, k + 1) - V(i, j + 1, k));
        const Scalar c10 =
            V(i + 1, j, k) + t2 * (V(i + 1, j, k + 1) - V(i + 1, j, k));
        const Scalar c11 = V(i + 1, j + 1, k) +
                           t2 * (V(i + 1, j + 1, k + 1) - V(i + 1, j + 1, k));
        const Scalar c0 = c00 + t1 * (c01 - c00);
        const Scalar c1 = c10 + t1 * (c11 - c10);
        return c0 + t0 * (c1 - c0);
    }

    // Generic N-D fallback (used by the std::vector overload of operator()).
    Scalar evaluate(const std::vector<Scalar>& xi) const {
        switch (axes_.size()) {
            case 1: return interp_1d(clamp_axis(0, xi[0]));
            case 2: return interp_2d(clamp_axis(0, xi[0]), clamp_axis(1, xi[1]));
            case 3:
                return interp_3d(clamp_axis(0, xi[0]), clamp_axis(1, xi[1]),
                                 clamp_axis(2, xi[2]));
            default:
                JIHAD_AERO_THROW_RT("BoundedGridInterpolator: only 1-D / 2-D / 3-D supported.");
        }
    }
};

}  // namespace jihad::dynamics
