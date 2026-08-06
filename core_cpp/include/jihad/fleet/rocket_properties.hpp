// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/fleet/rocket_properties.hpp — Plain-old-data view of one
// JIHAD rocket model directory (web/public/data/rocket_models/<id>/).
//
// Carries the mass + geometry + stage + aero-table-paths block read from
// the JSON sidecar produced by ``tools/regenerate_rocket_json.py``. The
// aero-table content itself is loaded by a later session (J-R3.13.3 CSV
// tables); here we only carry filenames + filesystem context so the
// loader chain can compose a Simulator without recursing back into
// Python.
//
// Design constraints:
//   * POD-only — no inheritance, no virtual, std::optional for missing
//     fields. The struct is freely copyable and trivially serialisable
//     for future Foxglove / MCAP roundtrips.
//   * No yaml-cpp dependency — only nlohmann::json (already in the
//     build per R3.2 algorithm registry).
//   * Bilingual rockets (Arabic comments in source YAML) supported —
//     the sidecar JSON is UTF-8 and the loader treats strings as opaque
//     byte sequences.
//
// @req SR-DSN-FLEET-LOADER-001
//   The JSON loader MUST round-trip every required field bit-exact
//   against the YAML source (validated by Python parity test).
//
// @req SR-DSN-FLEET-LOADER-002
//   Loading the same rocket directory twice MUST yield ==-equal structs
//   (no hidden globals, no clock-dependent fields).

#pragma once

#include <array>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

namespace jihad::fleet {

/// Schema version embedded at the top of every rocket_properties.{yaml,json}.
/// The C++ loader only accepts major == 2 (R3.1 v2 schema). Older v1
/// rockets must be migrated via ``tools/migrate_v1_to_v2.py`` first.
struct SchemaVersion {
    int major{0};
    int minor{0};
};

/// Identity + provenance block — populated from ``meta.*`` in the JSON.
struct RocketMeta {
    std::string id;                       ///< stable ID (lowercase, no spaces)
    std::string display_name;             ///< human-readable name
    std::string family;                   ///< taxonomic family (e.g. "air_to_air_short_range")
    std::optional<std::string> nation;    ///< country of origin (optional, mostly _lite rockets)
    std::optional<std::string> operator_class;
};

/// Outer geometric envelope of the rocket.
/// ``ref_area_m2`` is derived from the diameter when missing in the YAML.
///
/// J-R7.7.5.24 (Rule #16 wall_thickness wiring):
/// ``wall_thickness_m`` is OPTIONAL. When > 0 the simulator factory builds a
/// ``StructuralModel`` member that runs the bending/stress envelope check
/// each tick. When 0 (or missing) the structural check is disabled and the
/// snapshot's structural fields stay at their nominal defaults.
struct RocketGeometry {
    double length_m{0.0};
    double diameter_m{0.0};
    double ref_area_m2{0.0};
    double wall_thickness_m{0.0};                     ///< 0 → disabled, > 0 → enables StructuralModel
    std::optional<int> fin_count;
    std::optional<std::string> fin_config_type;       ///< "X" | "+" | (other)
    std::optional<std::string> fin_location_kind;     ///< "tail" | "canard" | ...
};

/// 3×3 inertia tensor block. Off-diagonal terms not used (axisymmetric).
struct InertiaTensor {
    double Ixx{0.0};
    double Iyy{0.0};
    double Izz{0.0};
};

/// Mass + CG + inertia at "dry" (burnout) and "full" (pre-burn) states.
struct RocketMass {
    double mass_dry_kg{0.0};
    double mass_propellant_kg{0.0};

    /// Body-frame CG position when no propellant remains, [x, y, z] (m).
    std::array<double, 3> cg_dry_body_m{0.0, 0.0, 0.0};
    /// Centroid of the propellant mass alone, [x, y, z] (m). The full/wet
    /// vehicle CG must be mass-weighted with cg_dry_body_m.
    std::array<double, 3> cg_propellant_body_m{0.0, 0.0, 0.0};

    InertiaTensor inertia_dry{};
    InertiaTensor inertia_full{};
};

/// Solid-propellant stage parameters.
struct SolidStage {
    std::string thrust_curve_csv;                  ///< CSV filename, relative to rocket dir
    std::optional<double> nozzle_exit_area_m2;
    std::optional<double> burn_time_s;             ///< only present in fleet `_lite` rockets
    std::optional<double> isp_vacuum_s;
};

/// Liquid-propellant stage parameters. Added in R3.13b.3B (falcon9_s1_lite REMOVED J-R7.7.5.23; retained for future liquid rockets).
///
/// The thrust curve carries the *nominal* (full-throttle) thrust profile
/// derived from ``thrust_nominal_n`` × ``mass_flow_nominal_kgs``. Throttle
/// commands are applied at runtime by the controller and are NOT baked
/// into the CSV (matches SpaceX / NASA / DLR liquid-engine YAML conventions).
struct LiquidStage {
    std::string thrust_curve_csv;                  ///< CSV filename, relative to rocket dir
    std::optional<double> isp_vacuum_s;
    std::optional<double> thrust_nominal_n;        ///< full-throttle vacuum thrust
    std::optional<double> mass_flow_nominal_kgs;   ///< full-throttle propellant mass flow
    std::optional<double> throttle_min_pct;        ///< control authority lower bound
    std::optional<double> throttle_max_pct;        ///< usually 100 (full throttle)
    std::optional<std::string> fuel;
    std::optional<std::string> oxidiser;
    std::optional<double> of_ratio;                ///< oxidiser/fuel mass ratio
};

/// One stage entry under ``stages[]``. Solid + liquid are first-class;
/// hybrid stays accessible via raw_json until a later session.
struct RocketStage {
    std::string stage_id;
    std::string propellant;                        ///< "solid" | "liquid" | "hybrid"
    RocketMass mass_overrides{};
    std::optional<SolidStage> solid;
    std::optional<LiquidStage> liquid;
    // hybrid intentionally not surfaced yet — kept in the raw_json
    // member for forward compatibility.
};

/// File-path block for the eight aero CSV tables that
/// ``web/public/data/rocket_models/<id>/`` may expose. Each entry is a
/// filename relative to the rocket dir; the loader resolves them to
/// absolute paths and stores both.
///
/// Only ``aero_coeffs_csv`` is mandatory. The other seven are optional
/// and either come from the JSON sidecar or default to the canonical
/// filename when the sidecar omits the field — callers MUST check
/// ``std::filesystem::exists()`` on the resolved path before loading,
/// since the canonical default applies even when no file is present
/// on disk (~17 of 25 rocket dirs ship `fin_deflection_drag.csv`).
struct AeroFiles {
    std::string aero_coeffs_csv;
    std::string ca_3d_motor_on_csv;
    std::string ca_3d_motor_off_csv;
    std::string damping_coeffs_csv;
    std::string fin_deflection_csv;
    std::string fin_deflection_drag_csv;   ///< R3.13b — defaults to "fin_deflection_drag.csv"
    std::string roll_aero_csv;
    /// Optional CAA(Mach, rho*V/mu [1/m]) surface evaluated by the
    /// aerodynamic model while the vehicle remains launcher-supported.
    std::string launcher_support_caa_csv;
    /// Axial station (m from nose) about which the authored Cm/Cn tables
    /// are defined.  Missing preserves the historical wet-CG fallback.
    std::optional<double> moment_reference_point_m;
    /// Meaning of the authored moment coefficients with respect to CG motion.
    /// fixed_reference_station applies the generic live-CG transfer;
    /// coefficient_about_live_cg declares that the deck already reports the
    /// moment about the live CG and therefore forbids a second transfer.
    std::string moment_reference_semantics = "fixed_reference_station";
    /// Unit basis of the authored rotational-rate damping derivatives.
    /// "per_radian" is the modern default; legacy decks may declare
    /// "per_degree" and receive the explicit rad/s -> deg/s conversion.
    std::string damping_units = "per_radian";
    /// Frame in which the source deck authored p/q/r damping coordinates.
    /// Modern decks use coordinate-relative body rates. Recovered source
    /// decks may explicitly request inertial body rates.
    std::string damping_rate_reference = "coordinate_relative";
    /// Behavior below the first authored Mach station. The default holds the
    /// first slice; recovered legacy decks may explicitly extrapolate the
    /// first interval down to Mach 0.
    std::string low_mach_policy = "hold_lowest_slice";
    /// Behavior of static CN/CM beyond the authored alpha axis.  The default
    /// holds the boundary; recovered decks may extend the boundary interval.
    std::string static_alpha_policy = "hold_authored_envelope";
    /// Definition of sideslip beta. The default uses the full 3-D velocity;
    /// independent-plane decks may explicitly use atan2(v_body_y, v_body_x).
    std::string sideslip_angle_policy = "three_dimensional_velocity";
    /// Conversion of coefficient totals to body forces. The modern default
    /// owns crossflow + energy projection; source decks can declare direct
    /// q*S*C body-axis application.
    std::string force_application_policy = "crossflow_energy_guard";
    /// Angle used to query CA tables. Default uses total alpha; legacy
    /// independently-reduced decks may declare pitch-plane alpha.
    std::string ca_angle_policy = "total_angle";
    /// Third-axis meaning for Reynolds-aware CA tables.
    std::string ca_reynolds_coordinate = "dimensionless";
};

/// Catalog-selected variable-mass rotational model. The defaults preserve the
/// modern plant. Recovered/reference decks can select other declared models
/// without any vehicle-name branch in the simulator factory.
struct RocketDynamicsPolicy {
    /// "cholesky_spd" | "linear_tensor"
    std::string inertia_interpolation = "cholesky_spd";
    /// Include -I_dot*omega in the rigid-body angular momentum equation.
    bool use_inertia_derivative = true;
};

/// Aggregate view of one rocket model directory.
///
/// ``directory`` is the absolute path on disk (so the aero CSV resolver
/// can join filenames without re-discovering it). ``raw_json`` holds the
/// untouched nlohmann::json so callers needing fields not surfaced here
/// (``envelope``, ``validation``, ``capabilities``) can read them
/// directly without forcing the struct to keep growing.
struct RocketProperties {
    std::filesystem::path directory;
    SchemaVersion schema_version{};
    RocketMeta meta{};
    RocketGeometry geometry{};
    RocketMass mass{};
    std::vector<RocketStage> stages;
    AeroFiles aero{};
    RocketDynamicsPolicy dynamics{};
    nlohmann::json raw_json;
};

/// Thrown by ``load_rocket_properties`` on schema / IO failures.
class RocketLoaderError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

/// Load ``<rocket_dir>/rocket_properties.json`` into a ``RocketProperties``.
///
/// The JSON sidecar is the canonical input (run
/// ``tools/regenerate_rocket_json.py`` after editing the YAML). On any
/// of the following, throws ``RocketLoaderError`` with a human-readable
/// message that points to the offending field path:
///
///   * missing rocket directory or missing sidecar
///   * unparseable JSON
///   * schema_version.major != 2
///   * required fields missing (geometry, mass, stages[0])
///   * non-finite values in critical scalars (mass, inertia, lengths)
///
/// Optional fields (``envelope``, ``validation``, ``launch``, ``seekers``)
/// are kept in ``raw_json`` only — they don't gate loading.
RocketProperties load_rocket_properties(const std::filesystem::path& rocket_dir);

/// Absolute path to one aero CSV by name, joined against ``properties.directory``.
/// Returns an empty path if the field is empty in ``properties.aero``.
std::filesystem::path resolve_aero_csv(
    const RocketProperties& properties,
    const std::string& csv_field_name);

/// Absolute path to the first-stage thrust curve CSV.
/// Throws if no stages or the first stage carries no thrust curve.
std::filesystem::path resolve_thrust_curve_csv(const RocketProperties& properties);

}  // namespace jihad::fleet
