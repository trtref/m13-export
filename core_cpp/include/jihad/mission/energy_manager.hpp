/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-007 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/energy_manager.hpp — Over-energy disposal scheduling.
//
// Phase 3.5.3.
//
// SR-MIS-007: "Energy management: over-energy disposal up to 15% without
// exceeding max-Q margin."
//
// When the rocket is over-energetic for the planned trajectory (e.g.
// due to motor batch variance, lighter-than-expected payload, or a
// a shorter-range mission), guidance must shed the excess
// energy without:
//   1. Exceeding structural max-Q (no aggressive S-turns at low altitude),
//   2. Exceeding max-G (no abrupt pitch maneuvers),
//   3. Causing the warhead to land outside the geofence.
//
// This module provides the *scheduling* primitive used by guidance: it
// selects between three disposal strategies and computes the schedule
// timing relative to flight phase.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/mission/types.hpp"

#include <string>

namespace jihad::mission {

// CLOSED-ENUM (Rule #24): adding DisposalStrategy requires:
//   - energy_manager.cpp::disposal_strategy_name() switch + execution branch
//   - test_energy_manager.cpp + late-ignition / staging timing logic
//   - DAL B reviewer pass (drives over-energy disposal — mission-success critical)
// Rationale: 4 strategies cover the canonical over-energy disposal
// taxonomy (None / Sturn serpentine / PitchUp drag-rise / LateIgnition
// staging delay). A new strategy = new dynamic manoeuvre with bespoke
// guidance + envelope check.
enum class DisposalStrategy {
    None,         // no disposal needed
    Sturn,        // serpentine roll maneuver during coast
    PitchUp,      // brief pitch-up to bleed energy via drag rise
    LateIgnition, // (multi-stage only) defer second-stage ignition
};

const char* disposal_strategy_name(DisposalStrategy s) noexcept;

// Disposal schedule.
struct DisposalSchedule {
    DisposalStrategy strategy = DisposalStrategy::None;
    Scalar t_start_s = 0.0;        // time after launch
    Scalar t_end_s = 0.0;
    Scalar amplitude_rad = 0.0;     // S-turn yaw or pitch-up amplitude
    Scalar period_s = 0.0;          // for S-turn only
    Scalar predicted_dv_loss_mps = 0.0;
    bool feasible = true;
    std::string reason;
};

// Decide disposal strategy and timing for an over-energy condition.
//
// `over_energy_pct` is the fractional excess (e.g. 0.05 = 5 % too much
// range). `max_q_margin_pa` is how much q-bar headroom remains before
// the structural limit. Returns a `DisposalSchedule` whose `feasible`
// flag is false if no strategy can dispose the energy without violating
// constraints.
DisposalSchedule plan_disposal(Scalar over_energy_pct,
                                 Scalar max_q_margin_pa,
                                 Scalar max_g_margin,
                                 Scalar tof_s,
                                 const MissionConstraints& cons);

}  // namespace jihad::mission
