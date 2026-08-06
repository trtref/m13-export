// SPDX-License-Identifier: Apache-2.0
// @req SR-GNC-007
// algorithm_registrations.cpp — Static registration of all GNC algorithms (R3.2.3).
//
// This file uses JIHAD_REGISTER_* macros to register every existing algorithm
// into the global registries. The UI discovers them via /api/algorithms/list.
//
// Adding a new algorithm: add one JIHAD_REGISTER_* call here (or in the
// algorithm's own .cpp file). The UI picks it up automatically.
//
// CATEGORY: design_only
// J-AUDIT-GREEN (2026-07-04) — retagged flight_optional → design_only and
// moved to jihad_core_design: the manual control registrations construct
// LqrController(LqrControllerParams) + HInfControllerParams::make_lqg_default()
// (throwing design-only ctors, J-R7.3.4b), and no flight TU consumes the
// registries — the board dispatches via its own static tables
// (embedded/firmware/flight_bindings.cpp).

#include "jihad/gnc/registry.hpp"

// Guidance laws
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/optimal_pn_guidance.hpp"
#include "jihad/gnc/pure_pursuit_guidance.hpp"
#include "jihad/gnc/bang_bang_guidance.hpp"
#include "jihad/gnc/sliding_mode_guidance.hpp"
#include "jihad/gnc/impact_angle_guidance.hpp"
#include "jihad/gnc/clos_guidance.hpp"
#include "jihad/gnc/igc_guidance.hpp"

// Controllers
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/lqr_controller.hpp"
#include "jihad/gnc/linear_mpc_controller.hpp"
#include "jihad/gnc/sliding_mode_controller.hpp"
#include "jihad/gnc/h_infinity_controller.hpp"
#include "jihad/gnc/three_loop_autopilot.hpp"
#include "jihad/gnc/indi_autopilot.hpp"
#include "jihad/gnc/l1_adaptive_controller.hpp"
#include "jihad/gnc/sdre_controller.hpp"

// Navigation
#include "jihad/gnc/navigation.hpp"

// Allocation
#include "jihad/gnc/allocation.hpp"

using namespace jihad::gnc;

// Force-link symbol — called from pybind11 module to ensure registrations
// are not dead-stripped by the linker.
namespace jihad::gnc {
void force_link_algorithm_registrations() {
    // Intentionally empty — the side effect is that this TU gets linked.
    volatile int dummy = 0;
    (void)dummy;
}
}  // namespace jihad::gnc

// ===========================================================================
// GUIDANCE REGISTRATIONS (14)
// ===========================================================================

JIHAD_REGISTER_GUIDANCE(PassthroughGuidance, "passthrough",
    .display_name = "Passthrough",
    .description = "Passes outer command through unchanged — debug only.",
    .reference = "",
    .dal = DalLevel::D,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"boost", "coast", "terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::Dynamic,
    .guidance_output_composition = GuidanceOutputComposition::None,
    .guidance_reference_output_domain = GuidanceOutputDomain::Dynamic,
    .guidance_reference_role = GuidanceReferenceRole::None,
    .normative_quantities = {}
);

JIHAD_REGISTER_GUIDANCE(BallisticGuidance, "ballistic",
    .display_name = "Ballistic velocity alignment",
    .description = "Velocity-aligned attitude with no trajectory-shaping objective.",
    .reference = "Zarchan ch. 12",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"boost", "coast", "terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_reference_role = GuidanceReferenceRole::StabilizationObjective,
    .normative_quantities = {"body_x_velocity_alignment"}
);

JIHAD_REGISTER_GUIDANCE(PitchProgramGuidance, "pitch-program",
    .display_name = "Pitch program",
    .description = "Open-loop pitch program (boost phase only).",
    .reference = "Zarchan ch. 2",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"boost"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_reference_role = GuidanceReferenceRole::SetpointProfile,
    .normative_quantities = {"pitch_angle_profile_deg"}
);

JIHAD_REGISTER_GUIDANCE(Waypoint3DGuidance, "waypoint-3d",
    .display_name = "Waypoint-3D",
    .description = "3D waypoint follower with cross-track / along-track gains.",
    .reference = "Zarchan ch. 3",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"K_p", {{"type", "number"}, {"minimum", 0.1}, {"maximum", 10.0}, {"default", 1.5}}},
        {"accel_cmd_max", {{"type", "number"}, {"minimum", 10}, {"maximum", 500}, {"default", 50}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::PrescribedGeometricPath,
    .normative_quantities = {"waypoint_position_ned_m"}
);

JIHAD_REGISTER_GUIDANCE(ProportionalNavigationGuidance, "pn",
    .display_name = "PN",
    .description = "Proportional Navigation (terminal homing).",
    .reference = "Zarchan ch. 4",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"n_gain", {{"type", "number"}, {"minimum", 2.0}, {"maximum", 6.0}, {"default", 4.0}}},
        {"use_apn", {{"type", "boolean"}, {"default", false}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}
);

// R3.15 Type-2 follow-up: AugmentedPnGuidance is a distinct subclass that
// forces ``use_apn=true`` and reports ``name() == "apn"`` — closes the
// vaporware where "apn" registered the bare PN class.
JIHAD_REGISTER_GUIDANCE(AugmentedPnGuidance, "apn",
    .display_name = "APN",
    .description = "Augmented PN with target-acceleration compensation.",
    .reference = "Zarchan ch. 5",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"n_gain", {{"type", "number"}, {"minimum", 2.0}, {"maximum", 6.0}, {"default", 4.0}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}
);

JIHAD_REGISTER_GUIDANCE(OptimalPnGuidance, "optimal-pn",
    .display_name = "Optimal PN",
    .description = "Optimal-control PN derived from Riccati equation.",
    .reference = "Bryson 1969 / Ben-Asher 1998",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"n_prime", {{"type", "number"}, {"minimum", 2.0}, {"maximum", 6.0}, {"default", 3.0}}},
        {"t_go_floor_s", {{"type", "number"}, {"minimum", 0.01}, {"maximum", 1.0}, {"default", 0.05}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}
);

JIHAD_REGISTER_GUIDANCE(PurePursuitGuidance, "pure-pursuit",
    .display_name = "Pure Pursuit",
    .description = "Direct line-of-sight pursuit — coast/terminal.",
    .reference = "Yanushevsky ch. 3",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m"}
);

JIHAD_REGISTER_GUIDANCE(PurePursuitGuidance, "lead-collision",
    .display_name = "Lead Collision",
    .description = "Constant-bearing collision course (head-on intercept).",
    .reference = "Yanushevsky ch. 3",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m"}
);

JIHAD_REGISTER_GUIDANCE(ClosGuidance, "clos",
    .display_name = "CLOS / Beam Rider",
    .description = "Command Line-Of-Sight (beam riding).",
    .reference = "Garnell ch. 9",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}
);

JIHAD_REGISTER_GUIDANCE(IgcGuidance, "igc",
    .display_name = "IGC (Integrated Guidance & Control)",
    .description = "Integrated Guidance & Control — terminal coupled loop.",
    .reference = "Shtessel ch. 5",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed |
                               GuidanceOutputDomain::AngularAccelerationBody,
    .guidance_output_composition = GuidanceOutputComposition::Alternatives,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}
);

JIHAD_REGISTER_GUIDANCE(BangBangGuidance, "bang-bang",
    .display_name = "Bang-Bang RCS",
    .description = "Saturated 2-state guidance for high-g engagement.",
    .reference = "Wertz ch. 18",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"rcs"},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m"}
);

JIHAD_REGISTER_GUIDANCE(SlidingModeGuidance, "sliding-mode-guidance",
    .display_name = "Sliding-Mode Terminal",
    .description = "Sliding-mode guidance law (Slotine-Li terminal homing).",
    .reference = "Yanushevsky ch. 7",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"terminal"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "line_of_sight_rate_rad_s"}
);

JIHAD_REGISTER_GUIDANCE(ImpactAngleGuidance, "impact-angle",
    .display_name = "Impact-Angle Control",
    .description = "Terminal guidance with impact-angle constraint.",
    .reference = "Ryoo-Cho-Tahk 2005",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {"seeker"},
    .applicable_phases = {"terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"desired_impact_angle_deg", {{"type", "number"}, {"minimum", -90}, {"maximum", 90}, {"default", -70}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed,
    .guidance_output_composition = GuidanceOutputComposition::Single,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "impact_angle_rad"}
);

// "lambert" is a Stage-2.6 ballistic PLANNING solver id (the two-impulse Lambert
// transfer is solved DESIGN-TIME — core_cpp/src/mission/lambert_ballistic.cpp +
// POST /api/mission/lambert), NOT a runtime steering law. At runtime an unpowered
// ballistic coast applies NO active steering, so the runtime equivalent is
// PassthroughGuidance. The registered factory class MUST stay in agreement with
// the Python runtime remap gnc_factories.py::_GUIDANCE_PLANNING_TO_RUNTIME
// {"lambert": "passthrough"} so any Rule #24 registry.create("lambert") dispatch
// returns passthrough — closing the F20 landmine. (Previously this registered
// Waypoint3DGuidance, diverging from the passthrough the runtime actually flies:
// a future registry.create() migration would have silently swapped the law.)
// Locked by test_algorithm_registry.cpp::LambertGuidanceAliasesPassthrough +
// test_run_endpoint_guidance_per_phase.py::test_lambert_coast_builds_passthrough.
//
// availability = Available (NOT Beta, F#4): there is no dedicated Lambert
// guidance class to "validate" — this is an alias to the fully-available
// PassthroughGuidance (same pattern as "lead-collision" → PurePursuitGuidance).
// "Beta" ("class exists but not fully validated") falsely implied a Lambert class
// under validation that never lands; the honest status of a working passthrough
// alias is Available, with the ballistic-coast caveat carried by the description.
JIHAD_REGISTER_GUIDANCE(PassthroughGuidance, "lambert",
    .display_name = "Lambert",
    .description = "Ballistic coast — no active steering at runtime; the "
                   "two-impulse Lambert transfer is solved design-time "
                   "(Stage 2.6 mission planning).",
    .reference = "Bate-Mueller-White ch. 5",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"coast"},
    .param_schema = nlohmann::json::object(),
    .guidance_output_domains = GuidanceOutputDomain::Dynamic,
    .guidance_output_composition = GuidanceOutputComposition::None,
    .guidance_reference_output_domain = GuidanceOutputDomain::Dynamic,
    .guidance_reference_role = GuidanceReferenceRole::PrescribedStateTrajectory,
    .normative_quantities = {"planned_position_ned_m", "planned_velocity_ned_m"}
);

// J-AIR.2.1 (G3) — unpowered equilibrium-glide range management. Holds the
// Sänger max-L/D flight-path angle (atan(1/(L/D))) during the unpowered descent
// of an air-dropped / boost-separated glide weapon, steering laterally toward
// the target bearing. Hands off to PN in the terminal phase via a
// PhaseDrivenGuidance schedule. Baseline anchor (Rule #19): Sänger range = L/D·h.
JIHAD_REGISTER_GUIDANCE(GlideGuidance, "glide",
    .display_name = "Glide (equilibrium L/D)",
    .description = "Unpowered equilibrium-glide range management — holds the "
                   "max-L/D flight-path angle (Sänger), cross-tracks to the "
                   "target. Coast/midcourse; PN takes the terminal endgame.",
    .reference = "Saenger equilibrium glide / Yanushevsky ch. 8",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"lift_drag_ratio", {{"type", "number"}, {"minimum", 0.5}, {"maximum", 10.0}, {"default", 3.0}}},
        {"k_gamma", {{"type", "number"}, {"minimum", 0.0}, {"maximum", 10.0}, {"default", 2.0}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed |
                               GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_output_composition = GuidanceOutputComposition::Alternatives,
    // Native design reference: attitude carries the authored flight-path-angle
    // and bearing profile.  Acceleration is an equivalent realization offered
    // to acceleration-tracking controller families.
    .guidance_reference_output_domain = GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_reference_role = GuidanceReferenceRole::SetpointProfile,
    .normative_quantities = {"flight_path_angle_rad", "bearing_rad"}
);

// J-AIR.3.1 (G4) — level / altitude-hold cruise to a waypoint. Holds a cruise
// (or sea-skim) altitude in straight-and-level flight (n ≈ 1 g), steering
// laterally toward the target bearing. Hands off to PN in the terminal phase.
// Baseline anchor (Rule #19): level cruise ⇒ load factor n ≈ 1 g (plan_cruise).
JIHAD_REGISTER_GUIDANCE(CruiseGuidance, "cruise",
    .display_name = "Cruise (altitude-hold)",
    .description = "Level / altitude-hold cruise to a waypoint (n ≈ 1 g), with "
                   "an optional sea-skim altitude. Coast/midcourse; PN takes "
                   "the terminal endgame.",
    .reference = "Level-flight cruise / Yanushevsky ch. 8",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"coast", "terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"cruise_altitude_m", {{"type", "number"}, {"minimum", 0.0}, {"maximum", 30000.0}, {"default", 0.0}}},
        {"sea_skim_altitude_m", {{"type", "number"}, {"minimum", 0.0}, {"maximum", 1000.0}, {"default", 0.0}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed |
                               GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_output_composition = GuidanceOutputComposition::Alternatives,
    .guidance_reference_output_domain = GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_reference_role = GuidanceReferenceRole::SetpointProfile,
    .normative_quantities = {"altitude_agl_m", "bearing_rad"}
);

// J-M130-FIX2 — boost climb setpoint law.  By default guidance authors the
// altitude objective and controller-compatible attitude/acceleration
// realizations; the selected control layer owns PID and fin actuation.  The
// explicitly configured direct-fin variant preserves the monolithic M130 path
// for airframes catalogued for it.  Program as boost, exit at burnout.
JIHAD_REGISTER_GUIDANCE(BoostAltHoldGuidance, "boost-alt-hold",
    .display_name = "Boost altitude setpoint (climb)",
    .description = "Boost-phase guidance setpoint for loft/altitude hold. The "
                   "selected controller owns closed-loop PID and fin actuation; "
                   "an explicit direct-fin legacy variant preserves the "
                   "monolithic M130 route. Exit at burnout.",
    .reference = "M130 _altitude_autopilot / Zarchan ch. 12 boost shaping",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"boost"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"boost_alt_hold_altitude_m", {{"type", "number"}, {"minimum", 0.0}, {"maximum", 30000.0}, {"default", 0.0}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AltitudeSetpoint |
                               GuidanceOutputDomain::AttitudeQuaternion |
                               GuidanceOutputDomain::AccelerationNed |
                               GuidanceOutputDomain::DirectFin,
    .guidance_output_composition = GuidanceOutputComposition::Alternatives,
    .guidance_reference_output_domain = GuidanceOutputDomain::AltitudeSetpoint,
    .guidance_reference_role = GuidanceReferenceRole::SetpointProfile,
    .normative_quantities = {"altitude_agl_m"}
);

// J-M130-FIX3 — biased proportional navigation with impact-angle constraint.
// A Bref bias integrator lofts the round from the instant this segment receives
// authority and decays into pure PN with the desired terminal flight-path angle.
// Program it first for an all-phases M130-style loft, or enter it later for a
// segment-entry terminal constraint. Needs a target (homing law).
JIHAD_REGISTER_GUIDANCE(PnBiasedGuidance, "pn-biased",
    .display_name = "Biased PN (impact-angle)",
    .description = "Biased proportional navigation with impact-angle "
                   "constraint (M130 pn2 mirror). A decaying bias integrator "
                   "(Bref) starts at command-authority entry, lofts the round, "
                   "then converges to pure PN at the desired terminal "
                   "flight-path angle. Applicable in all phases; needs a target.",
    .reference = "M130 pn2 (biased PN + impact angle) / Zarchan ch. 5-6",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {"boost", "midcourse", "terminal"},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"impact_angle_deg", {{"type", "number"}, {"minimum", -89.0}, {"maximum", 89.0}, {"default", -60.0}}},
        {"tau_bias_s", {{"type", "number"}, {"minimum", 0.1}, {"maximum", 60.0}, {"default", 15.0}}}
    }}},
    .guidance_output_domains = GuidanceOutputDomain::AccelerationNed |
                               GuidanceOutputDomain::AttitudeQuaternion,
    .guidance_output_composition = GuidanceOutputComposition::Alternatives,
    .guidance_reference_output_domain = GuidanceOutputDomain::AccelerationNed,
    .guidance_reference_role = GuidanceReferenceRole::TerminalConstraintSet,
    .normative_quantities = {"terminal_position_ned_m", "impact_angle_rad"}
);

// ===========================================================================
// CONTROL REGISTRATIONS (10)
// ===========================================================================

JIHAD_REGISTER_CONTROL(PassthroughAutopilot, "passthrough",
    .display_name = "Passthrough",
    .description = "Zero-moment control backend for ballistic/debug runs.",
    .reference = "",
    .dal = DalLevel::D,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object(),
    .control_guidance_input_domains = GuidanceOutputDomain::Dynamic,
    .control_guidance_input_priority = {},
    .control_guidance_compound_input_domains =
        GuidanceOutputDomain::Dynamic
);

JIHAD_REGISTER_CONTROL(PIDCascadeAutopilot, "pid-cascade",
    .display_name = "PID cascade",
    .description = "Cascaded PID (attitude -> rate).",
    .reference = "Ogata ch. 8",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"kp", {{"type", "number"}, {"minimum", 0}, {"default", 2.0}}},
        {"ki", {{"type", "number"}, {"minimum", 0}, {"default", 0.1}}},
        {"kd", {{"type", "number"}, {"minimum", 0}, {"default", 0.5}}}
    }}},
    .control_guidance_input_domains =
        GuidanceOutputDomain::AltitudeSetpoint |
        GuidanceOutputDomain::AttitudeQuaternion |
        GuidanceOutputDomain::AccelerationNed,
    .control_guidance_input_priority = {
        GuidanceOutputDomain::AltitudeSetpoint,
        GuidanceOutputDomain::AttitudeQuaternion,
        GuidanceOutputDomain::AccelerationNed},
    .control_guidance_compound_input_domains =
        GuidanceOutputDomain::Dynamic
);

JIHAD_REGISTER_CONTROL(ThreeLoopAutopilot, "three-loop",
    .display_name = "Three-loop",
    .description = "Garnell three-loop missile autopilot (acc + rate + damping).",
    .reference = "Garnell ch. 7",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object(),
    .control_guidance_input_domains = GuidanceOutputDomain::AccelerationNed,
    .control_guidance_input_priority = {
        GuidanceOutputDomain::AccelerationNed},
    .control_guidance_compound_input_domains =
        GuidanceOutputDomain::Dynamic
);

JIHAD_REGISTER_CONTROL(IndiAutopilot, "dynamic-inversion",
    .display_name = "Dynamic inversion",
    .description = "Incremental Nonlinear Dynamic Inversion (INDI).",
    .reference = "Sieberling 2010",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object(),
    .control_guidance_input_domains =
        GuidanceOutputDomain::AngularAccelerationBody,
    .control_guidance_input_priority = {
        GuidanceOutputDomain::AngularAccelerationBody},
    .control_guidance_compound_input_domains =
        GuidanceOutputDomain::Dynamic
);

// J-R7.6.5 — Manual registrations for controllers that require constructor
// params (make_default factories). Same pattern as allocation registrations.
// Previously all 5 were registered as PassthroughAutopilot (silent lie).
namespace {
const bool _ctrl_manual_reg = [] {
    AlgorithmMetadata m;
    const auto set_attitude_input_contract = [](AlgorithmMetadata& meta) {
        meta.control_guidance_input_domains =
            GuidanceOutputDomain::AttitudeQuaternion |
            GuidanceOutputDomain::AccelerationNed;
        meta.control_guidance_input_priority = {
            GuidanceOutputDomain::AttitudeQuaternion,
            GuidanceOutputDomain::AccelerationNed};
        // The Python/runtime factory wraps these attitude regulators in
        // AccelToAttitudeAutopilot. The possible union describes that
        // supported realization; the bare C++ registry factory remains
        // pinned below as the exact default contract.
        meta.control_default_guidance_input_domains =
            GuidanceOutputDomain::AttitudeQuaternion;
        meta.control_guidance_compound_input_domains =
            GuidanceOutputDomain::Dynamic;
        meta.control_default_guidance_compound_input_domains =
            GuidanceOutputDomain::Dynamic;
    };

    // LQR — requires LqrControllerParams (DARE solver needs A/B/Q/R).
    m = {}; m.id = "lqr"; m.display_name = "LQR";
    m.description = "Linear Quadratic Regulator (gain-scheduled per phase).";
    m.reference = "Stengel ch. 6";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    set_attitude_input_contract(m);
    control_registry().register_algorithm("lqr", m,
        [](const nlohmann::json&) -> std::unique_ptr<AutopilotBackend> {
            return std::make_unique<LqrController>(
                LqrControllerParams::make_default());
        });

    // Linear MPC — requires LinearMpcParams (horizon + A/B/Q/R).
    m = {}; m.id = "linear-mpc"; m.display_name = "Linear MPC";
    m.description = "Receding-horizon Linear MPC with input/state constraints.";
    m.reference = "Camacho ch. 4";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    set_attitude_input_contract(m);
    m.param_schema = nlohmann::json{{"type", "object"}, {"properties", {
        {"horizon", {{"type", "integer"}, {"minimum", 5}, {"maximum", 50}, {"default", 20}}}
    }}};
    control_registry().register_algorithm("linear-mpc", m,
        [](const nlohmann::json&) -> std::unique_ptr<AutopilotBackend> {
            return std::make_unique<LinearMpcController>(
                LinearMpcParams::make_default());
        });

    // Sliding-Mode Control — requires SlidingModeControllerParams.
    m = {}; m.id = "sliding-mode-control"; m.display_name = "Sliding-mode (SMC)";
    m.description = "Slotine-Li sliding-mode controller with boundary layer.";
    m.reference = "Khalil ch. 14";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    set_attitude_input_contract(m);
    control_registry().register_algorithm("sliding-mode-control", m,
        [](const nlohmann::json&) -> std::unique_ptr<AutopilotBackend> {
            return std::make_unique<SlidingModeController>(
                SlidingModeControllerParams::make_default());
        });

    // H-infinity — requires HInfControllerParams (LQG/LTR baseline).
    m = {}; m.id = "h-infinity"; m.display_name = "H-infinity";
    m.description = "H-infinity mixed-sensitivity controller (LQG/LTR baseline).";
    m.reference = "Skogestad ch. 9";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    set_attitude_input_contract(m);
    control_registry().register_algorithm("h-infinity", m,
        [](const nlohmann::json&) -> std::unique_ptr<AutopilotBackend> {
            return std::make_unique<HInfController>(
                HInfControllerParams::make_lqg_default());
        });

    // L1 Adaptive — SISO design-time tool, NOT an AutopilotBackend.
    // Registered for UI discovery only; factory throws on create().
    m = {}; m.id = "adaptive"; m.display_name = "Adaptive (SISO)";
    m.description = "L1 Adaptive Controller — SISO design-time tool, not a flight autopilot.";
    m.reference = "Hovakimyan ch. 2";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Experimental;
    m.control_guidance_input_domains = GuidanceOutputDomain::Dynamic;
    m.control_guidance_input_priority.clear();
    m.control_default_guidance_input_domains = GuidanceOutputDomain::Dynamic;
    m.control_guidance_compound_input_domains = GuidanceOutputDomain::Dynamic;
    m.control_default_guidance_compound_input_domains =
        GuidanceOutputDomain::Dynamic;
    control_registry().register_algorithm("adaptive", m,
        [](const nlohmann::json&) -> std::unique_ptr<AutopilotBackend> {
            JIHAD_THROW_OR_TRAP(std::runtime_error(
                "Control backend 'adaptive' (L1AdaptiveController) is a SISO "
                "design-time tool, not an AutopilotBackend. Wrap it in an MIMO "
                "adapter before plugging it into the closed-loop runner."));
            return nullptr;
        });

    // SDRE — State-Dependent Riccati Equation nonlinear regulator.
    // Path A (tabulated, mcu-safe): K(x) pre-computed offline and shipped as
    // a gain table. Path B (online, linux/accelerated only): bounded Kleinman
    // warm-start re-solved every `riccati_update_decimation` ticks (Rule #26).
    // NOT a catalog default (Rule #104); selectable in the wizard only.
    m = {}; m.id = "sdre"; m.display_name = "SDRE";
    m.description =
        "State-Dependent Riccati Equation nonlinear regulator (discrete SD-DRE; "
        "tabulated or bounded online solve). NOT a catalog default — selectable "
        "in the wizard only (Rule #104).";
    m.reference = "\xc3\x87imen 2008; Mracek & Cloutier 1998";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Experimental;
    set_attitude_input_contract(m);
    control_registry().register_algorithm("sdre", m,
        [](const nlohmann::json&) -> std::unique_ptr<AutopilotBackend> {
            return std::make_unique<SdreController>(
                SdreControllerParams::make_default());
        });

    return true;
}();
}  // namespace

// ===========================================================================
// NAVIGATION REGISTRATIONS (3 here + 2 design-only)
// ===========================================================================
// J-AUDIT-GREEN (2026-07-04) — the `truth` + `noisy` oracle registrations
// MOVED to src/gnc/truth_navigation.cpp (jihad_core_design). They were the
// last flight→design symbol edges in libjihad_core_flight.a (this TU pulled
// the TruthNavigation vtable + NoisyTruthNavigation ctor into the ARM
// archive). Host builds still register them via
// force_link_truth_navigation_registrations(); the flight binary correctly
// cannot construct a perfect-state oracle (Rule #6 + J-PIPELINE.E2E.8.1).

// J-PIPELINE.E2E.24.1 — these registrations reference the nav wrapper classes
// guarded in navigation.hpp; a FlightGncPackage slice that excludes an estimator
// (-DJIHAD_INCLUDE_<ENGINE>=0) also drops its registration here. Default-ON
// macros come from navigation.hpp (included above).
#if JIHAD_INCLUDE_EKF15
JIHAD_REGISTER_NAV(EKF15Navigation, "ekf15",
    .display_name = "EKF-15",
    .description = "15-state EKF (pos, vel, att, accel_bias, gyro_bias).",
    .reference = "Groves ch. 14",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object()
);
#endif  // JIHAD_INCLUDE_EKF15

#if JIHAD_INCLUDE_EKF22
JIHAD_REGISTER_NAV(EKF22Navigation, "ekf22",
    .display_name = "EKF-22",
    .description = "22-state EKF — ekf15 + earth-field perturbation, baro bias, mag bias.",
    .reference = "Groves ch. 14",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object()
);
#endif  // JIHAD_INCLUDE_EKF22

// R3.5 — UKF-15 (USQUE-style error-state Unscented KF).
// @req SR-NAV-UKF-001 SR-NAV-UKF-002
#if JIHAD_INCLUDE_UKF15
JIHAD_REGISTER_NAV(UKF15Navigation, "ukf15",
    .display_name = "UKF-15",
    .description = "15-state Unscented KF — sigma-point predict, linear KF update on GPS/baro.",
    .reference = "Crassidis & Markley (2003) USQUE; Wan & van der Merwe (2000) scaled UKF.",
    .dal = DalLevel::B,
    .availability = AvailabilityStatus::Available,
    .required_capabilities = {},
    .applicable_phases = {},
    .param_schema = nlohmann::json::object()
);
#endif  // JIHAD_INCLUDE_UKF15

// F-CPP-4 (this session) — the "chain" id MUST build the REAL
// EstimatorChainNavigation (a Rule #86-compliant composite that switches its
// child estimator by flight phase), NOT TruthNavigation (a perfect-state
// oracle). The JIHAD_REGISTER_NAV macro default-constructs `Class{}`, but
// `EstimatorChainNavigation{}` throws ("stages must not be empty"), so the
// chain uses a MANUAL factory (same pattern as the allocators below) that
// seeds the default child set — identical to the Python run pipeline's
// gnc_factories._chain() default (EKF15 boost + UKF15 coast). Pre-fix the
// registry advertised display_name "Estimator chain / IMM-style switching" but
// the factory returned a TruthNavigation oracle, so any registry-driven C++
// consumer (fleet_runner, capability introspection) silently got a
// perfect-state oracle masquerading as a real estimator chain (Rule #102
// meaning-contract drift — name ≠ behavior — + Rule #10 consumer-reach: the
// real EstimatorChainNavigation was unreachable via the registry). The actual
// authored stages still arrive through the Python `_chain()` path at run time;
// this factory only governs the registry default-construction + metadata.
namespace {
const bool _nav_chain_reg = [] {
    AlgorithmMetadata m;
    m.id = "chain";
    m.display_name = "Estimator chain";
    m.description = "EstimatorChain — phase-scheduled switching between "
                    "candidate estimators (EKF15/UKF15/CKF15/EKF22).";
    m.reference = "Bar-Shalom ch. 11";
    m.dal = DalLevel::B;
    m.availability = AvailabilityStatus::Beta;
    navigation_registry().register_algorithm(
        "chain", m,
        [](const nlohmann::json&) -> std::unique_ptr<NavigationBackend> {
            // Default child set mirrors gnc_factories._chain() (the Python run
            // pipeline default when no stages are authored). UKF15 is added
            // only when it is compiled into this build (it can be sliced out of
            // a flight binary); EKF15 is always present, so the chain always
            // has at least one valid child.
            std::vector<ChainStageConfig> stages;
            stages.push_back(ChainStageConfig{"ekf15", /*flight_phase=*/0,
                                              /*enabled=*/true});
#if JIHAD_INCLUDE_UKF15
            stages.push_back(ChainStageConfig{"ukf15", /*flight_phase=*/1,
                                              /*enabled=*/true});
#endif
            return std::make_unique<EstimatorChainNavigation>(
                /*long_range_mode=*/false, std::move(stages));
        });
    return true;
}();
}  // namespace

// ===========================================================================
// ALLOCATION REGISTRATIONS (4)
// ===========================================================================

// Allocation registrations use manual code because the concrete allocators
// require constructor params. The factory produces a zero-deflection placeholder;
// config-driven instantiation happens in the engine wiring layer.
namespace {
const bool _alloc_reg = [] {
    auto make_factory = [] {
        return [](const nlohmann::json&) -> std::unique_ptr<ActuatorAllocator> {
            return std::make_unique<BallisticPassthroughAllocator>(jihad::Vector4::Zero());
        };
    };

    AlgorithmMetadata m;

    m = {}; m.id = "fins"; m.display_name = "Fins";
    m.description = "4-fin cruciform (X or +) inverse-mix allocator.";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    allocation_registry().register_algorithm("fins", m, make_factory());

    m = {}; m.id = "tvc"; m.display_name = "TVC";
    m.description = "Thrust-vector control gimbal allocator.";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    m.required_capabilities = {"tvc"};
    allocation_registry().register_algorithm("tvc", m, make_factory());

    m = {}; m.id = "rcs"; m.display_name = "RCS";
    m.description = "Cold-gas RCS thruster allocator.";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    m.required_capabilities = {"rcs"};
    allocation_registry().register_algorithm("rcs", m, make_factory());

    m = {}; m.id = "blended"; m.display_name = "Blended";
    m.description = "Blended fins + TVC (priority mixer).";
    m.dal = DalLevel::B; m.availability = AvailabilityStatus::Available;
    m.required_capabilities = {"tvc"};
    allocation_registry().register_algorithm("blended", m, make_factory());

    return true;
}();
}  // namespace
