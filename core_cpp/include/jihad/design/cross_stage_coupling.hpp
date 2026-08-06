/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
#pragma once
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// cross_stage_coupling.hpp — Cross-stage coupling checker (N7, SR-UX-041).
//
// Given a vehicle DesignSpec + mission/GNC summary parameters, checks for
// coupling violations — cases where an assumption made in one stage is
// broken by a change in another.
//
// Examples:
//   • GNC autopilot bandwidth requires static_margin ≥ 1.5 cal
//   • Vertical launch requires T/W ≥ 1.5
//   • Terminal guidance (PN/APN) requires moving target in mission
//   • High T/W + low fineness → structural risk

#include <string>
#include <vector>
#include "jihad/design/design_spec.hpp"

namespace jihad::design {

// -- Severity levels --------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding cross_stage_coupling::Severity requires:
//   - cross_stage_coupling.cpp R01..R0n rule severity assignment
//   - test_cross_stage_coupling.cpp + design feedback UI
//   - DAL D reviewer pass (design-time coupling rules)
// Rationale: 3 levels (Info / Warn / Error) mirror the standard
// design-feedback taxonomy. A new severity = new policy band, requires
// design-team consensus.
enum class Severity { Info, Warn, Error };

// -- Coupling violation -----------------------------------------------------
struct CouplingViolation {
    std::string rule_id;         // "R01", "R02", ...
    std::string source_stage;    // "vehicle", "mission", "gnc"
    std::string affected_stage;  // the stage whose assumption is broken
    std::string description;     // human-readable message
    Severity severity = Severity::Warn;
    double actual   = 0.0;       // the value that violates
    double required = 0.0;       // the threshold
};

// -- Lightweight cross-stage input ------------------------------------------
// Only the fields actually needed for coupling checks, to avoid pulling
// in full Mission/GNC specs into the design-time C++ library.

struct MissionSummary {
    double launch_angle_deg = 90.0;   // 90 = vertical
    bool   has_target       = false;
    bool   target_moving    = false;
    double target_range_m   = 0.0;    // ground range to target
};

struct GncSummary {
    bool   has_guidance_terminal = false;  // PN/APN configured?
    bool   uses_canards          = false;
    double control_bandwidth_hz  = 0.0;   // autopilot outer-loop bandwidth
    double pn_gain               = 3.0;   // PN gain (if used)

    // Sprint 2 — fields needed for R11/R12/R13 (GAPS §1.6 + §5.4 + §7.2).
    // Empty strings disable the corresponding rule.
    /// Allocation backend selected in Stage 3.5 ("fins" | "tvc" | "rcs" | "blended").
    /// R11 fires when "blended" pairs with a non-canard vehicle.
    std::string allocation_backend;
    /// Worst-case (any-phase) passive guidance backend ("passive" / "open-loop"
    /// / "drag-brake"). R12 fires when this is non-empty AND the vehicle is
    /// statically unstable (SM_dry < 1.0 cal).
    std::string passive_guidance_backend;
    /// Worst-case demanded lateral acceleration (g). 0 disables R13.
    double n_demanded_g          = 0.0;
    /// Achievable lateral acceleration (g) at max-Q from the C++ control
    /// authority estimator. 0 disables R13.
    double n_achievable_g        = 0.0;

    // Sprint 3 — fields needed for R16 (GAPS §4.3 + §8 actuator_vs_hinge_moment).
    // 0 disables R16 entirely (no actuator picked yet).
    /// Hinge moment per fin at trim (N·m). Comes from
    /// `ControlAuthorityResult.hinge_moment_Nm`.
    double hinge_moment_per_fin_Nm = 0.0;
    /// Selected actuator's stall torque (N·m). 0 → "no actuator picked yet".
    double actuator_torque_max_Nm  = 0.0;
    /// Selected actuator's slew rate (deg/s). 0 → "no actuator picked yet".
    double actuator_rate_max_dps   = 0.0;
    /// Mechanical deflection limit of the actuator (deg). 0 → "no actuator picked".
    double actuator_delta_max_deg  = 0.0;
    /// Torque safety factor for R16 (default 1.5 if 0).
    double actuator_torque_safety_factor = 0.0;
};

// -- Main check function ----------------------------------------------------
/// Returns all coupling violations for the given triple.
/// Empty vector = no violations.
std::vector<CouplingViolation> check_couplings(
    const DesignSpec& vehicle,
    const MissionSummary& mission,
    const GncSummary& gnc
);

}  // namespace jihad::design
