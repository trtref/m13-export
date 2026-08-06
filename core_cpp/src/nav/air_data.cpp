// SPDX-License-Identifier: Apache-2.0
// jihad/nav/air_data.cpp — Air Data Computer implementation.
//
// CATEGORY: flight_essential
// Rule #6 (AGENTS.md §1): Pitot / Mach / dynamic-pressure derivations are
// consumed by every guidance + autopilot loop — ships on every flight
// binary regardless of the selected controller / estimator.

#include "jihad/nav/air_data.hpp"

#include <cmath>

namespace jihad::nav {

namespace {

// Subsonic Bernoulli (compressible, isentropic):
//   q = p_s · ((1 + 0.5·γ·M²)^(γ/(γ-1)) - 1)
// Returns q for given M, p_s, γ.
inline Scalar subsonic_q(Scalar mach, Scalar p_s, Scalar gamma) {
    const Scalar exponent = gamma / (gamma - 1.0);
    return p_s * (std::pow(1.0 + 0.5 * (gamma - 1.0) * mach * mach, exponent) - 1.0);
}

// Supersonic Rayleigh-pitot (normal shock then isentropic stagnation):
//   p_t / p_s = ((γ+1)·M²/2)^(γ/(γ-1))
//             · ((γ+1) / (2γ·M² - (γ-1)))^(1/(γ-1))
// returned as q = p_t - p_s (since p_t = q + p_s).
inline Scalar supersonic_q(Scalar mach, Scalar p_s, Scalar gamma) {
    const Scalar e1 = gamma / (gamma - 1.0);
    const Scalar e2 = 1.0 / (gamma - 1.0);
    const Scalar M2 = mach * mach;
    const Scalar t1 = std::pow((gamma + 1.0) * M2 / 2.0, e1);
    const Scalar t2 = std::pow((gamma + 1.0) / (2.0 * gamma * M2 - (gamma - 1.0)), e2);
    const Scalar p_ratio = t1 * t2;
    return p_s * (p_ratio - 1.0);
}

}  // namespace

Scalar pressure_altitude(Scalar p_static_pa, const AirDataConfig& cfg) {
    if (p_static_pa <= 0.0) return 0.0;

    // ISA tropospheric inverse:
    //   p/p0 = (1 - L·h/T0)^(g/(R·L))
    //   h = (T0/L) · (1 - (p/p0)^(R·L/g))
    const Scalar exponent = cfg.R_specific * cfg.L / cfg.g;
    const Scalar p_ratio  = p_static_pa / cfg.p0;
    return (cfg.T0 / cfg.L) * (1.0 - std::pow(p_ratio, exponent));
}

Scalar speed_of_sound(Scalar T_K, const AirDataConfig& cfg) {
    return (T_K > 0.0) ? std::sqrt(cfg.gamma * cfg.R_specific * T_K) : 0.0;
}

Scalar mach_from_pitot(Scalar q_pa, Scalar p_static_pa, const AirDataConfig& cfg) {
    if (q_pa <= 0.0 || p_static_pa <= 0.0) return 0.0;

    // Threshold to switch to supersonic branch — Mach 1 boundary.
    // q_M1_subsonic / p_s = (1.2)^3.5 - 1 ≈ 0.8929 (with γ=1.4)
    // We compute it once for the actual γ instead of hardcoding.
    const Scalar q_at_mach1 = subsonic_q(1.0, p_static_pa, cfg.gamma);

    if (q_pa <= q_at_mach1) {
        // Subsonic — direct algebraic inversion.
        // (1 + 0.5·(γ-1)·M²)^(γ/(γ-1)) = q/p_s + 1
        // 0.5·(γ-1)·M² = (q/p_s + 1)^((γ-1)/γ) - 1
        // M² = 2 · ((q/p_s + 1)^((γ-1)/γ) - 1) / (γ-1)
        const Scalar exponent = (cfg.gamma - 1.0) / cfg.gamma;
        const Scalar bracket = std::pow(q_pa / p_static_pa + 1.0, exponent) - 1.0;
        const Scalar M2 = 2.0 * bracket / (cfg.gamma - 1.0);
        return std::sqrt(std::max(M2, 0.0));
    }

    // Supersonic — bisection on Rayleigh-pitot.
    // Bracket: M_low = 1.0 (we know q > q_at_mach1), M_high = 6.0 (~2 km/s).
    Scalar lo = 1.0, hi = 6.0;
    for (int it = 0; it < cfg.mach_solver_max_iter; ++it) {
        const Scalar mid = 0.5 * (lo + hi);
        const Scalar q_mid = supersonic_q(mid, p_static_pa, cfg.gamma);
        if (std::fabs(q_mid - q_pa) < cfg.mach_solver_tol * p_static_pa) {
            return mid;
        }
        if (q_mid < q_pa) lo = mid;
        else              hi = mid;
        if ((hi - lo) < cfg.mach_solver_tol) return mid;
    }
    return 0.5 * (lo + hi);
}

Scalar cas_from_q(Scalar q_pa, const AirDataConfig& cfg) {
    if (q_pa <= 0.0) return 0.0;
    // V_cas = a0 · sqrt( ((γ-1)/(γ+1)) · 2/(γ-1) ... )
    // Standard form (γ=1.4 simplifies to 2/7):
    //   V_cas = a0 · sqrt(5 · ((q/p0 + 1)^(2/7) - 1))
    // Generalized for arbitrary γ:
    //   V_cas² = (2γ/(γ-1)) · p0/ρ0 · ((q/p0 + 1)^((γ-1)/γ) - 1)
    //   note: a0² = γ·p0/ρ0  →  p0/ρ0 = a0²/γ
    //   →  V_cas² = a0² · (2/(γ-1)) · ((q/p0 + 1)^((γ-1)/γ) - 1)
    const Scalar a0_sq = cfg.gamma * cfg.p0 / cfg.rho0;
    const Scalar exponent = (cfg.gamma - 1.0) / cfg.gamma;
    const Scalar bracket = std::pow(q_pa / cfg.p0 + 1.0, exponent) - 1.0;
    const Scalar V2 = a0_sq * 2.0 / (cfg.gamma - 1.0) * bracket;
    return (V2 > 0.0) ? std::sqrt(V2) : 0.0;
}

AirData compute_air_data(Scalar q_pa, Scalar p_static_pa, Scalar T_static_K,
                         const AirDataConfig& cfg) {
    AirData out{};
    out.valid = false;
    out.mach = 0.0;
    out.tas_m_s = 0.0;
    out.cas_m_s = 0.0;
    out.ias_m_s = 0.0;
    out.pressure_altitude_m = 0.0;
    out.dynamic_pressure_pa = 0.0;

    if (p_static_pa <= 0.0 || T_static_K <= 0.0) return out;

    out.pressure_altitude_m = pressure_altitude(p_static_pa, cfg);
    out.ias_m_s = ias_from_q(q_pa, cfg);
    out.cas_m_s = cas_from_q(q_pa, cfg);
    out.mach    = mach_from_pitot(q_pa, p_static_pa, cfg);

    const Scalar a_local = speed_of_sound(T_static_K, cfg);
    out.tas_m_s = out.mach * a_local;

    const Scalar rho_local = density_from_pT(p_static_pa, T_static_K, cfg);
    out.dynamic_pressure_pa = 0.5 * rho_local * out.tas_m_s * out.tas_m_s;

    out.valid = (q_pa >= 0.0);
    return out;
}

}  // namespace jihad::nav
