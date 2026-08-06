/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-007 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/boost_cutoff.hpp — Boost cutoff condition selectors.
//
// Phase 3.5.3.
//
// At burnout the rocket transitions from powered ascent to coast. The
// "cutoff condition" is the criterion guidance evaluates to decide WHEN
// to terminate the burn. Four canonical modes exist:
//
//   * Mass     — burn until propellant fraction reaches a target.
//   * Velocity — burn until inertial speed reaches a target.
//   * Gamma    — burn until flight-path angle drops to a target.
//   * I-bar    — burn until total impulse delivered = target.
//
// Given a desired Lambert burnout state (v*, γ*, m*) the planner picks
// the criterion most consistent with the mission constraints. The
// runtime guidance loop then evaluates the chosen criterion against the
// live state every tick.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/mission/types.hpp"

#include <string>

namespace jihad::mission {

// CLOSED-ENUM (Rule #24): adding CutoffMode requires:
//   - boost_cutoff.cpp::cutoff_mode_name() switch + classification branch
//   - test_boost_cutoff.cpp + targeting_solver tests
//   - DAL B reviewer pass (drives boost-cutoff timing → guidance handoff)
// Rationale: 4 modes cover the canonical boost-cutoff sensing criteria
// (mass fraction / inertial velocity / flight-path angle / integrated
// impulse Ibar). A new value = new cutoff criterion with bespoke
// physics + SR.
enum class CutoffMode {
    Mass,         // m_remaining / m_initial
    Velocity,     // |V|
    Gamma,        // flight-path angle
    Ibar,         // ∫ thrust dt
};

const char* cutoff_mode_name(CutoffMode m) noexcept;

// Cutoff target.
//
// Each field is set to a value that triggers the cutoff condition when
// the live state reaches/passes it. Fields not relevant to the chosen
// mode default to 0 and are unused at runtime.
struct CutoffSpec {
    CutoffMode mode = CutoffMode::Velocity;
    Scalar target_velocity_mps = 0.0;
    Scalar target_gamma_rad = 0.0;
    Scalar target_propellant_remaining_kg = 0.0;
    Scalar target_impulse_ns = 0.0;
};

// Pick a CutoffSpec consistent with the planner's intent for a Lambert
// solution + simple rocket parameters (initial mass, propellant mass,
// estimated total impulse). Strategy:
//
//   * Default to Velocity-mode if v* is positive — most robust signal
//     that survives perturbations and atmospheric drag.
//   * Fall back to Mass-mode if propellant fraction implies depletion
//     before v* is reached.
//   * Override to Gamma-mode if mission constraints require strict
//     trajectory-shape control (e.g. cruise).
CutoffSpec pick_cutoff(const LaunchParams& target_state,
                        Scalar initial_mass_kg,
                        Scalar propellant_mass_kg,
                        Scalar total_impulse_ns,
                        bool prefer_gamma = false);

// Evaluate whether the live state has reached the cutoff threshold for
// the given spec. Returns true if guidance should terminate the burn.
//
// `live_speed_mps`, `live_gamma_rad`, `live_propellant_remaining_kg`,
// `live_impulse_ns` are the current measurements (or estimates).
bool cutoff_reached(const CutoffSpec& spec,
                     Scalar live_speed_mps,
                     Scalar live_gamma_rad,
                     Scalar live_propellant_remaining_kg,
                     Scalar live_impulse_ns);

}  // namespace jihad::mission
