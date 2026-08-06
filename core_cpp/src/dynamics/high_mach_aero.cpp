// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/high_mach_aero.cpp — implementation of the modified-
// Newtonian + Eckert + Van Driest II library used by the hypersonic
// aerodynamic correction layer.
//
// All formulae are referenced to Anderson, "Hypersonic and High-
// Temperature Gas Dynamics", 2nd ed., AIAA, 2006.
//
// @req SR-AER-HMA-001..004
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/dynamics/high_mach_aero.hpp"

#include <cmath>
#include <stdexcept>

namespace jihad::dynamics {

namespace {

// Validate γ > 1 — physical requirement for an ideal gas with two or
// more degrees of freedom (γ = 7/5 = 1.4 for diatomic cold air).
inline void check_gamma(Scalar gamma) {
    if (!(gamma > 1.0) || !std::isfinite(gamma)) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: gamma must be > 1 (got " +
            std::to_string(static_cast<double>(gamma)) + ")"));
    }
}

inline void check_finite_positive(Scalar v, const char* name) {
    if (!std::isfinite(v) || v <= 0.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            std::string("HighMachAero: ") + name +
            " must be finite and positive (got " +
            std::to_string(static_cast<double>(v)) + ")"));
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// (1) Modified-Newtonian Cp_max — Rayleigh pitot tube (Anderson §3.4
// eq. 3.50).
// ---------------------------------------------------------------------------
Scalar HighMachAero::cp_max_modified_newtonian(Scalar mach, Scalar gamma) {
    check_gamma(gamma);
    if (!std::isfinite(mach)) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: mach must be finite (got NaN/Inf)"));
    }
    if (mach < 1.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: cp_max_modified_newtonian requires "
            "mach >= 1 (subsonic flows do not form a normal shock); "
            "got " + std::to_string(static_cast<double>(mach))));
    }

    const Scalar M2 = mach * mach;
    const Scalar gp1 = gamma + 1.0;
    const Scalar gm1 = gamma - 1.0;

    //   first  = (γ+1)² M² / (4γM² − 2(γ−1))
    //   second = (1 − γ + 2γM²) / (γ+1)
    //   p02/p∞ = first^(γ/(γ−1)) · second
    //   Cp     = (p02/p∞ − 1) / (½γM²)
    const Scalar first = (gp1 * gp1 * M2) / (4.0 * gamma * M2 - 2.0 * gm1);
    const Scalar second = (1.0 - gamma + 2.0 * gamma * M2) / gp1;
    const Scalar pratio = std::pow(first, gamma / gm1) * second;
    return (pratio - 1.0) / (0.5 * gamma * M2);
}

// ---------------------------------------------------------------------------
// (1a) Local modified-Newtonian Cp.
// ---------------------------------------------------------------------------
Scalar HighMachAero::cp_modified_newtonian(Scalar theta_local_rad,
                                            Scalar mach, Scalar gamma) {
    if (!std::isfinite(theta_local_rad)) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: theta_local_rad must be finite"));
    }
    if (theta_local_rad <= 0.0) {
        return 0.0;  // shadow side — Newtonian impact theory gives Cp = 0.
    }
    const Scalar cp_max = cp_max_modified_newtonian(mach, gamma);
    const Scalar s = std::sin(theta_local_rad);
    return cp_max * s * s;
}

// ---------------------------------------------------------------------------
// (2) Effective γ — Hermite smoothstep engineering fit.
//
// γ_eff(T) = 1.40 − 0.20 · smoothstep((T − T_lo)/(T_hi − T_lo))
//
// with T_lo = 1000 K (vibration negligible, cold-air γ holds) and
// T_hi = 8000 K (dissociation regime, γ saturates at 1.20).  The
// smoothstep is the cubic Hermite s²(3 − 2s) clamped to [0, 1] —
// continuous up to the second derivative, which is more numerically
// stable than tanh for finite-difference Jacobians.
// ---------------------------------------------------------------------------
Scalar HighMachAero::gamma_effective(Scalar t_stagnation_K) {
    check_finite_positive(t_stagnation_K, "t_stagnation_K");
    constexpr Scalar T_lo = 1000.0;
    constexpr Scalar T_hi = 8000.0;
    Scalar s = (t_stagnation_K - T_lo) / (T_hi - T_lo);
    if (s <= 0.0) return 1.40;
    if (s >= 1.0) return 1.20;
    const Scalar smooth = s * s * (3.0 - 2.0 * s);
    return 1.40 - 0.20 * smooth;
}

// ---------------------------------------------------------------------------
// Stagnation temperature ratio.
// ---------------------------------------------------------------------------
Scalar HighMachAero::stagnation_temperature_K(Scalar t_freestream_K,
                                                Scalar mach, Scalar gamma) {
    check_gamma(gamma);
    check_finite_positive(t_freestream_K, "t_freestream_K");
    if (!std::isfinite(mach) || mach < 0.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: mach must be finite and non-negative"));
    }
    return t_freestream_K * (1.0 + 0.5 * (gamma - 1.0) * mach * mach);
}

// ---------------------------------------------------------------------------
// (3) Eckert reference temperature.
// ---------------------------------------------------------------------------
Scalar HighMachAero::eckert_reference_temperature_K(Scalar t_freestream_K,
                                                     Scalar mach,
                                                     Scalar t_wall_K) {
    check_finite_positive(t_freestream_K, "t_freestream_K");
    check_finite_positive(t_wall_K, "t_wall_K");
    if (!std::isfinite(mach) || mach < 0.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: mach must be finite and non-negative"));
    }
    const Scalar M2 = mach * mach;
    return t_freestream_K * (1.0 + 0.032 * M2
                              + 0.58 * (t_wall_K / t_freestream_K - 1.0));
}

// ---------------------------------------------------------------------------
// (4) Van Driest II compressibility-correction factor Fc.
//
// Anderson §6.6 (eq. 6.91-6.94, simplified).  We use the closed-form
// Fc = (T_aw/T_∞ − 1) / [arcsin(A) + arcsin(B)]² where
//   A = (2a² − b)/sqrt(b² + 4a²),  B = b/sqrt(b² + 4a²),
//   a² = ((γ−1)/2 · r · M²) / (T_w/T_∞),
//   b  = (T_aw/T_∞ − 1) / (T_w/T_∞).
// We use recovery factor r = 0.89 (turbulent BL).
// ---------------------------------------------------------------------------
Scalar HighMachAero::van_driest_II_factor(Scalar mach, Scalar t_wall_K,
                                            Scalar t_freestream_K,
                                            Scalar gamma) {
    check_gamma(gamma);
    check_finite_positive(t_wall_K, "t_wall_K");
    check_finite_positive(t_freestream_K, "t_freestream_K");
    if (!std::isfinite(mach) || mach < 0.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: mach must be finite and non-negative"));
    }

    if (mach < 1e-9) {
        return 1.0;  // incompressible limit.
    }

    const Scalar r = 0.89;
    const Scalar M2 = mach * mach;
    const Scalar Tw_Tinf = t_wall_K / t_freestream_K;
    const Scalar Taw_Tinf = 1.0 + r * 0.5 * (gamma - 1.0) * M2;

    const Scalar a2 = (0.5 * (gamma - 1.0) * r * M2) / Tw_Tinf;
    const Scalar b  = (Taw_Tinf - 1.0) / Tw_Tinf;          // > 0 always

    const Scalar denom = std::sqrt(b * b + 4.0 * a2);
    const Scalar A = (2.0 * a2 - b) / denom;
    const Scalar B = b / denom;

    // Clamp into valid arcsin domain (should already be in [-1,1]).
    const auto clamp_unit = [](Scalar x) {
        if (x >  1.0) return  1.0;
        if (x < -1.0) return -1.0;
        return x;
    };
    const Scalar denom_arcsin = std::asin(clamp_unit(A)) + std::asin(clamp_unit(B));
    if (std::abs(denom_arcsin) < 1e-12) {
        return 1.0;  // degenerate → no correction.
    }

    return (Taw_Tinf - 1.0) / (denom_arcsin * denom_arcsin);
}

// ---------------------------------------------------------------------------
// (4a) Schultz-Grunow Cf_inc.
// ---------------------------------------------------------------------------
Scalar HighMachAero::cf_schultz_grunow_incompressible(Scalar reynolds_x) {
    check_finite_positive(reynolds_x, "reynolds_x");
    // Schultz-Grunow: 0.37 · (log10 Rex)^(-2.584).
    const Scalar log10_re = std::log10(reynolds_x);
    return 0.37 * std::pow(log10_re, -2.584);
}

// ---------------------------------------------------------------------------
// (4b) Compressible Cf via Van Driest II.
// ---------------------------------------------------------------------------
Scalar HighMachAero::cf_van_driest_2(Scalar reynolds_x, Scalar mach,
                                      Scalar t_wall_K,
                                      Scalar t_freestream_K,
                                      Scalar gamma) {
    const Scalar Cf_inc = cf_schultz_grunow_incompressible(reynolds_x);
    const Scalar Fc = van_driest_II_factor(mach, t_wall_K, t_freestream_K,
                                            gamma);
    return Cf_inc / Fc;
}

// ---------------------------------------------------------------------------
// (5) Adiabatic wall temperature.
// ---------------------------------------------------------------------------
Scalar HighMachAero::adiabatic_wall_temperature_K(Scalar t_freestream_K,
                                                    Scalar mach,
                                                    Scalar gamma,
                                                    Scalar recovery_factor) {
    check_gamma(gamma);
    check_finite_positive(t_freestream_K, "t_freestream_K");
    if (!std::isfinite(mach) || mach < 0.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: mach must be finite and non-negative"));
    }
    if (!std::isfinite(recovery_factor) || recovery_factor <= 0.0
        || recovery_factor > 1.0) {
        JIHAD_THROW_OR_TRAP(HighMachAeroError(
            "HighMachAero: recovery_factor must be in (0, 1]"));
    }
    return t_freestream_K * (1.0 + recovery_factor * 0.5
                              * (gamma - 1.0) * mach * mach);
}

}  // namespace jihad::dynamics
