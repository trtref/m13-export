// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/launcher_registrations.cpp — Static-init registrations
// for every concrete `ILauncherModel` derived class (R7.21).
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-REG-001 SR-LAUNCH-FREEBODY-001
//
// =============================================================================
// What this file is
// =============================================================================
// Mirrors `core_cpp/src/gnc/algorithm_registrations.cpp` — every archetype
// declares itself via `JIHAD_REGISTER_LAUNCHER(Class, "id", .meta...)` so the
// pluginization registry is populated at static-init.
//
// **Order of registration is the order returned by
// `launcher_registry().list()`** — keep it aligned with `LAUNCHER_TAXONOMY.md`
// §3.1 (FreeBody first, then Rail, Tube, SoftTube, CanisterVLS, Silo, TEL,
// Tower, AircraftPylon, AircraftRail) so the wizard's 10-card picker order is
// deterministic.
//
// Adding a new archetype:
//   1. Add the `.cpp` file under
//   `core_cpp/src/sim/launchers/<id>_launcher.cpp`.
//   2. Add the source to `core_cpp/CMakeLists.txt` under `jihad_core_flight`.
//   3. Add the `#include "jihad/sim/launchers/<id>_launcher.hpp"` here.
//   4. Add `JIHAD_REGISTER_LAUNCHER(...)` block here in the canonical order.
//   5. Update `LAUNCHER_TAXONOMY.md` §3 + `BASELINE_REGISTRY.yaml` + tests.
//
// J-R7.21.4..12 each add exactly one `JIHAD_REGISTER_LAUNCHER(...)` block here.

#include "jihad/sim/launchers/aircraft_pylon_launcher.hpp"
#include "jihad/sim/launchers/aircraft_rail_launcher.hpp"
#include "jihad/sim/launchers/canister_vls_launcher.hpp"
#include "jihad/sim/launchers/free_body_launcher.hpp"
#include "jihad/sim/launchers/rail_launcher.hpp"
#include "jihad/sim/launchers/registry.hpp"
#include "jihad/sim/launchers/silo_launcher.hpp"
#include "jihad/sim/launchers/soft_launch_tube_launcher.hpp"
#include "jihad/sim/launchers/tel_launcher.hpp"
#include "jihad/sim/launchers/tower_launcher.hpp"
#include "jihad/sim/launchers/tube_launcher.hpp"

namespace jihad::sim::launchers {

// Force-link symbol — called from pybind11 module + tests to ensure the
// static-init registrations below are not dead-stripped by the linker
// (-Wl,--gc-sections eats unreferenced TUs in static libs). Defined in the
// same TU as the `JIHAD_REGISTER_LAUNCHER` calls so taking the symbol
// pulls everything in. Same trick as `force_link_algorithm_registrations()`
// in `core_cpp/src/gnc/algorithm_registrations.cpp`.
void force_link_launcher_registrations() {
  volatile int dummy = 0;
  (void)dummy;
}

// ===========================================================================
// 1. FREE BODY (R7.21.3 — degenerate identity, default for legacy parity)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    FreeBodyLauncher, "free_body", .display_name = "Free body",
    .description = "Degenerate identity launcher — instant 6-DOF, no "
                   "constraint. Default for legacy fleet replays.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #1)",
    .dal = ::jihad::gnc::DalLevel::D,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {},
    // J-LAUNCH-MODE-SSOT — degenerate identity launcher: valid in every mode.
    .applicable_launch_modes = {"ground", "air", "ship"},
    .param_schema = nlohmann::json::object());

// ===========================================================================
// 2. RAIL (R7.21.4 — 1-DOF rail constraint + Coulomb friction + tip-off)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    RailLauncher, "rail", .display_name = "Rail",
    .description = "1-DOF rail constraint with Coulomb friction, hold-down "
                   "(T/W < 1 freezes the rocket), and gravity-driven tip-off "
                   "pitch rate at exit. M270 MLRS / AIM-9 LAU-7 / sounding "
                   "rocket class.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #2) + "
                 "NAVAIR 01-AIM9 §3.4 + Carlucci & Jacobson §10.4",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — surface-launched archetype: ground only.
    .applicable_launch_modes = {"ground"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"rail_length_m", "rail_effective_length_m",
                                "rail_friction_coefficient"})},
        {"properties",
         nlohmann::json{
             {"rail_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.1},
                             {"maximum", 50.0},
                             {"description",
                              "Physical rail length (m). PHYSICAL_ENVELOPE: "
                              "launcher-rail-length-m."}}},
             {"rail_effective_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 50.0},
                             {"description",
                              "Effective rail length used for CG-exit "
                              "geometry (m). Must be ≤ rail_length_m."}}},
             {"rail_friction_coefficient",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Coulomb μ between shoe and rail. Default 0.10 "
                              "for steel-on-steel rail systems."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Empirical tip-off τ in Carlucci §10.4 form "
                              "ω_pitch ≈ g_perp × τ. Default 0.05 s "
                              "(AIM-9 LAU-7). Set to zero when distributed "
                              "rear-support handoff is enabled."}}},
             {"support_transition_length_m",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.0},
                  {"maximum", 50.0},
                  {"description",
                   "Final rail distance (m) over which rear-support "
                   "gravity tip-off is integrated. Zero disables the "
                   "distributed model."}}},
             {"support_station_from_nose_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 50.0},
                             {"description",
                              "Rear support axial station measured from the "
                              "vehicle nose (m). Required when transition "
                              "length is non-zero."}}},
             {"support_normal_force_bias",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Dimensionless additional rail-normal support "
                              "load applied during the distributed handoff."}}},
             {"support_friction_scale",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Multiplier applied to Coulomb rail friction "
                              "inside the distributed-support transition. "
                              "Default 1 preserves constant friction."}}},
             {"integration_mode",
              nlohmann::json{
                  {"type", "string"},
                  {"enum",
                   nlohmann::json::array(
                       {"semi_implicit_euler",
                        "legacy_gill_output_phase"})},
                  {"default", "semi_implicit_euler"},
                  {"description",
                   "Launcher integration contract. semi_implicit_euler is "
                   "the generic physical default. "
                   "legacy_gill_output_phase reproduces the recovered "
                   "output-before-Gill support phase for explicit "
                   "design/reference comparison only."}}},
             {"support_gravity_projection",
              nlohmann::json{
                  {"type", "string"},
                  {"enum", nlohmann::json::array(
                               {"full_vector",
                                "local_vertical_magnitude"})},
                  {"description",
                   "Distributed-support gravity projection. The local-"
                   "vertical policy is valid only with the explicit legacy "
                   "integration contract."}}},
             {"support_axial_aero_semantics",
              nlohmann::json{
                  {"type", "string"},
                  {"enum",
                   nlohmann::json::array(
                       {"physical_force",
                        "recovered_positive_coefficient_grid"})},
                  {"description",
                   "Signed plant axial force by default; the recovered "
                   "positive CAA grid is an explicit source-deck "
                   "compatibility contract."}}},
             {"support_pitch_attitude_semantics",
              nlohmann::json{
                  {"type", "string"},
                  {"enum",
                   nlohmann::json::array(
                       {"current_boundary",
                        "recovered_previous_boundary"})},
                  {"description",
                   "Current boundary attitude by default; the previous-"
                   "boundary value preserves the recovered output call "
                   "order."}}},
             {"support_pitch_reference_frame",
              nlohmann::json{
                  {"type", "string"},
                  {"enum",
                   nlohmann::json::array(
                       {"coordinate_relative", "launch_inertial"})},
                  {"description",
                   "Coordinate-relative by default; launch_inertial "
                   "reproduces a source deck whose support attitude is "
                   "evaluated in the inertial launch basis."}}},
             {"support_translation_constraint",
              nlohmann::json{
                  {"type", "string"},
                  {"enum",
                   nlohmann::json::array(
                       {"three_dimensional", "longitudinal_plane"})},
                  {"default", "three_dimensional"},
                  {"description",
                   "Platform lateral-guide contract during distributed "
                   "support handoff. three_dimensional preserves the full "
                   "translation vector; longitudinal_plane reacts the "
                   "crossrange component while retaining axial and "
                   "pitch-plane motion. This is a general rail-platform "
                   "property, independent of integration mode."}}},
             {"support_accelerometer_semantics",
              nlohmann::json{
                  {"type", "string"},
                  {"enum",
                   nlohmann::json::array(
                       {"executed_constraint_specific_force",
                        "free_body_force_over_mass"})},
                  {"default", "executed_constraint_specific_force"},
                  {"description",
                   "Accelerometer input while the rail owns the tick. The "
                   "default reports constraint-realized specific force. "
                   "free_body_force_over_mass reproduces source decks that "
                   "formed controller feedback from plant forces/mass and "
                   "excluded launcher reactions; it requires the explicit "
                   "legacy integration contract."}}},
             {"trigger",
              nlohmann::json{
                  {"type", "object"},
                  {"description",
                   "Rail release policy. Geometry still releases the vehicle "
                   "when the effective rail length is reached."},
                  {"properties",
                   nlohmann::json{
                       {"kind",
                        nlohmann::json{
                            {"type", "string"},
                            {"enum",
                             nlohmann::json::array(
                                 {"time", "exit_velocity",
                                  "thrust_to_weight"})}}},
                       {"threshold",
                        nlohmann::json{{"type", "number"},
                                       {"minimum", 0.0}}},
                       {"fallback_time_s",
                        nlohmann::json{{"type", "number"},
                                       {"minimum", 0.0},
                                       {"maximum", 60.0}}}}}}},
         }}});

// ===========================================================================
// 3. TUBE (R7.21.5 — 1-DOF tube + chamber-gas barrel pressure + friction)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    TubeLauncher, "tube", .display_name = "Tube",
    .description = "1-DOF tube with chamber-gas barrel pressure pulse, "
                   "Coulomb friction along bore, hold-down (T/W < 1 freezes), "
                   "and gravity-driven tip-off pitch rate at muzzle exit. "
                   "Hot-launch (Stinger FIM-92) and cold-launch (RPG-7, "
                   "60/81/120 mm mortar) systems supported.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #3) + "
                 "Raytheon Stinger brochure + RPG-7 Russian published spec",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — surface-launched archetype: ground only.
    .applicable_launch_modes = {"ground"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"tube_length_m", "tube_inner_diameter_m",
                                "barrel_pressure_peak_Pa"})},
        {"properties",
         nlohmann::json{
             {"tube_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.3},
                             {"maximum", 25.0},
                             {"description",
                              "Tube physical length (m). PHYSICAL_ENVELOPE: "
                              "launcher-tube-length-m."}}},
             {"tube_inner_diameter_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.04},
                             {"maximum", 2.5},
                             {"description",
                              "Tube inner diameter (bore) (m). Bore area "
                              "= π·D²/4 drives F_pressure. 0.04 m covers "
                              "RPG-7 (40 mm, smallest tactical tube)."}}},
             {"tube_friction_coefficient",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Coulomb μ between projectile and tube wall. "
                              "Default 0.05 (typically lower than rails)."}}},
             {"barrel_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 5.0e7},
                             {"description",
                              "Peak chamber gas pressure (Pa). Stinger ≈ "
                              "0.9 MPa; RPG-7 ≈ 11 MPa; 50 MPa upper bound "
                              "for any tactical tube system."}}},
             {"barrel_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 10.0},
                             {"description",
                              "Duration the barrel pressure stays at peak "
                              "(rectangular profile). Stinger ≈ 0.25 s."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Carlucci §10.4 τ. Tubes typically smaller "
                              "than rails (default 0.02 s)."}}},
         }}});

// ===========================================================================
// 4. SOFT-LAUNCH TUBE (R7.21.6 — eject motor → free fall → main ignition)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    SoftLaunchTubeLauncher, "soft_tube", .display_name = "Soft-launch tube",
    .description = "Eject motor pops the rocket out of a short tube at low "
                   "velocity; rocket coasts in free-fall a few metres; "
                   "main motor ignites at safe distance. Javelin / NLAW / "
                   "LOSAT / Predator SRAW class. Three-phase lifecycle: "
                   "Ignition (in tube) → Releasing (free fall) → Free "
                   "(main motor lit).",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #4) + "
                 "Lockheed Martin Javelin TM 9-1425",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — surface-launched archetype: ground only.
    .applicable_launch_modes = {"ground"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"tube_length_m", "tube_inner_diameter_m",
                                "main_ignition_distance_m"})},
        {"properties",
         nlohmann::json{
             {"tube_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.3},
                             {"maximum", 5.0},
                             {"description",
                              "Eject tube length (m). Javelin CLU = 1.10 m."}}},
             {"tube_inner_diameter_m",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.04},
                  {"maximum", 0.30},
                  {"description", "Tube bore (m). Javelin = 0.127 m."}}},
             {"tube_friction_coefficient",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Coulomb μ during eject phase. Default 0.05."}}},
             {"eject_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0e7},
                             {"description",
                              "Eject motor peak pressure (Pa). Low compared "
                              "to TubeLauncher (≤ 10 MPa upper bound)."}}},
             {"eject_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description", "Eject motor burn duration (s). "
                                             "Default 0.05 s (Javelin)."}}},
             {"main_ignition_distance_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 50.0},
                             {"description",
                              "Distance from tube exit at which main motor "
                              "ignites. Default 4.5 m (Javelin canonical)."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description",
                              "Gravity for free-fall integration. "
                              "Default 9.80665 m/s² (Earth standard)."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Carlucci §10.4 τ. Default 0.01 s — smaller "
                              "than RailLauncher's because the projectile "
                              "is far from the launcher when main lights."}}},
         }}});

// ===========================================================================
// 5. CANISTER / VLS (R7.21.7 — hot launch Mk 41 + cold launch Sylver/UVLS)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    CanisterVlsLauncher, "canister_vls", .display_name = "Canister / VLS",
    .description = "Vertical canister with mode dispatch. HOT mode (Mk 41 / "
                   "Mk 57 / Vertikalniy): main motor ignites inside canister, "
                   "exhaust vented through plenum, lid blows off at frangible "
                   "rupture pressure (~100 kPa), missile exits canister under "
                   "chamber pressure. COLD mode (Sylver SAAB A70 / Kalibr "
                   "UVLS / S-300/S-400): small eject motor in canister base "
                   "pushes missile vertically out at low velocity, missile "
                   "coasts in free-fall above canister, main motor lights at "
                   "safe altitude (~30 m).",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #5) + "
                 "NSWCDD-TR-91/162 Mk 41 VLS Engineering Documentation + "
                 "SAAB Sylver A70 brochure",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — vertical canister: ground cells (Mk 41 ashore) +
    // shipboard VLS. Not an air-launched archetype.
    .applicable_launch_modes = {"ground", "ship"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"canister_length_m",
                                "canister_inner_diameter_m", "launch_mode"})},
        {"properties",
         nlohmann::json{
             {"launch_mode",
              nlohmann::json{
                  {"type", "string"},
                  {"enum", nlohmann::json::array({"hot", "cold"})},
                  {"description",
                   "Hot = main motor in canister (Mk 41); "
                   "Cold = eject motor + free-fall above (Sylver)."}}},
             {"canister_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 15.0},
                             {"description",
                              "Canister height (m). Mk 41 strike = 7.93 m, "
                              "Sylver A70 = 7.0 m."}}},
             {"canister_inner_diameter_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.3},
                             {"maximum", 1.0},
                             {"description",
                              "Canister bore (m). Mk 41 = 0.635 m (25 in)."}}},
             {"tube_friction_coefficient",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.0},
                  {"maximum", 1.0},
                  {"description", "Coulomb μ inside canister. Default 0.03."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Carlucci §10.4 τ. Default 0.005 s — VLS "
                              "guidance is tighter than open rails."}}},
             {"chamber_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0e7},
                             {"description",
                              "Hot mode: main motor chamber pressure (Pa). "
                              "Mk 41 published = 4e5 Pa."}}},
             {"chamber_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 60.0},
                             {"description",
                              "Hot mode: chamber pressure pulse duration. "
                              "Mk 41 = 0.8 s."}}},
             {"lid_blow_pressure_Pa",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.0},
                  {"maximum", 1.0e7},
                  {"description",
                   "Hot mode: pressure at which canister lid "
                   "ruptures (Pa). Mk 41 frangible disk ~100 kPa."}}},
             {"eject_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0e7},
                             {"description",
                              "Cold mode: eject motor peak pressure (Pa). "
                              "Sylver ~200 kPa."}}},
             {"eject_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 5.0},
                             {"description",
                              "Cold mode: eject motor burn duration. "
                              "Sylver ~0.5 s."}}},
             {"main_ignition_altitude_m",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.0},
                  {"maximum", 200.0},
                  {"description",
                   "Cold mode: altitude above canister exit at "
                   "which main motor ignites. S-300 / Sylver ~30 m."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description",
                              "Gravity for free-fall integration. "
                              "Default 9.80665 m/s² (Earth standard)."}}},
         }}});

// ===========================================================================
// 6. SILO (R7.21.8 — first DAL-A launcher; strategic / nuclear class
//    cold-launch with eject piston + lid-open Erecting phase + ExternalCommand
//    canonical primary trigger)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    SiloLauncher, "silo", .display_name = "Strategic Silo",
    .description =
        "Strategic / nuclear-class cold-launch silo. Russian R-36 "
        "(SS-18 Satan), Sarmat (RS-28), Topol-M silo variant, "
        "Minuteman III. The first archetype to use the Erecting "
        "lifecycle phase (silo lid opens over ~2.5 s before eject "
        "piston fires). Cold-gas piston pushes missile up the silo "
        "to ~30 m/s exit; missile then coasts in free-fall above "
        "the silo top with main motor ignition at ~30 m altitude. "
        "FIRST archetype where ExternalCommand (RSO/launch-authority "
        "GO order) is the canonical primary trigger — the launcher "
        "will not transition Attached → Erecting without an explicit "
        "set_external_command(true) call. DAL A: deployment requires "
        "hardware interlocks (safe-arm device + RSO + range safety "
        "officer per Rule #2); the simulation model alone is not a "
        "flight asset.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #6) + START-II Annex "
                 "§III.B (cold launch envelope) + Carlucci §10.4",
    .dal = ::jihad::gnc::DalLevel::A,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — surface-launched archetype: ground only.
    .applicable_launch_modes = {"ground"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"silo_depth_m", "silo_inner_diameter_m"})},
        {"properties",
         nlohmann::json{
             {"silo_depth_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 10.0},
                             {"maximum", 50.0},
                             {"description",
                              "Silo depth (m). R-36 baseline = 32 m, "
                              "Minuteman III = ~24 m."}}},
             {"silo_inner_diameter_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 5.0},
                             {"description",
                              "Silo inner diameter (m). R-36 baseline = "
                              "3.0 m, Minuteman III = 1.8 m."}}},
             {"tube_friction_coefficient",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Coulomb μ inside silo. Default 0.02 — "
                              "smoother than tactical canisters."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Carlucci §10.4 τ. Default 0.003 s — "
                              "tightest of all archetypes."}}},
             {"silo_lid_open_duration_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 30.0},
                             {"description",
                              "Time to fully open silo lid (s). R-36 "
                              "published = 2.5 s (pyro bolt + hydraulic)."}}},
             {"eject_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0e7},
                             {"description",
                              "Cold-gas eject piston peak pressure (Pa). "
                              "R-36 baseline = 1.5e6 Pa."}}},
             {"eject_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 10.0},
                             {"description",
                              "Cold-gas pressure pulse duration. R-36 "
                              "baseline = 1.0 s."}}},
             {"main_ignition_altitude_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 10.0},
                             {"maximum", 200.0},
                             {"description",
                              "Altitude above silo top at which main motor "
                              "ignites. R-36 baseline = 30 m."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description",
                              "Gravity for free-fall integration. "
                              "Default 9.80665 m/s²."}}},
         }}});

// ===========================================================================
// 7. TEL (R7.21.9 — first archetype to use all 6 lifecycle states +
//    first archetype with time-varying body orientation during Erecting +
//    first archetype with INS alignment phase modeled in-line.
//    Iskander 9P78-1 / Pershing II / SCUD-B / HIMARS class)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    TelLauncher, "tel", .display_name = "Transporter-Erector-Launcher",
    .description =
        "Wheeled or tracked ground vehicle that carries the missile "
        "horizontally, erects it via a hydraulic ram, performs INS "
        "alignment, then ignites + releases. Industry examples: "
        "Russian Iskander 9P78-1 (SS-26 Stone), SCUD-B 9P117M Uragan "
        "(SS-1c), Pershing II MGM-31C (US, declassified), Topol-M "
        "road-mobile TEL (SS-27), HIMARS M142 (tactical scale). "
        "**First archetype to use ALL 6 lifecycle states**: "
        "Attached → Erecting → Aligned → Ignition → Releasing → "
        "Free. **First archetype with time-varying launcher "
        "orientation during Erecting** — the hydraulic ram rotates "
        "the rocket body from `start_erection_angle_deg` (typ 0° "
        "horizontal) to `target_erection_angle_deg` (typ 90° "
        "vertical) over `erection_time_s` (60-180 s). **First "
        "archetype with INS alignment phase** — after Erecting, "
        "the launcher remains stationary for `alignment_time_s` "
        "(~10 s) so the INS can settle before main ignition.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #7) + MIL-STD-810G "
                 "§514.7 (vibration regime) + IISS Military Balance 2018 "
                 "+ Carlucci §10.4",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — surface-launched archetype: ground only.
    .applicable_launch_modes = {"ground"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"rail_length_m", "erection_time_s"})},
        {"properties",
         nlohmann::json{
             {"rail_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 30.0},
                             {"description",
                              "Rail length (m). Iskander baseline = 7.0 m, "
                              "HIMARS ~5 m, Pershing II ~9 m."}}},
             {"tube_friction_coefficient",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.0},
                  {"maximum", 1.0},
                  {"description", "Coulomb μ on the rail. Default 0.05."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", 0.0},
                  {"maximum", 1.0},
                  {"description",
                   "Carlucci §10.4 τ. Default 0.010 s — moderate "
                   "(larger than silo due to mechanical hydraulics)."}}},
             {"start_erection_angle_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 89.0},
                             {"description",
                              "Erection start angle (deg from horizontal). "
                              "Default 0° (horizontal)."}}},
             {"target_erection_angle_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 90.0},
                             {"description",
                              "Erection target angle (deg from horizontal). "
                              "Default 90° (vertical). Must exceed start."}}},
             {"erection_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 10.0},
                             {"maximum", 600.0},
                             {"description",
                              "Hydraulic ram time horizontal→vertical (s). "
                              "Iskander published = 90 s, SCUD-B = "
                              "120-180 s, HIMARS = ~30 s."}}},
             {"alignment_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 600.0},
                             {"description",
                              "INS settling time after erection (s). "
                              "Default 10 s — INS-class dependent."}}},
             {"chamber_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0e8},
                             {"description",
                              "Main motor chamber pressure peak (Pa). "
                              "Default 5e5 Pa = 5 bar."}}},
             {"chamber_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 60.0},
                             {"description",
                              "Main motor chamber burn duration. "
                              "Default 3.0 s."}}},
             {"bore_diameter_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.05},
                             {"maximum", 3.0},
                             {"description",
                              "Effective bore diameter for pressure "
                              "force. Iskander 9M723 = 0.92 m."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description", "Gravity for in-rail dynamics. "
                                             "Default 9.80665 m/s²."}}},
         }}});

// ===========================================================================
// 8. TOWER (R7.21.10 — second DAL-A launcher; first archetype with
//    multi-engine count + first archetype with combined AND-trigger
//    [chamber_pressure AND T/W] + first archetype with swing-arm tip-
//    off contribution. Falcon 9 / Saturn V / Starship Super Heavy / SLS
//    / Atlas V class)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    TowerLauncher, "tower", .display_name = "Launch Tower",
    .description = "Vertical launch tower / mount holding a multi-engine "
                   "rocket on the pad. Engines ignite + build chamber pressure "
                   "while held down by hydraulic clamps, then release when "
                   "T/W >= threshold AND chamber pressure stable. Industry "
                   "examples: SpaceX Falcon 9 (9 Merlin), Starship Super "
                   "Heavy (33 Raptor), Saturn V (5 F-1), SLS (4 RS-25 + 2 "
                   "SRB), Atlas V, H3, Ariane 6. **Second DAL-A launcher** "
                   "in the registry — deployment requires LCC GO order + RSO "
                   "clear + manned crews evacuated + release interlocks "
                   "satisfied per Rule #2. "
                   "**First archetype with multi-engine count** (`num_engines` "
                   "1-33). **First archetype with combined AND-logic trigger** "
                   "— release requires BOTH chamber_pressure >= threshold "
                   "AND T/W >= t_w_release_threshold. **First archetype with "
                   "swing-arm tip-off contribution** — eccentric arm offset "
                   "produces second-order ω during Releasing.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #8) + SpaceX Falcon 9 "
                 "user guide rev 5 §3.2 (Aug 2020) + ULA Atlas V vehicle "
                 "reference §4 + NASA TM-X-58197 §3.4 (Saturn V Apollo)",
    .dal = ::jihad::gnc::DalLevel::A,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — surface-launched archetype: ground only.
    .applicable_launch_modes = {"ground"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required", nlohmann::json::array({"tower_height_m", "num_engines"})},
        {"properties",
         nlohmann::json{
             {"tower_height_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 10.0},
                             {"maximum", 200.0},
                             {"description",
                              "Tower clearance height above pad (m). "
                              "Falcon 9 baseline = 70 m, Saturn V = "
                              "~110 m, SLS = ~115 m."}}},
             {"bore_diameter_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.1},
                             {"maximum", 3.0},
                             {"description",
                              "Per-engine effective bore diameter (m). "
                              "Merlin 1D ~0.335 m, Raptor 2 ~1.3 m, "
                              "F-1 ~1.4 m."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Carlucci §10.4 τ. Default 0.020 s — "
                              "larger than tactical due to hydraulic "
                              "swing-arm coupling."}}},
             {"num_engines",
              nlohmann::json{{"type", "integer"},
                             {"minimum", 1},
                             {"maximum", 33},
                             {"description",
                              "Number of engines firing in unison. "
                              "Falcon 9 = 9, Saturn V = 5, Starship "
                              "Super Heavy = 33, SLS core = 4."}}},
             {"pre_ignition_align_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 600.0},
                             {"description",
                              "INS settle + final checks (T-N to T-0). "
                              "Falcon 9 = ~3 s, Saturn V = ~9 s."}}},
             {"chamber_pressure_per_engine_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0e6},
                             {"maximum", 3.0e7},
                             {"description",
                              "Per-engine peak chamber pressure (Pa). "
                              "Merlin 1D = ~9.7 MPa, Raptor 2 = ~30 MPa, "
                              "F-1 = ~7.0 MPa."}}},
             {"chamber_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 600.0},
                             {"description",
                              "Stage 1 burn duration. Falcon 9 = ~150 s, "
                              "Saturn V S-IC = ~160 s."}}},
             {"t_w_release_threshold",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.5},
                             {"maximum", 5.0},
                             {"description",
                              "Thrust-to-weight ratio at hold-down "
                              "release. Falcon 9 = ~1.3, Saturn V = "
                              "~1.13, SLS = ~1.5."}}},
             {"swing_arm_retraction_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 30.0},
                             {"description",
                              "Hydraulic swing-arm retraction duration. "
                              "Falcon 9 = ~0.6 s, Saturn V = ~10 s."}}},
             {"swing_arm_eccentric_offset_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Eccentric offset of swing-arm contact "
                              "point from centerline (m). Drives second-"
                              "order tip-off moment."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description",
                              "Gravity for dynamics. Default 9.80665 "
                              "m/s² (Earth standard)."}}},
         }}});

// ===========================================================================
// 9. AIRCRAFT PYLON (R7.21.11 — first AIR-launched archetype; first
//    archetype with non-zero initial velocity + carrier-frame ejector
//    impulse + carrier-orientation inheritance. AIM-120 / AGM-86 /
//    Hellfire / Mk 80 drop class)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    AircraftPylonLauncher, "aircraft_pylon",
    .display_name = "Aircraft Pylon (Drop)",
    .description = "Carriage-aircraft pylon drop-class release. Missile/bomb "
                   "hangs vertically below a wing/fuselage hardpoint; pilot "
                   "commands release; ejector cartridge fires a pyrotechnic "
                   "gas charge through small pistons that push the store DOWN "
                   "in carrier body frame at ~1.2-1.8 m/s (MIL-STD-8591 §5.4); "
                   "store coasts in carrier wake for ~0.5 s safe-separation "
                   "interval; main motor lights. Industry examples: AIM-120 "
                   "AMRAAM, AGM-86 ALCM, AGM-158 JASSM, Hellfire AGM-114, "
                   "Mk 82/Mk 84 GP bombs, Tomahawk BGM-109 CSRL. **First AIR-"
                   "launched archetype** in the registry. **First archetype "
                   "with non-zero initial velocity** — inherits "
                   "carrier_velocity_m_s at t=0. **First archetype with "
                   "carrier-frame ejector impulse** — ejector vector rotates "
                   "with carrier attitude (banked + pitched). **First "
                   "archetype with carrier-orientation inheritance** — rocket "
                   "quat at t=0 is carrier attitude + optional pylon cant.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #9) + MIL-STD-8591 "
                 "§5.4 (DoD design criteria, airborne stores) + AIAA "
                 "2014-1066 (Computational analysis of F-18 weapon "
                 "separation, 2014)",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — carrier-aircraft archetype: air-launched only.
    .applicable_launch_modes = {"air"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required", nlohmann::json::array({"carrier_velocity_m_s",
                                            "ejector_velocity_m_s"})},
        {"properties",
         nlohmann::json{
             {"carrier_velocity_m_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1000.0},
                             {"description",
                              "Carrier airspeed at release (m/s). "
                              "Typical strike envelope = 150-300 m/s. "
                              "0 = hovering / static drop tests."}}},
             {"carrier_heading_deg",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", -180.0},
                  {"maximum", 360.0},
                  {"description", "Carrier compass heading (deg)."}}},
             {"carrier_pitch_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", -90.0},
                             {"maximum", 90.0},
                             {"description",
                              "Carrier pitch attitude (deg). + = nose-up, "
                              "- = nose-down dive."}}},
             {"carrier_bank_deg",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", -180.0},
                  {"maximum", 180.0},
                  {"description", "Carrier roll/bank attitude (deg)."}}},
             {"release_pitch_offset_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", -30.0},
                             {"maximum", 30.0},
                             {"description",
                              "Pylon cant pitch offset (rocket attitude "
                              "vs carrier attitude)."}}},
             {"release_heading_offset_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", -30.0},
                             {"maximum", 30.0},
                             {"description", "Pylon cant heading offset."}}},
             {"ejector_velocity_m_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 20.0},
                             {"description",
                              "Ejector cartridge ΔV applied over "
                              "ejector_burn_time_s (m/s). MIL-STD-8591 "
                              "§5.4: 4-6 ft/s = 1.22-1.83 m/s typical."}}},
             {"ejector_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Ejector cartridge burn duration. ~35 ms "
                              "typical (pyrotechnic gas charge)."}}},
             {"coast_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 10.0},
                             {"description",
                              "Safe-separation coast time after ejector "
                              "burn, before main motor lights (~0.5 s "
                              "typical for tactical missiles)."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description",
                              "Gravity for coast-phase free-fall "
                              "integration."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Ejector cartridge asymmetry τ. Default "
                              "0.005 s tactical-grade."}}},
         }}});

// ===========================================================================
// 10. AIRCRAFT RAIL (R7.21.12 — LAST archetype; synthesis of
//     AircraftPylonLauncher's carrier-velocity inheritance + RailLauncher's
//     1-DOF rail traversal with chamber-pressure thrust. AIM-9 / AGM-65 /
//     R-73 / ASRAAM class)
// ===========================================================================

JIHAD_REGISTER_LAUNCHER(
    AircraftRailLauncher, "aircraft_rail",
    .display_name = "Aircraft Rail (Powered)",
    .description = "Rail-launched air-to-air missile from a short (~1 m) "
                   "launch rail under a wing/fuselage hardpoint. Main motor "
                   "ignites with the rocket still on the rail; rocket "
                   "accelerates along the rail under chamber-pressure thrust; "
                   "exits at ~15 m/s relative to the carrier; simulator owns "
                   "6-DOF dynamics. Industry examples: AIM-9 Sidewinder from "
                   "F-16/F-15 LAU-7, AIM-132 ASRAAM from Typhoon, R-73 Vympel "
                   "from MiG-29/Su-27, AGM-65 Maverick from A-10, Hellfire "
                   "AGM-114 rail variant from AH-64 Apache. **LAST archetype** "
                   "(#10 of 10) — closes the 10-archetype launcher taxonomy. "
                   "Synthesis of two prior patterns: AircraftPylonLauncher's "
                   "carrier-velocity inheritance + carrier-orientation "
                   "inheritance, plus RailLauncher's 1-DOF rail traversal "
                   "with chamber-pressure thrust + Coulomb friction + tip-off "
                   "τ. Differs from AircraftPylon: main motor ignites WHILE "
                   "on rail (no ejector). Differs from RailLauncher: non-zero "
                   "initial velocity (carrier-inherited) + carrier-frame rail "
                   "axis. Default trigger ExitVelocity 15 m/s per LAUNCHER_"
                   "TAXONOMY §5.2 + AIM-9 published.",
    .reference = "LAUNCHER_TAXONOMY.md §3.1 (archetype #10) + NAVAIR 01-AIM9 "
                 "Launcher Manual (publicly released) + AIM-9M missile fact "
                 "sheet (1995) + R-73 Almaz-Antey product sheet",
    .dal = ::jihad::gnc::DalLevel::B,
    .availability = ::jihad::gnc::AvailabilityStatus::Available,
    .required_capabilities = {}, .applicable_phases = {"boost"},
    // J-LAUNCH-MODE-SSOT — carrier-aircraft archetype: air-launched only.
    .applicable_launch_modes = {"air"},
    .param_schema = nlohmann::json{
        {"type", "object"},
        {"required",
         nlohmann::json::array({"carrier_velocity_m_s", "rail_length_m"})},
        {"properties",
         nlohmann::json{
             {"carrier_velocity_m_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1000.0},
                             {"description",
                              "Carrier airspeed at release (m/s). Typical "
                              "strike envelope = 150-300 m/s."}}},
             {"carrier_heading_deg",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", -180.0},
                  {"maximum", 360.0},
                  {"description", "Carrier compass heading (deg)."}}},
             {"carrier_pitch_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", -90.0},
                             {"maximum", 90.0},
                             {"description", "Carrier pitch attitude (deg)."}}},
             {"carrier_bank_deg",
              nlohmann::json{
                  {"type", "number"},
                  {"minimum", -180.0},
                  {"maximum", 180.0},
                  {"description", "Carrier roll/bank attitude (deg)."}}},
             {"release_pitch_offset_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", -30.0},
                             {"maximum", 30.0},
                             {"description",
                              "Rail cant pitch offset (rocket attitude "
                              "vs carrier attitude)."}}},
             {"release_heading_offset_deg",
              nlohmann::json{{"type", "number"},
                             {"minimum", -30.0},
                             {"maximum", 30.0},
                             {"description", "Rail cant heading offset."}}},
             {"rail_length_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.3},
                             {"maximum", 5.0},
                             {"description",
                              "Rail length (m). LAU-7 baseline = 1.0 m. "
                              "AGM-65 launchers ~1.5 m."}}},
             {"bore_diameter_m",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.05},
                             {"maximum", 0.5},
                             {"description",
                              "Nozzle/bore exit diameter (m). AIM-9 = "
                              "0.127 m, AGM-65 = 0.305 m, R-73 = 0.170 m."}}},
             {"tube_friction_coefficient",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Coulomb μ on the rail. Default 0.03 — "
                              "ball-bearing-slick (lower than ground "
                              "tactical rails)."}}},
             {"tip_off_time_constant_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 1.0},
                             {"description",
                              "Carlucci §10.4 τ. Default 0.005 s tactical-"
                              "grade."}}},
             {"chamber_pressure_peak_Pa",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0e6},
                             {"maximum", 5.0e7},
                             {"description",
                              "Main motor chamber pressure peak (Pa). "
                              "AIM-9 boost = ~10 MPa, AGM-65 = ~20 MPa."}}},
             {"chamber_burn_time_s",
              nlohmann::json{{"type", "number"},
                             {"minimum", 0.0},
                             {"maximum", 30.0},
                             {"description",
                              "Boost-phase motor burn duration (s). AIM-9 "
                              "= ~3 s, AGM-65 = ~5 s."}}},
             {"gravity_m_s2",
              nlohmann::json{{"type", "number"},
                             {"minimum", 1.0},
                             {"maximum", 20.0},
                             {"description", "Gravity for in-rail dynamics."}}},
         }}});

// ===========================================================================
// All 10 archetypes registered — taxonomy complete.
// ===========================================================================

} // namespace jihad::sim::launchers
