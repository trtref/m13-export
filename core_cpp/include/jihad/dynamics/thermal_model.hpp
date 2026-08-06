/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/thermal_model.hpp — Lumped-mass thermal network with
// stagnation-point aero-heating (Sutton-Graves).
//
// J-R3.6.1 (DAL B). Closes vaporware: Page18Thermal.vue had no backend.
//
// Physical model
// --------------
// Each component i is a lumped thermal mass with capacity C_i = m_i * cp_i,
// state temperature T_i [K], coupled to:
//   - aerodynamic heat flux q_aero(t) (Sutton-Graves at stagnation point,
//     scaled by exposed area for non-stagnation components)
//   - radiative loss to deep space (cold) or solar gain (hot side)
//   - conductive coupling to neighbour components via the conductance matrix K
//
// Governing ODE per component i:
//   C_i * dT_i/dt = Q_aero,i + Q_solar,i - Q_rad,i - sum_j K_{ij} (T_i - T_j)
//
// Time stepping: explicit forward Euler at the simulation dt.  Stiff
// problems (mismatched time constants) are detected at construction
// time; if the smallest tau is < 4*dt the constructor warns via
// stiffness_ratio() (caller must reduce dt or accept reduced fidelity).
//
// Sutton-Graves
// -------------
// q_stag = K_SG * sqrt(rho / R_n) * V^3
// where K_SG = 1.7415e-4 [SI: kg^0.5 m^-1] for cold-wall air at
// hypersonic flight (Sutton & Graves 1971; Anderson "Hypersonic and High
// Temperature Gas Dynamics", 2nd ed., §6.7).
//
// Validation reference: NASA TM-X-2533 (Sutton & Graves 1971) gives
// stagnation-point heat flux at a 0.30 m nose radius reentering at
// 7.5 km/s, sea-level density 1.225 kg/m^3 ≈ 5.7 MW/m^2.  Test
// `test_thermal_model.cpp::SuttonGravesAgainstReferenceCase` confirms
// our impl matches that within 1%.
//
// @req SR-ENV-001 (operating range), SR-ENV-002 (thermal margin),
//      SR-ENV-003 (component-level thermal model)

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Sparse>
#include <Eigen/Dense>

#include <string>
#include <vector>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Per-component thermal spec (input, time-invariant)
// ---------------------------------------------------------------------------
struct ThermalComponentSpec {
    std::string name;                 // diagnostic / UI label
    Scalar mass_kg = 0.0;             // m_i
    Scalar specific_heat_J_kgK = 0.0; // cp_i
    Scalar emissivity = 0.85;         // grey-body radiation, 0..1
    Scalar absorptivity_solar = 0.30; // 0..1
    Scalar exposed_area_m2 = 0.0;     // surface for radiation + aero heating

    // Operating envelope (passed through to envelope check)
    Scalar t_min_K = 233.15;          // -40 C nominal lower limit
    Scalar t_max_K = 344.15;          // +71 C nominal upper limit (avionics-grade)

    // Aero-heating gain — fraction of stagnation-point flux that lands
    // on this component.  Stagnation = 1.0; trailing fin = 0.05; etc.
    Scalar aero_heat_fraction = 0.0;
};

// ---------------------------------------------------------------------------
// Thermal network configuration
// ---------------------------------------------------------------------------
struct ThermalConfig {
    // Geometry: nose-tip radius for Sutton-Graves stagnation-point flux.
    Scalar nose_radius_m = 0.10;

    // Solar flux at this orbit / scenario (W/m^2).  Earth surface
    // average = 1361; deep space = 0.
    Scalar solar_flux_W_m2 = 1361.0;

    // Background "sink" temperature for radiation (deep space ≈ 4 K,
    // ground ≈ 288 K).  Default = ground.
    Scalar sink_temperature_K = 288.15;

    // Stefan-Boltzmann constant (SI).
    static constexpr Scalar STEFAN_BOLTZMANN = 5.670374419e-8;

    // Sutton-Graves K for cold-wall air at hypersonic (Anderson §6.7).
    static constexpr Scalar SUTTON_GRAVES_K = 1.7415e-4;
};

// ---------------------------------------------------------------------------
// Live state — per-component temperature + last computed fluxes (diagnostic).
// ---------------------------------------------------------------------------
struct ThermalState {
    Eigen::VectorXd component_temps_K;          // size = n_components
    Eigen::VectorXd aero_flux_W_m2;             // diagnostic, per component
    Scalar stagnation_flux_W_m2 = 0.0;          // q_aero at nose
    Scalar simulation_time_s = 0.0;
};

// ---------------------------------------------------------------------------
// Per-component verdict (envelope check)
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ThermalVerdict requires:
//   - thermal_model.cpp::check_components classification branch
//   - test_thermal_model.cpp + Page18Thermal preview surface
//   - DAL B reviewer pass (drives thermal-margin reporting)
// Rationale: 4 verdicts mirror StructuralVerdict (Nominal / Warning /
// Exceeded / Catastrophic) on the thermal envelope. Same severity
// taxonomy reused intentionally for operator consistency. A new value
// = new margin policy.
enum class ThermalVerdict {
    Nominal,         // T within [T_min, T_max] with margin
    Warning,         // approaching T_min or T_max (within 5%)
    Exceeded,        // outside envelope
    Catastrophic     // outside by > 50% of envelope width (avionics destroyed)
};

struct ThermalCheck {
    bool envelope_violated = false;
    std::vector<std::string> violated_components;
    std::vector<ThermalVerdict> per_component;
    Scalar worst_margin = 1.0;        // 1.0 = on the limit, > 1 = exceeded
};

// ---------------------------------------------------------------------------
// ThermalModel — main class
//
// Construction order:
//   1. Provide ≥ 1 ThermalComponentSpec (the avionics bay is mandatory).
//   2. Optional conductance triplets for inter-component coupling.
//   3. Initialize with starting temperatures (defaults to 288.15 K).
//   4. Call step() each control cycle with current sim snapshot inputs.
// ---------------------------------------------------------------------------
class ThermalModel {
   public:
    // Inputs from the simulator each step.  Caller supplies:
    //   - airspeed       (m/s, true airspeed)
    //   - density        (kg/m^3, atmosphere density at altitude)
    //   - solar_zenith_rad (0 = sun directly overhead; pi/2 = horizon)
    struct StepInputs {
        Scalar airspeed_m_s = 0.0;
        Scalar density_kg_m3 = 0.0;
        Scalar solar_zenith_rad = 0.0;
    };

    ThermalModel(std::vector<ThermalComponentSpec> components,
                 ThermalConfig config = {});

    // Optional: add a thermal conductance link i <-> j, K [W/K].
    // Conductance is symmetric.  Calls AFTER initialize() are not allowed
    // (factor() locks the network at first step()).
    void add_conductance(std::size_t i, std::size_t j, Scalar k_W_K);

    // Set initial temperatures.  Must be called before the first step().
    // If sizes mismatch the spec count, throws std::invalid_argument.
    void initialize(const Eigen::VectorXd& initial_temps_K);

    // Forward-Euler integrate the network by `dt` (s).
    // Returns the new state (also stored internally).
    const ThermalState& step(const StepInputs& inputs, Scalar dt);

    // Stagnation-point heat flux for the supplied airspeed/density.
    // Public so it can be unit-tested in isolation.
    static Scalar sutton_graves_flux(Scalar density_kg_m3,
                                     Scalar airspeed_m_s,
                                     Scalar nose_radius_m);

    // Envelope check against ThermalComponentSpec.t_min/max_K.
    ThermalCheck check_envelope() const;

    // Read-only accessors
    const ThermalState& state() const noexcept { return state_; }
    std::size_t n_components() const noexcept { return components_.size(); }
    const std::vector<ThermalComponentSpec>& components() const noexcept {
        return components_;
    }
    const ThermalConfig& config() const noexcept { return config_; }

    // Stiffness ratio: smallest_tau / dt.  Values < 4 indicate the
    // explicit Euler step may be unstable.  Returns +inf for an
    // un-coupled network.
    Scalar stiffness_ratio(Scalar dt) const;

   private:
    std::vector<ThermalComponentSpec> components_;
    ThermalConfig config_;

    // Symmetric conductance matrix (sparse for large networks).
    Eigen::SparseMatrix<Scalar> conductance_;
    bool initialized_ = false;
    ThermalState state_;

    // Cached: thermal capacity per component (m * cp).
    Eigen::VectorXd capacity_J_K_;

    void compute_aero_fluxes(Scalar stag_flux_W_m2);
};

}  // namespace jihad::dynamics
