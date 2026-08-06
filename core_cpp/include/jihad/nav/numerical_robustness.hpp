/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/nav/numerical_robustness.hpp — DAL ≥ B adversarial-input helpers.
//
// Founded by Rule #12 (AGENTS.md §1) on 2026-05-19 after the NaN-poisoning
// audit of EKF15 / EKF22 / UKF15 / CKF15. The four filters all shared a
// common `apply_update` template that:
//
//   1. Built `R` directly from `sigma * sigma` with no floor.
//   2. Computed `S.inverse()` with no PSD / success check.
//   3. Compared `chi² > threshold` AFTER the inverse, so a NaN chi² (from a
//      singular `S`) silently passed the gate (`NaN > 25 == false`) and
//      poisoned the state.
//
// This header centralises the building blocks for the fix:
//
//   * `r_floor`   — clamp `σ²` to `max(σ², ε²)` where ε = 1e-12 (default).
//   * `is_valid_sigma`  — finite, non-negative scalar predicate.
//   * `is_valid_meas3`  — finite-vector predicate for 3-DOF measurements.
//
// IEEE 754 audit (Rule #12):
//   * All scalar comparisons handle NaN: rejection on NaN, not acceptance.
//   * All sigma inputs floored to max(σ², 1e-12) before reaching the noise
//     covariance.
//   * Callers that build `R` from external sigmas SHALL route every value
//     through `r_floor()`.
//
// Pattern reference (CORRECT): see `apply_update` in EKF15 after
// J-R7.6.1 — uses `ldlt()` + `info()` + `isPositive()` checks BEFORE the
// chi² gate, plus Joseph-form covariance update.

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Core>
#include <Eigen/Cholesky>
#include <Eigen/Eigenvalues>
#include <Eigen/LU>  // .inverse() — explicit, not via common/types.hpp (Rule #15)
#include <algorithm>
#include <cmath>

namespace jihad::nav {

// Minimum allowed measurement-noise variance (m², (m/s)², nT², etc.). Floor
// applied via `r_floor` before any matrix inverse / decomposition. The choice
// 1e-12 is small enough never to affect well-posed updates, large enough to
// keep `S = HPH' + R` strictly positive definite when `P` shrinks toward zero
// during long IMU-only propagation.
constexpr Scalar kRFloor = static_cast<Scalar>(1e-12);

// Floor `σ²` so that the resulting variance is never below `kRFloor`. Also
// returns the floor when `sigma` is non-finite (NaN / Inf) so a malformed
// sensor packet cannot poison `R`.
//
// Rationale (Rule #12):
//   `R.diagonal() = σ * σ` with σ = 0 yields a singular S, then S.inverse()
//   produces NaN, which slips through `chi² > threshold` because every
//   IEEE-754 comparison with NaN is false. Flooring upstream keeps S strictly
//   positive definite for the LDLT decomposition that replaces inverse().
inline Scalar r_floor(Scalar sigma) noexcept {
    if (!std::isfinite(sigma)) return kRFloor;
    const Scalar var = sigma * sigma;
    return std::max(var, kRFloor);
}

// `true` when `sigma` is finite and strictly positive. Use at update entry
// to reject obviously-malformed sensor packets early (before R is even
// built). σ=0 means "perfect measurement, zero uncertainty" which is
// physically meaningless and produces a singular R (Rule #12 R-floor
// catches σ=NaN/Inf/<0 but σ=0 must also be rejected per Phase 1 J-R7.18.1
// audit — the test fixture in `test_nav_adversarial.cpp::RejectsZeroSigma`
// encodes this contract).
inline bool is_valid_sigma(Scalar sigma) noexcept {
    return std::isfinite(sigma) && sigma > static_cast<Scalar>(0.0);
}

// `true` when every component of `v` is finite. Cheap and branchless via
// Eigen's allFinite().
inline bool is_valid_meas3(const Vector3& v) noexcept {
    return v.allFinite();
}

// ---------------------------------------------------------------------------
// Covariance PSD repair (Rule #12 / Rule #13) — used by the sigma-point
// (UKF15) and cubature-point (CKF15) predict steps.
// ---------------------------------------------------------------------------
//
// Both filters form the matrix square root of the state covariance every
// predict (Cholesky of (n+λ)·P for UKF, of P for CKF). If P has drifted
// indefinite — a tiny negative eigenvalue from round-off over a long
// IMU-only coast, or a poisoned update — the Cholesky fails. The historical
// fallback returned a ZERO sigma/cubature set, which silently collapsed the
// predicted covariance to the process-noise term Q alone, with no counter and
// no flag — a Rule #12 (PSD) violation + a Rule #13 (silent-failure) one. The
// next update then ran against a meaningless covariance.
//
// `repair_covariance_psd` removes that silent path. The caller takes its
// direct Cholesky first (so the steady-state healthy path is byte-for-byte
// unchanged — no parity/determinism impact, Rule #20 / R2) and only invokes
// this helper WHEN that Cholesky fails. The helper then:
//   1. resets P to a known-good prior if any entry is non-finite (NaN/Inf),
//   2. otherwise projects P onto the nearest PSD matrix by flooring its
//      eigenvalues to `kCovEigenFloor` (Higham, "Computing a nearest
//      symmetric positive semidefinite matrix", 1988) — which PRESERVES the
//      healthy eigenvalues and only lifts the bad ones, so real covariance
//      information survives.
//
// On return P is guaranteed symmetric, finite, and positive-definite, so the
// caller's re-attempted Cholesky cannot fail. The caller inspects the returned
// status and increments the matching diagnostic counter so the repair is
// observable (fail-loud) instead of a silent covariance collapse.
//
// Real-time (Rule #26): all matrices are fixed-size N×N (no heap). The
// eigen-decomposition runs only on the rare repair path; the steady-state
// path never enters this function.

// CLOSED-ENUM (Rule #24): adding CovRepairStatus requires:
//   - numerical_robustness.cpp/.hpp + every EKF/UKF/CKF/IMM/MHE caller
//     that maps the status into telemetry (grep "CovRepairStatus::")
//   - DAL B reviewer pass (covariance repair is a flight-critical diagnostic)
// Rationale: 2 outcomes cover the only repair branches the algorithm can
// take — eigenvalue floor (recoverable) vs full reset (catastrophic). A
// third value would require a new physical repair strategy, not a refactor.
enum class CovRepairStatus : int {
    kRepaired = 1,   // P had a non-positive eigenvalue; floored to PSD.
    kReset    = 2,   // P was non-finite (or un-decomposable); reset to prior.
};

// Minimum covariance eigenvalue after a PSD repair. Small enough never to
// perturb a healthy filter, large enough to keep the Cholesky strictly
// positive-definite (mirrors the kRFloor philosophy on the R side).
constexpr Scalar kCovEigenFloor = static_cast<Scalar>(1e-12);

// In-place covariance PSD repair. Call ONLY after a direct Cholesky of P has
// already failed. Guarantees on return: P is symmetric, finite, and strictly
// positive-definite (smallest eigenvalue ≥ kCovEigenFloor), so the caller's
// retried Cholesky succeeds. Never silently collapses the covariance.
template <int N>
[[nodiscard]] CovRepairStatus repair_covariance_psd(
    Eigen::Matrix<Scalar, N, N>& P,
    const Eigen::Matrix<Scalar, N, N>& fallback_prior) noexcept {
    using Mat = Eigen::Matrix<Scalar, N, N>;

    // (1) Non-finite → reset to a known-good prior (NaN/Inf cannot be repaired).
    if (!P.allFinite()) {
        P = fallback_prior;
        return CovRepairStatus::kReset;
    }

    // (2) Symmetrise — the eigen-solver assumes a symmetric input.
    P = static_cast<Scalar>(0.5) * (P + P.transpose().eval());

    // (3) Nearest-PSD projection by eigenvalue flooring (Higham 1988).
    Eigen::SelfAdjointEigenSolver<Mat> es(P);
    if (es.info() != Eigen::Success) {
        // Decomposition itself failed to converge — last-resort reset.
        P = fallback_prior;
        return CovRepairStatus::kReset;
    }

    Eigen::Matrix<Scalar, N, 1> evals = es.eigenvalues();
    for (int i = 0; i < N; ++i) {
        // NaN-safe floor: `!(x >= floor)` is true for NaN as well.
        if (!(evals(i) >= kCovEigenFloor)) {
            evals(i) = kCovEigenFloor;
        }
    }
    const Mat& V = es.eigenvectors();
    P = V * evals.asDiagonal() * V.transpose();
    P = static_cast<Scalar>(0.5) * (P + P.transpose().eval());
    return CovRepairStatus::kRepaired;
}

}  // namespace jihad::nav
