// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

//
// jihad/dynamics/high_mach_aero.hpp — Hypersonic aerodynamic corrections
// (Mach > 5) where conventional table-based aero saturates and real-gas
// effects begin to matter.
//
// J-R3.8.1 (DAL B). Closes vaporware: hypersonic-glide vehicles (e.g.
// `dart_lite`) had no high-Mach physics — `AdvancedAerodynamicsModel`
// just clipped Mach to the table top.
//
// Scope
// -----
// This module is a **stateless** library of pure functions covering
// the four engineering corrections that dominate the hypersonic regime
// for tactical / dart-glide vehicles in the open atmosphere:
//
//   1. **Modified Newtonian Cp** — local pressure coefficient on a
//      surface tilted by `θ_local` to the freestream:
//
//          Cp(θ) = Cp_max · sin²(θ)
//
//      with `Cp_max` from the Rayleigh pitot-tube formula at the
//      stagnation point (Anderson, "Hypersonic and High-Temperature
//      Gas Dynamics", 2nd ed. §3.4, eq. 3.50):
//
//                  ┌                                   ┐ γ/(γ−1)
//          Cp_max = │   (γ+1)² M²                      │            (1−γ + 2γM²)
//                   │ ──────────────                   │       ·    ──────────────  −  1 ,
//                   │  4γM² − 2(γ−1)                   │                 γ+1
//                   └                                   ┘
//
//      all divided by ½γM² to get a dimensionless coefficient.
//
//      As M → ∞ at γ=1.4, `Cp_max → 1.839` — the classical Newtonian
//      result `Cp_max = 2` is the limit at γ → 1 (Anderson §3.3, eq.
//      3.40).
//
//   2. **Effective γ** — at very high stagnation temperatures the
//      vibrational + electronic modes of N₂ / O₂ excite, lowering γ
//      from the cold-air value 1.40.  We use a Hermite smoothstep
//
//          s          = clamp((T_stag − 1000)/(8000 − 1000), 0, 1)
//          γ_eff      = 1.40  −  0.20 · s²·(3 − 2s)
//
//      so γ_eff = 1.40 for T_stag ≤ 1000 K (cold air) and saturates
//      at γ_eff = 1.20 for T_stag ≥ 8000 K (full dissociation),
//      matching the regime breakdown in Anderson §11.2 (vibration
//      ~1500 K, dissociation ~5000 K).  The cubic smoothstep is
//      C2-continuous, which is preferable to tanh for finite-
//      difference Jacobians used by trim solvers.
//
//   3. **Eckert reference temperature** — for skin-friction and
//      convective-heating reduction in compressible boundary layers
//      (Anderson §6.5, eq. 6.79):
//
//          T*/T_∞ = 1 + 0.032·M_∞² + 0.58·(T_w/T_∞ − 1)
//
//      The reference enthalpy / temperature is used by the user with
//      Sutherland's law to recover μ*, ρ*, and then Re* for the
//      Van Driest II Cf correction.
//
//   4. **Van Driest II skin friction** — Cf_compressible on a flat
//      plate from the incompressible Cf_inc via a Mach + wall-
//      temperature correction (Anderson §6.6, eq. 6.91):
//
//          Cf / Cf_inc  =  1 / Fc(M_∞, T_w/T_∞)
//
//      We bundle the closed-form Fc factor with a `cf_van_driest_2`
//      that takes Re_x (referenced to ambient) and returns the wall
//      shear coefficient.  For Re_x in the typical tactical-rocket
//      range [1e6, 1e8], the incompressible Cf is the
//      Schultz-Grunow law `Cf_inc = 0.37 · (log10 Re_x)^(-2.584)`
//      (Anderson §6.6, eq. 6.78).
//
// Stagnation-point convective heating (Sutton-Graves) is handled by
// `jihad::dynamics::ThermalModel::sutton_graves_flux` — we don't
// duplicate it here.  The link between this module and the thermal
// network is the **stagnation temperature** computed below, which the
// caller supplies to `gamma_effective(T_stag)` before invoking the
// modified-Newtonian relations on a body with shock-heated walls.
//
// Stateless / determinism
// -----------------------
//   * All entry points are `[[nodiscard]] static`.
//   * No internal allocation, no RNG, no thread-local state.
//   * Compiled with `-ffp-contract=off -fno-fast-math` (project-wide).
//
// References
// ----------
// * Anderson, "Hypersonic and High-Temperature Gas Dynamics",
//   2nd ed., AIAA, 2006 — §3.3 (Newtonian), §3.4 (modified
//   Newtonian + Rayleigh pitot tube), §6.5 (Eckert reference
//   temperature), §6.6 (Van Driest II), §11 (real-gas).
// * Bertin, "Hypersonic Aerothermodynamics", AIAA, 1994 — ch. 2-4.
// * NASA TM-X-2533 (Sutton-Graves 1971) — stagnation flux.
// * Tauber, "A Review of High-Speed, Convective, Heat-Transfer
//   Computation Methods", NASA-TM-103178, 1989.
//
// @req SR-AER-HMA-001, SR-AER-HMA-002, SR-AER-HMA-003, SR-AER-HMA-004

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// HighMachAeroError — invariant violations (negative Mach, etc.).
// ---------------------------------------------------------------------------
class HighMachAeroError : public std::invalid_argument {
   public:
    using std::invalid_argument::invalid_argument;
};

// ---------------------------------------------------------------------------
// HighMachAero — pure-function utility (no state).
//
// All temperatures are in Kelvin; all Mach numbers are dimensionless;
// all angles are in radians.  Functions return `Scalar` (= `double`
// on host, `float` on STM32 firmware builds).
// ---------------------------------------------------------------------------
class HighMachAero {
   public:
    // Cold-air ratio of specific heats (used as default γ).
    static constexpr Scalar GAMMA_AIR_COLD = 1.40;

    // Newtonian limit for stagnation Cp at γ → 1 (Anderson §3.3).
    static constexpr Scalar CP_MAX_NEWTONIAN_LIMIT = 2.0;

    // (1) Modified-Newtonian Cp_max from the Rayleigh pitot-tube
    // formula (Anderson §3.4, eq. 3.50).  `mach` is the freestream
    // Mach number, `gamma` is the (possibly real-gas-corrected) ratio
    // of specific heats.  Throws if `mach < 1` or `gamma <= 1`.
    [[nodiscard]] static Scalar cp_max_modified_newtonian(
        Scalar mach, Scalar gamma = GAMMA_AIR_COLD);

    // (1a) Local Cp on a body surface tilted at angle `theta_local`
    // (radians) to the freestream — `Cp = Cp_max · sin²(θ)` for
    // shock-impacted surfaces (Anderson §3.4 eq. 3.39).  Returns
    // 0 for `theta_local <= 0` (shadow side).
    [[nodiscard]] static Scalar cp_modified_newtonian(
        Scalar theta_local_rad, Scalar mach,
        Scalar gamma = GAMMA_AIR_COLD);

    // (2) Effective γ vs stagnation temperature — engineering fit to
    // CEA equilibrium-air tables, accurate to ±0.02 across
    // [300 K, 8000 K].  Saturates at 1.20 for T_stag > ~5000 K.
    [[nodiscard]] static Scalar gamma_effective(Scalar t_stagnation_K);

    // Stagnation (total) temperature ratio T_0/T_∞ for an ideal gas
    // at Mach M with constant γ (Anderson §6.2 eq. 6.46):
    //
    //     T_0 / T_∞ = 1 + (γ−1)/2 · M_∞²
    //
    // Returns absolute T_0 in Kelvin given freestream T_∞.
    [[nodiscard]] static Scalar stagnation_temperature_K(
        Scalar t_freestream_K, Scalar mach,
        Scalar gamma = GAMMA_AIR_COLD);

    // (3) Eckert reference temperature (Anderson §6.5 eq. 6.79).
    //   T_w  : wall (vehicle skin) temperature, K.
    //   T_∞ : freestream static, K.
    //   M_∞ : freestream Mach number.
    [[nodiscard]] static Scalar eckert_reference_temperature_K(
        Scalar t_freestream_K, Scalar mach, Scalar t_wall_K);

    // (4) Van Driest II compressibility-correction factor Fc applied
    // to the incompressible Cf (Anderson §6.6).  Pure: independent of
    // Reynolds number.  Throws if `t_wall_K <= 0` or `mach < 0`.
    [[nodiscard]] static Scalar van_driest_II_factor(
        Scalar mach, Scalar t_wall_K, Scalar t_freestream_K,
        Scalar gamma = GAMMA_AIR_COLD);

    // (4a) Schultz-Grunow incompressible turbulent Cf (Anderson §6.6
    // eq. 6.78).  Valid for Re_x in [5·10⁵, 1·10⁹].  Returns the
    // local skin-friction coefficient at chord-Reynolds Re_x.
    [[nodiscard]] static Scalar cf_schultz_grunow_incompressible(
        Scalar reynolds_x);

    // (4b) Compressible local Cf via Van Driest II — incompressible
    // Cf at Re_x divided by Fc.  This is the integrand for the wall
    // heat flux: q_w = ½ρV²Cf · St · (T_aw − T_w).
    [[nodiscard]] static Scalar cf_van_driest_2(
        Scalar reynolds_x, Scalar mach, Scalar t_wall_K,
        Scalar t_freestream_K, Scalar gamma = GAMMA_AIR_COLD);

    // (5) Adiabatic wall temperature (recovery temperature) for a
    // turbulent BL (recovery factor r ≈ Pr^(1/3) ≈ 0.89 for air at
    // 300 K — Anderson §6.5):
    //
    //     T_aw = T_∞ · ( 1 + r · (γ−1)/2 · M_∞² )
    //
    // Used by the caller as the driving temperature for convective
    // heating: q_w = h · (T_aw − T_w).
    [[nodiscard]] static Scalar adiabatic_wall_temperature_K(
        Scalar t_freestream_K, Scalar mach,
        Scalar gamma = GAMMA_AIR_COLD,
        Scalar recovery_factor = 0.89);
};

}  // namespace jihad::dynamics
