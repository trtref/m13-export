// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/sim/cpa_bracket.hpp — sub-step closest-point-of-approach (CPA) between
// two consecutive trajectory samples (MAJOR-C, Zarchan Ch.3 §"good to V_c·Δt").
//
//
// PURPOSE: ClosedLoopRunner samples the relative geometry once per fixed RK4
// tick (dt). The miss distance is the closest approach, which falls BETWEEN
// samples. The runner's primary capture extrapolates a single tick forward with
// a constant-velocity (linear) model — exact for straight-line relative motion,
// but it MISSES the CPA when the relative motion is curved or the crossing is
// fast (|V_rel|·dt comparable to the miss), leaving only the coarse per-tick
// ``min_range`` (good only to ~V_rel·dt — metres at high closing speed, vs the
// ~0.8 ft Zarchan obtains by refining the integrator step to 0.0002 s).
//
// This helper recovers that terminal accuracy WITHOUT sub-stepping the RK4
// integrator (so every golden trajectory / MCAP-replay baseline stays bit-exact,
// Rule #20 / Rule #14): given the relative position + velocity at the two
// samples that BRACKET the closing→receding transition, it builds the cubic
// Hermite interpolant of the relative trajectory (matching position AND velocity
// at both ends) and solves for the minimum-range time analytically (bisection on
// the bracketed d|R|²/dt root).
//
// Exactness note: a cubic Hermite matching {R0,V0,R1,V1} reproduces ANY constant-
// relative-acceleration trajectory EXACTLY (a quadratic is a cubic with zero
// leading term, uniquely determined by the same four constraints). So for the
// dominant curvature term the CPA is exact; the residual is O(dt⁴) jerk — far
// below the coarse per-tick floor it replaces.
//
// IEEE 754 audit (Rule #12):
// - Non-finite inputs ⇒ valid == false (no fabricated CPA).
// - Bracket precondition checked with NaN-safe comparisons (NaN ⇒ false ⇒ invalid).
// - Bounded loop (Rule #26): fixed bisection count, no heap, no recursion.
//
// Rule #20 determinism: pure function of its arguments; no RNG, no wall clock.
// Rule #23 reusability: free function, unit-tested directly (test_cpa_bracket).
//
// @req SR-CTL-TB-MISS-001

#pragma once

#include "jihad/common/types.hpp"

#include <cmath>

namespace jihad::sim {

struct RelativeKinematicSample {
    Vector3 position = Vector3::Zero();  // target - missile (m)
    Vector3 velocity = Vector3::Zero();  // target - missile (m/s)
    bool valid = false;
};

// Shared cubic-Hermite relative state on u=t/h in [0,1]. Matching both endpoint
// positions and velocities makes constant-relative-acceleration motion exact and
// supplies one deterministic sub-step path for CPA and target-entry events.
inline RelativeKinematicSample cubic_hermite_relative_state(
    const Vector3& R0, const Vector3& V0, const Vector3& R1,
    const Vector3& V1, Scalar h, Scalar u) {
    RelativeKinematicSample out;
    if (!R0.allFinite() || !V0.allFinite() || !R1.allFinite() ||
        !V1.allFinite() || !std::isfinite(h) || h <= Scalar{0} ||
        !std::isfinite(u) || u < Scalar{0} || u > Scalar{1}) {
        return out;
    }
    const Scalar u2 = u * u;
    const Scalar u3 = u2 * u;
    const Scalar h00 = Scalar{2} * u3 - Scalar{3} * u2 + Scalar{1};
    const Scalar h10 = u3 - Scalar{2} * u2 + u;
    const Scalar h01 = -Scalar{2} * u3 + Scalar{3} * u2;
    const Scalar h11 = u3 - u2;
    out.position =
        h00 * R0 + (h10 * h) * V0 + h01 * R1 + (h11 * h) * V1;

    const Scalar d00 = Scalar{6} * u2 - Scalar{6} * u;
    const Scalar d10 = Scalar{3} * u2 - Scalar{4} * u + Scalar{1};
    const Scalar d01 = -Scalar{6} * u2 + Scalar{6} * u;
    const Scalar d11 = Scalar{3} * u2 - Scalar{2} * u;
    const Vector3 derivative_u =
        d00 * R0 + (d10 * h) * V0 + d01 * R1 + (d11 * h) * V1;
    out.velocity = derivative_u / h;
    out.valid = out.position.allFinite() && out.velocity.allFinite();
    return out;
}

struct SphereEntry {
    Vector3 offset = Vector3::Zero();
    Scalar t_entry = Scalar{0};
    Scalar fraction = Scalar{0};
    bool entered = false;
    bool input_valid = true;
};

// Event-isolation budget. 128 deterministic scan cells bound curved/maneuvering
// motion before the fixed 60-iteration root solve. Under the runtime target
// envelope (omega <= 10 rad/s, dt <= 0.1 s), each cell spans <= 1/128 rad of
// periodic phase; a within-cell enter+exit is exposed by its closing→receding
// stationary point even when both cell endpoints remain outside the sphere.
inline constexpr int kSphereEntryScanCells = 128;
inline constexpr int kSphereEntryBisectIters = 60;

struct SphereFunctionSample {
    RelativeKinematicSample state;
    Scalar value_m2 = Scalar{0};       // |R|^2 - radius^2
    Scalar range_rate_term = Scalar{0};  // R dot V
    bool valid = false;
};

template <typename Evaluator>
inline SphereFunctionSample evaluate_sphere_function(
    const Evaluator& evaluator, Scalar u, Scalar radius_sq_m2) {
    SphereFunctionSample out;
    out.state = evaluator(u);
    if (!out.state.valid) return out;
    out.value_m2 = out.state.position.squaredNorm() - radius_sq_m2;
    out.range_rate_term = out.state.position.dot(out.state.velocity);
    out.valid = std::isfinite(out.value_m2) &&
                std::isfinite(out.range_rate_term);
    return out;
}

template <typename Evaluator>
inline SphereEntry bisect_first_sphere_crossing(
    const Evaluator& evaluator, Scalar radius_sq_m2, Scalar h,
    Scalar lo, Scalar hi) {
    SphereEntry out;
    for (int i = 0; i < kSphereEntryBisectIters; ++i) {
        const Scalar mid = Scalar{0.5} * (lo + hi);
        const SphereFunctionSample sample =
            evaluate_sphere_function(evaluator, mid, radius_sq_m2);
        if (!sample.valid) {
            out.input_valid = false;
            return out;
        }
        if (sample.value_m2 > Scalar{0}) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    const Scalar u_entry = hi;
    const SphereFunctionSample entry =
        evaluate_sphere_function(evaluator, u_entry, radius_sq_m2);
    if (!entry.valid) {
        out.input_valid = false;
        return out;
    }
    out.offset = entry.state.position;
    out.t_entry = u_entry * h;
    out.fraction = u_entry;
    out.entered = true;
    return out;
}

// Find the FIRST entry into |R| <= radius for a bounded, deterministic relative
// state evaluator. The scan detects endpoint crossings and sub-cell minima;
// bisection then isolates the first entry without clamping or heap allocation.
template <typename Evaluator>
inline SphereEntry first_sphere_entry(const Evaluator& evaluator,
                                      Scalar radius_m, Scalar h) {
    SphereEntry out;
    if (!std::isfinite(radius_m) || radius_m <= Scalar{0} ||
        !std::isfinite(h) || h <= Scalar{0}) {
        out.input_valid = false;
        return out;
    }
    const Scalar radius_sq_m2 = radius_m * radius_m;
    if (!std::isfinite(radius_sq_m2)) {
        out.input_valid = false;
        return out;
    }

    Scalar left_u = Scalar{0};
    SphereFunctionSample left =
        evaluate_sphere_function(evaluator, left_u, radius_sq_m2);
    if (!left.valid) {
        out.input_valid = false;
        return out;
    }
    if (left.value_m2 <= Scalar{0}) {
        out.offset = left.state.position;
        out.entered = true;
        return out;
    }

    for (int cell = 1; cell <= kSphereEntryScanCells; ++cell) {
        const Scalar right_u =
            static_cast<Scalar>(cell) /
            static_cast<Scalar>(kSphereEntryScanCells);
        const SphereFunctionSample right =
            evaluate_sphere_function(evaluator, right_u, radius_sq_m2);
        if (!right.valid) {
            out.input_valid = false;
            return out;
        }

        if (right.value_m2 <= Scalar{0}) {
            return bisect_first_sphere_crossing(
                evaluator, radius_sq_m2, h, left_u, right_u);
        }

        // Both cell endpoints are outside, but a closing→receding minimum can
        // dip through the sphere entirely between them. Isolate that stationary
        // point first, then isolate entry on [left, minimum].
        if (left.range_rate_term < Scalar{0} &&
            right.range_rate_term >= Scalar{0}) {
            Scalar stationary_lo = left_u;
            Scalar stationary_hi = right_u;
            for (int i = 0; i < kSphereEntryBisectIters; ++i) {
                const Scalar mid =
                    Scalar{0.5} * (stationary_lo + stationary_hi);
                const SphereFunctionSample sample =
                    evaluate_sphere_function(evaluator, mid, radius_sq_m2);
                if (!sample.valid) {
                    out.input_valid = false;
                    return out;
                }
                if (sample.range_rate_term < Scalar{0}) {
                    stationary_lo = mid;
                } else {
                    stationary_hi = mid;
                }
            }
            const Scalar stationary_u =
                Scalar{0.5} * (stationary_lo + stationary_hi);
            const SphereFunctionSample stationary =
                evaluate_sphere_function(evaluator, stationary_u,
                                         radius_sq_m2);
            if (!stationary.valid) {
                out.input_valid = false;
                return out;
            }
            if (stationary.value_m2 <= Scalar{0}) {
                return bisect_first_sphere_crossing(
                    evaluator, radius_sq_m2, h, left_u, stationary_u);
            }
        }

        left_u = right_u;
        left = right;
    }
    return out;
}

struct CpaBracket {
    Vector3 offset = Vector3::Zero();  // relative position (target − missile) at CPA
    Scalar t_cpa = Scalar{0};          // time of CPA measured from the first sample (s)
    bool valid = false;                // false ⇒ endpoints do not bracket a closing→receding min
};

// Bisection budget: 2^-60 of the [0,1] parameter interval ≪ double machine
// epsilon (2.2e-16); 60 is a fixed upper bound (Holzmann Rule 2 / Rule #26).
inline constexpr int kCpaBracketBisectIters = 60;

// Closest approach of the relative trajectory on [0, h], reconstructed from the
// endpoint samples. ``R0,V0`` are the relative position/velocity at t=0 (first
// sample), ``R1,V1`` at t=h (second sample). Returns ``valid == false`` unless
// the endpoints bracket a closing→receding transition (R0·V0 < 0 and R1·V1 > 0).
inline CpaBracket closest_approach_offset(const Vector3& R0, const Vector3& V0,
                                          const Vector3& R1, const Vector3& V1,
                                          Scalar h) {
    CpaBracket out;
    if (!std::isfinite(h) || h <= Scalar{0}) return out;
    if (!R0.allFinite() || !V0.allFinite() || !R1.allFinite() ||
        !V1.allFinite()) {
        return out;
    }
    const Scalar rdotv0 = R0.dot(V0);
    const Scalar rdotv1 = R1.dot(V1);
    // Bracket precondition: closing at the start, receding at the end. NaN-safe
    // (NaN comparisons are false ⇒ invalid), so a poisoned tick is rejected.
    if (!(rdotv0 < Scalar{0}) || !(rdotv1 > Scalar{0})) return out;

    // g(u) ∝ d|R|²/du = 2·R(u)·R'(u); g(0) < 0 (closing), g(1) > 0 (receding) by
    // the bracket precondition, so a minimum-range root lies in (0,1). Bisect.
    Scalar lo = Scalar{0};
    Scalar hi = Scalar{1};
    for (int i = 0; i < kCpaBracketBisectIters; ++i) {
        const Scalar mid = Scalar{0.5} * (lo + hi);
        const RelativeKinematicSample sample =
            cubic_hermite_relative_state(R0, V0, R1, V1, h, mid);
        if (!sample.valid) return out;
        const Scalar g = sample.position.dot(sample.velocity);
        if (g < Scalar{0}) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    const Scalar u_star = Scalar{0.5} * (lo + hi);
    const RelativeKinematicSample sample =
        cubic_hermite_relative_state(R0, V0, R1, V1, h, u_star);
    if (!sample.valid) return out;
    const Vector3 offset = sample.position;
    if (!offset.allFinite()) return out;  // Rule #12 — never a poisoned result
    out.offset = offset;
    out.t_cpa = u_star * h;
    out.valid = true;
    return out;
}

}  // namespace jihad::sim
