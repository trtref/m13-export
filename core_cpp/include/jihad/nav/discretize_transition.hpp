// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-ROBUST-001
// CATEGORY: flight_essential

// jihad/nav/discretize_transition.hpp — Higher-order Taylor discretization
// of the linearized continuous error-state transition matrix for EKFs.
//
//
// Problem solved (founded 2026-05-25, J-R7.36.6, Zarchan Ch.1 Gap #3 closure):
//   EKF15/EKF22 historically discretized the continuous error dynamics as
//   `Φ = I + F_c · dt` — a first-order Euler approximation, O(dt). The
//   exact discretization is `Φ = exp(F_c · dt)`, with Taylor series:
//
//       Φ = I + F_c·dt + (F_c·dt)² / 2! + (F_c·dt)³ / 3! + …
//
//   At high IMU rate (1 kHz, dt = 0.001 s) the second-order term is
//   O(dt²) ≈ 1e-6 of `||F_c||` per element — usually negligible. At lower
//   rates (100 Hz, dt = 0.01) or under aggressive manoeuvres
//   (`||F_c·dt||` grows because `[acc_b]_×` and `[ω]_×` are large),
//   first-order truncation visibly degrades covariance fidelity, which
//   in turn affects the innovation gate and Kalman gain.
//
// Strategy:
//   * Compute `M = F_c · dt` once.
//   * Accumulate the Taylor series `Φ = Σ_{k=0..N} M^k / k!` up to a
//     configurable order N (default 3 → O(dt^4), consistent with RK4
//     trajectory integration).
//   * Use Horner-like nested multiplication for numerical stability:
//
//       Φ = I + M·(I + M·(I/2 + M·(I/6 + …)))   [up to order 3]
//
//   * No heap allocation, fixed-size templated matrices, deterministic
//     IEEE-754 evaluation.
//
// Why a truncated series instead of `Eigen::MatrixExponential::expm()`?
//   * `expm()` uses Padé(13) + scaling-and-squaring (Higham 2005). It is
//     more accurate for large `||M||` but allocates a few workspace
//     matrices on construction and pulls in `unsupported/Eigen/MatrixFunctions`.
//     We do not need that accuracy at IMU rates: a 3rd-order truncation
//     gives O(dt^4) error, identical order to the RK4 trajectory integrator.
//   * Bit-exact reproducibility across compilers / WASM / firmware (Rule
//     #20) is much easier to guarantee with a manual Taylor accumulator
//     than with the Padé scaling-square branch logic.
//   * WCET (Rule #26): N matrix-matrix multiplies, all stack-allocated,
//     bounded by N + 1.
//
// Validation strategy (tests in test_discretize_transition.cpp):
//   * Bit-exact match to `Eigen::MatrixExponential` at order ≥ 8 for
//     small `||F_c · dt||` (≤ 0.1).
//   * Richardson convergence: halving dt reduces error by 2^(N+1) for an
//     order-N truncation on a matrix with no nilpotent structure.
//   * Backward-compat: order = 1 produces bit-exact match to the legacy
//     `I + F_c · dt` line that this helper replaces.
//   * Rule #12 adversarial: NaN/Inf in F_c → returns matrix with non-
//     finite entries (caller detects via `allFinite()` and rejects).

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

namespace jihad::nav {

// ---------------------------------------------------------------------------
// discretize_transition_taylor — compute Φ ≈ exp(F_c · dt) via truncated
// Taylor series.
//
// Template parameters:
//   N         — state dimension (15 for EKF15, 22 for EKF22)
//   ORDER     — truncation order (default 3 → O(dt^4) error). Range [1, 8].
//
// Inputs:
//   F_c       — continuous state-transition matrix [1/s]
//   dt        — discretization step [s]  (must be > 0 and finite)
//
// Output:
//   Φ such that x_{k+1} ≈ Φ · x_k   for x_dot = F_c · x  (homogeneous part)
//
// ORDER reference:
//   1  → I + F_c·dt                       (legacy first-order Euler)
//   2  → I + F_c·dt + (F_c·dt)²/2
//   3  → I + F_c·dt + (F_c·dt)²/2 + (F_c·dt)³/6   (default — O(dt^4))
//   4  → adds (F_c·dt)⁴ / 24
//   …  up to 8.
//
// Numerical note: we use the Horner-like nested form to minimise round-off:
//   Φ = I + M(I + M(I/2 + M(I/6 + M(I/24 + ...))))
// where M = F_c · dt. This avoids computing high-power matrices directly
// (which would amplify roundoff for nearly-nilpotent F_c blocks like
// `[acc_b]_×`).
template <int N, int ORDER = 3>
inline Eigen::Matrix<Scalar, N, N> discretize_transition_taylor(
    const Eigen::Matrix<Scalar, N, N>& F_c,
    Scalar dt) noexcept
{
    static_assert(ORDER >= 1 && ORDER <= 8,
                  "ORDER must be in [1, 8] (Taylor truncation order)");

    using Mat = Eigen::Matrix<Scalar, N, N>;

    const Mat I = Mat::Identity();
    const Mat M = F_c * dt;

    // 1/k! reciprocals precomputed at compile time (k = 1..8).
    constexpr Scalar inv_fact[9] = {
        Scalar(1.0),                  // 1/0! (unused; identity term)
        Scalar(1.0),                  // 1/1!
        Scalar(0.5),                  // 1/2!
        Scalar(1.0 / 6.0),            // 1/3!
        Scalar(1.0 / 24.0),           // 1/4!
        Scalar(1.0 / 120.0),          // 1/5!
        Scalar(1.0 / 720.0),          // 1/6!
        Scalar(1.0 / 5040.0),         // 1/7!
        Scalar(1.0 / 40320.0),        // 1/8!
    };

    // Horner-like nested accumulator:
    //   acc_k = I * (1/k!)  + M * acc_{k+1}
    // starting from acc_{ORDER} = I * (1/ORDER!).
    Mat acc = I * inv_fact[ORDER];
    for (int k = ORDER - 1; k >= 1; --k) {
        // acc = I * inv_fact[k] + M * acc
        acc = I * inv_fact[k] + M * acc;
    }
    // Final step (k = 0): the 1/0! = 1 coefficient on I, plus M·acc.
    // Φ = I + M · acc_1.
    return I + M * acc;
}

// ---------------------------------------------------------------------------
// Convenience overload — dynamic ORDER selection from a config field.
//
// Use this when the truncation order needs to be config-driven at runtime
// (e.g. a calibration toggle between legacy bit-exact mode (order=1) and
// the new default (order=3)). For most flight code, prefer the templated
// form above so the compiler can fully unroll the matrix-matrix multiplies.
//
// Returns Φ with truncation order clamped to [1, 8]. If `order_hint`
// is out of range we silently clamp — this is a defensive guard, the
// caller is expected to validate input range upstream.
template <int N>
inline Eigen::Matrix<Scalar, N, N> discretize_transition_taylor_runtime(
    const Eigen::Matrix<Scalar, N, N>& F_c,
    Scalar dt,
    int order_hint) noexcept
{
    const int order = (order_hint < 1) ? 1 : (order_hint > 8 ? 8 : order_hint);
    switch (order) {
        case 1: return discretize_transition_taylor<N, 1>(F_c, dt);
        case 2: return discretize_transition_taylor<N, 2>(F_c, dt);
        case 3: return discretize_transition_taylor<N, 3>(F_c, dt);
        case 4: return discretize_transition_taylor<N, 4>(F_c, dt);
        case 5: return discretize_transition_taylor<N, 5>(F_c, dt);
        case 6: return discretize_transition_taylor<N, 6>(F_c, dt);
        case 7: return discretize_transition_taylor<N, 7>(F_c, dt);
        case 8:
        default:
            return discretize_transition_taylor<N, 8>(F_c, dt);
    }
}

}  // namespace jihad::nav
