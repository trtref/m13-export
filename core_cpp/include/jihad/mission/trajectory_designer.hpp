// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-006 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/trajectory_designer.hpp — Ballistic trajectory shape
// designer for stationary targets.
//
// Phase 3.5.2 — Per-mission-type solvers.
//
// Wraps `lambert_ballistic` to produce a triplet of shaped solutions
// (Lofted / MinEnergy / Depressed) annotated with predicted KPIs
// (apogee, max-Q approximation, max-G approximation, max-heating
// approximation) computed from the vacuum closed-form.
//
// Atmospheric refinement is deferred to a later sub-phase that wires the
// existing Phase 2 atmosphere/aero/propulsion models into a numerical
// shooting loop. The current pass populates KPIs analytically so that
// `check_constraints` can filter against `MissionConstraints` consistently.

#pragma once

#include "jihad/mission/lambert_ballistic.hpp"
#include "jihad/mission/types.hpp"

#include <vector>

namespace jihad::mission {

// ---------------------------------------------------------------------------
// Inputs to the designer — assembled by `targeting_solver` from the
// upstream `MissionSolverInputs`.
// ---------------------------------------------------------------------------
struct DesignerInput {
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;

    Scalar impact_lat_rad = 0.0;
    Scalar impact_lon_rad = 0.0;
    Scalar impact_alt_m = 0.0;

    Scalar burnout_altitude_m = 50000.0;   // initial guess
    // Legacy direct-call seam.  The top-level targeting solver overwrites the
    // launch mass with ``estimate_mass_at_cutoff_kg`` from the rocket
    // capability.  Zero means unavailable; a nominal 100 kg default would be
    // fabricated output (Rule #36/#37).
    Scalar payload_mass_kg = 0.0;
    MissionConstraints constraints;

    // Real propulsive capability of the rocket (filled from the resolved
    // preset). Drives the ΔV reachability gate per shape — `valid == false`
    // ⇒ the gate is skipped (no fabricated verdict, Rule #36).
    RocketCapability rocket;
};

// ---------------------------------------------------------------------------
// Approximate KPIs derived from a Lambert vacuum trajectory.
//
// `rocket` (optional) supplies the BOOST axial-load term of max-G (rocket T/W).
// An invalid / default capability ⇒ only the Allen-Eggers re-entry deceleration
// term is used — no fabricated boost load (Rule #36).
// ---------------------------------------------------------------------------
TrajectoryKPIs estimate_kpis_from_lambert(
    const LambertOutput& lam,
    const RocketCapability& rocket = RocketCapability{});

// ---------------------------------------------------------------------------
// Build the three canonical ballistic solutions.
// ---------------------------------------------------------------------------
std::vector<TrajectorySolution> design_ballistic_triplet(const DesignerInput& in);

}  // namespace jihad::mission
