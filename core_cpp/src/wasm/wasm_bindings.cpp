/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// jihad/wasm/wasm_bindings.cpp — Embind exports for the design-time layer.
//
// CATEGORY: design_only
// Rule #6 (AGENTS.md §1): WebAssembly bindings for the in-browser
// design preview. Never cross-compiled to ARM — Embind / `emscripten.h`
// are incompatible with `arm-none-eabi-g++`. The ARM canary asserts
// none of these symbols appear in `libjihad_core_flight.a`.
//
// Exposed surface (intentionally minimal — Phase 5.9 Wave 0):
//
//   Enums:
//     NoseShape (Conical=0, Ogive=1, Parabolic=2, VonKarman=3)
//
//   Value types:
//     NoseConeGeom, BodyTubeGeom, FinSetGeom, DesignSpec
//     AeroContribution, StaticMarginResult
//
//   Free functions:
//     compute_static_margin(spec, prop_fraction)        → StaticMarginResult
//     compute_static_margin_calibers_full_tank(spec)    → double
//     compute_static_margin_calibers_dry(spec)          → double
//     compute_tw_ratio(spec, prop_fraction)             → double
//     compute_tw_ratio_liftoff(spec)                    → double
//     compute_tw_ratio_burnout(spec)                    → double
//     nose_contribution(nose)                           → AeroContribution
//     fins_contribution(fins, d_at_fins, d_ref)         → AeroContribution
//
// JS-side use (after `import jihadCore from './jihad_core.js'`):
//
//     const core = await jihadCore();
//     const spec = new core.DesignSpec();
//     spec.nose.shape = core.NoseShape.Ogive;
//     spec.nose.length_m = 0.30;
//     // ... fill rest
//     const sm = core.compute_static_margin_calibers_full_tank(spec);
//     spec.delete();   // Embind value types own a heap allocation; free it.
//
// IMPORTANT: All struct types use value_object<T>() bindings, not class
// bindings, so JS gets plain old objects with field-by-field marshalling.
// This avoids manual `.delete()` calls in the constraint-badge hot path.

#include <emscripten/bind.h>

#include "jihad/design/design_spec.hpp"
#include "jihad/design/static_margin.hpp"
#include "jihad/design/trim_ld.hpp"
#include "jihad/design/wing_lift.hpp"
#include "jihad/design/tw_ratio.hpp"
#include "jihad/design/ballistic_estimator.hpp"
#include "jihad/design/valid_range.hpp"
#include "jihad/design/cross_stage_coupling.hpp"
#include "jihad/design/control_authority.hpp"
#include "jihad/design/actuator_sizing.hpp"
#include "jihad/design/q_envelope.hpp"

using namespace emscripten;
using namespace jihad::design;

EMSCRIPTEN_BINDINGS(jihad_design) {
    // -----------------------------------------------------------------------
    // Enums
    // -----------------------------------------------------------------------
    enum_<NoseShape>("NoseShape")
        .value("Conical",   NoseShape::Conical)
        .value("Ogive",     NoseShape::Ogive)
        .value("Parabolic", NoseShape::Parabolic)
        .value("VonKarman", NoseShape::VonKarman);

    // -----------------------------------------------------------------------
    // Geometry value objects (POD-like, marshalled by value across JS↔WASM)
    // -----------------------------------------------------------------------
    value_object<NoseConeGeom>("NoseConeGeom")
        .field("shape",           &NoseConeGeom::shape)
        .field("length_m",        &NoseConeGeom::length_m)
        .field("base_diameter_m", &NoseConeGeom::base_diameter_m);

    value_object<BodyTubeGeom>("BodyTubeGeom")
        .field("length_m",   &BodyTubeGeom::length_m)
        .field("diameter_m", &BodyTubeGeom::diameter_m);

    value_object<FinSetGeom>("FinSetGeom")
        .field("count",                &FinSetGeom::count)
        .field("root_chord_m",         &FinSetGeom::root_chord_m)
        .field("tip_chord_m",          &FinSetGeom::tip_chord_m)
        .field("semi_span_m",          &FinSetGeom::semi_span_m)
        .field("sweep_length_m",       &FinSetGeom::sweep_length_m)
        .field("position_from_nose_m", &FinSetGeom::position_from_nose_m);

    value_object<WingSetGeom>("WingSetGeom")
        .field("count",                &WingSetGeom::count)
        .field("root_chord_m",         &WingSetGeom::root_chord_m)
        .field("tip_chord_m",          &WingSetGeom::tip_chord_m)
        .field("span_m",               &WingSetGeom::span_m)
        .field("sweep_deg",            &WingSetGeom::sweep_deg)
        .field("position_from_nose_m", &WingSetGeom::position_from_nose_m)
        .field("incidence_deg",        &WingSetGeom::incidence_deg);

    value_object<DesignSpec>("DesignSpec")
        .field("nose",                &DesignSpec::nose)
        .field("body",                &DesignSpec::body)
        .field("fins_tail",           &DesignSpec::fins_tail)
        .field("has_canard",          &DesignSpec::has_canard)
        .field("fins_canard",         &DesignSpec::fins_canard)
        .field("has_wing",            &DesignSpec::has_wing)
        .field("wing",                &DesignSpec::wing)
        .field("mass_dry_kg",         &DesignSpec::mass_dry_kg)
        .field("mass_propellant_kg",  &DesignSpec::mass_propellant_kg)
        .field("payload_mass_kg",     &DesignSpec::payload_mass_kg)
        .field("xcg_dry_m",           &DesignSpec::xcg_dry_m)
        .field("xcg_full_m",          &DesignSpec::xcg_full_m)
        .field("thrust_max_N",        &DesignSpec::thrust_max_N)
        .field("burn_time_s",         &DesignSpec::burn_time_s);

    // -----------------------------------------------------------------------
    // Result value objects
    // -----------------------------------------------------------------------
    value_object<AeroContribution>("AeroContribution")
        .field("CN_alpha_per_rad", &AeroContribution::CN_alpha_per_rad)
        .field("x_cp_m_from_nose", &AeroContribution::x_cp_m_from_nose);

    value_object<StaticMarginResult>("StaticMarginResult")
        .field("CN_alpha_total_per_rad", &StaticMarginResult::CN_alpha_total_per_rad)
        .field("x_cp_m_from_nose",       &StaticMarginResult::x_cp_m_from_nose)
        .field("x_cg_m_from_nose",       &StaticMarginResult::x_cg_m_from_nose)
        .field("static_margin_calibers", &StaticMarginResult::static_margin_calibers)
        .field("d_ref_m",                &StaticMarginResult::d_ref_m);

    // -----------------------------------------------------------------------
    // Free functions
    // -----------------------------------------------------------------------
    function("compute_static_margin",
             &compute_static_margin);
    function("compute_static_margin_calibers_full_tank",
             &compute_static_margin_calibers_full_tank);
    function("compute_static_margin_calibers_dry",
             &compute_static_margin_calibers_dry);

    function("compute_tw_ratio",
             &compute_tw_ratio);
    function("compute_tw_ratio_liftoff",
             &compute_tw_ratio_liftoff);
    function("compute_tw_ratio_burnout",
             &compute_tw_ratio_burnout);

    function("nose_contribution", &nose_contribution);
    function("fins_contribution", &fins_contribution);

    // Wing lift (lifting-surface estimator) — WING_LIFTING_SURFACE_MODELING_PLAN.md.
    function("wing_contribution", &wing_contribution);
    function("wing_lift_curve_slope_per_rad", &wing_lift_curve_slope_per_rad);
    function("wing_total_area_m2", &wing_total_area_m2);
    function("wing_aspect_ratio", &wing_aspect_ratio);
    function("wing_mac_m", &wing_mac_m);
    function("wing_cn_increment", &wing_cn_increment);
    function("wing_ca_increment", &wing_ca_increment);

    // -----------------------------------------------------------------------
    // Ballistic estimator (Wave 1, N6)
    // -----------------------------------------------------------------------
    value_object<BallisticOptions>("BallisticOptions")
        .field("dt_s",              &BallisticOptions::dt_s)
        .field("max_t_s",           &BallisticOptions::max_t_s)
        .field("launch_angle_deg",  &BallisticOptions::launch_angle_deg)
        .field("cd_override",       &BallisticOptions::cd_override);

    value_object<BallisticResult>("BallisticResult")
        .field("apogee_m",          &BallisticResult::apogee_m)
        .field("max_q_pa",          &BallisticResult::max_q_pa)
        .field("max_g",             &BallisticResult::max_g)
        .field("max_mach",          &BallisticResult::max_mach)
        .field("flight_time_s",     &BallisticResult::flight_time_s)
        .field("burnout_alt_m",     &BallisticResult::burnout_alt_m)
        .field("burnout_speed_mps", &BallisticResult::burnout_speed_mps)
        .field("impact_speed_mps",  &BallisticResult::impact_speed_mps);

    function("estimate_ballistic_3dof", &estimate_ballistic_3dof);
    function("atmo_density",            &atmo_density);
    function("speed_of_sound",          &speed_of_sound);
    function("estimate_cd_from_fineness", &estimate_cd_from_fineness);

    // J-F-G.1 (2026-06-05) — Trim L/D derivation. Wizard's Range badge
    // (Stage 1.2 Design Constraints) reads this in place of the pre-
    // J-F-G family-constant lookup table that lived in
    // `web/src/composers/familyDesignProfile.ts:215`. Closes a partial
    // Rule #37 violation (the L/D was hardcoded per-family in TS,
    // outside the `check_input_derived_physics.py` gate's scope).
    // See trim_ld.hpp for the algorithm + Tier-A references.
    function("derive_trim_ld", &derive_trim_ld);

    // -- Valid range (N4) ---------------------------------------------------
    // FieldRange has a std::vector<string> which Embind can't marshal as
    // value_object.  We use a JS-friendly wrapper struct instead.
    value_object<FieldRange>("FieldRange")
        .field("min",  &FieldRange::min)
        .field("max",  &FieldRange::max)
        .field("step", &FieldRange::step);

    // Wrapper that joins constraints into one semicolon-delimited string.
    function("valid_range_for_field",
        optional_override([](const std::string& field, const DesignSpec& spec) -> val {
            auto fr = valid_range_for_field(field, spec);
            val obj = val::object();
            obj.set("min",  fr.min);
            obj.set("max",  fr.max);
            obj.set("step", fr.step);
            std::string joined;
            for (size_t i = 0; i < fr.binding_constraints.size(); ++i) {
                if (i > 0) joined += "; ";
                joined += fr.binding_constraints[i];
            }
            obj.set("constraints", joined);
            return obj;
        }));

    // -- Sprint 2: Control Authority (GAPS §3 + §7) -------------------------
    value_object<ControlAuthorityOptions>("ControlAuthorityOptions")
        .field("q_max_pa",                 &ControlAuthorityOptions::q_max_pa)
        .field("alpha_trim_rad",           &ControlAuthorityOptions::alpha_trim_rad)
        .field("delta_max_rad",            &ControlAuthorityOptions::delta_max_rad)
        .field("CL_max",                   &ControlAuthorityOptions::CL_max)
        .field("Ch_delta_per_rad",         &ControlAuthorityOptions::Ch_delta_per_rad)
        .field("mass_kg_override",         &ControlAuthorityOptions::mass_kg_override)
        // Sprint 3 §6.3 — Structural g-limit clamp.
        .field("lateral_g_limit",          &ControlAuthorityOptions::lateral_g_limit)
        .field("structural_safety_factor", &ControlAuthorityOptions::structural_safety_factor);

    value_object<ControlAuthorityResult>("ControlAuthorityResult")
        .field("hinge_moment_Nm",      &ControlAuthorityResult::hinge_moment_Nm)
        .field("control_moment_Nm",    &ControlAuthorityResult::control_moment_Nm)
        .field("trim_deflection_rad",  &ControlAuthorityResult::trim_deflection_rad)
        .field("trim_deflection_deg",  &ControlAuthorityResult::trim_deflection_deg)
        .field("delta_max_rad",        &ControlAuthorityResult::delta_max_rad)
        .field("maneuvering_margin",   &ControlAuthorityResult::maneuvering_margin)
        .field("n_max_aero_g",         &ControlAuthorityResult::n_max_aero_g)
        .field("n_max_actuator_g",     &ControlAuthorityResult::n_max_actuator_g)
        // Sprint 3 §6.3 — structural-limited n_max + 3-way clamp flag.
        .field("n_max_structural_g",   &ControlAuthorityResult::n_max_structural_g)
        .field("n_max_achievable_g",   &ControlAuthorityResult::n_max_achievable_g)
        .field("authority_saturated",  &ControlAuthorityResult::authority_saturated)
        .field("structural_limited",   &ControlAuthorityResult::structural_limited)
        .field("CN_delta_per_rad",     &ControlAuthorityResult::CN_delta_per_rad);

    function("compute_control_authority", &compute_control_authority);

    // -- Sprint 3: Actuator Sizing Chain (GAPS §4) --------------------------
    enum_<ActuatorMatchVerdict>("ActuatorMatchVerdict")
        .value("Pass",         ActuatorMatchVerdict::Pass)
        .value("Warn",         ActuatorMatchVerdict::Warn)
        .value("Fail",         ActuatorMatchVerdict::Fail)
        .value("NotEvaluated", ActuatorMatchVerdict::NotEvaluated);

    value_object<ActuatorCapability>("ActuatorCapability")
        .field("torque_max_Nm",  &ActuatorCapability::torque_max_Nm)
        .field("rate_max_dps",   &ActuatorCapability::rate_max_dps)
        .field("delta_max_deg",  &ActuatorCapability::delta_max_deg)
        .field("model_order",    &ActuatorCapability::model_order)
        .field("tau_servo_s",    &ActuatorCapability::tau_servo_s)
        .field("wn_rad_s",       &ActuatorCapability::wn_rad_s)
        .field("id",             &ActuatorCapability::id);

    value_object<ActuatorSizingOptions>("ActuatorSizingOptions")
        .field("hinge_moment_Nm",      &ActuatorSizingOptions::hinge_moment_Nm)
        .field("control_bandwidth_hz", &ActuatorSizingOptions::control_bandwidth_hz)
        .field("torque_safety_factor", &ActuatorSizingOptions::torque_safety_factor)
        .field("bandwidth_ratio",      &ActuatorSizingOptions::bandwidth_ratio);

    value_object<ActuatorSizingResult>("ActuatorSizingResult")
        .field("required_torque_Nm",     &ActuatorSizingResult::required_torque_Nm)
        .field("required_rate_dps",      &ActuatorSizingResult::required_rate_dps)
        .field("required_bandwidth_hz",  &ActuatorSizingResult::required_bandwidth_hz)
        .field("actuator_bandwidth_hz",  &ActuatorSizingResult::actuator_bandwidth_hz)
        .field("torque_margin",          &ActuatorSizingResult::torque_margin)
        .field("rate_margin",            &ActuatorSizingResult::rate_margin)
        .field("bandwidth_margin",       &ActuatorSizingResult::bandwidth_margin)
        .field("torque_verdict",         &ActuatorSizingResult::torque_verdict)
        .field("rate_verdict",           &ActuatorSizingResult::rate_verdict)
        .field("bandwidth_verdict",      &ActuatorSizingResult::bandwidth_verdict)
        .field("overall_verdict",        &ActuatorSizingResult::overall_verdict)
        .field("torque_undersized",      &ActuatorSizingResult::torque_undersized)
        .field("rate_undersized",        &ActuatorSizingResult::rate_undersized)
        .field("bandwidth_undersized",   &ActuatorSizingResult::bandwidth_undersized);

    function("evaluate_actuator_match", &evaluate_actuator_match);

    // -- Sprint 4 §6.2 — Max-Q envelope check -------------------------------
    enum_<StructuralClass>("StructuralClass")
        .value("Hobby",    StructuralClass::Hobby)
        .value("Amateur",  StructuralClass::Amateur)
        .value("Sounding", StructuralClass::Sounding)
        .value("Tactical", StructuralClass::Tactical)
        .value("Exotic",   StructuralClass::Exotic);

    enum_<QEnvelopeVerdict>("QEnvelopeVerdict")
        .value("Safe",         QEnvelopeVerdict::Safe)
        .value("Marginal",     QEnvelopeVerdict::Marginal)
        .value("Danger",       QEnvelopeVerdict::Danger)
        .value("NotEvaluated", QEnvelopeVerdict::NotEvaluated);

    value_object<QEnvelopeResult>("QEnvelopeResult")
        .field("max_q_pa",       &QEnvelopeResult::max_q_pa)
        .field("q_threshold_pa", &QEnvelopeResult::q_threshold_pa)
        .field("margin_ratio",   &QEnvelopeResult::margin_ratio)
        .field("verdict",        &QEnvelopeResult::verdict)
        .field("applied_class",  &QEnvelopeResult::applied_class);

    function("evaluate_q_envelope", &evaluate_q_envelope);
    function("q_threshold_for_class", &q_threshold_for_class);

    // -- Cross-stage coupling (N7) ------------------------------------------
    enum_<Severity>("Severity")
        .value("Info",  Severity::Info)
        .value("Warn",  Severity::Warn)
        .value("Error", Severity::Error);

    value_object<MissionSummary>("MissionSummary")
        .field("launch_angle_deg",  &MissionSummary::launch_angle_deg)
        .field("has_target",        &MissionSummary::has_target)
        .field("target_moving",     &MissionSummary::target_moving)
        .field("target_range_m",    &MissionSummary::target_range_m);

    value_object<GncSummary>("GncSummary")
        .field("has_guidance_terminal",     &GncSummary::has_guidance_terminal)
        .field("uses_canards",              &GncSummary::uses_canards)
        .field("control_bandwidth_hz",      &GncSummary::control_bandwidth_hz)
        .field("pn_gain",                   &GncSummary::pn_gain)
        // Sprint 2 — fields used by R13/R14/R15 (GAPS §1.6 + §5.4 + §7.2).
        .field("allocation_backend",        &GncSummary::allocation_backend)
        .field("passive_guidance_backend",  &GncSummary::passive_guidance_backend)
        .field("n_demanded_g",              &GncSummary::n_demanded_g)
        .field("n_achievable_g",            &GncSummary::n_achievable_g)
        // Sprint 3 — fields used by R16/R17 (GAPS §4.3 + §8 actuator_vs_hinge_moment).
        .field("hinge_moment_per_fin_Nm",        &GncSummary::hinge_moment_per_fin_Nm)
        .field("actuator_torque_max_Nm",         &GncSummary::actuator_torque_max_Nm)
        .field("actuator_rate_max_dps",          &GncSummary::actuator_rate_max_dps)
        .field("actuator_delta_max_deg",         &GncSummary::actuator_delta_max_deg)
        .field("actuator_torque_safety_factor",  &GncSummary::actuator_torque_safety_factor);

    // check_couplings returns vector<CouplingViolation> — marshal to JS array.
    function("check_couplings",
        optional_override([](const DesignSpec& vehicle,
                             const MissionSummary& mission,
                             const GncSummary& gnc) -> val {
            auto violations = check_couplings(vehicle, mission, gnc);
            val arr = val::array();
            for (size_t i = 0; i < violations.size(); ++i) {
                val obj = val::object();
                obj.set("rule_id",        violations[i].rule_id);
                obj.set("source_stage",   violations[i].source_stage);
                obj.set("affected_stage", violations[i].affected_stage);
                obj.set("description",    violations[i].description);
                obj.set("severity",       static_cast<int>(violations[i].severity));
                obj.set("actual",         violations[i].actual);
                obj.set("required",       violations[i].required);
                arr.set(i, obj);
            }
            return arr;
        }));
}

// ===========================================================================
// J-GS.1.8 — Gain Schedule WASM scaffold (Embind bindings for the 3 schedulers)
//
// CATEGORY: design_only — same as the parent `jihad_design` block; the
// Embind / Emscripten dependency rules these symbols out of the ARM canary
// just like every other binding in this translation unit.
//
// This is the v1 SCAFFOLD: the live operator path remains the server fetch
// (`/api/rockets/{id}/gain-table`) consumed by `useGainScheduleStore.ts`.
// The bindings exposed here let a future in-browser preview build a scheduler
// from flat arrays and query the bilinearly-interpolated gain without a server
// round-trip. Emscripten compilation and a real browser consumer remain
// deferred in `MOCK_DEBT.yaml::gain-schedule-wasm-binding-deferred`.
//
// Marshalling choices (Rule #14 wire format + Rule #21 portability):
//   * `value_object<SchedulePoint>` exposes ONLY the scalar fields
//     (`mach`, `altitude_m`, plus the controller-specific scalars for
//     three-loop). Eigen matrices (`K`, `P`, `A_K`, `B_K`, `C_K`, `D_K`)
//     cannot be marshalled by Embind value_object — they would need
//     custom JS↔WASM serialisers per shape. The free `interpolate_*_flat`
//     helpers accept those matrices as one flat std::vector<double> in
//     row-major order, which Embind handles natively.
//   * `class_<...Scheduler>` exposes only the envelope accessors (mach
//     count / axis bounds / etc.) — the JS caller does NOT build a
//     scheduler instance and re-query it; it calls the free function
//     once per query. Building 5×4 anchors on every Mach-slider tick is
//     ~5 µs (Rule #26 bounded) and keeps the API surface minimal.
//   * `interpolate_lqr_gain_flat` and `interpolate_three_loop_gain_flat`
//     return EMPTY vectors on any validation failure (Rule #13 fail-loud
//     surfaces as `result.length === 0` on the JS side so a future caller
//     can fail visibly rather than display a fabricated interpolation).
//   * The H∞ scheduler is exposed as accessors only; matrix-shape-
//     dependent interpolation (n_K varies per anchor) is deferred to a
//     follow-up Emscripten session.
//
// @req SR-DSN-GAIN-SCHEDULE-WASM-001  // placeholder — registered with
//                                     // J-GS.2.7 + J-GS.6.x SRS sweep.

#include "jihad/gnc/lqr_scheduler_2d.hpp"
#include "jihad/gnc/three_loop_scheduler.hpp"
#include "jihad/gnc/hinf_scheduler.hpp"
#include "jihad/gnc/three_loop_autopilot_params.hpp"

EMSCRIPTEN_BINDINGS(jihad_gain_schedule) {
    using namespace jihad::gnc;

    // -----------------------------------------------------------------------
    // LqrScheduler2D — Mach × altitude bilinear LQR gain selector.
    // -----------------------------------------------------------------------
    value_object<LqrSchedule2DPoint>("LqrSchedule2DPoint")
        .field("mach",                &LqrSchedule2DPoint::mach)
        .field("altitude_m",          &LqrSchedule2DPoint::altitude_m)
        .field("dynamic_pressure_pa", &LqrSchedule2DPoint::dynamic_pressure_pa);
    // K (3×6) and P (n×n) skipped — see the per-call flat marshalling
    // helper `interpolate_lqr_gain_flat` below.

    class_<LqrScheduler2D>("LqrScheduler2D")
        .constructor<>()
        .function("mach_count",      &LqrScheduler2D::mach_count)
        .function("altitude_count",  &LqrScheduler2D::altitude_count)
        .function("mach_min",        &LqrScheduler2D::mach_min)
        .function("mach_max",        &LqrScheduler2D::mach_max)
        .function("altitude_min_m",  &LqrScheduler2D::altitude_min_m)
        .function("altitude_max_m",  &LqrScheduler2D::altitude_max_m)
        .function("gain_rows",       &LqrScheduler2D::gain_rows)
        .function("gain_cols",       &LqrScheduler2D::gain_cols);

    // Stateless query — builds a scheduler from flat arrays + returns the
    // 18-element row-major K matrix at (mach_query, altitude_m_query).
    //
    // Layout of `K_flat`: (mach_count * altitude_count * 18) doubles in
    // row-major nesting (mach outer, altitude middle, K-entry inner —
    // row-major 3×6 per anchor). Mirrors the C++ `LqrScheduler2D`
    // canonical anchor ordering (mach outer, altitude inner) so the JS
    // caller's index arithmetic matches the on-disk `gain_table.bin`
    // format byte-for-byte (Rule #23 — one layout, every consumer).
    //
    // Returns an empty vector on ANY validation failure (Rule #13).
    function("interpolate_lqr_gain_flat", optional_override(
        [](const std::vector<double>& mach_axis,
           const std::vector<double>& alt_axis,
           const std::vector<double>& K_flat,
           double mach_query,
           double altitude_m_query) -> std::vector<double> {
            constexpr std::size_t kPerAnchor = 18;  // 3 rows × 6 cols
            const std::size_t mc = mach_axis.size();
            const std::size_t ac = alt_axis.size();
            if (mc == 0 || ac == 0 ||
                K_flat.size() != mc * ac * kPerAnchor) {
                return {};
            }

            std::vector<LqrSchedule2DPoint> anchors;
            anchors.reserve(mc * ac);
            for (std::size_t i = 0; i < mc; ++i) {
                for (std::size_t j = 0; j < ac; ++j) {
                    LqrSchedule2DPoint p;
                    p.mach = mach_axis[i];
                    p.altitude_m = alt_axis[j];
                    p.K = Eigen::MatrixXd(3, 6);
                    const std::size_t base = (i * ac + j) * kPerAnchor;
                    for (int r = 0; r < 3; ++r) {
                        for (int c = 0; c < 6; ++c) {
                            p.K(r, c) = K_flat[base + static_cast<std::size_t>(r * 6 + c)];
                        }
                    }
                    anchors.push_back(std::move(p));
                }
            }

            LqrScheduler2D sched;
            const LqrError err = LqrScheduler2D::try_from_points(
                mach_axis, alt_axis, std::move(anchors), &sched);
            if (err != LqrError::Ok) {
                return {};  // Rule #13 — caller sees length 0 == failure
            }

            Eigen::MatrixXd K;
            try {
                K = sched.gain_at(mach_query, altitude_m_query);
            } catch (...) {
                // gain_at throws on NaN inputs (Inf naturally clamps to
                // the edge). Either way the JS caller sees length 0.
                return {};
            }

            std::vector<double> result;
            result.reserve(kPerAnchor);
            for (int r = 0; r < 3; ++r) {
                for (int c = 0; c < 6; ++c) {
                    result.push_back(K(r, c));
                }
            }
            return result;
        }));

    // -----------------------------------------------------------------------
    // ThreeLoopScheduler — Mach × altitude bilinear selector for the
    // Garnell three-loop autopilot scalar gains.
    // -----------------------------------------------------------------------
    value_object<ThreeLoopSchedulePoint>("ThreeLoopSchedulePoint")
        .field("mach",       &ThreeLoopSchedulePoint::mach)
        .field("altitude_m", &ThreeLoopSchedulePoint::altitude_m)
        .field("k_a",        &ThreeLoopSchedulePoint::k_a)
        .field("k_q",        &ThreeLoopSchedulePoint::k_q)
        .field("k_d",        &ThreeLoopSchedulePoint::k_d)
        .field("k_roll",     &ThreeLoopSchedulePoint::k_roll);
    // moment_max (Vector3) skipped — flowed through the flat helper below
    // as 3 trailing scalars per anchor.

    class_<ThreeLoopScheduler>("ThreeLoopScheduler")
        .constructor<>()
        .function("mach_count",     &ThreeLoopScheduler::mach_count)
        .function("altitude_count", &ThreeLoopScheduler::altitude_count)
        .function("empty",          &ThreeLoopScheduler::empty);

    // Stateless query — builds a scheduler from flat arrays + returns the
    // 7-element [k_a, k_q, k_d, k_roll, mm_roll, mm_pitch, mm_yaw]
    // bilinear blend at (mach_query, altitude_m_query).
    //
    // Layout of `scalars_flat`: (mc * ac * 7) doubles, row-major nesting
    // (mach outer, altitude middle, scalar-tuple inner).
    function("interpolate_three_loop_gain_flat", optional_override(
        [](const std::vector<double>& mach_axis,
           const std::vector<double>& alt_axis,
           const std::vector<double>& scalars_flat,
           double mach_query,
           double altitude_m_query) -> std::vector<double> {
            constexpr std::size_t kPerAnchor = 7;
            const std::size_t mc = mach_axis.size();
            const std::size_t ac = alt_axis.size();
            if (mc == 0 || ac == 0 ||
                scalars_flat.size() != mc * ac * kPerAnchor) {
                return {};
            }

            std::vector<ThreeLoopSchedulePoint> anchors;
            anchors.reserve(mc * ac);
            for (std::size_t i = 0; i < mc; ++i) {
                for (std::size_t j = 0; j < ac; ++j) {
                    ThreeLoopSchedulePoint p;
                    p.mach = mach_axis[i];
                    p.altitude_m = alt_axis[j];
                    const std::size_t base = (i * ac + j) * kPerAnchor;
                    p.k_a    = scalars_flat[base + 0];
                    p.k_q    = scalars_flat[base + 1];
                    p.k_d    = scalars_flat[base + 2];
                    p.k_roll = scalars_flat[base + 3];
                    p.moment_max = ::jihad::Vector3(scalars_flat[base + 4],
                                                    scalars_flat[base + 5],
                                                    scalars_flat[base + 6]);
                    anchors.push_back(std::move(p));
                }
            }

            ThreeLoopScheduler sched;
            const LqrError err = ThreeLoopScheduler::try_from_points(
                mach_axis, alt_axis, std::move(anchors), &sched);
            if (err != LqrError::Ok) {
                return {};
            }

            ThreeLoopAutopilotParams params;
            try {
                params = sched.params_at(mach_query, altitude_m_query);
            } catch (...) {
                return {};
            }
            return std::vector<double>{
                params.K_a,
                params.K_q,
                params.K_d,
                params.K_roll,
                params.moment_max.x(),
                params.moment_max.y(),
                params.moment_max.z(),
            };
        }));

    // -----------------------------------------------------------------------
    // HinfScheduler — Mach × altitude scheduler for the H∞ autopilot LTI
    // realisation. Matrix shapes depend on the controller order n_K, which
    // varies per design. The v1 scaffold exposes only the envelope
    // accessors.
    // -----------------------------------------------------------------------
    value_object<HinfSchedulePoint>("HinfSchedulePoint")
        .field("mach",       &HinfSchedulePoint::mach)
        .field("altitude_m", &HinfSchedulePoint::altitude_m);
    // A_K, B_K, C_K, D_K (Eigen::MatrixXd with caller-defined n_K) skipped
    // — exposed via the flat helper in a follow-up session once the n_K
    // marshalling contract is settled (likely a leading int header per
    // anchor, then n_K · n_K + n_K · 6 + 3 · n_K + 3 · 6 doubles).

    class_<HinfScheduler>("HinfScheduler")
        .constructor<>()
        .function("mach_count",       &HinfScheduler::mach_count)
        .function("altitude_count",   &HinfScheduler::altitude_count)
        .function("controller_order", &HinfScheduler::controller_order);
}
