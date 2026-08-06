// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/design/covariance_homing.hpp — Zarchan Ch.5 covariance analysis of the
// single-lag homing loop (statistical performance projection in ONE run).
//
// What it computes
// ----------------
// Propagates the state-covariance matrix X(t) of the linear single-lag homing
// loop driven by a random target maneuver, by direct integration of the
// nonlinear matrix differential equation (Zarchan, "Tactical and Strategic
// Missile Guidance", Ch.5, Eq. for Ẋ):
//
//     Ẋ(t) = F(t)·X(t) + [F(t)·X(t)]ᵀ + Q(t)
//
// and reports, in a SINGLE run (the power of covariance analysis vs. the
// per-flight-time adjoint):
//
//   * σ_miss = √X(1,1) at t_F  — std-dev of the miss distance.
//   * σ_nL(t)            — std-dev of the COMMANDED missile acceleration over
//                          the whole flight, via σ²_nL = A(t)·X·A(t)ᵀ.
//   * the acceleration-saturation probability P(|n_L| > n_available) under the
//     Gaussian assumption (Ch.5 "5× target / 32% saturation" insight).
//
// State vector (Ch.5)
// -------------------
//   x = [ y,  ẏ,  ÿ_T,  D ]ᵀ
//     y   — relative separation (the miss coordinate)
//     ẏ   — relative velocity
//     ÿ_T — target acceleration (driven by white noise → the maneuver shaping
//           filter; spectral density Φ_S = n_T² / t_F on Q(3,3))
//     D   — single-lag guidance / flight-control state
//
// F(t) is time-varying through t_go = t_F − t (with a floor against the t_go→0
// singularity, mirroring Ch.5 Listing 5.2's TGO = TF − T + 1e-5). RK4 is used
// because Ch.5 §"Numerical Considerations" requires a higher-order integrator
// for the covariance ODE (RK2 degrades the σ accuracy).
//
// Approximation (Rule #34): this is the LINEAR single-lag homing model — a
// design-time statistical tool, registered in APPROXIMATION_REGISTRY.yaml
// (covariance_homing). The full 6-DOF Monte-Carlo run is the truth source.
//
// References
// ----------
//   * Zarchan, P. (2012). "Tactical and Strategic Missile Guidance", 6th ed.,
//     AIAA, Ch.5 (Covariance Analysis and the Homing Loop) — Listing 5.2
//     (σ_miss = 13.3 ft for a 3-g uniform target maneuver, N'=3, τ=1 s,
//     V_c=4000 ft/s, t_F=10 s) + Fig. 5.6/5.8 (σ_nL ≈ 12/9/6.1 g at
//     t_go = 0.5/1/2 s, growing to ~15 g = 5× the 3-g target).
//   * Gelb, A. (1974). "Applied Optimal Estimation", MIT Press — the
//     covariance propagation Ẋ = FX + (FX)ᵀ + Q.
//
// Scope: pure C++17 + Eigen; host-only design tool; CATEGORY: design_only.
//
// @req SR-DSN-COV-001, SR-DSN-COV-002, SR-DSN-COV-003

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>
#include <vector>

namespace jihad::design {

class CovarianceHomingError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// Single-lag homing-loop parameters (Ch.5 Listing 5.2 defaults reproduce the
// 13.3-ft baseline). Units are caller-chosen but MUST be self-consistent
// (Zarchan uses feet: V_c in ft/s, n_T in ft/s², g0 = 32.2 ft/s²).
// ---------------------------------------------------------------------------
struct HomingLoopParams {
    Scalar nav_ratio = 3.0;             // N' (effective navigation ratio)
    Scalar tau_s = 1.0;                 // guidance + flight-control lag (s)
    Scalar closing_velocity = 4000.0;   // V_c (ft/s in the baseline)
    Scalar flight_time_s = 10.0;        // t_F
    Scalar target_accel = 96.6;         // n_T maneuver magnitude (ft/s² = 3 g)
    Scalar g0 = 32.2;                   // gravity in the chosen units (ft/s²)
    Scalar dt_s = 0.01;                 // RK4 step (Ch.5 H = 0.01)
    Scalar tgo_floor_s = 1.0e-5;        // t_go→0 singularity guard (Ch.5 1e-5)
    // The PN command gain N'/(τ·t_go) is singular as t_go→0, so σ_nL spikes
    // non-physically in the last fraction of a second (the real missile has
    // already saturated / the linear model has broken down). peak_sigma_nl is
    // therefore evaluated only over t_go ≥ this floor — the region where the
    // Ch.5 "~5× target" trend is physically meaningful (Ch.5 quotes 12/9/6.1 g
    // at t_go = 0.5/1/2 s, never at t_go→0).
    Scalar peak_eval_tgo_floor_s = 0.2;
};

// ---------------------------------------------------------------------------
// Result — σ profiles over the whole flight + the scalar miss σ at intercept.
// ---------------------------------------------------------------------------
struct CovarianceHomingResult {
    Scalar sigma_miss = 0.0;            // √X(1,1) at t_F (miss-distance σ)
    std::vector<Scalar> time_s;         // sample times
    std::vector<Scalar> sigma_y;        // √X(1,1)(t) — relative-position σ
    std::vector<Scalar> sigma_nl;       // √(A·X·Aᵀ)(t) — commanded-accel σ (accel units)
    Scalar peak_sigma_nl = 0.0;         // max σ_nL over the flight (accel units)
    Scalar peak_sigma_nl_g = 0.0;       // peak σ_nL / g0 (in g)
};

// ---------------------------------------------------------------------------
// analyze_covariance_homing — integrate Ẋ = FX + (FX)ᵀ + Q with RK4 and
// extract σ_miss, σ_y(t), σ_nL(t). Throws CovarianceHomingError on non-finite
// or non-positive params (τ, V_c, t_F, dt, g0 must be > 0).
// ---------------------------------------------------------------------------
[[nodiscard]] CovarianceHomingResult analyze_covariance_homing(const HomingLoopParams& p);

// ---------------------------------------------------------------------------
// prob_acceleration_saturation — P(|n_L| > n_available) under N(0, σ_nL²):
//
//     P = erfc( (n_available / σ_nL) / √2 )
//
// (= 2·(1 − Φ(n_available/σ_nL))). At n_available = σ_nL (1-σ) → ≈ 0.317
// (Ch.5 "32 % probability of acceleration saturation"). σ_nL and n_available
// MUST be in the same units. Returns 0 for a non-positive σ_nL (no demand) and
// 1 for a non-positive capability (always saturates). NaN-safe.
// ---------------------------------------------------------------------------
Scalar prob_acceleration_saturation(Scalar sigma_nl, Scalar n_available);

}  // namespace jihad::design
