// SPDX-License-Identifier: Apache-2.0
// @req SR-TIM-003 @req SR-PER-005
// CATEGORY: flight_essential

// jihad/nav/air_data.hpp — Air Data Computer (TAS / IAS / Mach / static).
//
// Inputs (per sample):
//   * Pitot differential pressure  q  (Pa)  = p_total - p_static
//   * Static (barometric) pressure p_s (Pa)
//   * Static (barometric) temperature T (K)  -- optional, for TAS
//
// Outputs:
//   * Indicated Airspeed (IAS, m/s)            — based on sea-level density
//   * Calibrated Airspeed (CAS, m/s)           — IAS with compressibility
//   * True Airspeed (TAS, m/s)                 — uses local density
//   * Mach number (dimensionless)              — using local sound speed
//   * Pressure altitude (m)                    — ISA inverse of p_s
//
// The compressible Bernoulli equation is used (subsonic, isentropic flow):
//
//   q = p_s * ( (1 + 0.5·γ·M²)^(γ/(γ-1)) - 1 )       (Rayleigh subsonic)
//
// For supersonic flow, the Rayleigh-pitot formula:
//
//   p_t/p_s = ((γ+1)·M² / 2)^(γ/(γ-1))
//             · ((γ+1) / (2γ·M² - (γ-1)))^(1/(γ-1))
//
// Inversion is done via bisection on M ∈ [0, 6]. Bounded loop, no allocation.

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::nav {

// Air-data outputs.
struct AirData {
    Scalar mach;                  // dimensionless
    Scalar tas_m_s;               // True airspeed
    Scalar cas_m_s;               // Calibrated airspeed (compressibility-corrected)
    Scalar ias_m_s;               // Indicated airspeed (incompressible at sea level)
    Scalar pressure_altitude_m;   // ISA-equivalent altitude
    Scalar dynamic_pressure_pa;   // q∞ = 0.5·ρ·V² (using TAS + local ρ)
    bool   valid;                 // false on degenerate inputs (e.g. q < 0 below threshold)
};

// ---------------------------------------------------------------------------
// Configuration — fixed atmospheric assumptions.
// Values match ISA standard (matches Python atmosphere.py constants).
// ---------------------------------------------------------------------------
struct AirDataConfig {
    Scalar gamma = 1.4;                    // Specific heat ratio (air)
    Scalar R_specific = 287.05287;         // J/(kg·K) — dry air gas constant
    Scalar p0 = 101325.0;                  // Pa  — ISA sea-level pressure
    Scalar rho0 = 1.225;                   // kg/m³ — ISA sea-level density
    Scalar T0 = 288.15;                    // K   — ISA sea-level temperature
    Scalar L = 0.0065;                     // K/m — ISA tropospheric lapse rate
    Scalar g = 9.80665;                    // m/s² — standard gravity
    Scalar mach_solver_tol = 1e-9;         // bisection convergence
    int    mach_solver_max_iter = 60;      // safety bound (bisection 6→0 in ~40 iters)
};

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

// Pressure altitude (m) from static pressure (Pa) using ISA troposphere:
//   h = (T0/L) * (1 - (p_s/p0)^(R·L/g))
// Above tropopause (~ 11 km, p_s ~ 22632 Pa) the formula extrapolates
// using an isothermal troposphere — caller should treat altitudes above
// ~ 20 km as advisory.
Scalar pressure_altitude(Scalar p_static_pa, const AirDataConfig& cfg);

// Density (kg/m³) from local pressure & temperature via ideal gas law.
//   ρ = p / (R · T)
inline Scalar density_from_pT(Scalar p_pa, Scalar T_K, const AirDataConfig& cfg) {
    return (T_K > 0.0) ? (p_pa / (cfg.R_specific * T_K)) : 0.0;
}

// Speed of sound (m/s) at given temperature.
//   a = sqrt(γ · R · T)
Scalar speed_of_sound(Scalar T_K, const AirDataConfig& cfg);

// Mach from differential pressure q and static pressure p_s.
// Subsonic branch: q = p_s * ((1 + 0.5·γ·M²)^(γ/(γ-1)) - 1)
// Supersonic branch (M ≥ 1): Rayleigh-pitot inversion via bisection.
// Returns 0.0 on q < 0 (degenerate).
Scalar mach_from_pitot(Scalar q_pa, Scalar p_static_pa, const AirDataConfig& cfg);

// IAS (m/s) — indicated airspeed treats pressure difference as if sea-level
// incompressible flow:  q = 0.5·ρ0·V_ias²  →  V_ias = sqrt(2q/ρ0)
// Returns 0 on q < 0.
inline Scalar ias_from_q(Scalar q_pa, const AirDataConfig& cfg) {
    return (q_pa > 0.0) ? std::sqrt(2.0 * q_pa / cfg.rho0) : 0.0;
}

// CAS (m/s) — accounts for compressibility but uses sea-level pressure:
//   V_cas = a0 · sqrt(5 · ((q/p0 + 1)^(2/7) - 1))    (subsonic)
// γ=1.4 hardcoded for the standard form.
Scalar cas_from_q(Scalar q_pa, const AirDataConfig& cfg);

// ---------------------------------------------------------------------------
// Full AirData from raw sensor readings (Pitot + Baro).
// ---------------------------------------------------------------------------
//   q_pa             : pitot differential pressure (Pa)
//   p_static_pa      : static pressure (Pa)
//   T_static_K       : static temperature (K), e.g. from baro temp probe
// On q < 0 (pitot fault, e.g. blocked tube or backwards flow), returns
// AirData{... valid=false ...} with all numerics = 0.
AirData compute_air_data(Scalar q_pa, Scalar p_static_pa, Scalar T_static_K,
                         const AirDataConfig& cfg);

}  // namespace jihad::nav
