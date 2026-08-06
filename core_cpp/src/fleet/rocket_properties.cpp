// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/rocket_properties.cpp — Load one rocket directory.
//
// Reads ``<dir>/rocket_properties.json`` (generated from YAML by
// ``tools/regenerate_rocket_json.py``) and produces a fully validated
// ``RocketProperties`` POD. See the header for design rationale.
//
// @req SR-DSN-FLEET-LOADER-001 @req SR-DSN-FLEET-LOADER-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/rocket_properties.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <sstream>
#include <utility>
#include <vector>

namespace jihad::fleet {

namespace {

constexpr const char* kSidecarFilename = "rocket_properties.json";

[[noreturn]] void fail(const std::string& where, const std::string& msg) {
    std::ostringstream oss;
    oss << "RocketLoader: " << where << ": " << msg;
    JIHAD_THROW_OR_TRAP(RocketLoaderError(oss.str()));
}

void require_finite(double value, const std::string& field) {
    if (!std::isfinite(value)) {
        fail(field, "non-finite value (NaN or Inf)");
    }
}

void require_positive(double value, const std::string& field) {
    require_finite(value, field);
    if (value <= 0.0) {
        std::ostringstream oss;
        oss << "non-positive value: " << value;
        fail(field, oss.str());
    }
}

const nlohmann::json& expect_object(
    const nlohmann::json& parent,
    const std::string& key,
    const std::string& parent_path)
{
    auto it = parent.find(key);
    if (it == parent.end()) {
        fail(parent_path + "." + key, "required object missing");
    }
    if (!it->is_object()) {
        fail(parent_path + "." + key, "expected JSON object");
    }
    return *it;
}

const nlohmann::json& expect_array(
    const nlohmann::json& parent,
    const std::string& key,
    const std::string& parent_path)
{
    auto it = parent.find(key);
    if (it == parent.end()) {
        fail(parent_path + "." + key, "required array missing");
    }
    if (!it->is_array()) {
        fail(parent_path + "." + key, "expected JSON array");
    }
    return *it;
}

double get_number(
    const nlohmann::json& obj,
    const std::string& key,
    const std::string& parent_path)
{
    auto it = obj.find(key);
    if (it == obj.end()) {
        fail(parent_path + "." + key, "required number missing");
    }
    if (!it->is_number()) {
        fail(parent_path + "." + key, "expected JSON number");
    }
    return it->get<double>();
}

std::string get_string(
    const nlohmann::json& obj,
    const std::string& key,
    const std::string& parent_path)
{
    auto it = obj.find(key);
    if (it == obj.end()) {
        fail(parent_path + "." + key, "required string missing");
    }
    if (!it->is_string()) {
        fail(parent_path + "." + key, "expected JSON string");
    }
    return it->get<std::string>();
}

std::optional<std::string> opt_string(
    const nlohmann::json& obj,
    const std::string& key)
{
    auto it = obj.find(key);
    if (it == obj.end() || !it->is_string()) {
        return std::nullopt;
    }
    return it->get<std::string>();
}

std::optional<int> opt_int(const nlohmann::json& obj, const std::string& key) {
    auto it = obj.find(key);
    if (it == obj.end() || !it->is_number_integer()) {
        return std::nullopt;
    }
    return it->get<int>();
}

std::optional<double> opt_number(const nlohmann::json& obj, const std::string& key) {
    auto it = obj.find(key);
    if (it == obj.end() || !it->is_number()) {
        return std::nullopt;
    }
    return it->get<double>();
}

std::array<double, 3> get_vec3(
    const nlohmann::json& obj,
    const std::string& key,
    const std::string& parent_path)
{
    auto it = obj.find(key);
    if (it == obj.end()) {
        fail(parent_path + "." + key, "required vec3 missing");
    }
    if (!it->is_array() || it->size() != 3) {
        fail(parent_path + "." + key, "expected JSON array of length 3");
    }
    std::array<double, 3> out{};
    for (size_t i = 0; i < 3; ++i) {
        if (!(*it)[i].is_number()) {
            fail(parent_path + "." + key + "[" + std::to_string(i) + "]",
                 "expected JSON number");
        }
        out[i] = (*it)[i].get<double>();
        require_finite(out[i], parent_path + "." + key + "[" + std::to_string(i) + "]");
    }
    return out;
}

InertiaTensor parse_inertia(
    const nlohmann::json& obj,
    const std::string& parent_path)
{
    InertiaTensor t{};
    t.Ixx = get_number(obj, "Ixx", parent_path);
    t.Iyy = get_number(obj, "Iyy", parent_path);
    t.Izz = get_number(obj, "Izz", parent_path);
    require_positive(t.Ixx, parent_path + ".Ixx");
    require_positive(t.Iyy, parent_path + ".Iyy");
    require_positive(t.Izz, parent_path + ".Izz");
    return t;
}

SchemaVersion parse_schema_version(const nlohmann::json& root) {
    const auto& obj = expect_object(root, "schema_version", "$");
    SchemaVersion v{};
    auto major = opt_int(obj, "major");
    auto minor = opt_int(obj, "minor");
    if (!major || !minor) {
        fail("$.schema_version", "missing major/minor integer fields");
    }
    v.major = *major;
    v.minor = *minor;
    if (v.major != 2) {
        std::ostringstream oss;
        oss << "unsupported schema major " << v.major
            << " (expected 2 — run tools/migrate_v1_to_v2.py for v1 rockets)";
        fail("$.schema_version", oss.str());
    }
    return v;
}

RocketMeta parse_meta(const nlohmann::json& root) {
    const auto& obj = expect_object(root, "meta", "$");
    RocketMeta m{};
    m.id = get_string(obj, "id", "$.meta");
    m.display_name = get_string(obj, "display_name", "$.meta");
    m.family = get_string(obj, "family", "$.meta");
    m.nation = opt_string(obj, "nation");
    m.operator_class = opt_string(obj, "operator_class");
    return m;
}

RocketGeometry parse_geometry(const nlohmann::json& root) {
    const auto& obj = expect_object(root, "geometry", "$");
    RocketGeometry g{};
    g.length_m = get_number(obj, "length_m", "$.geometry");
    g.diameter_m = get_number(obj, "diameter_m", "$.geometry");
    require_positive(g.length_m, "$.geometry.length_m");
    require_positive(g.diameter_m, "$.geometry.diameter_m");

    auto ref_area = opt_number(obj, "ref_area_m2");
    if (ref_area && std::isfinite(*ref_area) && *ref_area > 0.0) {
        g.ref_area_m2 = *ref_area;
    } else {
        // Derived from diameter when missing (matches Python loader).
        const double r = g.diameter_m * 0.5;
        g.ref_area_m2 = 3.14159265358979323846 * r * r;
    }

    // J-R7.7.5.24 — optional wall thickness for StructuralModel.
    // Accepts either ``wall_thickness_m`` (canonical SI) or
    // ``wall_thickness_mm`` (UI convention) and converts. Rule #12: any
    // non-finite or negative value is treated as "absent" → disabled,
    // rather than propagating NaN into the structural model.
    auto wall_m = opt_number(obj, "wall_thickness_m");
    if (!wall_m) {
        if (auto wall_mm = opt_number(obj, "wall_thickness_mm")) {
            wall_m = (*wall_mm) * 1e-3;
        }
    }
    if (wall_m && std::isfinite(*wall_m) && *wall_m > 0.0) {
        // Sanity: wall ≤ outer radius. If user specifies a wall thicker
        // than the radius the YAML is wrong — fail-loud (Rule #13).
        const double r = g.diameter_m * 0.5;
        if (*wall_m > r) {
            fail("$.geometry.wall_thickness_m",
                 "must be <= diameter_m/2");
        }
        g.wall_thickness_m = *wall_m;
    } else {
        g.wall_thickness_m = 0.0;  // disabled
    }

    g.fin_count = opt_int(obj, "fin_count");
    g.fin_config_type = opt_string(obj, "fin_config_type");
    g.fin_location_kind = opt_string(obj, "fin_location_kind");
    return g;
}

RocketMass parse_mass(const nlohmann::json& root) {
    const auto& obj = expect_object(root, "mass", "$");
    RocketMass m{};
    m.mass_dry_kg = get_number(obj, "mass_dry_kg", "$.mass");
    m.mass_propellant_kg = get_number(obj, "mass_propellant_kg", "$.mass");
    require_positive(m.mass_dry_kg, "$.mass.mass_dry_kg");
    require_finite(m.mass_propellant_kg, "$.mass.mass_propellant_kg");
    if (m.mass_propellant_kg < 0.0) {
        fail("$.mass.mass_propellant_kg", "negative propellant mass");
    }

    m.cg_dry_body_m = get_vec3(obj, "cg_dry_body_m", "$.mass");

    const bool has_propellant_cg = obj.find("cg_propellant_body_m") != obj.end();
    const bool has_full_cg = obj.find("cg_full_body_m") != obj.end();
    if (!has_propellant_cg && !has_full_cg) {
        fail("$.mass",
             "one of cg_propellant_body_m or cg_full_body_m is required");
    }

    std::optional<std::array<double, 3>> full_cg;
    if (has_full_cg) {
        full_cg = get_vec3(obj, "cg_full_body_m", "$.mass");
    }
    if (has_propellant_cg) {
        m.cg_propellant_body_m =
            get_vec3(obj, "cg_propellant_body_m", "$.mass");
    } else if (m.mass_propellant_kg > 0.0) {
        // The public schema permits the complete-vehicle CG anchor instead
        // of the propellant centroid. Convert it into the internal mass-model
        // representation without changing the catalog schema:
        //   x_prop = ((m_dry + m_prop) x_full - m_dry x_dry) / m_prop.
        const double wet_mass_kg = m.mass_dry_kg + m.mass_propellant_kg;
        for (std::size_t axis = 0; axis < 3; ++axis) {
            m.cg_propellant_body_m[axis] =
                (wet_mass_kg * (*full_cg)[axis] -
                 m.mass_dry_kg * m.cg_dry_body_m[axis]) /
                m.mass_propellant_kg;
            require_finite(m.cg_propellant_body_m[axis],
                           "$.mass.cg_propellant_body_m[derived]");
        }
    } else {
        // With no propellant the centroid is physically inert. Keep it at the
        // dry CG and require the authored full anchor to describe the same
        // configuration.
        m.cg_propellant_body_m = m.cg_dry_body_m;
    }

    if (full_cg) {
        constexpr double kCgConsistencyToleranceM = 1.0e-6;
        const double wet_mass_kg = m.mass_dry_kg + m.mass_propellant_kg;
        for (std::size_t axis = 0; axis < 3; ++axis) {
            const double reconstructed_full_cg_m =
                (m.mass_dry_kg * m.cg_dry_body_m[axis] +
                 m.mass_propellant_kg * m.cg_propellant_body_m[axis]) /
                wet_mass_kg;
            if (std::abs(reconstructed_full_cg_m - (*full_cg)[axis]) >
                kCgConsistencyToleranceM) {
                fail("$.mass.cg_full_body_m",
                     "conflicts with dry/propellant mass and CG fields");
            }
        }
    }

    m.inertia_dry = parse_inertia(
        expect_object(obj, "inertia_dry", "$.mass"), "$.mass.inertia_dry");
    // Every current live catalog sidecar declares ``inertia_full``.
    // Retain the deterministic ``inertia_dry`` fallback for legacy
    // migrated_v1 inputs outside the live catalog and for the explicit
    // compatibility regression fixture. Such inputs under-estimate
    // pre-burn rotational inertia by the propellant contribution.
    if (auto it = obj.find("inertia_full");
        it != obj.end() && it->is_object()) {
        m.inertia_full = parse_inertia(*it, "$.mass.inertia_full");
    } else {
        m.inertia_full = m.inertia_dry;
    }
    return m;
}

RocketStage parse_stage(
    const nlohmann::json& obj,
    size_t index)
{
    const std::string path = "$.stages[" + std::to_string(index) + "]";
    if (!obj.is_object()) {
        fail(path, "expected JSON object");
    }
    RocketStage s{};
    s.stage_id = get_string(obj, "stage_id", path);
    s.propellant = get_string(obj, "propellant", path);
    // Optional per-stage mass override block.
    if (auto it = obj.find("mass"); it != obj.end() && it->is_object()) {
        s.mass_overrides.mass_dry_kg = it->value("mass_dry_kg", 0.0);
        s.mass_overrides.mass_propellant_kg = it->value("mass_propellant_kg", 0.0);
    }

    if (s.propellant == "solid") {
        if (auto it = obj.find("solid"); it != obj.end() && it->is_object()) {
            SolidStage solid{};
            solid.thrust_curve_csv =
                get_string(*it, "thrust_curve_csv", path + ".solid");
            solid.nozzle_exit_area_m2 = opt_number(*it, "nozzle_exit_area_m2");
            solid.burn_time_s = opt_number(*it, "burn_time_s");
            solid.isp_vacuum_s = opt_number(*it, "isp_vacuum_s");
            s.solid = std::move(solid);
        } else {
            fail(path + ".solid",
                 "propellant=solid but no solid{} block present");
        }
    } else if (s.propellant == "liquid") {
        // R3.13b.3B — liquid stage support (falcon9_s1_lite REMOVED J-R7.7.5.23; support retained for future liquid rockets).
        // The liquid block carries ``thrust_curve_csv`` (nominal/full-throttle
        // profile) plus engine-spec metadata. Throttle is applied at runtime,
        // not baked into the CSV.
        if (auto it = obj.find("liquid"); it != obj.end() && it->is_object()) {
            LiquidStage liquid{};
            liquid.thrust_curve_csv =
                get_string(*it, "thrust_curve_csv", path + ".liquid");
            liquid.isp_vacuum_s          = opt_number(*it, "isp_vacuum_s");
            liquid.thrust_nominal_n      = opt_number(*it, "thrust_nominal_n");
            liquid.mass_flow_nominal_kgs = opt_number(*it, "mass_flow_nominal_kgs");
            liquid.throttle_min_pct      = opt_number(*it, "throttle_min_pct");
            liquid.throttle_max_pct      = opt_number(*it, "throttle_max_pct");
            liquid.fuel                  = opt_string(*it, "fuel");
            liquid.oxidiser              = opt_string(*it, "oxidiser");
            liquid.of_ratio              = opt_number(*it, "of_ratio");
            s.liquid = std::move(liquid);
        } else {
            fail(path + ".liquid",
                 "propellant=liquid but no liquid{} block present");
        }
    }
    // hybrid intentionally left for a later session — accessible via raw_json.
    return s;
}

AeroFiles parse_aero(const nlohmann::json& root) {
    const auto& obj = expect_object(root, "aero", "$");
    AeroFiles a{};
    // Only ``aero_coeffs_csv`` is required — every committed rocket
    // ships it, and the R3.13a Simulator factory consumes only this
    // table. The other seven filenames (ca_3d_*, damping, fin_def,
    // fin drag, roll, and launcher-support CAA)
    // describe higher-fidelity aero pieces that 5 catalog rockets omit
    // (ZO/booster, ZO_n/warhead, Ge, Gehad1, tail_single_s). Keeping
    // them optional lets the factory still produce a Simulator from
    // those rockets; downstream callers that need the extra tables can
    // check for empty strings.
    a.aero_coeffs_csv     = get_string(obj, "aero_coeffs_csv", "$.aero");
    a.ca_3d_motor_on_csv  = opt_string(obj, "ca_3d_motor_on_csv").value_or("");
    a.ca_3d_motor_off_csv = opt_string(obj, "ca_3d_motor_off_csv").value_or("");
    a.damping_coeffs_csv  = opt_string(obj, "damping_coeffs_csv").value_or("");
    a.fin_deflection_csv  = opt_string(obj, "fin_deflection_csv").value_or("");
    a.roll_aero_csv       = opt_string(obj, "roll_aero_csv").value_or("");
    a.launcher_support_caa_csv =
        opt_string(obj, "launcher_support_caa_csv").value_or("");
    a.moment_reference_point_m =
        opt_number(obj, "moment_reference_point_m");
    a.moment_reference_semantics =
        opt_string(obj, "moment_reference_semantics")
            .value_or("fixed_reference_station");
    if (a.moment_reference_semantics != "fixed_reference_station" &&
        a.moment_reference_semantics != "coefficient_about_live_cg") {
        fail("$.aero.moment_reference_semantics",
             "must be fixed_reference_station or coefficient_about_live_cg");
    }
    if (a.moment_reference_semantics == "coefficient_about_live_cg" &&
        a.moment_reference_point_m.has_value()) {
        fail("$.aero",
             "coefficient_about_live_cg forbids moment_reference_point_m");
    }
    if (a.moment_reference_point_m) {
        require_finite(*a.moment_reference_point_m,
                       "$.aero.moment_reference_point_m");
        if (*a.moment_reference_point_m < 0.0) {
            fail("$.aero.moment_reference_point_m",
                 "must be >= 0 m from the nose");
        }
    }
    a.damping_units =
        opt_string(obj, "damping_units").value_or("per_radian");
    if (a.damping_units != "per_radian" &&
        a.damping_units != "per_degree") {
        fail("$.aero.damping_units",
             "must be 'per_radian' or 'per_degree'");
    }
    a.damping_rate_reference =
        opt_string(obj, "damping_rate_reference")
            .value_or("coordinate_relative");
    if (a.damping_rate_reference != "coordinate_relative" &&
        a.damping_rate_reference != "inertial") {
        fail("$.aero.damping_rate_reference",
             "must be 'coordinate_relative' or 'inertial'");
    }
    a.low_mach_policy =
        opt_string(obj, "low_mach_policy").value_or("hold_lowest_slice");
    if (a.low_mach_policy != "hold_lowest_slice" &&
        a.low_mach_policy != "linear_extrapolate_first_interval") {
        fail("$.aero.low_mach_policy",
             "must be 'hold_lowest_slice' or "
             "'linear_extrapolate_first_interval'");
    }
    a.static_alpha_policy =
        opt_string(obj, "static_alpha_policy")
            .value_or("hold_authored_envelope");
    if (a.static_alpha_policy != "hold_authored_envelope" &&
        a.static_alpha_policy !=
            "linear_extrapolate_boundary_intervals") {
        fail("$.aero.static_alpha_policy",
             "must be 'hold_authored_envelope' or "
             "'linear_extrapolate_boundary_intervals'");
    }
    a.sideslip_angle_policy =
        opt_string(obj, "sideslip_angle_policy")
            .value_or("three_dimensional_velocity");
    if (a.sideslip_angle_policy != "three_dimensional_velocity" &&
        a.sideslip_angle_policy != "axial_yaw_plane") {
        fail("$.aero.sideslip_angle_policy",
             "must be 'three_dimensional_velocity' or 'axial_yaw_plane'");
    }
    a.force_application_policy =
        opt_string(obj, "force_application_policy")
            .value_or("crossflow_energy_guard");
    if (a.force_application_policy != "crossflow_energy_guard" &&
        a.force_application_policy != "direct_body_coefficients") {
        fail("$.aero.force_application_policy",
             "must be 'crossflow_energy_guard' or "
             "'direct_body_coefficients'");
    }
    a.ca_angle_policy =
        opt_string(obj, "ca_angle_policy").value_or("total_angle");
    if (a.ca_angle_policy != "total_angle" &&
        a.ca_angle_policy != "pitch_plane_alpha") {
        fail("$.aero.ca_angle_policy",
             "must be 'total_angle' or 'pitch_plane_alpha'");
    }
    a.ca_reynolds_coordinate =
        opt_string(obj, "ca_reynolds_coordinate")
            .value_or("dimensionless");
    if (a.ca_reynolds_coordinate != "dimensionless" &&
        a.ca_reynolds_coordinate != "rho_velocity_over_mu_per_m") {
        fail("$.aero.ca_reynolds_coordinate",
             "must be 'dimensionless' or "
             "'rho_velocity_over_mu_per_m'");
    }
    // `fin_deflection_drag.csv` is optional. The current live catalog ships
    // six files: five are declared explicitly and one is discovered through
    // this canonical sibling filename. When neither a declaration nor a
    // sibling file exists, the factory's existence check leaves
    // `tables.cd_delta` empty and AerodynamicsModel uses default behaviour.
    a.fin_deflection_drag_csv =
        opt_string(obj, "fin_deflection_drag_csv")
            .value_or("fin_deflection_drag.csv");
    return a;
}

RocketDynamicsPolicy parse_dynamics(const nlohmann::json& root) {
    RocketDynamicsPolicy policy{};
    const auto it = root.find("dynamics");
    if (it == root.end()) {
        return policy;
    }
    if (!it->is_object()) {
        fail("$.dynamics", "expected JSON object");
    }

    const auto interpolation = it->find("inertia_interpolation");
    if (interpolation != it->end()) {
        if (!interpolation->is_string()) {
            fail("$.dynamics.inertia_interpolation", "expected JSON string");
        }
        policy.inertia_interpolation = interpolation->get<std::string>();
        if (policy.inertia_interpolation != "cholesky_spd" &&
            policy.inertia_interpolation != "linear_tensor") {
            fail("$.dynamics.inertia_interpolation",
                 "must be 'cholesky_spd' or 'linear_tensor'");
        }
    }

    const auto inertia_rate = it->find("use_inertia_derivative");
    if (inertia_rate != it->end()) {
        if (!inertia_rate->is_boolean()) {
            fail("$.dynamics.use_inertia_derivative",
                 "expected JSON boolean");
        }
        policy.use_inertia_derivative = inertia_rate->get<bool>();
    }
    return policy;
}

}  // namespace

RocketProperties load_rocket_properties(const std::filesystem::path& rocket_dir)
{
    namespace fs = std::filesystem;

    if (!fs::is_directory(rocket_dir)) {
        fail(rocket_dir.string(), "not a directory");
    }
    const fs::path sidecar = rocket_dir / kSidecarFilename;
    if (!fs::is_regular_file(sidecar)) {
        // R3.13b — Multi-stage detection. Top-level multi-stage rocket
        // dirs (ZO_n, ph2_n, ZO_n, ph2_n) carry only a `stages/`
        // subdirectory; each stage is a self-contained single-stage
        // rocket from the loader's perspective. Surface a friendly
        // error that lists the available stage paths so the operator
        // can re-invoke with the correct target.
        // @req SR-DSN-FLEET-MULTISTAGE-002
        const fs::path stages_dir = rocket_dir / "stages";
        if (fs::is_directory(stages_dir)) {
            std::ostringstream oss;
            oss << "missing rocket_properties.json at " << rocket_dir.string()
                << " — this is a multi-stage rocket directory. Pick a stage:";
            std::vector<std::string> stage_paths;
            for (const auto& entry : fs::directory_iterator(stages_dir)) {
                if (entry.is_directory() &&
                    fs::is_regular_file(entry.path() / kSidecarFilename)) {
                    stage_paths.push_back(entry.path().string());
                }
            }
            std::sort(stage_paths.begin(), stage_paths.end());
            for (const auto& sp : stage_paths) {
                oss << "\n  --rocket=" << sp;
            }
            if (stage_paths.empty()) {
                oss << "\n  (no stage subdirs with rocket_properties.json found)";
            }
            fail(rocket_dir.string(), oss.str());
        }
        fail(sidecar.string(),
             "missing rocket_properties.json — run "
             "`python3 tools/regenerate_rocket_json.py --write` first");
    }

    std::ifstream in(sidecar);
    if (!in.is_open()) {
        fail(sidecar.string(), "cannot open for reading");
    }

    nlohmann::json root;
    root = nlohmann::json::parse(in, nullptr, false);
    if (root.is_discarded()) {
        fail(sidecar.string(), "JSON parse error");
    }
    if (!root.is_object()) {
        fail(sidecar.string(), "top-level JSON value must be an object");
    }

    RocketProperties out{};
    out.directory = fs::absolute(rocket_dir);
    out.schema_version = parse_schema_version(root);
    out.meta = parse_meta(root);
    out.geometry = parse_geometry(root);
    out.mass = parse_mass(root);

    const auto& stages = expect_array(root, "stages", "$");
    if (stages.empty()) {
        fail("$.stages", "must contain at least one stage entry");
    }
    out.stages.reserve(stages.size());
    for (size_t i = 0; i < stages.size(); ++i) {
        out.stages.push_back(parse_stage(stages[i], i));
    }

    out.aero = parse_aero(root);
    out.dynamics = parse_dynamics(root);
    if (out.aero.moment_reference_point_m &&
        *out.aero.moment_reference_point_m > out.geometry.length_m) {
        fail("$.aero.moment_reference_point_m",
             "must lie within geometry.length_m");
    }
    out.raw_json = std::move(root);
    return out;
}

std::filesystem::path resolve_aero_csv(
    const RocketProperties& p,
    const std::string& field)
{
    const std::string* name = nullptr;
    if      (field == "aero_coeffs_csv")     name = &p.aero.aero_coeffs_csv;
    else if (field == "ca_3d_motor_on_csv")  name = &p.aero.ca_3d_motor_on_csv;
    else if (field == "ca_3d_motor_off_csv") name = &p.aero.ca_3d_motor_off_csv;
    else if (field == "damping_coeffs_csv")  name = &p.aero.damping_coeffs_csv;
    else if (field == "fin_deflection_csv")  name = &p.aero.fin_deflection_csv;
    else if (field == "fin_deflection_drag_csv")
                                              name = &p.aero.fin_deflection_drag_csv;
    else if (field == "roll_aero_csv")       name = &p.aero.roll_aero_csv;
    else if (field == "launcher_support_caa_csv")
        name = &p.aero.launcher_support_caa_csv;
    else {
        fail("resolve_aero_csv", "unknown aero field: " + field);
    }
    if (name->empty()) return {};
    return p.directory / *name;
}

std::filesystem::path resolve_thrust_curve_csv(const RocketProperties& p)
{
    if (p.stages.empty()) {
        fail("resolve_thrust_curve_csv", "rocket has no stages");
    }
    const auto& s0 = p.stages.front();
    // Solid + liquid stages both ship a ``thrust_curve_csv`` field. Hybrid
    // stays unsupported here until a later session.
    if (s0.solid && !s0.solid->thrust_curve_csv.empty()) {
        return p.directory / s0.solid->thrust_curve_csv;
    }
    if (s0.liquid && !s0.liquid->thrust_curve_csv.empty()) {
        return p.directory / s0.liquid->thrust_curve_csv;
    }
    fail("resolve_thrust_curve_csv",
         "first stage carries no thrust_curve_csv "
         "(propellant=" + s0.propellant + ")");
}

}  // namespace jihad::fleet
