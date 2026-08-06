/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// @req SR-MIS-001 @req SR-MIS-002 @req SR-MIS-003 @req SR-MIS-004
// @req SR-MIS-005 @req SR-MIS-006 @req SR-MIS-007 @req SR-MIS-008
// CATEGORY: flight_essential

//
// jihad/mission/types.hpp — Mission Engagement Layer POD value types.
//
// Phase 3.5 — Mission Engagement Layer.
//
// These types flow between the targeting solver, trajectory designers,
// boost cutoff logic, footprint envelope generator and PIP predictor. They
// form the data contract that the pybind11
// bindings + FastAPI server + Vue UI all consume.
//
// Conventions (consistent with rest of the project):
//   * Angles in radians (suffix _rad), distances in metres (_m), time
//     in seconds (_s) unless explicitly named otherwise.
//   * Frames: NED (North-East-Down launch tangent), LLA (geodetic).
//   * Quaternions: scalar-first [w,x,y,z] in jihad::Vector4.
//   * No dynamic allocation in hot paths — std::vector used only for
//     polygon boundaries / waypoint chains (filled at solve() time).

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>
#include <cstddef>
#include <string>
#include <variant>
#include <vector>

namespace jihad::mission {

// ---------------------------------------------------------------------------
// Mission classification — chosen by Stage 2.1 in the wizard.
// Drives which solver branch in `targeting_solver` runs and which
// `TrajectoryShape`s are admissible.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding MissionType requires:
//   - mission/types.cpp::mission_type_name() switch + solver dispatch
//   - targeting_solver.cpp branch + wizard Stage 2.1 picker
//   - shared/schemas/enums/mission.yaml + TS codegen + Pydantic
//   - DAL B reviewer pass (drives entire mission-planning pipeline)
// Rationale: 5 types cover the operational mission taxonomy (Ballistic /
// Glide / Cruise / Intercept / DataCollection). A new type = new mission
// class with bespoke solver + admissible shapes + SR.
enum class MissionType {
    Ballistic,        // un-powered coast after boost; stationary target
    Glide,            // un-powered glide with L/D control
    Cruise,           // sustained powered flight following waypoints
    Intercept,        // closed-loop intercept of a moving target
    DataCollection,   // test flight (no impact target)
};

// CLOSED-ENUM (Rule #24): adding TrajectoryShape requires:
//   - mission/types.cpp::trajectory_shape_name() switch
//   - targeting_solver.cpp shape-specific solver branch
//   - trajectory_designer / fan-of-solutions UI (Stage 2.6)
//   - Lambert::Shape mirror enum for ballistic triplet
//   - DAL B reviewer pass (drives launch elevation via Rule #41 handoff)
// Rationale: 7 shapes cover the canonical trajectory family (Lofted /
// MinEnergy / Depressed for ballistic; Cruise / Glide / Vertical for
// mission-specific; Custom escape hatch for operator override). A new
// shape = new trajectory geometry with its own solver.
// Trajectory shape selected by trajectory_designer / fan-of-solutions UI.
enum class TrajectoryShape {
    Lofted,        // high apogee, long TOF (ballistic)
    MinEnergy,     // optimal γ for given range (ballistic)
    Depressed,     // low apogee, short TOF (ballistic)
    Cruise,        // level/cruise profile (cruise mission)
    Glide,         // glide profile (glide mission)
    Vertical,      // vertical / sounding (data-collection)
    Custom,        // operator-overridden
};

const char* mission_type_name(MissionType m) noexcept;
const char* trajectory_shape_name(TrajectoryShape s) noexcept;

// ---------------------------------------------------------------------------
// Launch site
// ---------------------------------------------------------------------------
struct LaunchSite {
    Scalar lat_rad = 0.0;
    Scalar lon_rad = 0.0;
    Scalar alt_m = 0.0;

    // Surface wind hint for the solver (caller's best estimate at T-0).
    // Refined dispersions live in `MissionEnvironment`.
    Vector3 surface_wind_ned = Vector3::Zero();

    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
};

// ---------------------------------------------------------------------------
// Target variants
// ---------------------------------------------------------------------------
struct StationaryTarget {
    Scalar lat_rad = 0.0;
    Scalar lon_rad = 0.0;
    Scalar alt_m = 0.0;
    Scalar cep_required_m = 100.0;   // SR-MIS-001 acceptance gate
    std::string facility;             // free-text descriptor
};

// CLOSED-ENUM (Rule #24): adding MovingVehicle requires:
//   - moving-target dynamics model selection (maneuverability prior)
//   - Stage 2.5 target picker UI + Pydantic schema
//   - DAL B reviewer pass (drives intercept guidance prior — maneuverability)
// Rationale: 4 kinds (Aircraft / Missile / Ground / Ship) cover the
// operational moving-target taxonomy. A new value = new platform class
// with bespoke maneuverability defaults.
enum class MovingVehicle {
    Aircraft,
    Missile,
    Ground,
    Ship,
};

struct MovingTarget {
    Scalar init_lat_rad = 0.0;
    Scalar init_lon_rad = 0.0;
    Scalar init_alt_m = 0.0;
    Scalar speed_mps = 0.0;
    Scalar heading_rad = 0.0;
    Scalar maneuverability_g = 0.0;     // max turn-G of target
    MovingVehicle vehicle = MovingVehicle::Aircraft;
};

// CLOSED-ENUM (Rule #24): adding AreaShape requires:
//   - area-target geometry decoding + intersection check
//   - Stage 2.5 area-target picker UI + Pydantic schema
//   - DAL B reviewer pass (drives area-coverage compliance)
// Rationale: 3 shapes (Circle / Polygon / Rectangle) cover the standard
// geographic area-target taxonomy. A new value = new geometry primitive
// (e.g. Spline, Ellipse) with its own intersection test.
enum class AreaShape {
    Circle,
    Polygon,
    Rectangle,
};

struct AreaTarget {
    AreaShape shape = AreaShape::Circle;
    // For circle:    [center_lat_rad, center_lon_rad, radius_m]
    // For polygon:   flat list of [lat_rad, lon_rad] pairs (pairs of 2)
    // For rectangle: [center_lat_rad, center_lon_rad, half_width_m, half_height_m]
    std::vector<Scalar> geometry;
};

struct CruiseWaypoints {
    // Each waypoint: Vector3{lat_rad, lon_rad, alt_m}
    std::vector<Vector3> waypoints_lla;
    Scalar cruise_alt_m = 0.0;
    Scalar cruise_mach = 0.0;
};

// CLOSED-ENUM (Rule #24): adding DataCollectionKind requires:
//   - data-collection test profile selection + stopping criteria
//   - Stage 2.5 test-flight picker UI + Pydantic schema
//   - DAL B reviewer pass (drives pre-flight release conditions)
// Rationale: 3 kinds (Boost / FullEnvelope / Endurance) cover the
// standard development-test taxonomy. A new value = new test campaign
// type with its own measurement-goal vocabulary.
enum class DataCollectionKind {
    Boost,
    FullEnvelope,
    Endurance,
};

struct DataCollectionGoal {
    DataCollectionKind test_kind = DataCollectionKind::FullEnvelope;
    std::vector<std::string> measurement_goals;  // "max-Q", "max-G", "apogee"...
};

using TargetSpec = std::variant<StationaryTarget, MovingTarget, AreaTarget,
                                CruiseWaypoints, DataCollectionGoal>;

// ---------------------------------------------------------------------------
// Launch parameters — what the rocket actually executes
// ---------------------------------------------------------------------------
struct LaunchParams {
    // Tower geometry (immutable once Stage 2.10 frozen).
    // pitch_rad: 0 = vertical (straight up), π/2 = horizontal.
    Scalar pitch_rad = 0.0;
    // azimuth_rad: 0 = north, π/2 = east (compass).
    Scalar azimuth_rad = 0.0;
    Scalar initial_speed_mps = 0.0;     // typically 0 for static tower

    // Boost-cutoff conditions chosen by the solver. Used downstream by
    // guidance to detect when to hand off to coast/terminal.
    Scalar t_cutoff_s = 0.0;
    Scalar v_cutoff_mps = 0.0;
    Scalar gamma_cutoff_rad = 0.0;       // flight-path angle at cutoff
    Scalar mass_at_cutoff_kg = 0.0;
};

// ---------------------------------------------------------------------------
// Per-trajectory KPIs
// ---------------------------------------------------------------------------
struct TrajectoryKPIs {
    Scalar tof_s = 0.0;
    Scalar range_m = 0.0;
    Scalar apogee_m = 0.0;
    Scalar max_q_pa = 0.0;
    Scalar max_g = 0.0;
    Scalar max_heating_w_m2 = 0.0;
};

// ---------------------------------------------------------------------------
// Solution returned by targeting_solver
// ---------------------------------------------------------------------------
struct TrajectorySolution {
    TrajectoryShape shape = TrajectoryShape::MinEnergy;
    LaunchParams launch;
    TrajectoryKPIs kpis;

    // Filled by Monte Carlo (`mc/run`); 0.0 means not yet validated.
    Scalar cep_predicted_m = 0.0;

    // ΔV reachability screen (real, rocket-based — set when the solver was
    // given a valid RocketCapability). `dv_checked == false` ⇒ no capability
    // was supplied, so these are unset and the gate did not run (Rule #36 —
    // the UI must show "unavailable", never a fabricated margin).
    bool dv_checked = false;
    Scalar achievable_dv_mps = 0.0;     // staged Tsiolkovsky ideal ΔV
    Scalar required_dv_mps = 0.0;       // burnout speed + boost losses
    Scalar dv_margin_mps = 0.0;         // achievable − required (>0 ⇒ reachable)

    bool feasible = false;
    std::string infeasibility_reason;   // empty when feasible=true

    // sha256(serialized inputs) — appears in mission.yaml + audit log
    // (set by targeting_solver after solve() completes).
    std::string solver_hash;
};

// ---------------------------------------------------------------------------
// Reachable footprint envelope
// ---------------------------------------------------------------------------
struct Footprint {
    // Boundary polygon of the reachable impact zone, NED frame relative
    // to launch site. Closed polygon (first == last point not required).
    std::vector<Vector3> reachable_polygon_ned;
    Vector3 launch_ned = Vector3::Zero();
    Scalar max_range_m = 0.0;
    Scalar min_range_m = 0.0;

    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
};

// ---------------------------------------------------------------------------
// PIP (Predicted Impact Point) — live state during flight
// ---------------------------------------------------------------------------
struct PIPState {
    Scalar t_s = 0.0;
    Vector3 pip_ned = Vector3::Zero();
    Matrix3 covariance_ned = Matrix3::Zero();   // 3-σ ellipse derived
    Scalar time_to_impact_s = 0.0;
    Scalar range_remaining_m = 0.0;
    Scalar pip_error_to_nominal_m = 0.0;        // |PIP − target|

    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
};

// ---------------------------------------------------------------------------
// Mission constraints (Stage 2.8) — solver discards solutions that violate
// these regardless of physical feasibility.
// ---------------------------------------------------------------------------
struct MissionConstraints {
    Scalar max_q_pa = 1.0e6;             // dynamic pressure limit
    Scalar max_g = 50.0;                 // structural G limit
    Scalar max_heating_w_m2 = 1.0e9;     // aerothermal limit
    Scalar geofence_radius_m = 0.0;      // 0 = disabled
};

// ---------------------------------------------------------------------------
// Mission environment (Stage 2.7)
// ---------------------------------------------------------------------------
struct MissionEnvironment {
    Vector3 wind_ned = Vector3::Zero();         // mean steady wind
    Scalar density_factor = 1.0;                // multiplier on standard atmosphere
    Scalar temperature_offset_K = 0.0;          // ISA deviation

    EIGEN_MAKE_ALIGNED_OPERATOR_NEW
};

// ---------------------------------------------------------------------------
// Rocket propulsive capability — the physics the targeting solver needs to
// answer "can THIS rocket reach the burnout state a trajectory shape demands?"
//
// Filled by the FastAPI layer from the resolved rocket preset (real catalog
// mass + thrust-curve impulse + Isp), NOT hand-entered. Per-stage so the
// staged-Tsiolkovsky ΔV (with inter-stage jettison) is computed correctly —
// a single-stack roll-up under-estimates ΔV for multi-stage rockets and would
// wrongly flag reachable shapes as infeasible.
//
// `valid == false` (e.g. capability could not be resolved) ⇒ the solver
// SKIPS the reachability gate rather than fabricating a verdict (Rule #36).
// ---------------------------------------------------------------------------
struct RocketStageCapability {
    Scalar dry_mass_kg = 0.0;          // jettisoned at stage separation
    Scalar propellant_mass_kg = 0.0;   // consumed during this stage's burn
    Scalar isp_s = 0.0;                // effective specific impulse [s]
    Scalar burn_time_s = 0.0;          // burn duration [s] (for gravity loss)
};

struct RocketCapability {
    std::vector<RocketStageCapability> stages;  // ordered booster → upper
    Scalar payload_mass_kg = 0.0;      // terminal mass that flies to target
    bool valid = false;                // false ⇒ reachability gate skipped
};

// ---------------------------------------------------------------------------
// Inputs aggregated by FastAPI from the wizard before calling solve()
// ---------------------------------------------------------------------------
struct MissionSolverInputs {
    std::string rocket_model_id;
    LaunchSite launch_site;
    TargetSpec target;
    MissionEnvironment env;
    MissionConstraints constraints;
    MissionType mission_type = MissionType::Ballistic;

    // Real propulsive capability of `rocket_model_id` (filled server-side).
    // Drives the ΔV reachability gate in the ballistic solver. Empty/invalid
    // ⇒ gate skipped (no fabricated feasibility — Rule #36).
    RocketCapability rocket;
};

// ---------------------------------------------------------------------------
// Monte-Carlo configuration (parity with py_glue/m13_py/mc_runner.py)
// User-facing knobs are exposed via web UI's McConfigPanel.vue.
// ---------------------------------------------------------------------------
struct MCDispersions {
    Scalar wind_sigma_mps = 5.0;             // 3-axis Gaussian σ
    Scalar aero_coeff_pct = 15.0;            // uniform ± % on Cd/CL/Cm
    Scalar mass_sigma_pct = 5.0;
    Scalar thrust_sigma_pct = 8.0;
    Scalar cg_offset_cm = 2.0;               // uniform ±cm (3-axis)
    Scalar gps_dropout_max_s = 10.0;
    Scalar imu_bias_sigma_dps = 0.5;
    Scalar launch_pitch_sigma_deg = 0.5;
    Scalar launch_heading_sigma_deg = 0.5;
};

// CLOSED-ENUM (Rule #24): adding StoppingRule requires:
//   - Monte-Carlo runner termination criterion branch
//   - test_mc_runner.py + Stage 2.9 MC config UI
//   - DAL D reviewer pass (design-time CEP estimation; not flight-critical)
// Rationale: 2 rules cover the canonical MC stopping criteria (Fixed
// n_runs / AdaptiveCEP convergence). A new value = new statistical
// stopping criterion (e.g. variance-bound, time-budget).
enum class StoppingRule {
    Fixed,         // run exactly n_runs
    AdaptiveCEP,   // stop when CEP_90 CI is within ±adaptive_cep_ci_pct
};

struct MCConfig {
    int n_runs = 1000;
    int seed = 42;
    int workers = 4;
    Scalar duration_s = 30.0;
    Scalar dt = 0.01;
    MCDispersions dispersions;
    StoppingRule stopping_rule = StoppingRule::Fixed;
    Scalar adaptive_cep_ci_pct = 5.0;        // ±5% confidence interval target
};

}  // namespace jihad::mission
