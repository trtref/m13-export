/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/hybrid_engine.hpp — R3.7.2 Hybrid rocket engine model.
//
// Purpose
// -------
// Models a hybrid rocket engine: solid fuel grain + liquid oxidizer (LOX,
// N2O, H2O2 typical).  The throttle command is the oxidizer mass-flow
// rate; the fuel regression follows the Marxman law:
//
//        r_dot = a · G_ox^n · L^m
//
// where G_ox is the oxidizer mass flux through the cylindrical port, L the
// port length, and (a, n, m) the empirical regression-rate constants
// (paraffin/N2O typical: a≈9.1e-5 m/s, n≈0.65, m=0).
//
// Physics
// -------
// 1. **Cylindrical-port grain**
//        A_port  = π · r²
//        A_burn  = 2 · π · r · L
//        V_fuel(t) = π · L · (R_outer² − r²)
//
// 2. **Mass flux through port**
//        G_ox = m_dot_ox / A_port
//
// 3. **Regression rate**
//        r_dot = a · G_ox^n · L^m            [m/s]
//
// 4. **Fuel mass flow**
//        m_dot_fuel = ρ_fuel · A_burn · r_dot
//
// 5. **Mixture ratio**
//        O/F = m_dot_ox / m_dot_fuel         (drifts as port opens)
//
// 6. **Specific impulse**
//        Isp(O/F, P_amb) = piecewise-linear interp on a 2D table
//        (3 reference O/F samples × {sea-level, vacuum}).
//
// 7. **Thrust**
//        F = (m_dot_ox + m_dot_fuel) · Isp · g0
//
// Determinism
// -----------
//   * No internal RNG.
//   * Forward-Euler integration; bit-exact across C++/Python/WASM under
//     the project's FP determinism flags.
//   * Only `std::pow` is invoked on the regression-rate path.
//
// Verdict
// -------
// `HybridEngineVerdict`:
//   * Idle           — disarmed or ox tank empty
//   * Nominal        — 0.5 ≤ O/F ≤ design_of × 1.5
//   * OffMixture     — running but O/F outside the nominal band
//   * Depleted       — fuel grain burnt to outer radius OR ox tank empty
//
// References
// ----------
//   * Marxman, "Combustion of Liquids and Solids in Hybrid Rockets" (1965).
//   * Karabeyoglu et al., "Modeling of Hybrid Rocket Low Frequency
//     Instabilities", JPP 2005.
//   * Sutton & Biblarz "Rocket Propulsion Elements" 9th ed., ch. 16.
//
// @req SR-HE-001..005

#pragma once

#include "jihad/common/types.hpp"

#include <string>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Static spec
// ---------------------------------------------------------------------------
struct HybridEngineSpec {
    std::string name = "hybrid";

    // Fuel grain — cylindrical single-port
    Scalar fuel_density_kg_m3   = 950.0;          // HTPB ≈ 920 kg/m³
    Scalar grain_outer_radius_m = 0.05;           // 5 cm
    Scalar grain_length_m       = 0.30;           // 30 cm
    Scalar initial_port_radius_m = 0.015;         // 1.5 cm

    // Marxman regression law: r_dot = a · G_ox^n · L^m
    Scalar regression_a_m_s     = 9.1e-5;         // paraffin/N2O typical
    Scalar regression_n         = 0.65;
    Scalar regression_m         = 0.0;

    // Performance — minimal table (3 O/F × 2 ambient)
    Scalar isp_sl_lean_s        = 200.0;
    Scalar isp_sl_design_s      = 240.0;
    Scalar isp_sl_rich_s        = 220.0;
    Scalar isp_vac_lean_s       = 230.0;
    Scalar isp_vac_design_s     = 270.0;
    Scalar isp_vac_rich_s       = 250.0;
    Scalar of_lean              = 3.0;
    Scalar of_design            = 6.0;
    Scalar of_rich              = 9.0;

    // Oxidizer feed envelope
    Scalar max_ox_flow_kg_s     = 1.0;            // throttle cap

    // Off-mixture verdict band: O/F ∈ [design × low_factor, design × high_factor]
    Scalar of_low_factor        = 0.5;
    Scalar of_high_factor       = 1.5;
};

// ---------------------------------------------------------------------------
// Live state
// ---------------------------------------------------------------------------
struct HybridEngineState {
    bool   armed                 = false;
    bool   is_running            = false;
    Scalar port_radius_m         = 0.0;
    Scalar regression_rate_m_s   = 0.0;
    Scalar oxidizer_flow_kg_s    = 0.0;
    Scalar fuel_flow_kg_s        = 0.0;
    Scalar of_ratio              = 0.0;
    Scalar isp_s                 = 0.0;
    Scalar thrust_N              = 0.0;
    Scalar fuel_mass_remaining_kg     = 0.0;
    Scalar oxidizer_mass_remaining_kg = 0.0;
    Scalar cumulative_impulse_Ns      = 0.0;
    Scalar elapsed_burn_s             = 0.0;
};

// ---------------------------------------------------------------------------
// Per-step inputs
// ---------------------------------------------------------------------------
struct HybridEngineInputs {
    Scalar oxidizer_flow_command_kg_s = 0.0;     // 0 → engine off
    Scalar ambient_pressure_Pa = 101325.0;       // for Isp interpolation
};

// ---------------------------------------------------------------------------
// Verdict
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding HybridEngineVerdict requires:
//   - hybrid_engine.cpp::hybrid_engine_verdict_label() switch
//   - test_hybrid_engine.cpp + propulsion pipeline cascade
//   - DAL B reviewer pass (drives hybrid-motor health reporting)
// Rationale: 4 verdicts cover the hybrid-engine operational lattice
// (Idle / Nominal / OffMixture O-F ratio drift / Depleted). A new value
// = new failure mode requiring physics model + SR.
enum class HybridEngineVerdict {
    Idle,
    Nominal,
    OffMixture,
    Depleted,
};

const char* hybrid_engine_verdict_label(HybridEngineVerdict v) noexcept;

// ---------------------------------------------------------------------------
// Hybrid engine model
// ---------------------------------------------------------------------------
class HybridEngine {
   public:
    explicit HybridEngine(HybridEngineSpec spec);

    // Charge the engine with oxidizer + initialise the fuel grain.
    // `oxidizer_mass_kg` must be > 0.  Fuel mass is derived from spec
    // geometry and density.  Throws on invalid input.
    void load_propellant(Scalar oxidizer_mass_kg);

    // Arm / disarm.
    void arm() noexcept;
    void disarm() noexcept;

    // Forward-Euler step.  Throws std::invalid_argument on bad inputs
    // and std::runtime_error before `load_propellant`.
    const HybridEngineState& step(const HybridEngineInputs& inputs, Scalar dt);

    // Synthetic verdict for downstream constraint / UI badges.
    HybridEngineVerdict verdict() const noexcept;

    // ---- Pure helpers (testable in isolation) ------------------------

    // Marxman regression rate.  Returns 0 when ox flow is zero or the
    // port radius is too small.
    static Scalar regression_rate_m_s(Scalar a, Scalar n, Scalar m,
                                      Scalar G_ox_kg_m2_s,
                                      Scalar grain_length_m) noexcept;

    // Fuel mass flow for a cylindrical port.
    static Scalar fuel_mass_flow_kg_s(Scalar fuel_density_kg_m3,
                                      Scalar port_radius_m,
                                      Scalar grain_length_m,
                                      Scalar regression_rate_m_s) noexcept;

    // Triangular-table Isp interpolation in (O/F, ambient_pressure).
    // Inputs out of the table are clamped to the closest endpoint.
    static Scalar isp_at_of_and_ambient(const HybridEngineSpec& spec,
                                        Scalar of_ratio,
                                        Scalar ambient_pa) noexcept;

    // Initial fuel mass given the spec (helper for tests / sizing).
    static Scalar initial_fuel_mass_kg(const HybridEngineSpec& spec) noexcept;

    // ---- Accessors ---------------------------------------------------
    const HybridEngineSpec&  spec()  const noexcept { return spec_; }
    const HybridEngineState& state() const noexcept { return state_; }

   private:
    HybridEngineSpec  spec_;
    HybridEngineState state_;
    bool              loaded_ = false;
};

}  // namespace jihad::dynamics
