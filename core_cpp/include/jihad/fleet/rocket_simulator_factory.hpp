/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/fleet/rocket_simulator_factory.hpp — Build a fully-wired
// ``jihad::sim::Simulator`` from one rocket directory on disk.
//
// This is the R3.13 production replacement for ``default_sim_factory.hpp``:
// instead of hard-coding the Qabthah1 numbers, ``build_rocket_simulator``
// reads
//   1. ``rocket_properties.json``  (mass, geometry, stage list)
//   2. ``thrust_curve.csv``        (time vs thrust vs mdot)
//   3. ``aero_coeffs.csv``         (Mach × alpha → Cd/Cn/Cm)
// and threads those values into the same bundle the default factory
// produced. Atmosphere + actuator + flight-phase blocks keep the same
// defaults as ``build_default_simulator`` for now — those pieces will
// gain rocket-specific overrides in a later session.
//
// Header-only (matches ``default_sim_factory.hpp``) so embedders that
// pull this header don't need extra TU wiring. All fleet loaders are
// linked through ``jihad_core``, so the only requirement is to link
// against that library.
//
// @req SR-DSN-FLEET-FACTORY-001
//   ``build_rocket_simulator`` MUST succeed on every rocket directory
//   that the fleet runner accepts (currently: the 19 dense-grid rockets
//   verified by ``test_aero_coeffs.EveryCommittedRocketLoadsCleanly``).
//
// @req SR-DSN-FLEET-FACTORY-002
//   The returned ``Simulator`` MUST step deterministically — two
//   ``build_rocket_simulator(<same_dir>)`` calls feeding identical
//   inputs MUST produce ==-equal NavState samples.

#pragma once

#include <cmath>
#include <filesystem>
#include <memory>
#include <stdexcept>
#include <utility>
#include <vector>

#include "jihad/common/no_exceptions.hpp"
#include "jihad/common/types.hpp"
#include "jihad/dynamics/actuator.hpp"
#include "jihad/dynamics/aerodynamics.hpp"
#include "jihad/dynamics/atmosphere.hpp"
#include "jihad/dynamics/us_std_1976_table.hpp"
#include "jihad/dynamics/equations_of_motion.hpp"
#include "jihad/dynamics/flight_phase.hpp"
#include "jihad/dynamics/mass_properties.hpp"
#include "jihad/dynamics/propulsion.hpp"
#include "jihad/sim/simulator.hpp"

#include "jihad/fleet/aero_coeffs.hpp"
#include "jihad/fleet/ca_3d_coeffs.hpp"
#include "jihad/fleet/damping_coeffs.hpp"
#include "jihad/fleet/fin_deflection_coeffs.hpp"
#include "jihad/fleet/fin_deflection_drag.hpp"
#include "jihad/fleet/launcher_support_caa.hpp"
#include "jihad/fleet/roll_aero_coeffs.hpp"
#include "jihad/fleet/rocket_properties.hpp"
#include "jihad/fleet/thrust_curve.hpp"

namespace jihad::fleet {

/// Bundle of every model the factory built. Mirrors
/// ``jihad::sim::DefaultSimBundle`` but lives in ``jihad::fleet`` so
/// embedders can tell the two factories apart in their imports.
struct RocketSimBundle {
    RocketProperties                                 properties;
    std::shared_ptr<dynamics::AtmosphereModel>       atmosphere;
    std::shared_ptr<dynamics::PropulsionModel>       propulsion;
    std::shared_ptr<dynamics::MassPropertiesModel>   mass_properties;
    std::shared_ptr<dynamics::AerodynamicsModel>     aerodynamics;
    std::shared_ptr<dynamics::ActuatorModel>         actuator;
    std::shared_ptr<dynamics::FlightPhaseManager>    flight_phase;
    std::shared_ptr<dynamics::RocketDynamics>        dynamics;
    std::shared_ptr<sim::Simulator>                  simulator;
};

namespace detail {

/// Build a US Standard 1976 atmosphere bundle. Same numbers as
/// ``build_default_simulator`` — both factories now consume the shared
/// SSOT header ``jihad/dynamics/us_std_1976_table.hpp`` (F8 closure,
/// Rule #23 / #64 / #108) instead of carrying hand-copied tables.
inline std::shared_ptr<dynamics::AtmosphereModel>
make_default_atmosphere() {
    namespace dyn = dynamics;
    constexpr Scalar D2R = 0.017453292519943295;
    dyn::AtmosphereTable t = dyn::make_us_std_1976_table();
    dyn::AtmosphereConfig cfg;
    cfg.latitude_rad = 24.5 * D2R;
    return std::make_shared<dyn::AtmosphereModel>(std::move(t), cfg);
}

/// Build a BoundedGridInterpolator from a (Mach × alpha) coefficient
/// table. Row-major layout matches ``BoundedGridInterpolator({mach,alpha},
/// data)`` from R3.7 — the same convention used by
/// ``build_default_simulator``.
inline dynamics::BoundedGridInterpolator
make_aero_interp(const AeroCoeffsTable& t,
                 const std::vector<Scalar>* which_coeff) {
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.alpha_axis_deg}, *which_coeff);
}

// ---------------------------------------------------------------------------
// R3.13b — Secondary aero table → BoundedGridInterpolator helpers.
// All five helpers mirror the (axes, flat row-major data) pattern of
// ``make_aero_interp`` so the factory's wiring section reads symmetrically.
// ---------------------------------------------------------------------------

/// Build a 2D (Mach × alpha) interpolator from a damping_coeffs table.
inline dynamics::BoundedGridInterpolator
make_damping_interp(const DampingCoeffsTable& t,
                    const std::vector<Scalar>* which_coeff) {
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.alpha_axis_deg}, *which_coeff);
}

/// Build a fin-effectiveness interpolator. Dimensionality auto-selects
/// from ``t.is_3d``: 2D (Mach × delta) or 3D (Mach × alpha × delta).
inline dynamics::BoundedGridInterpolator
make_fin_deflection_interp(const FinDeflectionCoeffsTable& t,
                           const std::vector<Scalar>* which_coeff) {
    if (t.is_3d) {
        return dynamics::BoundedGridInterpolator(
            {t.mach_axis, t.alpha_axis_deg, t.delta_axis_deg},
            *which_coeff);
    }
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.delta_axis_deg}, *which_coeff);
}

/// Build a 2D (Mach × delta) interpolator from a fin_deflection_drag table.
inline dynamics::BoundedGridInterpolator
make_fin_drag_interp(const FinDeflectionDragTable& t) {
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.delta_axis_deg}, t.cd_delta);
}

/// Build a 3D (Mach × alpha × def_roll) interpolator from a roll_aero table.
inline dynamics::BoundedGridInterpolator
make_roll_aero_interp(const RollAeroCoeffsTable& t) {
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.alpha_axis_deg, t.def_roll_axis_deg},
        t.cll);
}

/// Build a CA interpolator from a 3D (Mach × alpha × Reynolds) table.
/// Falls back to 2D (Mach × alpha) when ``has_reynolds == false``
/// (mirrors the legacy ca_3d format the Python loader supports).
inline dynamics::BoundedGridInterpolator
make_ca_3d_interp(const Ca3dCoeffsTable& t) {
    if (t.has_reynolds) {
        return dynamics::BoundedGridInterpolator(
            {t.mach_axis, t.alpha_axis_deg, t.reynolds_axis}, t.ca);
    }
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.alpha_axis_deg}, t.ca);
}

/// Build the optional launcher-support axial coefficient interpolator.
///
/// Unlike the general CA table, this recovered surface is authored directly
/// against Reynolds-per-metre (rho*V/mu). AerodynamicsModel owns the table;
/// the launcher receives only its evaluated value for the current boundary.
inline dynamics::BoundedGridInterpolator
make_launcher_support_caa_interp(const LauncherSupportCaaTable& t) {
    return dynamics::BoundedGridInterpolator(
        {t.mach_axis, t.reynolds_axis_per_m}, t.caa);
}

/// Merge per-stage mass override on top of the whole-rocket aggregate,
/// field-by-field. Every override field that is "populated" (positive
/// for masses + inertia diagonals, non-zero for CG x-component) wins
/// over the aggregate; the rest inherit from the aggregate. This is the
/// C++ parallel of ``presets.py::_apply_stage_overrides`` and the
/// canonical pattern for catalog multi-stage rockets like
/// ``rocket_canard_warhead_ph2_n`` whose per-stage ``mass:`` blocks
/// declare only ``mass_dry_kg`` + ``mass_propellant_kg`` (the rest
/// inherits from the whole-rocket aggregate).
///
/// Single-stage rockets (e.g. ``aim9_lite``) emit a per-stage ``mass:``
/// block that mirrors the aggregate's mass numbers, so the merged
/// result is bit-identical to "use aggregate everywhere" — the
/// pre-J-R7.7.5.23 single-stage regression tests pin this property.
inline RocketMass merge_stage_mass(const RocketMass& aggregate,
                                   const RocketMass& override) noexcept {
    RocketMass merged = aggregate;
    if (override.mass_dry_kg > 0.0)        merged.mass_dry_kg = override.mass_dry_kg;
    if (override.mass_propellant_kg > 0.0) merged.mass_propellant_kg = override.mass_propellant_kg;
    if (override.cg_dry_body_m[0] != 0.0)        merged.cg_dry_body_m = override.cg_dry_body_m;
    if (override.cg_propellant_body_m[0] != 0.0) merged.cg_propellant_body_m = override.cg_propellant_body_m;
    if (override.inertia_dry.Ixx > 0.0)  merged.inertia_dry = override.inertia_dry;
    if (override.inertia_full.Ixx > 0.0) merged.inertia_full = override.inertia_full;
    return merged;
}

/// Compute the pre-burn CG of the complete mass represented by ``mass``.
/// ``cg_propellant_body_m`` is the propellant centroid, not the wet-vehicle
/// CG. This helper is shared by mass and aero construction so their nominal
/// reference identity cannot diverge.
inline double wet_vehicle_cg_x_m(const RocketMass& mass) {
    if (!(mass.mass_dry_kg > 0.0) || mass.mass_propellant_kg < 0.0 ||
        !std::isfinite(mass.mass_dry_kg) ||
        !std::isfinite(mass.mass_propellant_kg) ||
        !std::isfinite(mass.cg_dry_body_m[0]) ||
        !std::isfinite(mass.cg_propellant_body_m[0])) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "wet_vehicle_cg_x_m: masses and axial CG coordinates must be finite; "
            "dry mass must be > 0 and propellant mass must be >= 0."));
    }

    const double wet_mass_kg = mass.mass_dry_kg + mass.mass_propellant_kg;
    if (!(wet_mass_kg > 0.0) || !std::isfinite(wet_mass_kg)) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "wet_vehicle_cg_x_m: total wet mass must be finite and > 0."));
    }
    return (mass.mass_dry_kg * mass.cg_dry_body_m[0] +
            mass.mass_propellant_kg * mass.cg_propellant_body_m[0]) /
           wet_mass_kg;
}

/// Build the StagePropertiesConfig for one stage of a rocket.
///
/// J-R7.7.5.23 (MOCK_DEBT::rocket-simulator-factory-cpp-single-stage
/// closure, 2026-06-02): previously this helper hard-coded ``stage_id=1``
/// and read ONLY ``RocketProperties.mass`` (the whole-rocket aggregate),
/// so multi-stage rocket directories without a ``stages/`` subdir would
/// silently lose stages 2+ at the ``stages.push_back(make_stage_config(p,
/// thrust))`` call in ``build_rocket_simulator``. The new signature takes
/// the per-stage ``RocketStage`` + a 0-based ``stage_index`` and prefers
/// ``stage.mass_overrides`` over the aggregate when populated (the
/// catalog convention for the per-stage ``mass:`` block on multi-stage
/// rockets like ``rocket_canard_warhead_ph2_n``). Single-stage rockets
/// keep ``mass_overrides`` empty, so the aggregate-fallback branch
/// produces a bit-identical ``StagePropertiesConfig`` and the existing
/// ``BuildsAim9LiteBundle`` / ``StepsAim9LiteDeterministically`` /
/// ``StepsQabthah1WithRealAeroTable`` regression tests stay byte-exact.
///
/// Burn time is taken from the shared ``thrust`` curve — the CLI factory
/// path uses ONE thrust curve per rocket (per-stage thrust + aero CSVs
/// live under ``stages/<id>/`` and are routed through the per-stage
/// subdir factory call). For multi-stage rockets accessed via the
/// top-level dir the resulting mass timeline is honest but the
/// propulsion + aero are shared across stages (the documented Rule #38
/// honest-scope of the top-level-dir build path).
///
/// @req SR-DSN-MULTISTAGE-ROLE-001 SR-DSN-FLEET-MULTISTAGE-001
inline dynamics::StagePropertiesConfig
make_stage_config(const RocketProperties& p,
                  const RocketStage&      stage,
                  std::size_t             stage_index,
                  const ThrustCurveTable& thrust) {
    namespace dyn = dynamics;
    dyn::StagePropertiesConfig s;
    s.stage_id = static_cast<int>(stage_index + 1);

    // Name: prefer the per-stage stage_id token (e.g. "booster",
    // "warhead") for multi-stage rockets; fall back to the rocket
    // display name / id for single-stage rockets (matches pre-refactor
    // behaviour bit-exact for the 15+ single-stage catalog rockets).
    if (!stage.stage_id.empty() && p.stages.size() > 1) {
        s.name = stage.stage_id;
    } else if (!p.meta.display_name.empty()) {
        s.name = p.meta.display_name;
    } else {
        s.name = p.meta.id;
    }

    // Mass + inertia + CG: per-stage override merged on top of the
    // whole-rocket aggregate, field-by-field. Single-stage rockets stay
    // bit-identical to the pre-refactor path (per-stage block mirrors
    // aggregate); multi-stage rockets take per-stage mass + propellant
    // from the override block and inherit CG + inertia from the
    // aggregate (the catalog convention for ``rocket_canard_warhead_*``).
    const RocketMass m = merge_stage_mass(p.mass, stage.mass_overrides);
    s.mass_dry        = m.mass_dry_kg;
    s.mass_propellant = m.mass_propellant_kg;

    // Inertia tensors — diagonal only (axisymmetric rocket bodies).
    // ``inertia_full`` in the JSON sidecar means "propellant present",
    // which the dynamics StageProperties calls ``Ixx_full`` (pre-burn).
    s.Ixx_full  = m.inertia_full.Ixx;
    s.Iyy_full  = m.inertia_full.Iyy;
    s.Izz_full  = m.inertia_full.Izz;
    s.Ixx_empty = m.inertia_dry.Ixx;
    s.Iyy_empty = m.inertia_dry.Iyy;
    s.Izz_empty = m.inertia_dry.Izz;

    // CG longitudinal location — x-axis is +nose. The catalog stores the
    // dry-vehicle CG and propellant centroid separately, so the full/wet CG
    // is their mass-weighted centroid (matching the Python builder).
    s.xcg_full  = wet_vehicle_cg_x_m(m);
    s.xcg_empty = m.cg_dry_body_m[0];
    s.inertia_interpolation =
        p.dynamics.inertia_interpolation == "linear_tensor"
            ? dyn::InertiaInterpolation::LinearTensor
            : dyn::InertiaInterpolation::CholeskyFactors;

    // burn_time: use the thrust curve span (Python ``ThrustCurve.
    // calculate_burn_time`` does the same thing). Shared across stages
    // when iterating the top-level dir; per-stage subdir builds get
    // their own per-stage thrust curve via independent factory calls.
    s.burn_time = thrust.burn_time_s();
    s.has_motor = true;
    s.has_fins  = p.geometry.fin_count.value_or(0) > 0;
    s.separation_trigger = dyn::SeparationTrigger::Burnout;
    return s;
}

/// Build the full multi-stage ``MassPropertiesConfig`` by iterating every
/// entry in ``properties.stages``. Single-stage rockets (``stages.size()
/// == 1``) produce a 1-stage config bit-identical to the pre-refactor
/// single-push-back path. Multi-stage rockets produce N-stage configs
/// with per-stage mass timelines, closing the
/// ``MOCK_DEBT::rocket-simulator-factory-cpp-single-stage`` gap.
///
/// J-R7.7.5.23 (closure, 2026-06-02). The parallel Python helper is
/// ``presets.py::_mass_properties`` which performs the same iteration on
/// ``preset.stages``. The two paths converge on a multi-stage
/// ``MassPropertiesConfig`` from independent sources of truth (Python
/// from the wizard / catalog ``StagePreset``, C++ from the catalog
/// ``RocketProperties.stages``).
///
/// @req SR-DSN-FLEET-MULTISTAGE-001
inline dynamics::MassPropertiesConfig
make_multi_stage_mass_config(const RocketProperties& properties,
                             const ThrustCurveTable& thrust) {
    namespace dyn = dynamics;
    dyn::MassPropertiesConfig cfg;
    cfg.stages.reserve(properties.stages.size());
    for (std::size_t i = 0; i < properties.stages.size(); ++i) {
        cfg.stages.push_back(
            make_stage_config(properties, properties.stages[i], i, thrust));
    }
    return cfg;
}

/// Build the AerodynamicsConfig from a rocket's geometry block.
inline dynamics::AerodynamicsConfig
make_aero_config(const RocketProperties& p) {
    namespace dyn = dynamics;
    dyn::AerodynamicsConfig cfg;
    cfg.S_ref            = p.geometry.ref_area_m2;
    cfg.L_ref            = p.geometry.length_m;
    cfg.D_body           = p.geometry.diameter_m;
    // Coefficient tables may be reduced about a wind-tunnel / legacy-model
    // station that is not the wet CG.  Consume the catalog declaration when
    // present; retain the wet-CG fallback for existing catalogs.
    if (p.aero.moment_reference_semantics ==
        "coefficient_about_live_cg") {
        cfg.moment_reference_point = std::nullopt;
    } else {
        cfg.moment_reference_point = p.aero.moment_reference_point_m.value_or(
            wet_vehicle_cg_x_m(p.mass));
    }
    cfg.damping_units =
        p.aero.damping_units == "per_degree"
            ? dyn::DampingUnits::PerDeg
            : dyn::DampingUnits::PerRad;
    cfg.damping_rate_reference =
        p.aero.damping_rate_reference == "inertial"
            ? dyn::DampingRateReference::Inertial
            : dyn::DampingRateReference::CoordinateRelative;
    cfg.low_mach_table_policy =
        p.aero.low_mach_policy == "linear_extrapolate_first_interval"
            ? dyn::LowMachTablePolicy::LinearExtrapolateFirstInterval
            : dyn::LowMachTablePolicy::HoldLowestSlice;
    cfg.static_alpha_table_policy =
        p.aero.static_alpha_policy ==
                "linear_extrapolate_boundary_intervals"
            ? dyn::StaticAlphaTablePolicy::
                  LinearExtrapolateBoundaryIntervals
            : dyn::StaticAlphaTablePolicy::HoldAuthoredEnvelope;
    cfg.sideslip_angle_policy =
        p.aero.sideslip_angle_policy == "axial_yaw_plane"
            ? dyn::SideslipAnglePolicy::AxialYawPlane
            : dyn::SideslipAnglePolicy::ThreeDimensionalVelocity;
    cfg.force_application_policy =
        p.aero.force_application_policy == "direct_body_coefficients"
            ? dyn::ForceApplicationPolicy::DirectBodyCoefficients
            : dyn::ForceApplicationPolicy::CrossflowEnergyGuard;
    cfg.ca_angle_policy =
        p.aero.ca_angle_policy == "pitch_plane_alpha"
            ? dyn::CAAnglePolicy::PitchPlaneAlpha
            : dyn::CAAnglePolicy::TotalAngle;
    cfg.ca_reynolds_coordinate =
        p.aero.ca_reynolds_coordinate == "rho_velocity_over_mu_per_m"
            ? dyn::CAReynoldsCoordinate::RhoVelocityOverMuPerMeter
            : dyn::CAReynoldsCoordinate::Dimensionless;
    // R3.13b — fin_drag now loaded conditionally per rocket. The
    // factory flips this on when ``fin_deflection_drag.csv`` exists +
    // ``tables.cd_delta`` is populated; rockets without the file keep
    // the conservative ``false`` so AerodynamicsModel skips fin-drag
    // accumulation entirely (matches Python loader semantics).
    cfg.compute_fin_drag = false;

    // Map the YAML fin_config_type string onto the enum. Default 'X'
    // matches the most common tactical missile fin layout.
    if (p.geometry.fin_config_type.has_value() &&
        *p.geometry.fin_config_type == "+") {
        cfg.fin_config = dyn::FinConfig::Plus;
    } else {
        cfg.fin_config = dyn::FinConfig::X;
    }
    if (p.geometry.fin_location_kind.has_value() &&
        *p.geometry.fin_location_kind == "canard") {
        cfg.fin_location = dyn::FinLocation::Canard;
    } else {
        cfg.fin_location = dyn::FinLocation::Tail;
    }
    return cfg;
}

}  // namespace detail

/// Construct a Simulator from a rocket directory on disk.
///
/// Throws:
///   * ``RocketLoaderError`` on rocket_properties.json schema / IO
///   * ``CsvParseError``     on thrust_curve / aero_coeffs IO
///   * ``std::runtime_error``on grid / monotonicity / sign-check failures
inline RocketSimBundle
build_rocket_simulator(const std::filesystem::path& rocket_dir,
                       sim::SimConfig cfg = {}) {
    namespace dyn = dynamics;

    // 1. Read every input file -----------------------------------------------
    RocketSimBundle out;
    out.properties = load_rocket_properties(rocket_dir);

    // R3.13b Session 2 — SR-DSN-FLEET-MULTISTAGE-002: multi-stage rockets
    // ship a top-level rocket_properties.json (overview) PLUS a stages/
    // subdir per stage. Building the top-level dir as a single rocket
    // would silently pick `stages.front()` and ignore stage 2+, hiding
    // the multi-stage configuration. Detect this case and emit a helpful
    // error listing the per-stage subdirs the caller should use instead.
    namespace fs_ = std::filesystem;
    if (out.properties.stages.size() > 1 &&
        fs_::exists(rocket_dir / "stages") &&
        fs_::is_directory(rocket_dir / "stages")) {
        std::string msg = "multi-stage rocket '" + out.properties.meta.id
                        + "' has " + std::to_string(out.properties.stages.size())
                        + " stages; build each stage subdir instead:";
        for (auto& p : fs_::directory_iterator(rocket_dir / "stages")) {
            if (p.is_directory() &&
                fs_::exists(p.path() / "rocket_properties.json")) {
                msg += "\n  - " + (p.path().filename() == ""
                                   ? p.path().string()
                                   : ("stages/" + p.path().filename().string()));
            }
        }
        JIHAD_THROW_OR_TRAP(RocketLoaderError(msg));
    }

    const auto thrust = load_thrust_curve(
        resolve_thrust_curve_csv(out.properties));
    const auto aero = load_aero_coeffs(
        resolve_aero_csv(out.properties, "aero_coeffs_csv"));

    // 2. Atmosphere — keep the default US 1976 table for now ----------------
    out.atmosphere = detail::make_default_atmosphere();

    // 3. Propulsion ---------------------------------------------------------
    dyn::PropulsionConfig prop_cfg;
    prop_cfg.propellant_mass = out.properties.mass.mass_propellant_kg;
    if (out.properties.stages.front().solid.has_value()) {
        const auto& s = *out.properties.stages.front().solid;
        if (s.nozzle_exit_area_m2.has_value()) {
            prop_cfg.nozzle_exit_area = *s.nozzle_exit_area_m2;
        }
    }
    std::optional<std::vector<Scalar>> mass_flow_opt;
    if (thrust.has_mass_flow()) {
        mass_flow_opt = thrust.mass_flow_kg_s;
    }
    out.propulsion = std::make_shared<dyn::PropulsionModel>(
        thrust.time_s, thrust.thrust_n,
        std::move(mass_flow_opt),
        std::move(prop_cfg));

    // 4. Mass properties ----------------------------------------------------
    // J-R7.7.5.23 (2026-06-02, MOCK_DEBT::rocket-simulator-factory-cpp-
    // single-stage closure): iterate every entry in ``properties.stages``
    // instead of pushing only stage 0. Single-stage rockets produce a
    // 1-stage config bit-identical to the pre-refactor path (the
    // single-stage regression tests pin this — see
    // BuildsAim9LiteBundle / StepsAim9LiteDeterministically /
    // StepsQabthah1WithRealAeroTable). Multi-stage rockets accessed
    // through the top-level dir now get their full mass timeline
    // (per-stage mass_overrides honoured); aero + propulsion remain
    // shared across stages on this CLI path (per-stage CSVs live under
    // ``stages/<id>/`` and route through independent factory calls per
    // the SR-DSN-FLEET-MULTISTAGE-002 guard below).
    auto mass_cfg = detail::make_multi_stage_mass_config(out.properties, thrust);
    out.mass_properties =
        std::make_shared<dyn::MassPropertiesModel>(std::move(mass_cfg));

    // 5. Aerodynamics -------------------------------------------------------
    // R3.13a — primary aero_coeffs.csv (Mach × alpha → Cd, Cn, Cm).
    dyn::AeroTables tables;
    tables.ca = detail::make_aero_interp(aero, &aero.cd);
    tables.cn = detail::make_aero_interp(aero, &aero.cn);
    tables.cm = detail::make_aero_interp(aero, &aero.cm);

    // R3.13b — secondary aero tables (all optional). Each loader is
    // gated by std::filesystem::exists() so rockets that omit a CSV
    // simply skip the slot — AerodynamicsModel falls back to the
    // defaults in AerodynamicsConfig (CMq_default, etc.).
    // @req SR-DSN-FLEET-FACTORY-WIRE-001 SR-DSN-FLEET-FACTORY-WIRE-002
    namespace fs = std::filesystem;
    auto aero_cfg = detail::make_aero_config(out.properties);

    // 5a. Damping derivatives — Cmq, Cnq, Clp (+ optional Clnr, Cyr).
    {
        const auto path = resolve_aero_csv(out.properties, "damping_coeffs_csv");
        if (!path.empty() && fs::exists(path)) {
            const auto damp = load_damping_coeffs(path);
            tables.cmq = detail::make_damping_interp(damp, &damp.cmq);
            tables.cnq = detail::make_damping_interp(damp, &damp.cnq);
            tables.clp = detail::make_damping_interp(damp, &damp.clp);
            if (damp.has_clnr()) {
                tables.clnr = detail::make_damping_interp(damp, &(*damp.clnr_opt));
            }
            if (damp.has_cyr()) {
                tables.cyr = detail::make_damping_interp(damp, &(*damp.cyr_opt));
            }
        }
    }

    // 5b. Fin effectiveness — CN_delta, CM_delta (2D Mach × delta or
    // 3D Mach × alpha × delta auto-detected from the table).
    {
        const auto path = resolve_aero_csv(out.properties, "fin_deflection_csv");
        if (!path.empty() && fs::exists(path)) {
            const auto fin = load_fin_deflection_coeffs(path);
            tables.cn_delta = detail::make_fin_deflection_interp(fin, &fin.cn_delta);
            tables.cm_delta = detail::make_fin_deflection_interp(fin, &fin.cm_delta);
            tables.fin_effectiveness_3d = fin.is_3d;
        }
    }

    // 5c. Fin drag from deflection — Cd_delta (Mach × delta).
    {
        const auto path = resolve_aero_csv(out.properties, "fin_deflection_drag_csv");
        if (!path.empty() && fs::exists(path)) {
            const auto fdrag = load_fin_deflection_drag(path);
            tables.cd_delta = detail::make_fin_drag_interp(fdrag);
            // Only enable fin-drag accumulation in AerodynamicsModel
            // when the table is actually populated (rockets without
            // the CSV keep ``compute_fin_drag = false`` from
            // make_aero_config()).
            aero_cfg.compute_fin_drag = true;
        }
    }

    // 5d. Roll moment from fin roll deflection — Cll (Mach × alpha × def_roll).
    {
        const auto path = resolve_aero_csv(out.properties, "roll_aero_csv");
        if (!path.empty() && fs::exists(path)) {
            const auto roll = load_roll_aero_coeffs(path);
            tables.cll_roll = detail::make_roll_aero_interp(roll);
        }
    }

    // 5e. CA motor on/off pair (R3.13b.5).
    //
    // The motor_on table overrides the 2D ca from aero_coeffs.csv when
    // the 3D Reynolds-aware table is shipped. When the motor_off file
    // is also present, both tables are wired into AeroTables so the
    // runtime selects the correct CA per tick based on the motor_on
    // flag (mode B in AeroTables). When only motor_on is shipped, the
    // legacy ``CA_motor_multiplier`` path applies (mode A).
    //
    // Strict requirement: when both files are present, they must share
    // the same dimensionality (both 2-D or both 3-D); the
    // AerodynamicsModel constructor rejects mismatched pairs.
    //
    // @req SR-DSN-FLEET-FACTORY-WIRE-002
    // @req SR-DSN-FLEET-AERO-MOTOR-PAIR-001
    {
        const auto path_on = resolve_aero_csv(out.properties, "ca_3d_motor_on_csv");
        if (!path_on.empty() && fs::exists(path_on)) {
            const auto ca_on = load_ca_3d_coeffs(path_on);
            tables.ca = detail::make_ca_3d_interp(ca_on);
            tables.ca_has_reynolds = ca_on.has_reynolds;

            const auto path_off = resolve_aero_csv(out.properties, "ca_3d_motor_off_csv");
            if (!path_off.empty() && fs::exists(path_off)) {
                const auto ca_off = load_ca_3d_coeffs(path_off);
                tables.ca_motor_off = detail::make_ca_3d_interp(ca_off);
            }
        }
    }

    // 5f. Optional launcher-support CAA(Mach, Reynolds_per_m).
    //
    // An omitted field is valid for every rocket: no launcher-support CAA
    // slot is installed and the normal aerodynamic/launcher behaviour is
    // unchanged. Once a catalog explicitly declares the field, however, the
    // file is authoritative and MUST load successfully. Do not guard the
    // declared path with exists(): doing so would silently turn a typo or
    // missing signed artifact into different flight physics.
    {
        const auto path =
            resolve_aero_csv(out.properties, "launcher_support_caa_csv");
        if (!path.empty()) {
            const auto support_caa = load_launcher_support_caa(path);
            tables.launcher_support_caa =
                detail::make_launcher_support_caa_interp(support_caa);
        }
    }

    out.aerodynamics = std::make_shared<dyn::AerodynamicsModel>(
        std::move(aero_cfg),
        std::move(tables));

    // 6. Actuator (same default as build_default_simulator) -----------------
    constexpr Scalar D2R = 0.017453292519943295;
    dyn::ActuatorConfig act_cfg;
    act_cfg.tau_servo   = 0.025;
    act_cfg.delta_max   = 15.0 * D2R;
    act_cfg.delta_min   = -act_cfg.delta_max;
    act_cfg.rate_max    = 300.0 * D2R;
    act_cfg.n_actuators = 4;
    out.actuator = std::make_shared<dyn::ActuatorModel>(act_cfg);

    // 7. Flight phase (burn time derived from the thrust curve) -------------
    dyn::FlightPhaseConfig phase_cfg;
    phase_cfg.auto_arm = true;
    phase_cfg.launch_hold_s = 0.0;
    phase_cfg.burnout_phase_hold_s = 0.0;
    phase_cfg.burnout_time = thrust.burn_time_s();
    out.flight_phase =
        std::make_shared<dyn::FlightPhaseManager>(std::move(phase_cfg));

    // 8. Dynamics -----------------------------------------------------------
    dyn::RocketDynamicsConfig dyn_cfg;
    dyn_cfg.mass_dry              = out.properties.mass.mass_dry_kg;
    dyn_cfg.mass_propellant       = out.properties.mass.mass_propellant_kg;
    dyn_cfg.gravity_model         = dyn::GravityModel::Constant;
    dyn_cfg.use_inertia_derivative =
        out.properties.dynamics.use_inertia_derivative;
    dyn_cfg.inertia_derivative_max_norm = 0.0;
    dyn_cfg.inertia_derivative_dt = 1e-3;
    out.dynamics = std::make_shared<dyn::RocketDynamics>(
        std::move(dyn_cfg),
        std::shared_ptr<const dyn::MassPropertiesModel>(out.mass_properties));

    // 9. Simulator ----------------------------------------------------------
    out.simulator = std::make_shared<sim::Simulator>(
        cfg, out.dynamics, out.atmosphere, out.propulsion,
        out.aerodynamics, out.actuator, out.flight_phase,
        out.mass_properties);

    // 10. Optional geometry-only StructuralModel (Rule #16 wire).
    //
    // Built only when the rocket YAML declares a non-zero
    // ``geometry.wall_thickness_m`` (parse_geometry converts from the
    // optional ``wall_thickness_mm`` alias). Outer radius derives from
    // canonical ``diameter_m``. Rule #13 (fail-loud): the constructor
    // throws on wall > radius, so malformed YAML aborts the build
    // rather than producing a silently-degraded simulator.
    //
    // No material strength or generic tactical limit is injected. Simulator
    // rigid-body moments produce advisory raw stress only, never a margin.
    // @req SR-STR-WIRE-001
    if (out.properties.geometry.wall_thickness_m > 0.0) {
        dyn::StructuralSpec ss{};
        ss.wall_thickness_m = static_cast<Scalar>(
            out.properties.geometry.wall_thickness_m);
        ss.tube_outer_radius_m = static_cast<Scalar>(
            out.properties.geometry.diameter_m * 0.5);
        out.simulator->set_structural_model(
            std::make_unique<dyn::StructuralModel>(std::move(ss)));
    }

    return out;
}

}  // namespace jihad::fleet
