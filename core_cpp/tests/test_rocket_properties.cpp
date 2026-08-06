// SPDX-License-Identifier: Apache-2.0
// tests/test_rocket_properties.cpp — Cover the JSON sidecar loader against
// committed `web/public/data/rocket_models/` files. Anchors R3.13 layer 1
// (J-R3.13.2).
//
// @req SR-DSN-FLEET-LOADER-001 — round-trip fields bit-exact
// @req SR-DSN-FLEET-LOADER-002 — deterministic across reloads

#include "jihad/fleet/rocket_properties.hpp"

#include <gtest/gtest.h>

#include <cstdlib>
#include <filesystem>
#include <fstream>

#include <nlohmann/json.hpp>

namespace {

namespace fs = std::filesystem;
using jihad::fleet::load_rocket_properties;
using jihad::fleet::RocketLoaderError;
using jihad::fleet::resolve_aero_csv;
using jihad::fleet::resolve_thrust_curve_csv;

// Project root is reachable from the build tree via CMake's CTest WORKING
// DIRECTORY (we run tests from ``core_cpp/build/`` so ``../../`` lands on the
// repo root). Provide an override env so manual invocations from anywhere
// still resolve the rocket catalog.
fs::path project_root() {
    if (const char* env = std::getenv("JIHAD_PROJECT_ROOT")) {
        return fs::path(env);
    }
    return fs::current_path() / "../..";
}

fs::path rocket_dir(const std::string& id) {
    return fs::canonical(project_root() / "web" / "public" / "data" /
                         "rocket_models" / id);
}

}  // namespace

TEST(RocketPropertiesLoader, LoadsAim9Lite) {
    auto p = load_rocket_properties(rocket_dir("aim9_lite"));

    EXPECT_EQ(p.schema_version.major, 2);
    // aim9_lite was migrated to schema v2.1 (launcher block); the SSOT
    // (web/public/data/rocket_models/aim9_lite) is {major:2, minor:1}.
    EXPECT_EQ(p.schema_version.minor, 1);
    EXPECT_EQ(p.meta.id, "aim9_lite");
    EXPECT_EQ(p.meta.family, "air_to_air_short_range");
    ASSERT_TRUE(p.meta.nation.has_value());
    EXPECT_EQ(*p.meta.nation, "USA");

    EXPECT_DOUBLE_EQ(p.geometry.length_m,   3.028);
    EXPECT_DOUBLE_EQ(p.geometry.diameter_m, 0.127);
    EXPECT_NEAR(p.geometry.ref_area_m2, 0.012667686977437444, 1e-15);

    EXPECT_DOUBLE_EQ(p.mass.mass_dry_kg,        55.0);
    EXPECT_DOUBLE_EQ(p.mass.mass_propellant_kg, 30.0);
    EXPECT_DOUBLE_EQ(p.mass.cg_dry_body_m[0],         1.5);
    EXPECT_DOUBLE_EQ(p.mass.cg_propellant_body_m[0],  1.8);
    EXPECT_DOUBLE_EQ(p.mass.inertia_dry.Ixx,   0.02);
    EXPECT_DOUBLE_EQ(p.mass.inertia_dry.Iyy,   4.0);
    EXPECT_DOUBLE_EQ(p.mass.inertia_full.Iyy,  5.5);

    ASSERT_EQ(p.stages.size(), 1u);
    EXPECT_EQ(p.stages[0].stage_id,   "main");
    EXPECT_EQ(p.stages[0].propellant, "solid");
    ASSERT_TRUE(p.stages[0].solid.has_value());
    EXPECT_EQ(p.stages[0].solid->thrust_curve_csv, "thrust_curve.csv");
    ASSERT_TRUE(p.stages[0].solid->burn_time_s.has_value());
    EXPECT_DOUBLE_EQ(*p.stages[0].solid->burn_time_s, 6.0);

    EXPECT_EQ(p.aero.aero_coeffs_csv,      "aero_coeffs.csv");
    EXPECT_EQ(p.aero.ca_3d_motor_on_csv,   "ca_3d_coeffs_motor_on.csv");
    EXPECT_EQ(p.aero.fin_deflection_csv,   "fin_deflection_coeffs.csv");
}

TEST(RocketPropertiesLoader, InertiaFullFallsBackToInertiaDry) {
    // Exercise the legacy omission contract with a local derivative of a
    // healthy catalog fixture; no live rocket is assigned missing inertia.
    const fs::path tmp = fs::temp_directory_path() /
                         "jihad_test_rocket_properties_inertia_fallback";
    fs::remove_all(tmp);
    fs::create_directories(tmp);
    nlohmann::json raw;
    {
        std::ifstream in(rocket_dir("rocket_canard_single_Sa_r") /
                         "rocket_properties.json");
        in >> raw;
    }
    raw["mass"].erase("inertia_full");
    {
        std::ofstream out(tmp / "rocket_properties.json");
        out << raw.dump(2) << '\n';
    }
    auto p = load_rocket_properties(tmp);
    EXPECT_GT(p.mass.inertia_dry.Ixx, 0.0);
    EXPECT_DOUBLE_EQ(p.mass.inertia_dry.Ixx, p.mass.inertia_full.Ixx);
    EXPECT_DOUBLE_EQ(p.mass.inertia_dry.Iyy, p.mass.inertia_full.Iyy);
    EXPECT_DOUBLE_EQ(p.mass.inertia_dry.Izz, p.mass.inertia_full.Izz);
    fs::remove_all(tmp);
}

TEST(RocketPropertiesLoader, LoadsAuthoredAeroMomentReferenceSemantics) {
    auto p = load_rocket_properties(rocket_dir("rocket_canard_warhead_raj"));
    ASSERT_TRUE(p.aero.moment_reference_point_m.has_value());
    EXPECT_DOUBLE_EQ(*p.aero.moment_reference_point_m, 1.995907);
    EXPECT_EQ(p.aero.moment_reference_semantics,
              "fixed_reference_station");
    EXPECT_EQ(p.aero.damping_units, "per_degree");
    EXPECT_EQ(p.aero.damping_rate_reference, "inertial");
    EXPECT_EQ(
        p.aero.low_mach_policy, "linear_extrapolate_first_interval");
    EXPECT_EQ(p.aero.static_alpha_policy, "hold_authored_envelope");
    EXPECT_EQ(p.aero.sideslip_angle_policy, "axial_yaw_plane");
    EXPECT_EQ(p.aero.force_application_policy, "crossflow_energy_guard");
    EXPECT_EQ(
        p.aero.ca_reynolds_coordinate, "rho_velocity_over_mu_per_m");
    EXPECT_EQ(p.dynamics.inertia_interpolation, "linear_tensor");
    EXPECT_FALSE(p.dynamics.use_inertia_derivative);
}

TEST(RocketPropertiesLoader, LoadsWarheadStaticAlphaBoundaryPolicy) {
    const fs::path warhead =
        rocket_dir("rocket_canard_warhead_raj") / "stages" / "warhead";
    const auto p = load_rocket_properties(warhead);
    EXPECT_EQ(p.aero.static_alpha_policy,
              "linear_extrapolate_boundary_intervals");
    EXPECT_EQ(p.aero.sideslip_angle_policy, "axial_yaw_plane");
    EXPECT_EQ(p.aero.force_application_policy,
              "direct_body_coefficients");
}

TEST(RocketPropertiesLoader, LoadsQabthah1MigratedV1) {
    auto p = load_rocket_properties(rocket_dir("Qabthah1"));

    EXPECT_EQ(p.meta.id, "Qabthah1");
    // J-R7.7.5.23 migration: was "migrated_v1", now canonical "anti_tank_atgm".
    EXPECT_EQ(p.meta.family, "anti_tank_atgm");
    // migrated_v1 rockets have no nation / envelope / validation blocks —
    // ensure the loader does not require them.
    EXPECT_FALSE(p.meta.nation.has_value());

    EXPECT_DOUBLE_EQ(p.geometry.diameter_m, 0.13);
    EXPECT_DOUBLE_EQ(p.mass.mass_propellant_kg, 1.63);
    EXPECT_DOUBLE_EQ(p.mass.inertia_full.Ixx, 0.0389);

    ASSERT_EQ(p.stages.size(), 1u);
    ASSERT_TRUE(p.stages[0].solid.has_value());
    EXPECT_FALSE(p.stages[0].solid->burn_time_s.has_value())
        << "Qabthah1 carries no burn_time_s in YAML — must surface as nullopt";
}

TEST(RocketPropertiesLoader, MultiStageBoosterAndWarheadStandalone) {
    // Multi-stage rockets store each stage as an independent rocket dir
    // under `<rocket>/stages/<booster|warhead>/`. Each carries its own
    // rocket_properties.{yaml,json} and is loaded standalone.
    const fs::path booster =
        project_root() / "web" / "public" / "data" / "rocket_models" /
        "rocket_canard_warhead_ZO_n" / "stages" / "booster";
    if (!fs::exists(booster / "rocket_properties.json")) {
        GTEST_SKIP() << "booster sidecar not generated yet — "
                        "run tools/regenerate_rocket_json.py";
    }
    auto p = load_rocket_properties(booster);
    EXPECT_EQ(p.schema_version.major, 2);
    EXPECT_FALSE(p.stages.empty());
}

TEST(RocketPropertiesLoader, IsDeterministicAcrossReloads) {
    const fs::path dir = rocket_dir("aim9_lite");
    auto a = load_rocket_properties(dir);
    auto b = load_rocket_properties(dir);

    EXPECT_DOUBLE_EQ(a.mass.mass_dry_kg,        b.mass.mass_dry_kg);
    EXPECT_DOUBLE_EQ(a.mass.mass_propellant_kg, b.mass.mass_propellant_kg);
    EXPECT_DOUBLE_EQ(a.geometry.length_m,       b.geometry.length_m);
    EXPECT_EQ(a.meta.id, b.meta.id);
    EXPECT_EQ(a.stages.size(), b.stages.size());
    // Two distinct loads should produce structurally identical raw_json
    // (no clock-dependent fields, no random IDs).
    EXPECT_EQ(a.raw_json, b.raw_json);
}

TEST(RocketPropertiesLoader, ResolvesAeroCsvPaths) {
    auto p = load_rocket_properties(rocket_dir("aim9_lite"));
    const auto path = resolve_aero_csv(p, "aero_coeffs_csv");
    EXPECT_TRUE(fs::is_regular_file(path)) << "missing CSV: " << path;
    EXPECT_EQ(path.filename().string(), "aero_coeffs.csv");
}

TEST(RocketPropertiesLoader, ResolvesThrustCurveCsv) {
    auto p = load_rocket_properties(rocket_dir("Qabthah1"));
    const auto thrust = resolve_thrust_curve_csv(p);
    EXPECT_TRUE(fs::is_regular_file(thrust));
    EXPECT_EQ(thrust.filename().string(), "thrust_curve.csv");
}

// LoadsFalcon9LiquidStage + ResolvesThrustCurveCsvForLiquidStage REMOVED J-R7.7.5.23
// (falcon9_s1_lite catalog entry deleted, launch_vehicle family out of scope).
// LiquidStage struct + parser branch retained for future liquid rockets.
// @req SR-DSN-FLEET-LIQUID-001 (parser retained, test deferred until next liquid rocket)

TEST(RocketPropertiesLoader, UnknownAeroFieldThrows) {
    auto p = load_rocket_properties(rocket_dir("aim9_lite"));
    EXPECT_THROW(resolve_aero_csv(p, "made_up_field"), RocketLoaderError);
}

TEST(RocketPropertiesLoader, MissingDirectoryThrows) {
    EXPECT_THROW(
        load_rocket_properties("/tmp/definitely_does_not_exist_jihad_test"),
        RocketLoaderError);
}

TEST(RocketPropertiesLoader, MissingSidecarThrows) {
    // Repo root has no rocket sidecar — exercise the "no JSON" error path.
    EXPECT_THROW(load_rocket_properties(project_root()), RocketLoaderError);
}

TEST(RocketPropertiesLoader, RejectsCorruptedJson) {
    // Write a tmp dir with malformed JSON and confirm the parser refuses.
    fs::path tmp = fs::temp_directory_path() /
                   "jihad_test_rocket_loader_corrupt";
    fs::create_directories(tmp);
    {
        std::ofstream o(tmp / "rocket_properties.json");
        o << "{ this is not valid JSON";
    }
    EXPECT_THROW(load_rocket_properties(tmp), RocketLoaderError);
    fs::remove_all(tmp);
}

TEST(RocketPropertiesLoader, RejectsV1SchemaWithHelpfulMessage) {
    fs::path tmp = fs::temp_directory_path() / "jihad_test_rocket_loader_v1";
    fs::create_directories(tmp);
    {
        std::ofstream o(tmp / "rocket_properties.json");
        o << R"({"schema_version":{"major":1,"minor":0}})";
    }
    try {
        load_rocket_properties(tmp);
        FAIL() << "v1 schema must throw";
    } catch (const RocketLoaderError& e) {
        std::string msg(e.what());
        EXPECT_NE(msg.find("major 1"), std::string::npos);
        EXPECT_NE(msg.find("migrate_v1_to_v2"), std::string::npos);
    }
    fs::remove_all(tmp);
}
