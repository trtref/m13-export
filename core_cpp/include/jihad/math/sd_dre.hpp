/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/math/sd_dre.hpp — State-Dependent Discrete Algebraic Riccati
// Equation (SD-DARE) fixed-size kernel for the SDRE autopilot.
//
// SDRE (State-Dependent Riccati Equation, Çimen 2008; Mracek & Cloutier
// 1998) is a nonlinear generalisation of LQR: instead of a single (A, B)
// linearisation about one trim point, the plant is re-expressed pointwise
// as ẋ = A(x)·x + B(x)·u (the State-Dependent Coefficient / SDC form) and
// the Riccati equation is re-solved at every operating point, yielding a
// state-varying gain K(x) and the control law u = −K(x)·x.
//
// This header is the **math layer** the SDRE controller (Path B — online
// solve, `linux`/`accelerated` profiles only) uses to re-solve the
// discrete Riccati equation each `riccati_update_decimation` tick. It is a
// deliberately thin, FIXED-SIZE (Rule #26 — no heap after init) mirror of
// the dynamic-size `jihad::math::try_solve_dare` kernel in
// `dare_kernel.cpp`, sharing the SAME fixed-point recursion so the two
// surfaces agree to solver tolerance (Rule #23 — one algorithm, two size
// specialisations):
//
//     P   = AᵀPA − (AᵀPB)(R + BᵀPB)⁻¹(BᵀPA) + Q          (SD-DARE)
//     K   = (R + BᵀPB)⁻¹(BᵀPA)
//     u   = −K·x
//
// Two entry points:
//
//   * `sd_dre_solve<N,M>(A, B, Q, R, P_seed, opts, out)` — the kernel.
//     Iterates the fixed-point recursion from `P_seed` up to
//     `opts.max_iterations`, early-exiting on residual convergence. The
//     SDRE controller calls this with:
//       – `P_seed = Q`, a LARGE cap        → full cold solve (init / reset,
//                                             off the bounded hot path).
//       – `P_seed = P_prev`, a SMALL cap   → Kleinman warm-start refinement
//                                             (Kleinman 1968) — because x
//                                             changes slowly between ticks,
//                                             P_prev is close to the new
//                                             fixed point and 1–3 iterations
//                                             converge, bounding WCET.
//
//   * `kleinman_refine<N,M>(...)` — a readability alias for the warm-start
//     call above (P_seed = P_prev, small cap).
//
// All matrices are FIXED-SIZE Eigen types (`Eigen::Matrix<Scalar, N, N>`
// …). For the SDRE attitude/rate regulator N=6, M=3, so `inner` is 3×3 —
// its LDLT factorisation is a stack operation with no heap allocation,
// satisfying Rule #26 on the bounded refinement path.
//
// **Determinism** (Rule #20): pure function of the inputs; no RNG, no
// clock, no static state. Same inputs → same P/K bit-exactly across runs,
// builds, and the C++ / Python / WASM parity axes (the fixed-point loop
// touches only Eigen's LDLT + dense products, which the project's
// `-ffp-contract=off …` flags pin identically on every target).
//
// **Adversarial-safe** (Rule #12): non-finite inputs, a non-positive-
// definite R, or a singular `R + BᵀPB` return a specific `DareStatus`
// value and leave `*out` UNTOUCHED — callers never consume partial state.
// The SDRE controller maps a non-Ok status to its hold-last-gain fallback
// (Rule #13 fail-loud via `AutopilotDiagnostics`).
//
// @req SR-CTL-SDRE-001, SR-CTL-SDRE-004

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/math/dare.hpp"  // DareOptions + DareStatus (reused, Rule #23)

#include <Eigen/Cholesky>
#include <Eigen/Dense>

#include <algorithm>
#include <cmath>

namespace jihad::math {

// ---------------------------------------------------------------------------
// SdDreSolution — fixed-size (P, K) pair returned by `sd_dre_solve`.
//
//   P — N×N positive-semidefinite cost-to-go.
//   K — M×N optimal feedback gain (u = −K·x).
// ---------------------------------------------------------------------------
template <int N, int M>
struct SdDreSolution {
    Eigen::Matrix<Scalar, N, N> P = Eigen::Matrix<Scalar, N, N>::Zero();
    Eigen::Matrix<Scalar, M, N> K = Eigen::Matrix<Scalar, M, N>::Zero();
    int iterations = 0;
    Scalar residual_norm = 0;
    bool converged = false;
};

// ---------------------------------------------------------------------------
// sd_dre_solve — fixed-size SD-DARE fixed-point kernel.
//
// Mirrors the exact recursion of `jihad::math::try_solve_dare`
// (dare_kernel.cpp) — same regulariser, same symmetrisation, same LDLT
// inner solve — so the fixed-size and dynamic-size surfaces converge to
// the same P/K (Rule #23). The ONLY differences:
//   * the seed is caller-supplied (`P_seed`, enabling warm-start), and
//   * the matrix sizes are compile-time (`Eigen::Matrix<Scalar, N, N>`
//     …), avoiding the `Eigen::MatrixXd` heap allocation try_solve_dare
//     performs for its working buffers (Rule #26).
//
// On any failure path `*out` is left UNTOUCHED and a specific DareStatus
// is returned (NullOutput / NonFiniteInputs / RNotPositiveDefinite /
// InnerSystemSingular / InnerSystemNonFinite / ResidualNonFinite /
// KRecoveryFailed / IterationCapExceeded). On success returns
// `DareStatus::Ok` and populates `out->{P, K, iterations, residual_norm,
// converged}`.
//
// `noexcept` — pure fixed-size linear algebra, no allocation, no throw.
// ---------------------------------------------------------------------------
template <int N, int M>
[[nodiscard]] DareStatus sd_dre_solve(
    const Eigen::Matrix<Scalar, N, N>& A,
    const Eigen::Matrix<Scalar, N, M>& B,
    const Eigen::Matrix<Scalar, N, N>& Q,
    const Eigen::Matrix<Scalar, M, M>& R,
    const Eigen::Matrix<Scalar, N, N>& P_seed,
    const DareOptions& opts,
    SdDreSolution<N, M>* out) noexcept {
    if (out == nullptr) {
        return DareStatus::NullOutput;
    }
    if (!A.allFinite() || !B.allFinite() || !Q.allFinite() ||
        !R.allFinite() || !P_seed.allFinite()) {
        return DareStatus::NonFiniteInputs;
    }
    // R ≻ 0 — required for the inner solve to be well-posed. Mirror the
    // dynamic kernel's LDLT positive-definite check (Rule #12).
    {
        Eigen::LDLT<Eigen::Matrix<Scalar, M, M>> r_ldlt(R);
        if (r_ldlt.info() != Eigen::Success || !r_ldlt.isPositive()) {
            return DareStatus::RNotPositiveDefinite;
        }
    }

    auto symmetrise = [](const Eigen::Matrix<Scalar, N, N>& Mx) {
        return (Scalar{0.5} * (Mx + Mx.transpose())).eval();
    };

    Eigen::Matrix<Scalar, N, N> P = symmetrise(P_seed);
    Eigen::Matrix<Scalar, N, N> P_next;
    Eigen::Matrix<Scalar, M, M> inner;
    Eigen::Matrix<Scalar, M, N> BtP;

    const int cap = std::max(1, opts.max_iterations);
    for (int k = 0; k < cap; ++k) {
        BtP.noalias() = B.transpose() * P;
        inner.noalias() = R + BtP * B;

        const Scalar inner_norm = inner.norm();
        if (!std::isfinite(inner_norm)) {
            return DareStatus::InnerSystemNonFinite;
        }
        if (inner_norm > 0) {
            inner.diagonal().array() +=
                opts.regulariser_eps * std::max(Scalar{1}, inner_norm);
        }

        Eigen::LDLT<Eigen::Matrix<Scalar, M, M>> ldlt(inner);
        if (ldlt.info() != Eigen::Success) {
            return DareStatus::InnerSystemSingular;
        }
        const Eigen::Matrix<Scalar, M, N> X = ldlt.solve(BtP * A);

        P_next.noalias() = A.transpose() * P * A -
                           (A.transpose() * P * B) * X + Q;
        P_next = symmetrise(P_next);

        const Scalar residual = (P_next - P).norm();
        P.swap(P_next);

        if (!std::isfinite(residual)) {
            return DareStatus::ResidualNonFinite;
        }

        if (residual <= opts.tolerance || k + 1 == cap) {
            // Recompute K with the current P (converged, or the best
            // estimate at the iteration cap — the caller inspects
            // `converged` to decide whether to trust a capped result).
            BtP.noalias() = B.transpose() * P;
            inner.noalias() = R + BtP * B;
            inner.diagonal().array() +=
                opts.regulariser_eps * std::max(Scalar{1}, inner.norm());
            Eigen::LDLT<Eigen::Matrix<Scalar, M, M>> ldlt2(inner);
            if (ldlt2.info() != Eigen::Success) {
                return DareStatus::KRecoveryFailed;
            }
            out->P = P;
            out->K = ldlt2.solve(BtP * A);
            out->iterations = k + 1;
            out->residual_norm = residual;
            out->converged = residual <= opts.tolerance;
            return out->converged ? DareStatus::Ok
                                  : DareStatus::IterationCapExceeded;
        }
    }

    // Unreachable — the `k + 1 == cap` branch above always returns on the
    // final iteration. Kept for the compiler's control-flow analysis
    // (Rule #27 defensive branching).
    return DareStatus::IterationCapExceeded;
}

// ---------------------------------------------------------------------------
// kleinman_refine — bounded warm-start refinement (Kleinman 1968).
//
// Readability alias for `sd_dre_solve` seeded with the PREVIOUS tick's P
// and a SMALL iteration cap. Because the SDC operating point x moves
// slowly between control ticks, `P_prev` is close to the new fixed point,
// so the recursion converges in 1–3 steps — the bound the SDRE
// controller relies on to keep the online-solve WCET finite (Rule #26).
//
// `max_iter` is the hard cap (e.g. `SdreControllerParams::
// kleinman_max_iterations = 5`). A return of `DareStatus::
// IterationCapExceeded` means the warm-start did NOT converge within the
// cap — the controller then either holds its last valid gain or falls
// back (Rule #13), rather than spinning the iteration unbounded.
// ---------------------------------------------------------------------------
template <int N, int M>
[[nodiscard]] DareStatus kleinman_refine(
    const Eigen::Matrix<Scalar, N, N>& A,
    const Eigen::Matrix<Scalar, N, M>& B,
    const Eigen::Matrix<Scalar, N, N>& Q,
    const Eigen::Matrix<Scalar, M, M>& R,
    const Eigen::Matrix<Scalar, N, N>& P_prev,
    int max_iter,
    Scalar tolerance,
    Scalar regulariser_eps,
    SdDreSolution<N, M>* out) noexcept {
    DareOptions opts;
    opts.max_iterations = std::max(1, max_iter);
    opts.tolerance = tolerance;
    opts.regulariser_eps = regulariser_eps;
    return sd_dre_solve<N, M>(A, B, Q, R, P_prev, opts, out);
}

}  // namespace jihad::math
