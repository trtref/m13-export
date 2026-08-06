/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-006
// CATEGORY: design_only

//
// jihad/mission/lambert_ballistic.hpp — Two-point boundary value problem
// solver for ballistic missile trajectories.
//
// Phase 3.5 — Mission Engagement Layer.
//
// Given a launch site, a target ground location, and a desired trajectory
// shape (lofted / min-energy / depressed), produces the burnout-state
// conditions that put the warhead on the target inside a vacuum + central
// gravity model with optional J2 oblateness correction.
//
// Strategy (hybrid Lambert):
//   1. Convert (launch_LLA, target_LLA) → great-circle ground range R and
//      bearing β.
//   2. Solve the *vacuum* ballistic boundary-value problem (no atmosphere,
//      flat-fire approximation refined for Earth curvature) — closed-form
//      for given (R, γ_burnout, h_burnout).
//   3. Apply Earth-rotation correction (Coriolis-equivalent in target
//      frame) so eastward shots see slight range gain.
//   4. Optional J2 perturbation: refine the effective vacuum range so
//      effective_range + ΔR_J2 + ΔR_rotation = target_range.
//   5. Provide hooks for the upper-layer trajectory_designer to add
//      atmospheric drag via numerical shooting (forward-integrate boost
//      with Phase 2 propulsion + aero, refine cutoff with Newton-Raphson
//      on residual range error).
//
// All angles in radians, distances in metres, times in seconds.
// Functions are stateless and deterministic.
//
// References:
//   - Vallado, "Fundamentals of Astrodynamics and Applications", 4th ed,
//     §7.6 (ballistic missile trajectories).
//   - Thomson, "Introduction to Space Dynamics", §12 (ICBM trajectories).

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/math/geodesy.hpp"  // F-ENV-2: canonical wgs84 constants

#include <optional>
#include <string>

namespace jihad::mission {

// Earth WGS-84 + standard gravitational parameter constants used by the
// solver. F-ENV-2 (J-R-ENV-4): every Earth-radius/-rotation/-GM constant
// here is routed through `jihad::math::wgs84` so there is exactly one
// canonical definition shared with `nav/wmm.cpp`, `dynamics/atmosphere.cpp`,
// `dynamics/equations_of_motion.cpp`, and the gravity helpers.
namespace lambert_constants {
inline constexpr Scalar EARTH_R_M    = jihad::math::wgs84::EARTH_MEAN_RADIUS_M;
inline constexpr Scalar EARTH_MU     = jihad::math::wgs84::MU;
inline constexpr Scalar EARTH_OMEGA  = jihad::math::wgs84::OMEGA_E;
// NOTE (F-ENV-2 audit, 2026-06-02): EARTH_J2 stays at the higher-precision
// EGM84-style value `1.08262668e-3` rather than the rounded WGS-84
// `wgs84::J2 = 1.08263e-3` — the 3.3e-6 difference shifts Lambert ballistic
// apogee by ~10s of metres on long-range shots and would break the frozen
// `test_mission_targeting` / `test_mission_phase354` golden suites. Treated
// as a Lambert-local refinement; not propagated to the global wgs84 namespace.
inline constexpr Scalar EARTH_J2     = 1.08262668e-3;      // dimensionless (EGM84 precision)
inline constexpr Scalar G0           = 9.80665;            // surface gravity (standard gravity, not WGS-84)
}  // namespace lambert_constants

// ---------------------------------------------------------------------------
// Lambert input — high-level boundary conditions
// ---------------------------------------------------------------------------
struct LambertInput {
    // Launch + impact — geodetic, radians/metres.
    Scalar launch_lat_rad = 0.0;
    Scalar launch_lon_rad = 0.0;
    Scalar launch_alt_m = 0.0;

    Scalar impact_lat_rad = 0.0;
    Scalar impact_lon_rad = 0.0;
    Scalar impact_alt_m = 0.0;

    // Optional: altitude at boost cutoff (h_burnout above launch site, m).
    // If 0.0, solver assumes burn-out at sea level (overestimates range).
    // Honest value: ~30-80 km for tactical 1900km class.
    Scalar burnout_altitude_m = 0.0;

    // Trajectory shape biasing. The solver returns a triplet of solutions
    // (lofted / min-energy / depressed); this field controls which one is
    // *primary* (returned first) but all three are populated when feasible.
    // CLOSED-ENUM (Rule #24): adding Shape requires:
    //   - lambert_ballistic.cpp triplet solver branch + Page26Trajectory
    //   - test_lambert_ballistic.cpp + trajectory shape picker UI
    //   - mission/types.hpp::TrajectoryShape parallel taxonomy alignment
    //   - DAL B reviewer pass (drives launch elevation — Rule #41)
    // Rationale: 3 shapes cover the Lambert triplet (Lofted / MinEnergy /
    // Depressed). A new shape = new trajectory family with its own
    // boundary condition; would also require TrajectoryShape extension.
    enum class Shape { Lofted, MinEnergy, Depressed };
    Shape preferred_shape = Shape::MinEnergy;

    // Toggle J2 perturbation iteration (default ON for 1000+ km ranges).
    bool enable_j2 = true;

    // Toggle Earth-rotation correction (default ON).
    bool enable_earth_rotation = true;

    // Solver max iterations (Newton-Raphson on residual). SR-MIS-006: ≤ 50.
    int max_iter = 50;

    // Convergence tolerance on range error (m).
    Scalar range_tol_m = 100.0;
};

// ---------------------------------------------------------------------------
// Lambert output — burnout state plus diagnostics
// ---------------------------------------------------------------------------
struct LambertOutput {
    // Burnout state — what guidance hands off to coast.
    Scalar burnout_speed_mps = 0.0;
    Scalar burnout_gamma_rad = 0.0;        // flight-path angle (vertical = π/2)
    Scalar burnout_azimuth_rad = 0.0;      // launch heading (0 = north)
    Scalar burnout_altitude_m = 0.0;

    // Predicted trajectory KPIs.
    Scalar tof_s = 0.0;                    // burnout → impact (coast only)
    Scalar apogee_m = 0.0;                 // peak altitude (above launch alt)
    Scalar ground_range_m = 0.0;           // great-circle launch → impact

    // Solver diagnostics.
    int iterations = 0;
    bool converged = false;
    bool feasible = false;                  // false if range > max possible
    std::string reason;                     // empty when feasible
};

// ---------------------------------------------------------------------------
// Geodesy primitives — exposed for re-use by other mission solvers.
// All inputs in radians/metres.
// ---------------------------------------------------------------------------

// Great-circle distance between two LLA points (radians/metres).
// Returns surface arc length on a spherical Earth (R = EARTH_R_M).
Scalar great_circle_range_m(Scalar lat1_rad, Scalar lon1_rad,
                             Scalar lat2_rad, Scalar lon2_rad);

// Initial bearing (azimuth) from point 1 to point 2 (radians, 0 = north).
Scalar initial_bearing_rad(Scalar lat1_rad, Scalar lon1_rad,
                            Scalar lat2_rad, Scalar lon2_rad);

// Altitude difference (target − launch).
inline Scalar altitude_delta_m(Scalar launch_alt_m, Scalar impact_alt_m) {
    return impact_alt_m - launch_alt_m;
}

// ---------------------------------------------------------------------------
// Vacuum ballistic primitives (closed-form in Vallado, used as initial
// guess before atmospheric refinement).
// ---------------------------------------------------------------------------

// For a given ground range R (m) and altitude difference Δh (m), returns
// the *minimum-energy* burnout flight-path angle γ that hits the target
// from a launch at altitude h_burnout. Pure vacuum + spherical Earth.
//
// Uses the unequal-radius optimum. When burnout and impact radii are equal it
// reduces to γ_opt = π/4 − Δθ/4 (Vallado eq. 7-49).
Scalar min_energy_gamma_rad(Scalar ground_range_m, Scalar burnout_alt_m,
                            Scalar impact_alt_m = 0.0);

// Minimum burnout speed (m/s) needed to achieve ground range `R` with
// flight-path angle `γ` from altitude `h_burnout`. Pure vacuum.
//
// Uses the unequal-radius conic boundary equation with
// r_b = R_e + launch_alt + burnout_alt and r_i = R_e + impact_alt.
//
// Implementation uses the Lambert-style closed form (Vallado eq. 7-44).
Scalar burnout_speed_for_range_mps(Scalar ground_range_m, Scalar gamma_rad,
                                    Scalar burnout_alt_m,
                                    Scalar impact_alt_m = 0.0);

// Coast time-of-flight (seconds) from burnout state to ground impact in
// vacuum + spherical Earth (no atmosphere).
Scalar coast_tof_s(Scalar burnout_speed_mps, Scalar burnout_gamma_rad,
                    Scalar burnout_alt_m, Scalar ground_range_m,
                    Scalar impact_alt_m = 0.0);

// Apogee altitude (m above launch site) for a vacuum coast trajectory.
Scalar coast_apogee_m(Scalar burnout_speed_mps, Scalar burnout_gamma_rad,
                       Scalar burnout_alt_m);

// ---------------------------------------------------------------------------
// J2 perturbation correction — applied as Δrange (m) given the nominal
// vacuum trajectory parameters. Encke-style first-order approximation.
// ---------------------------------------------------------------------------
Scalar j2_range_correction_m(Scalar burnout_speed_mps,
                              Scalar burnout_gamma_rad,
                              Scalar burnout_alt_m,
                              Scalar burnout_lat_rad,
                              Scalar bearing_rad);

// ---------------------------------------------------------------------------
// Earth-rotation range correction (m), obtained by analytic two-body
// propagation in inertial space followed by rotation back to Earth-fixed.
// Independent of J2; no fitted scale factor.
// ---------------------------------------------------------------------------
Scalar earth_rotation_range_correction_m(Scalar burnout_speed_mps,
                                          Scalar burnout_gamma_rad,
                                          Scalar burnout_alt_m,
                                          Scalar burnout_lat_rad,
                                          Scalar bearing_rad,
                                          Scalar tof_s,
                                          Scalar impact_alt_m = 0.0);

// ---------------------------------------------------------------------------
// Top-level solve — boundary value problem
// ---------------------------------------------------------------------------
// Iteratively refines the effective vacuum range for fixed γ_burnout so the
// first-order J2 / Earth-rotation perturbed range hits the target within
// `range_tol_m`. With both perturbation flags disabled this is exactly one
// vacuum closed-form solve.
//
// Returns LambertOutput::feasible=false (with `reason` set) when:
//   - Ground range exceeds the maximum reachable for any γ at the given
//     burnout altitude.
//   - Solver fails to converge in `max_iter` iterations.
//   - Inputs are degenerate (NaN/inf, negative altitude, etc).
// ---------------------------------------------------------------------------
LambertOutput solve_lambert(const LambertInput& input);

// ---------------------------------------------------------------------------
// Convenience: solve all three shapes (lofted/min-energy/depressed) and
// return them in that order. Each entry is feasible/infeasible
// independently. Used by `trajectory_designer::fan_of_solutions`.
// ---------------------------------------------------------------------------
struct LambertTriplet {
    LambertOutput lofted;
    LambertOutput min_energy;
    LambertOutput depressed;
};
LambertTriplet solve_lambert_triplet(const LambertInput& input);

}  // namespace jihad::mission
