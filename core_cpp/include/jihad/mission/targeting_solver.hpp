// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-006 @req SR-MIS-008
// CATEGORY: design_only

//
// jihad/mission/targeting_solver.hpp — High-level mission engagement
// dispatcher.
//
// Phase 3.5 — Mission Engagement Layer.
//
// Given `MissionSolverInputs` (rocket, launch site, target, environment,
// constraints, mission type), produces a list of candidate
// `TrajectorySolution`s. Internally dispatches on `MissionType`:
//
//   Ballistic       → Lambert solver (lofted/min-energy/depressed triplet)
//   Glide           → glide_solver  (Phase 3.5.2 — placeholder for now)
//   Cruise          → cruise_planner (Phase 3.5.2 — placeholder)
//   Intercept       → intercept_solver (Phase 3.5.2 — placeholder)
//   DataCollection  → data_collection_planner (Phase 3.5.2 — placeholder)
//
// The Phase 3.5.1 implementation completes the Ballistic+Stationary path
// (the SR-MIS-001 acceptance gate). Other mission types return a single
// solution flagged `feasible=false` with `infeasibility_reason` set, until
// 3.5.2 lands.
//
// Each returned `TrajectorySolution` carries:
//   * solver_hash (sha256 of canonicalized inputs) for audit trail.
//   * cep_predicted_m = 0.0 — populated later by Monte-Carlo runner.

#pragma once

#include "jihad/mission/lambert_ballistic.hpp"
#include "jihad/mission/types.hpp"

#include <string>
#include <vector>

namespace jihad::mission {

// ---------------------------------------------------------------------------
// solver_hash — deterministic short hash of inputs for audit trail.
// Implemented as FNV-1a 64-bit folded into hex (16 chars). Replaceable with
// a full SHA-256 once a portable implementation is wired in (Phase 3.5.6).
// Uses canonical text serialization to ensure cross-language parity.
// ---------------------------------------------------------------------------
std::string compute_solver_hash(const MissionSolverInputs& inputs);

// ---------------------------------------------------------------------------
// Top-level solve.
// ---------------------------------------------------------------------------
//   * Returns empty vector if inputs are invalid (e.g. rocket_model_id
//     missing). Caller treats this as 4xx-class error.
//   * Returns 1+ solutions otherwise. Each carries its own
//     feasible/reason flags so callers can render the full set in UI even
//     when some shapes are infeasible.
// ---------------------------------------------------------------------------
std::vector<TrajectorySolution> solve(const MissionSolverInputs& inputs);

// ---------------------------------------------------------------------------
// Validate constraints — returns infeasibility reason (empty on pass).
// Centralised so individual solvers don't duplicate constraint logic.
// ---------------------------------------------------------------------------
std::string check_constraints(const TrajectoryKPIs& kpis,
                                const MissionConstraints& cons);

// ---------------------------------------------------------------------------
// ΔV reachability — does the rocket have the propulsive budget to reach the
// burnout state a trajectory shape demands? (SR-MIS-011)
//
// This is the wiring that makes rocket DYNAMICS — not just launch/target
// geometry — drive feasibility. Without it the solver answers "what burnout
// state hits the target", never "can this rocket achieve it".
//
// Honesty (Rule #34): this is a first-order ADVISORY screen. The ideal ΔV is
// exact textbook Tsiolkovsky (Rule #19), but the burnout speed → required-ΔV
// step folds gravity + drag losses into one documented boost-efficiency
// factor. The authoritative feasibility is the Stage-4 6-DOF run. The screen's
// VALUE is that it is rocket-dependent: a weak rocket correctly fails a long
// shape, a strong one passes — which the geometry-only solver could never do.
// ---------------------------------------------------------------------------

// Ideal vacuum delta-V via staged Tsiolkovsky with inter-stage jettison.
// Adversarial-guarded (Rule #12): degenerate stages (Isp ≤ 0, prop ≤ 0,
// non-finite mass ratio) contribute 0 ΔV instead of NaN/Inf. Returns 0 when
// the capability is invalid/empty.
Scalar staged_delta_v_mps(const RocketCapability& cap);

// Estimate the physical stack mass [kg] when the vehicle reaches the requested
// burnout speed.  The calculation walks the same staged-Tsiolkovsky model used
// by ``staged_delta_v_mps`` and the same boost-efficiency assumption used by
// ``check_reachability``.  A cutoff inside a stage therefore preserves the
// unburned propellant instead of collapsing every solution to dry mass.
//
// Returns 0.0 when the capability is absent/malformed or the requested speed is
// unreachable.  Zero is the explicit "unavailable" sentinel on the legacy
// scalar wire; callers must never substitute a nominal vehicle mass.
[[nodiscard]] Scalar estimate_mass_at_cutoff_kg(
    Scalar burnout_speed_mps,
    const RocketCapability& cap);

struct ReachabilityResult {
    bool checked = false;            // false ⇒ no valid capability, gate skipped
    Scalar achievable_dv_mps = 0.0;  // ideal staged Tsiolkovsky ΔV
    Scalar required_dv_mps = 0.0;    // burnout speed ÷ boost efficiency
    Scalar margin_mps = 0.0;         // achievable − required
    bool reachable = true;           // true when not checked (no false verdict)
    std::string reason;              // set only when checked && !reachable
};

// Screen a required burnout speed against the rocket's ΔV budget.
// `burnout_speed_mps` is the inertial speed the Lambert solution needs at
// cutoff. Returns checked=false (reachable=true) when `cap.valid` is false so
// callers never surface a fabricated verdict (Rule #36).
[[nodiscard]] ReachabilityResult check_reachability(Scalar burnout_speed_mps,
                                      const RocketCapability& cap);

// Estimate the boost burnout altitude [m] — where powered flight ends and the
// ballistic coast begins. This REPLACES the former hardcoded 50 km, which made
// every trajectory (even a 3 km tactical shot) report a ~50 km apogee.
//
// Rocket-derived when capability is known: during boost the rocket ramps 0 →
// v_burnout over the total burn, so the mean climb ≈ ½·v_burnout·t_burn·(vertical
// fraction). Falls back to a range-scaled estimate when no capability is given
// (so a short-range shot still gets a realistic low burnout, not 50 km). Result
// is clamped to a physical window [50 m, 200 km]. Adversarial-guarded (Rule #12).
Scalar estimate_burnout_altitude_m(const RocketCapability& cap,
                                   Scalar ground_range_m);

// ---------------------------------------------------------------------------
// Conversion helpers (visible for binding + tests).
// ---------------------------------------------------------------------------

// Pull the LLA target out of a `TargetSpec` — only stationary/area/cruise
// targets have a deterministic aim-point. Moving targets return the
// initial position. DataCollectionGoal returns nullopt-equivalent (false).
struct AimPoint {
    Scalar lat_rad = 0.0;
    Scalar lon_rad = 0.0;
    Scalar alt_m = 0.0;
    bool valid = false;
    std::string reason;
};
AimPoint extract_aim_point(const TargetSpec& target);

// Convert a Lambert burnout state into a `LaunchParams` — pitch is the
// tower elevation needed for the burn-out flight-path angle (γ). For a
// vertical tower at sea level, pitch ≈ π/2 − γ; this works as an MVP.
LaunchParams burnout_to_launch_params(const LambertOutput& lambert,
                                       Scalar mass_at_cutoff_kg = 0.0);

}  // namespace jihad::mission
