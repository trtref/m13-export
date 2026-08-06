// SPDX-License-Identifier: Apache-2.0
// @req SR-NAV-UKF-001 @req SR-NAV-UKF-002 @req SR-PER-005 @req SR-FDI-002
// CATEGORY: flight_optional

// jihad/nav/ukf15.hpp — 15-state Error-State Unscented Kalman Filter (INS+GPS+Baro).
//
// Architecture: USQUE-style error-state UKF per Crassidis & Markley (2003),
// "Unscented Filtering for Spacecraft Attitude Estimation", J. Guidance,
// Vol. 26, No. 4. Same error-state vector and nominal-state representation
// as EKF15 (see ekf15.hpp + ekf_state.hpp):
//
//   error state (15-dim): δp(3), δv(3), δθ(3), δb_g(3), δb_a(3)
//   nominal state:        pos, vel, quat (body→NED), gyro_bias, accel_bias
//
// Why error-state UKF (not full-state):
//   * Quaternion unit-norm constraint is automatically preserved by injecting
//     the small-angle correction δθ via q_new = q ⊗ exp(0.5·δθ).
//   * Numerical stability matches EKF15 — same scaling on all blocks.
//   * Sigma points are zero-mean Gaussian in error space, so no quaternion
//     averaging needed for the *predicted* mean (always zero by construction).
//
// Sigma-point selection (Wan & van der Merwe scaled UKF):
//   * n = 15 → 2n+1 = 31 sigma points
//   * λ = α²·(n+κ) - n   with α=0.001, κ=0  (nominally tight spread)
//   * weights:
//       Wₘ⁰ = λ/(n+λ),    Wᶜ⁰ = λ/(n+λ) + (1 - α² + β),    β=2 (Gaussian prior)
//       Wₘⁱ = Wᶜⁱ = 1/(2(n+λ))   for i=1..2n
//
// Predict:
//   * Generate 31 sigma points from current covariance via Cholesky.
//   * For each sigma:
//       - Reconstruct full state by injecting δθ into nominal quaternion.
//       - Strapdown integrate over dt with bias-corrected IMU.
//       - Recover error δθ relative to predicted nominal mean.
//   * Recompose mean (always δ=0) and covariance from weighted sigma scatter.
//
// Update (linear measurements — GPS pos/vel, baro altitude):
//   * Same closed-form Kalman update as EKF15 — no need to propagate sigmas
//     through the linear measurement function.
//   * This is the "linear-measurement UKF" optimization: when h(x) is linear
//     the UKF reduces to KF on the measurement step (Julier & Uhlmann 1997).
//
// Real-time properties:
//   * 31 × 15 sigma matrix, 31 × 15 propagated matrix — fixed-size Eigen.
//   * Cholesky of 15×15 P per predict — O(n³)=3375 flops, well under 100µs.
//   * No heap allocation in steady-state operation.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/nav/ekf_state.hpp"

namespace jihad::nav {

// Sigma-point count: 2n+1 for n-dim state.
constexpr int kUkf15SigmaCount = 2 * kEkf15Dim + 1;

using Covariance15Ukf = Eigen::Matrix<Scalar, kEkf15Dim, kEkf15Dim>;
using StateVec15Ukf   = Eigen::Matrix<Scalar, kEkf15Dim, 1>;
using SigmaMatrix15   = Eigen::Matrix<Scalar, kEkf15Dim, kUkf15SigmaCount>;

// Configuration — identical to Ekf15Config plus UKF tuning parameters.
struct Ukf15Config {
    ProcessNoise process_noise;
    Vector3 gravity_ned = Vector3(0.0, 0.0, 9.80665);
    bool   compensate_earth_rate = false;
    Scalar latitude_for_earth_rate = 0.0;
    Scalar innovation_gate_chi2 = 25.0;
    bool   gate_innovations = true;

    // UKF scaling (Wan-van der Merwe, sometimes called "scaled UKF").
    //   alpha — sigma-point spread. For n=15 we use 0.1 as default; α=1e-3
    //           (common in low-dim problems) makes (n+λ) ≈ 1.5e-5 which
    //           places the sigma-point scatter inside float64 round-off for
    //           this dimensionality — causing numerical drift on stationary
    //           test cases. α=0.1 keeps (n+λ) ≈ 0.15 which is numerically
    //           well-conditioned while still preserving the Gaussian prior.
    //   beta  — prior distribution. β=2 is optimal for Gaussian.
    //   kappa — secondary scaling. κ=0 is standard; κ=3-n minimizes 4th-moment
    //           error for higher-order Taylor capture.
    Scalar alpha = 1e-1;
    Scalar beta  = 2.0;
    Scalar kappa = 0.0;
};

// ---------------------------------------------------------------------------
// Ukf15 — main class.
// ---------------------------------------------------------------------------
class Ukf15 {
public:
    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
    explicit Ukf15(Ukf15Config cfg = {});

    void initialize(const NavStateInternal& nominal,
                    const Covariance15Ukf& P0);

    // Reuse EKF15's default initial covariance — same state layout, same
    // physically-meaningful priors.
    static Covariance15Ukf default_initial_covariance();

    // ---- Predict (call once per IMU sample) -----------------------------
    void predict(const ImuSample& imu);

    // ---- Updates --------------------------------------------------------
    MeasurementUpdateOutcome update_gps(const GpsMeas& meas);
    MeasurementUpdateOutcome update_baro(const BaroMeas& meas);

    // ---- Accessors ------------------------------------------------------
    const NavStateInternal& state() const noexcept { return nominal_; }
    const Covariance15Ukf& covariance() const noexcept { return P_; }
    Covariance15Ukf& mutable_covariance() noexcept { return P_; }
    Scalar time() const noexcept { return nominal_.t; }
    const EkfDiagnostics& diagnostics() const noexcept { return diag_; }
    const Ukf15Config& config() const noexcept { return cfg_; }

    void reset();

    // Effective UKF weights — exposed for diagnostics & parity tests.
    Scalar weight_m0() const noexcept;   // mean weight, sigma 0
    Scalar weight_c0() const noexcept;   // cov  weight, sigma 0
    Scalar weight_i()  const noexcept;   // weight for sigmas 1..2n (mean = cov)

protected:
    NavStateInternal nominal_{};
    Covariance15Ukf  P_{Covariance15Ukf::Zero()};
    Ukf15Config      cfg_{};
    EkfDiagnostics   diag_{};

    // Cached weights — recomputed if alpha/beta/kappa change via reset().
    Scalar lambda_ = 0.0;
    Scalar wm0_ = 0.0;
    Scalar wc0_ = 0.0;
    Scalar wi_  = 0.0;

    // Internal helpers.
    void compute_weights();

    // Generate 2n+1 sigma points from current P (zero-mean error Gaussian).
    //   χ⁰ = 0
    //   χⁱ = +√((n+λ)·P)·eᵢ      i=1..n
    //   χⁱ = -√((n+λ)·P)·eᵢ₋ₙ    i=n+1..2n
    // Non-const: repairs P_ in place to the nearest PSD matrix (and bumps the
    // diagnostics counters) if it has drifted indefinite/non-finite, so the
    // Cholesky never silently collapses the sigma set (Rule #12 / Rule #13).
    SigmaMatrix15 generate_sigma_points();

    // Apply error-state correction to nominal (same as EKF15).
    void inject_correction(const StateVec15Ukf& dx);
};

}  // namespace jihad::nav
