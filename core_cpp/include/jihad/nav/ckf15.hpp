// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-CKF-001 @req SR-NAV-CKF-002
// CATEGORY: flight_optional

// jihad/nav/ckf15.hpp — 15-state Error-State Cubature Kalman Filter (INS+GPS+Baro).
//
// Architecture: error-state CKF following Arasaratnam & Haykin (2009),
// "Cubature Kalman Filters", IEEE Trans. Automatic Control, Vol. 54,
// No. 6. Same 15-element error-state vector as EKF15 / UKF15:
//
//   error state (15-dim): δp(3), δv(3), δθ(3), δb_g(3), δb_a(3)
//   nominal state:        pos, vel, quat (body→NED), gyro_bias, accel_bias
//
// Why CKF over UKF:
//   * No tuning parameters (UKF's α, β, κ are absent — eliminates the
//     numerical-stability sensitivity that motivated R3.5.1's α=0.1
//     deviation from the textbook α=1e-3 on n=15).
//   * Fixed weight 1/(2n) for every cubature point — guaranteed positive,
//     so the predicted covariance is always at least PSD without the
//     β-correction term that UKF needs.
//   * Strictly 3rd-order accurate for any nonlinear function — matches
//     UKF's 2nd-order on Gaussian moments + an extra exact moment.
//
// Cubature-point selection (spherical-radial 3rd-order rule):
//   * n = 15 → 2n = 30 cubature points (no central point, unlike UKF).
//   * χᵢ      = +√n · eᵢ      for i = 1..n
//   * χᵢ₊ₙ   = -√n · eᵢ      for i = 1..n
//   * Weights: Wᵢ = 1/(2n) for every point.
//
// Predict:
//   * Cholesky of P at current step → L such that L·Lᵀ = P.
//   * Generate 30 cubature points: χᵢ = ±√n · L[:,j].
//   * Inject each error into the nominal state, strapdown integrate over
//     dt, recover the post-predict error relative to the integrated
//     nominal mean.
//   * Recompose mean (≈ 0 by construction) and covariance from the
//     equally-weighted scatter.
//
// Update (linear measurements — GPS pos/vel, baro altitude):
//   * Same closed-form Kalman update as EKF15 / UKF15. Linear h(x) makes
//     the cubature transform redundant, so we degrade to KF on the
//     measurement step (the well-known "linear-measurement CKF" trick).
//
// Real-time properties:
//   * 30 × 15 cubature matrix, fixed-size Eigen — no heap.
//   * Cholesky of 15×15 P per predict — O(n³) = 3375 flops (~3-5 µs on
//     Cortex-M7 @ 480 MHz with FPU).
//   * Mirrors UKF15 binary footprint within ~6 % — same dependencies.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"

namespace jihad::nav {

// Cubature-point count: 2n for n-dim state (no central point).
constexpr int kCkf15CubaturePointsCount = 2 * kEkf15Dim;

using Covariance15Ckf = Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim>;
using StateVec15Ckf   = Eigen::Matrix<Scalar, kEkf15Dim, 1>;
using CubatureMatrix15 = Eigen::Matrix<Scalar, kEkf15Dim, kCkf15CubaturePointsCount>;

// Configuration — identical structure to Ekf15Config / Ukf15Config but
// without the UKF tuning parameters (no α, β, κ in CKF).
struct Ckf15Config {
    ProcessNoise process_noise;
    Vector3 gravity_ned = Vector3(0.0, 0.0, 9.80665);
    bool   compensate_earth_rate = false;
    Scalar latitude_for_earth_rate = 0.0;
    Scalar innovation_gate_chi2 = 25.0;
    bool   gate_innovations = true;
};

// ---------------------------------------------------------------------------
// Ckf15 — main class.
// ---------------------------------------------------------------------------
class Ckf15 {
public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    explicit Ckf15(Ckf15Config cfg = {});

    void initialize(const NavStateInternal& nominal,
                    const Covariance15Ckf& P0);

    // Reuse EKF15's default initial covariance — same state layout, same
    // physically-meaningful priors.
    static Covariance15Ckf default_initial_covariance();

    // ---- Predict (call once per IMU sample) -----------------------------
    void predict(const ImuSample& imu);

    // ---- Updates --------------------------------------------------------
    MeasurementUpdateOutcome update_gps(const GpsMeas& meas);
    MeasurementUpdateOutcome update_baro(const BaroMeas& meas);

    // ---- Accessors ------------------------------------------------------
    const NavStateInternal& state() const noexcept { return nominal_; }
    const Covariance15Ckf& covariance() const noexcept { return P_; }
    Covariance15Ckf& mutable_covariance() noexcept { return P_; }
    Scalar time() const noexcept { return nominal_.t; }
    const EkfDiagnostics& diagnostics() const noexcept { return diag_; }
    const Ckf15Config& config() const noexcept { return cfg_; }

    void reset();

    // Cubature-point weight (uniform across all 2n points).
    static constexpr Scalar weight() noexcept {
        return 1.0 / (2.0 * static_cast<Scalar>(kEkf15Dim));
    }

protected:
    NavStateInternal nominal_{};
    Covariance15Ckf  P_{Covariance15Ckf::Zero()};
    Ckf15Config      cfg_{};
    EkfDiagnostics   diag_{};

    // Generate 2n cubature points from current P (zero-mean error Gaussian).
    //   χⁱ      = +√n·L·eᵢ       i=1..n
    //   χⁱ⁺ⁿ  = -√n·L·eᵢ       i=1..n
    // where L is Cholesky factor of P (P = L·Lᵀ).
    // Non-const: repairs P_ in place to the nearest PSD matrix (and bumps the
    // diagnostics counters) if it has drifted indefinite/non-finite, so the
    // Cholesky never silently collapses the cubature set (Rule #12 / Rule #13).
    CubatureMatrix15 generate_cubature_points();

    // Apply error-state correction to nominal (same as EKF15 / UKF15).
    void inject_correction(const StateVec15Ckf& dx);
};

}  // namespace jihad::nav
