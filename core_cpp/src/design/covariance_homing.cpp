// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-DSN-COV-001 @req SR-DSN-COV-002 @req SR-DSN-COV-003
//
// jihad/design/covariance_homing.cpp — Zarchan Ch.5 covariance analysis of the
// single-lag homing loop. See covariance_homing.hpp for the model + the
// Rule #34 linear-homing approximation rationale. Host-only design tool:
// throws std::runtime_error (CovarianceHomingError), never JIHAD_THROW_OR_TRAP.

#include "jihad/design/covariance_homing.hpp"

#include <Eigen/Core>
#include <cmath>

namespace jihad::design {

namespace {

using Mat4 = Eigen::Matrix<Scalar, 4, 4>;
using Row4 = Eigen::Matrix<Scalar, 1, 4>;

// System dynamics matrix F(t) — Ch.5 Listing 5.2. t_go = t_F − t (floored).
Mat4 system_matrix(const HomingLoopParams& p, Scalar t) {
    const Scalar tgo = (p.flight_time_s - t) + p.tgo_floor_s;
    Mat4 F = Mat4::Zero();
    F(0, 1) = 1.0;                                            // ẏ
    F(1, 0) = -p.nav_ratio / (p.tau_s * tgo);                // N'/(τ·t_go)
    F(1, 2) = 1.0;
    F(1, 3) = p.nav_ratio * p.closing_velocity / p.tau_s;    // N'·V_c/τ
    F(3, 0) = 1.0 / (p.tau_s * p.closing_velocity * tgo);
    F(3, 3) = -1.0 / p.tau_s;
    return F;
}

// Commanded-acceleration output row A(t): n_L = A·x (Ch.5 Listing 5.2).
Row4 accel_row(const HomingLoopParams& p, Scalar t) {
    const Scalar tgo = (p.flight_time_s - t) + p.tgo_floor_s;
    Row4 A = Row4::Zero();
    A(0, 0) = p.nav_ratio / (p.tau_s * tgo);                 // N'/(τ·t_go)
    A(0, 3) = -p.nav_ratio * p.closing_velocity / p.tau_s;   // −N'·V_c/τ
    return A;
}

}  // namespace

CovarianceHomingResult analyze_covariance_homing(const HomingLoopParams& p) {
    if (!(p.tau_s > 0.0) || !(p.closing_velocity > 0.0) ||
        !(p.flight_time_s > 0.0) || !(p.dt_s > 0.0) || !(p.g0 > 0.0) ||
        !(p.tgo_floor_s > 0.0) || !std::isfinite(p.nav_ratio) ||
        !std::isfinite(p.target_accel)) {
        throw CovarianceHomingError(
            "analyze_covariance_homing: params must be finite and positive");
    }

    // Process-noise spectral density: the uniform target maneuver of magnitude
    // n_T over t_F as white noise through the integrator on ÿ_T (Ch.5
    // Φ_S = n_T²/t_F on Q(3,3), 0-indexed [2][2]).
    Mat4 Q = Mat4::Zero();
    Q(2, 2) = p.target_accel * p.target_accel / p.flight_time_s;

    // Covariance derivative Ẋ = F·X + (F·X)ᵀ + Q at time t.
    const auto deriv = [&](const Mat4& X, Scalar t) -> Mat4 {
        const Mat4 FX = system_matrix(p, t) * X;
        return FX + FX.transpose() + Q;
    };

    CovarianceHomingResult r;
    Mat4 X = Mat4::Zero();  // X(0) = 0 (Ch.5 — the only error source is the maneuver)
    Scalar t = 0.0;
    const Scalar dt = p.dt_s;
    const Scalar t_end = p.flight_time_s - 1.0e-4;  // Ch.5 stops at TF−1e-4

    const auto record = [&]() {
        const Scalar var_y = X(0, 0);
        const Row4 A = accel_row(p, t);
        const Scalar var_nl = (A * X * A.transpose())(0, 0);
        const Scalar s_y = var_y > 0.0 ? std::sqrt(var_y) : 0.0;
        const Scalar s_nl = var_nl > 0.0 ? std::sqrt(var_nl) : 0.0;
        r.time_s.push_back(t);
        r.sigma_y.push_back(s_y);
        r.sigma_nl.push_back(s_nl);
        // Peak excludes the t_go→0 PN singularity (non-physical spike).
        const Scalar tgo = (p.flight_time_s - t) + p.tgo_floor_s;
        if (tgo >= p.peak_eval_tgo_floor_s && std::isfinite(s_nl) &&
            s_nl > r.peak_sigma_nl) {
            r.peak_sigma_nl = s_nl;
        }
    };
    record();

    // RK4 on the matrix ODE (Ch.5 §Numerical Considerations: RK4 required).
    while (t < t_end) {
        const Mat4 k1 = deriv(X, t);
        const Mat4 k2 = deriv(X + 0.5 * dt * k1, t + 0.5 * dt);
        const Mat4 k3 = deriv(X + 0.5 * dt * k2, t + 0.5 * dt);
        const Mat4 k4 = deriv(X + dt * k3, t + dt);
        X += (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4);
        // Keep X symmetric against round-off drift (Rule #12 hygiene).
        X = 0.5 * (X + X.transpose().eval());
        t += dt;
        record();
    }

    const Scalar var_miss = X(0, 0);
    r.sigma_miss = var_miss > 0.0 ? std::sqrt(var_miss) : 0.0;
    r.peak_sigma_nl_g = r.peak_sigma_nl / p.g0;
    return r;
}

Scalar prob_acceleration_saturation(Scalar sigma_nl, Scalar n_available) {
    // No commanded-accel spread → no saturation risk.
    if (!std::isfinite(sigma_nl) || sigma_nl <= 0.0) return 0.0;
    // Non-positive / non-finite capability → always saturates.
    if (!std::isfinite(n_available) || n_available <= 0.0) return 1.0;
    const Scalar ratio = n_available / sigma_nl;
    // P(|n_L| > n_available) = erfc( ratio / √2 ).
    return std::erfc(ratio / std::sqrt(static_cast<Scalar>(2.0)));
}

}  // namespace jihad::design
