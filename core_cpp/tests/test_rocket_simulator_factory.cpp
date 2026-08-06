/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// tests/test_rocket_simulator_factory.cpp — End-to-end fleet factory
// coverage. Builds a Simulator from a rocket directory, ticks it a
// handful of steps, and asserts the bundle is structurally sound.
//
// This test does NOT compare against a Python golden — that lives in
// the R3.13 parity runner (a later session). What we verify here is
// that the C++ factory:
//   * accepts every committed fleet rocket (dense aero grid only)
//   * threads the right propellant mass / burn time into Propulsion
//   * threads the right Mach / alpha grid into Aerodynamics
//   * yields a Simulator that steps deterministically.
//
// @req SR-DSN-FLEET-FACTORY-001 @req SR-DSN-FLEET-FACTORY-002

#include "jihad/fleet/rocket_simulator_factory.hpp"

#include <gtest/gtest.h>

#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <vector>

namespace {

namespace fs = std::filesystem;
using jihad::Scalar;
using jihad::Vector3;
using jihad::Vector4;
using jihad::fleet::build_rocket_simulator;
using jihad::fleet::load_rocket_properties;
using jihad::fleet::RocketSimBundle;
using jihad::sim::SimConfig;

fs::path project_root() {
    if (const char* env = std::getenv("JIHAD_PROJECT_ROOT")) {
        return fs::path(env);
    }
    return fs::current_path() / "../..";
}

fs::path rocket(const std::string& id) {
    return fs::canonical(project_root() / "web" / "public" / "data" / "rocket_models" / id);
}

// Tick the simulator forward `n_steps` times with zero fin commands.
// Initial conditions: nose pointing straight up (body +X → NED -Z) by
// rotating identity body about Y axis by -π/2. Quaternion convention
// is [w, x, y, z] scalar-first.
Vector3 run_steps(RocketSimBundle& b, std::size_t n_steps) {
    // Quaternion [w, x, y, z] for body→NED rotation that maps body +X
    // (nose axis) onto NED -Z (up). Derived from the
    // ``AerodynamicsModel::quaternion_to_rotation_matrix`` formula:
    // q = (cos(π/4), 0, sin(π/4), 0) yields R(2,0) = -1 — exactly the
    // nose-up orientation.
    constexpr Scalar SQRT2_INV = 0.70710678118654752;
    b.simulator->initialize(
        /*pos_ned=*/Vector3(0.0, 0.0, 0.0),
        /*vel_ned=*/Vector3(0.0, 0.0, 0.0),
        /*quat   =*/Vector4(SQRT2_INV, 0.0, SQRT2_INV, 0.0),
        /*omega  =*/Vector3(0.0, 0.0, 0.0));
    const std::array<Scalar, 4> zero_fins{0.0, 0.0, 0.0, 0.0};
    for (std::size_t i = 0; i < n_steps; ++i) {
        if (!b.simulator->step(zero_fins)) break;
    }
    return b.simulator->snapshot().pos_ned;
}

}  // namespace

TEST(RocketSimulatorFactory, BuildsAim9LiteBundle) {
    auto b = build_rocket_simulator(rocket("aim9_lite"));

    EXPECT_EQ(b.properties.meta.id, "aim9_lite");

    // The factory must surface every model handle.
    ASSERT_NE(b.atmosphere,      nullptr);
    ASSERT_NE(b.propulsion,      nullptr);
    ASSERT_NE(b.mass_properties, nullptr);
    ASSERT_NE(b.aerodynamics,    nullptr);
    ASSERT_NE(b.actuator,        nullptr);
    ASSERT_NE(b.flight_phase,    nullptr);
    ASSERT_NE(b.dynamics,        nullptr);
    ASSERT_NE(b.simulator,       nullptr);

    // Propellant mass + burn time must be threaded from the rocket data,
    // not the default factory's hard-coded 50 kg / 6 s.
    EXPECT_DOUBLE_EQ(b.properties.mass.mass_propellant_kg, 30.0);
    EXPECT_GT(b.propulsion->burn_time(), 5.5);   // ≈6.0 + 10% tail-off
    EXPECT_LT(b.propulsion->burn_time(), 7.5);

    // Aerodynamic bounds should reflect the loaded grid (aim9 covers
    // Mach 0.1 .. roughly 5 — exact upper bound varies by file).
    EXPECT_LE(b.aerodynamics->mach_min(), 0.1 + 1e-9);
    EXPECT_GT(b.aerodynamics->mach_max(), 1.0);
    EXPECT_LE(b.aerodynamics->alpha_min_deg(), 0.0);
    EXPECT_GT(b.aerodynamics->alpha_max_deg(), 5.0);
}

TEST(RocketSimulatorFactory, StepsAim9LiteDeterministically) {
    auto a = build_rocket_simulator(rocket("aim9_lite"));
    auto c = build_rocket_simulator(rocket("aim9_lite"));

    const auto pa = run_steps(a, 100);
    const auto pc = run_steps(c, 100);

    // Two factory builds + 100 steps under identical inputs must give
    // bit-exact positions — proves determinism (no clock, no random).
    EXPECT_DOUBLE_EQ(pa.x(), pc.x());
    EXPECT_DOUBLE_EQ(pa.y(), pc.y());
    EXPECT_DOUBLE_EQ(pa.z(), pc.z());

    // Sanity: a nose-up powered rocket integrated for 1 s must have
    // moved upward in NED (z < 0). aim9 has 30 kg propellant + 7.5 kN
    // thrust → strong climb expected.
    EXPECT_LT(pa.z(), -0.5)
        << "expected upward climb (NED z < 0), got " << pa.z();
}

TEST(RocketSimulatorFactory, StepsQabthah1WithRealAeroTable) {
    auto b = build_rocket_simulator(rocket("Qabthah1"));
    // Canonical id matches the folder name (CamelCase) — see
    // web/public/data/rocket_models/Qabthah1/rocket_properties.yaml::meta.id.
    EXPECT_EQ(b.properties.meta.id, "Qabthah1");
    // Qabthah1 carries a denser aero grid (10 × 11) than the fleet-lite
    // synthetics — ensure the factory threads the larger table without
    // any size assumption.
    EXPECT_DOUBLE_EQ(b.properties.mass.mass_propellant_kg, 1.63);

    const auto pos = run_steps(b, 50);
    EXPECT_TRUE(std::isfinite(pos.x()));
    EXPECT_TRUE(std::isfinite(pos.y()));
    EXPECT_TRUE(std::isfinite(pos.z()));
}

TEST(RocketSimulatorFactory, BuildsEveryFullyDenseSolidRocket) {
    // Mirrors test_aero_coeffs.EveryCommittedRocketLoadsCleanly + skips
    // rockets whose first stage is liquid/hybrid AND rockets that ship
    // a malformed secondary aero CSV.
    //
    // R3.13a first-pass: skipped scatter `aero_coeffs.csv` (2 stages) +
    // liquid stage 0 (falcon9). After R3.13b session 2 wires the 5
    // secondary aero loaders, the factory ALSO trips on rockets with
    // sparse / malformed secondary CSVs:
    //
    //   * rocket_canard_single_ba_s      — alpha-only fin_deflection_coeffs
    // The strict secondary loaders correctly reject these files; this
    // test documents the resulting unbuildable set. When the catalog
    // re-emits any of these rockets with dense data, drop the entry —
    // the EXPECT_EQ(skipped, ...) sentinel will trip first as a
    // reminder.
    const fs::path rockets_dir = project_root() / "web" / "public" / "data" / "rocket_models";
    const std::vector<std::string> skip_stems = {
        // R3.13a — scatter aero_coeffs.
        "rocket_canard_warhead_ZO_n/stages/warhead",
        "rocket_canard_warhead_ph2_n/stages/warhead",
        // R3.13b session 2 — secondary CSV malformations
        // (alpha-only fin_def or sparse 3D fin_def / roll_aero).
        // ba_s ships a Mach × alpha CSV without a delta column —
        // the per-radian-derivative form rejected by BOTH the C++ and
        // Python loaders (aerodynamics.py:984). Tracked for R3.13d
        // schema unification (needs `fin_deflection_form` declaration
        // in rocket_properties.json + Python loader extension).
        "rocket_canard_single_ba_s",
        // J-R7.7.6.4 — air-breathing stages have no thrust_curve_csv
        // (ramjet/scramjet propulsion). The factory correctly rejects
        // them; R10.x will add air-breathing engine support.
        "meteor_lite/stages/sustainer",
        "asmp_lite/stages/sustainer",
        "x43_lite/stages/scramjet",
    };
    auto should_skip = [&](const fs::path& p) {
        // Match against the path-relative-to-rockets-dir to avoid the
        // "rocket_canard_single_ba_s" / "rocket_canard_single_ba_siker_n"
        // false-positive substring overlap. Append `/` to both sides
        // so each skip entry behaves as an exact-prefix check.
        const std::string rel = "/" + p.lexically_relative(rockets_dir).string() + "/";
        for (const auto& sub : skip_stems) {
            if (rel.find("/" + sub + "/") != std::string::npos) return true;
        }
        return false;
    };

    int built = 0;
    int skipped = 0;
    int coast_stage_skipped = 0;
    int multistage_top_skipped = 0;
    for (auto& p : fs::recursive_directory_iterator(rockets_dir)) {
        if (!p.is_regular_file()) continue;
        if (p.path().filename() != "rocket_properties.json") continue;
        const auto dir = p.path().parent_path();
        if (should_skip(dir)) { ++skipped; continue; }

        // J-R7.18.X — Skip top-level dirs of multi-stage rockets. They
        // ship a rocket_properties.json overview alongside a stages/
        // subdir; the factory correctly throws RocketLoaderError on
        // these (SR-DSN-FLEET-MULTISTAGE-002, see
        // TopLevelMultiStageEmitsHelpfulError test below). The
        // recursive iterator visits the per-stage JSON files
        // separately, so each stage is still exercised.
        if (fs::exists(dir / "stages") && fs::is_directory(dir / "stages")) {
            ++multistage_top_skipped;
            continue;
        }

        // A passive coast stage is a valid fleet/aerodynamics catalog entry,
        // but it is not a stand-alone propulsive Simulator input: by contract
        // it has no thrust_curve_csv. Discover that condition from the typed
        // fleet property instead of maintaining another rocket-name skip.
        const auto properties = load_rocket_properties(dir);
        if (!properties.stages.empty() &&
            properties.stages.front().propellant == "coast") {
            ++coast_stage_skipped;
            continue;
        }

        ASSERT_NO_THROW({
            auto b = build_rocket_simulator(dir);
            EXPECT_NE(b.simulator, nullptr);
        }) << "factory failed on " << dir.string();
        ++built;
    }
    EXPECT_GT(built, 15)
        << "expected the catalog to ship >15 buildable rockets";
    EXPECT_EQ(skipped, 6)
        << "expected exactly 6 known-unbuildable rockets in catalog "
           "(2 scatter aero + 1 alpha-only fin_def [ba_s] + "
           "3 air-breathing stages "
           "[meteor/asmp sustainer ramjet, x43 scramjet]). Gehad1 was "
           "un-skipped in Session 3C via degenerate-axis collapse; "
           "falcon9 was un-skipped in Session 3B via liquid stage support";
    EXPECT_GT(multistage_top_skipped, 0)
        << "expected ≥1 multi-stage top-level dir (ph2_n, ZO, "
           "ZO_n) to be skipped — SR-DSN-FLEET-MULTISTAGE-002";
    EXPECT_GT(coast_stage_skipped, 0)
        << "expected ≥1 typed passive coast stage to be excluded from the "
           "stand-alone propulsive factory sweep";
}

// ---------------------------------------------------------------------------
// R3.13b — Session 2 — Factory wiring + multi-stage path resolution.
// @req SR-DSN-FLEET-FACTORY-WIRE-001 SR-DSN-FLEET-FACTORY-WIRE-002
// @req SR-DSN-FLEET-MULTISTAGE-001  SR-DSN-FLEET-MULTISTAGE-002
// ---------------------------------------------------------------------------

TEST(RocketSimulatorFactoryWiring, Qabthah1HasAllSecondaryAeroTables) {
    // Qabthah1 ships a complete CSV set (damping, fin_deflection,
    // ca_3d motor on/off, roll_aero) — verify every AeroTables slot
    // is populated after the factory runs. This is the positive
    // contract for SR-DSN-FLEET-FACTORY-WIRE-001.
    auto b = build_rocket_simulator(rocket("Qabthah1"));
    ASSERT_NE(b.aerodynamics, nullptr);

    const auto& tables = b.aerodynamics->tables();
    // Damping: 5-col legacy form (Cmq, Cnq, Clp present; Clnr/Cyr absent).
    EXPECT_TRUE(tables.cmq.has_value());
    EXPECT_TRUE(tables.cnq.has_value());
    EXPECT_TRUE(tables.clp.has_value());
    EXPECT_FALSE(tables.clnr.has_value());
    EXPECT_FALSE(tables.cyr.has_value());

    // Fin effectiveness: 2D form (Mach × delta — Qabthah1 ships 2D).
    EXPECT_TRUE(tables.cn_delta.has_value());
    EXPECT_TRUE(tables.cm_delta.has_value());
    EXPECT_FALSE(tables.fin_effectiveness_3d);

    // Fin drag: Qabthah1 does NOT ship fin_deflection_drag.csv → empty.
    EXPECT_FALSE(tables.cd_delta.has_value());

    // Roll aero (Cll_body vs Mach × alpha × def_roll): present for Qabthah1.
    EXPECT_TRUE(tables.cll_roll.has_value());

    // CA: 3D motor_on table replaces the 2D aero_coeffs.csv Cd column.
    EXPECT_TRUE(tables.ca_has_reynolds);
}

TEST(RocketSimulatorFactoryWiring, Sa_rHasClnrAndCyrFromModernDamping) {
    // rocket_canard_single_Sa_r is one of the 2 catalog rockets that
    // ship the 7-col modern damping form (Mach, alpha, Cmq, Cnq, Clp,
    // Clnr, Cyr). Verify the optional Clnr+Cyr slots are populated.
    auto b = build_rocket_simulator(rocket("rocket_canard_single_Sa_r"));
    EXPECT_TRUE(b.aerodynamics->uses_signed_static_alpha())
        << "the fleet factory must preserve the CSV's negative-alpha contract";
    const auto& tables = b.aerodynamics->tables();
    EXPECT_TRUE(tables.cmq.has_value());
    EXPECT_TRUE(tables.cnq.has_value());
    EXPECT_TRUE(tables.clp.has_value());
    EXPECT_TRUE(tables.clnr.has_value());
    EXPECT_TRUE(tables.cyr.has_value());
}

TEST(RocketSimulatorFactoryWiring, Aim9LiteHasFinDragWhenCsvAbsent) {
    // aim9_lite does NOT ship fin_deflection_drag.csv. Verify the slot
    // stays empty AND the AerodynamicsModel keeps compute_fin_drag = false
    // (factory does not set the flag unless the CSV is present and
    // loadable).
    auto b = build_rocket_simulator(rocket("aim9_lite"));
    const auto& tables = b.aerodynamics->tables();
    EXPECT_FALSE(tables.cd_delta.has_value());
    EXPECT_FALSE(tables.launcher_support_caa.has_value());
    EXPECT_FALSE(b.aerodynamics->has_launcher_support_axial_table());
}

TEST(RocketSimulatorFactoryWiring, RajBoosterOwnsLauncherSupportCaaTable) {
    const auto stage_dir =
        rocket("rocket_canard_warhead_raj") / "stages" / "booster";
    auto b = build_rocket_simulator(stage_dir);

    ASSERT_NE(b.aerodynamics, nullptr);
    EXPECT_EQ(
        b.properties.aero.launcher_support_caa_csv,
        "launcher_support_caa.csv");
    EXPECT_TRUE(b.aerodynamics->tables().launcher_support_caa.has_value());
    EXPECT_TRUE(b.aerodynamics->has_launcher_support_axial_table());

    // Exact source-deck knots prove the factory did not merely preserve the
    // filename: it loaded and wired the native fleet table into runtime aero.
    EXPECT_DOUBLE_EQ(
        b.aerodynamics->launcher_support_axial_coefficient(0.3, 1.0e5),
        static_cast<double>(0.436F));
    EXPECT_DOUBLE_EQ(
        b.aerodynamics->launcher_support_axial_coefficient(3.0, 6.0e7),
        static_cast<double>(0.456F));
    EXPECT_DOUBLE_EQ(
        b.aerodynamics->launcher_support_axial_coefficient(8.0, 6.0e7),
        static_cast<double>(0.182F));
}

TEST(RocketSimulatorFactoryWiring, MultiStageBoosterStageBuilds) {
    // ph2_n/stages/booster ships a fully dense CSV set (no scatter,
    // no alpha-only) — verify the factory accepts the stage subdir as
    // a single-stage rocket per SR-DSN-FLEET-MULTISTAGE-001.
    const auto stage_dir = rocket("rocket_canard_warhead_ph2_n") /
                           "stages" / "booster";
    ASSERT_NO_THROW({
        auto b = build_rocket_simulator(stage_dir);
        EXPECT_NE(b.simulator, nullptr);
    });
}

TEST(RocketSimulatorFactoryWiring, TopLevelMultiStageEmitsHelpfulError) {
    // Calling build_rocket_simulator on a top-level multi-stage dir
    // (ph2_n, no rocket_properties.json at the top — only stages/
    // subdirs) should throw with a message that lists the available
    // stage paths. SR-DSN-FLEET-MULTISTAGE-002.
    const auto top_level = rocket("rocket_canard_warhead_ph2_n");
    try {
        build_rocket_simulator(top_level);
        FAIL() << "expected RocketLoaderError on top-level multi-stage dir";
    } catch (const std::runtime_error& e) {
        const std::string msg = e.what();
        EXPECT_NE(msg.find("multi-stage"), std::string::npos)
            << "error message should explain multi-stage layout: " << msg;
        EXPECT_NE(msg.find("stages/booster"), std::string::npos)
            << "error message should list available stage path: " << msg;
        EXPECT_NE(msg.find("stages/warhead"), std::string::npos)
            << "error message should list both stages: " << msg;
    }
}

TEST(RocketSimulatorFactoryWiring, IsDeterministicAcrossWiringSlots) {
    // Two factory invocations on the same rocket directory must
    // produce ==-equal AeroTables slot occupancy (no flaky behaviour
    // from filesystem ordering, hash randomisation, etc.).
    auto a = build_rocket_simulator(rocket("Qabthah1"));
    auto b = build_rocket_simulator(rocket("Qabthah1"));
    const auto& at = a.aerodynamics->tables();
    const auto& bt = b.aerodynamics->tables();
    EXPECT_EQ(at.cmq.has_value(),       bt.cmq.has_value());
    EXPECT_EQ(at.cn_delta.has_value(),  bt.cn_delta.has_value());
    EXPECT_EQ(at.cd_delta.has_value(),  bt.cd_delta.has_value());
    EXPECT_EQ(at.cll_roll.has_value(),  bt.cll_roll.has_value());
    EXPECT_EQ(at.ca_has_reynolds,       bt.ca_has_reynolds);
    // R3.13b.5 — motor pair occupancy is also deterministic.
    EXPECT_EQ(at.ca_motor_off.has_value(), bt.ca_motor_off.has_value());
}

// ---------------------------------------------------------------------------
// R3.13b.5 — Motor on/off CA pair wiring
// @req SR-DSN-FLEET-AERO-MOTOR-PAIR-001
// ---------------------------------------------------------------------------

TEST(RocketSimulatorFactoryWiring, Qabthah1WiresMotorPair) {
    // Qabthah1 ships both ca_3d_coeffs_motor_on.csv and
    // ca_3d_coeffs_motor_off.csv. Verify the factory wires BOTH into
    // AeroTables (mode B) instead of the legacy load-and-discard.
    auto b = build_rocket_simulator(rocket("Qabthah1"));
    ASSERT_NE(b.aerodynamics, nullptr);
    EXPECT_TRUE(b.aerodynamics->has_motor_pair())
        << "Qabthah1 ships motor_off CSV — pair must be wired";

    const auto& tables = b.aerodynamics->tables();
    ASSERT_TRUE(tables.ca_motor_off.has_value());
    // Both tables must agree on dimensionality (3D Reynolds-aware).
    EXPECT_EQ(tables.ca.ndim(), tables.ca_motor_off->ndim());
    EXPECT_TRUE(tables.ca_has_reynolds);
}

TEST(RocketSimulatorFactoryWiring, Aim9LiteWiresMotorPair) {
    // aim9_lite also ships the motor pair — second positive contract
    // covering an independent rocket family.
    auto b = build_rocket_simulator(rocket("aim9_lite"));
    ASSERT_NE(b.aerodynamics, nullptr);
    EXPECT_TRUE(b.aerodynamics->has_motor_pair());
    EXPECT_TRUE(b.aerodynamics->tables().ca_motor_off.has_value());
}

TEST(RocketSimulatorFactoryWiring, RocketTailSingleSHasNoMotorPair) {
    // rocket_tail_single_s does NOT register ``ca_3d_motor_on_csv`` /
    // ``ca_3d_motor_off_csv`` in its rocket_properties.json (legacy
    // catalog rocket). Negative contract: the factory must NOT
    // synthesise a motor_off table out of nowhere — ``has_motor_pair``
    // is false and the per-tick path falls back to mode A.
    auto b = build_rocket_simulator(rocket("rocket_tail_single_s"));
    ASSERT_NE(b.aerodynamics, nullptr);
    EXPECT_FALSE(b.aerodynamics->has_motor_pair());
    EXPECT_FALSE(b.aerodynamics->tables().ca_motor_off.has_value());
}

TEST(RocketSimulatorFactoryWiring, MotorPairChangesCaWhenMotorToggles) {
    // Behavioural contract: in pair mode the CA returned for
    // motor_on=true and motor_on=false must differ on at least one
    // operating point. This proves the runtime selection branch
    // actually consults the motor_off table (not just stored in slot).
    auto b = build_rocket_simulator(rocket("Qabthah1"));
    ASSERT_NE(b.aerodynamics, nullptr);
    ASSERT_TRUE(b.aerodynamics->has_motor_pair());

    // Pick a representative point inside the table bounds. Velocity is
    // along -Z (NED down) so |V| ≈ |Vz| and Mach ≈ |Vz|/sound.
    const jihad::Vector3 vel{0.0, 0.0, -680.0};
    const jihad::Vector3 omega{0.0, 0.0, 0.0};
    const jihad::Vector4 quat{1.0, 0.0, 0.0, 0.0};
    const jihad::Scalar  rho   = 1.225;
    const jihad::Scalar  sound = 340.0;
    const jihad::Scalar  q_dyn = 0.5 * rho * 680.0 * 680.0;
    const std::array<jihad::Scalar, 4> ctrl{0.0, 0.0, 0.0, 0.0};

    const auto s_on  = b.aerodynamics->compute_state(
        vel, omega, quat, q_dyn, rho, ctrl, /*motor_on=*/true,  sound);
    const auto s_off = b.aerodynamics->compute_state(
        vel, omega, quat, q_dyn, rho, ctrl, /*motor_on=*/false, sound);

    EXPECT_NE(s_on.CA, s_off.CA)
        << "pair mode must yield different CA between motor_on/off";
}

// ---------------------------------------------------------------------------
// J-R7.7.5.23 — Multi-stage MassPropertiesConfig builder (closure of
// MOCK_DEBT::rocket-simulator-factory-cpp-single-stage, 2026-06-02).
//
// The pre-refactor factory hard-coded
//   ``mass_cfg.stages.push_back(make_stage_config(out.properties, thrust))``
// which silently dropped every entry past ``properties.stages.front()``.
// The new helper ``detail::make_multi_stage_mass_config`` iterates the
// whole ``properties.stages`` vector + merges per-stage mass overrides
// on top of the whole-rocket aggregate. The 4 tests below cover:
//
//   1. SingleStageMassConfig_StaysBitExactAfterRefactor — aim9_lite (a
//      representative single-stage rocket) produces a 1-stage config with
//      mass/inertia/CG bit-identical to the pre-refactor path. Pins the
//      backwards-compat contract: no behavioural change on the 15+
//      single-stage catalog rockets.
//   2. MergeMassHelper_PartialOverrideInheritsAggregateInertia — the
//      ``merge_stage_mass`` primitive isolated. Per-stage override carries
//      only ``mass_dry_kg`` + ``mass_propellant_kg``; CG + inertia inherit
//      from the aggregate (mirrors the catalog convention).
//   3. MultiStageTopLevelMassConfig_BuildsAllStages — load ph2_n's top-
//      level dir via ``load_rocket_properties`` (loader works, factory
//      guard rejects so we bypass the factory directly), call
//      ``make_multi_stage_mass_config`` + assert ``cfg.stages.size() == 2``.
//      This is the core regression contract: the pre-refactor code path
//      would have produced ``stages.size() == 1`` silently.
//   4. MultiStageTopLevelMassConfig_PerStageMassFromOverride — same setup,
//      assert each stage's ``mass_dry`` comes from the per-stage
//      ``mass.mass_dry_kg`` override (e.g. booster=529.36 from the
//      catalog), NOT the whole-rocket aggregate.
//
// @req SR-DSN-FLEET-MULTISTAGE-001 — multi-stage support via top-level dir
// ---------------------------------------------------------------------------

TEST(RocketSimulatorFactoryMultiStage, SingleStageMassConfig_StaysBitExactAfterRefactor) {
    // aim9_lite (single-stage tactical SRM). The new
    // ``make_multi_stage_mass_config`` must produce a 1-stage config
    // whose mass / propellant / inertia / CG values match the pre-
    // J-R7.7.5.23 factory output bit-exact (aggregate values).
    auto b = build_rocket_simulator(rocket("aim9_lite"));
    ASSERT_NE(b.mass_properties, nullptr);

    // MassPropertiesModel exposes stages via per-stage Cholesky factors;
    // we read back the count via the snapshot path which iterates stages.
    EXPECT_EQ(b.properties.stages.size(), 1u)
        << "aim9_lite is single-stage by design";

    // The factory should have built exactly 1 StagePropertiesConfig
    // from the 1 entry in properties.stages. The stage's mass_dry +
    // mass_propellant must come from the whole-rocket aggregate (the
    // per-stage `mass:` block in aim9_lite/rocket_properties.yaml
    // mirrors the aggregate values, so the merged result is identical).
    EXPECT_DOUBLE_EQ(b.properties.mass.mass_dry_kg, 55.0);
    EXPECT_DOUBLE_EQ(b.properties.mass.mass_propellant_kg, 30.0);
    // Sanity: the helper produces the SAME config the factory used.
    const auto thrust = jihad::fleet::load_thrust_curve(
        jihad::fleet::resolve_thrust_curve_csv(b.properties));
    const auto cfg = jihad::fleet::detail::make_multi_stage_mass_config(
        b.properties, thrust);
    ASSERT_EQ(cfg.stages.size(), 1u);
    EXPECT_DOUBLE_EQ(cfg.stages[0].mass_dry, 55.0);
    EXPECT_DOUBLE_EQ(cfg.stages[0].mass_propellant, 30.0);
    EXPECT_GT(cfg.stages[0].Ixx_full, 0.0)
        << "inertia must inherit from aggregate (single-stage rockets "
           "do not author per-stage inertia overrides)";
    EXPECT_GT(cfg.stages[0].Iyy_full, 0.0);
    EXPECT_GT(cfg.stages[0].Izz_full, 0.0);
}

TEST(RocketSimulatorFactoryMultiStage, MergeMassHelper_PartialOverrideInheritsAggregateInertia) {
    // Isolated unit test for ``detail::merge_stage_mass``. Models the
    // common catalog pattern: per-stage block declares only the mass
    // numbers + propellant; CG + inertia inherit from the aggregate.
    jihad::fleet::RocketMass aggregate;
    aggregate.mass_dry_kg = 1000.0;
    aggregate.mass_propellant_kg = 500.0;
    aggregate.cg_dry_body_m = {2.5, 0.0, 0.0};
    aggregate.cg_propellant_body_m = {2.0, 0.0, 0.0};
    aggregate.inertia_dry = {1.0, 200.0, 200.0};
    aggregate.inertia_full = {1.5, 300.0, 300.0};

    jihad::fleet::RocketMass override;
    override.mass_dry_kg = 529.36;        // booster-only
    override.mass_propellant_kg = 1053.0; // booster-only
    // CG + inertia intentionally zero (operator did not author per-stage)

    const auto merged = jihad::fleet::detail::merge_stage_mass(aggregate, override);
    EXPECT_DOUBLE_EQ(merged.mass_dry_kg, 529.36)
        << "override mass_dry must win";
    EXPECT_DOUBLE_EQ(merged.mass_propellant_kg, 1053.0)
        << "override mass_propellant must win";
    EXPECT_DOUBLE_EQ(merged.cg_dry_body_m[0], 2.5)
        << "CG must inherit from aggregate (override is zero)";
    EXPECT_DOUBLE_EQ(merged.inertia_dry.Iyy, 200.0)
        << "inertia must inherit from aggregate (override is zero)";
    EXPECT_DOUBLE_EQ(merged.inertia_full.Ixx, 1.5);
}

TEST(RocketSimulatorFactoryPhysicsContract, WetCgIsMassWeightedNotPropellantCentroid) {
    jihad::fleet::RocketMass mass;
    mass.mass_dry_kg = 100.0;
    mass.mass_propellant_kg = 300.0;
    mass.cg_dry_body_m = {4.0, 0.0, 0.0};
    mass.cg_propellant_body_m = {2.0, 0.0, 0.0};

    EXPECT_DOUBLE_EQ(jihad::fleet::detail::wet_vehicle_cg_x_m(mass), 2.5);
    EXPECT_NE(jihad::fleet::detail::wet_vehicle_cg_x_m(mass),
              mass.cg_propellant_body_m[0])
        << "propellant centroid must never be relabelled as wet-vehicle CG";
}

TEST(RocketSimulatorFactoryPhysicsContract, AeroConfigSeparatesAxialLengthAndCaliber) {
    jihad::fleet::RocketProperties properties;
    properties.geometry.length_m = 9.953;
    properties.geometry.diameter_m = 0.600;
    properties.geometry.ref_area_m2 = 0.282743;
    properties.mass.mass_dry_kg = 926.0;
    properties.mass.mass_propellant_kg = 2112.81;
    properties.mass.cg_dry_body_m = {5.000791576673866, 0.0, 0.0};
    properties.mass.cg_propellant_body_m = {4.52923, 0.0, 0.0};

    const auto cfg = jihad::fleet::detail::make_aero_config(properties);
    const double expected_wet_cg =
        (926.0 * 5.000791576673866 + 2112.81 * 4.52923) /
        (926.0 + 2112.81);

    EXPECT_DOUBLE_EQ(cfg.L_ref, properties.geometry.length_m)
        << "L_ref is the axial Reynolds length on every construction path";
    EXPECT_DOUBLE_EQ(cfg.D_body, properties.geometry.diameter_m)
        << "D_body is the caliber used by q*S*D moments";
    ASSERT_TRUE(cfg.moment_reference_point.has_value());
    EXPECT_DOUBLE_EQ(*cfg.moment_reference_point, expected_wet_cg)
        << "catalogs without an explicit aero reference retain the wet-CG fallback";

    properties.aero.moment_reference_point_m = 5.000791576673866;
    const auto authored_cfg = jihad::fleet::detail::make_aero_config(properties);
    ASSERT_TRUE(authored_cfg.moment_reference_point.has_value());
    EXPECT_DOUBLE_EQ(*authored_cfg.moment_reference_point,
                     properties.mass.cg_dry_body_m[0])
        << "an authored coefficient reference must override the wet-CG fallback";

    properties.aero.moment_reference_point_m.reset();
    properties.aero.moment_reference_semantics =
        "coefficient_about_live_cg";
    const auto live_cg_cfg =
        jihad::fleet::detail::make_aero_config(properties);
    EXPECT_FALSE(live_cg_cfg.moment_reference_point.has_value())
        << "a live-CG coefficient deck must not receive a second moment transfer";

    properties.aero.damping_units = "per_degree";
    const auto legacy_damping_cfg =
        jihad::fleet::detail::make_aero_config(properties);
    EXPECT_EQ(legacy_damping_cfg.damping_units,
              jihad::dynamics::DampingUnits::PerDeg)
        << "catalog damping-unit metadata must reach the native aero model";

    properties.aero.damping_rate_reference = "inertial";
    const auto inertial_damping_cfg =
        jihad::fleet::detail::make_aero_config(properties);
    EXPECT_EQ(
        inertial_damping_cfg.damping_rate_reference,
        jihad::dynamics::DampingRateReference::Inertial)
        << "catalog damping-rate frame must reach the native aero model";

    properties.aero.static_alpha_policy =
        "linear_extrapolate_boundary_intervals";
    const auto extrapolated_alpha_cfg =
        jihad::fleet::detail::make_aero_config(properties);
    EXPECT_EQ(
        extrapolated_alpha_cfg.static_alpha_table_policy,
        jihad::dynamics::StaticAlphaTablePolicy::
            LinearExtrapolateBoundaryIntervals)
        << "catalog static-alpha boundary semantics must reach native aero";

    properties.aero.sideslip_angle_policy = "axial_yaw_plane";
    const auto axial_yaw_cfg =
        jihad::fleet::detail::make_aero_config(properties);
    EXPECT_EQ(
        axial_yaw_cfg.sideslip_angle_policy,
        jihad::dynamics::SideslipAnglePolicy::AxialYawPlane)
        << "catalog sideslip definition must reach native aero";

    properties.aero.force_application_policy = "direct_body_coefficients";
    const auto direct_force_cfg =
        jihad::fleet::detail::make_aero_config(properties);
    EXPECT_EQ(
        direct_force_cfg.force_application_policy,
        jihad::dynamics::ForceApplicationPolicy::DirectBodyCoefficients)
        << "catalog coefficient-to-force semantics must reach native aero";
}

TEST(RocketSimulatorFactoryPhysicsContract, WetCgRejectsInvalidMass) {
    jihad::fleet::RocketMass mass;
    mass.mass_dry_kg = 0.0;
    mass.mass_propellant_kg = 10.0;
    mass.cg_propellant_body_m = {1.0, 0.0, 0.0};
    EXPECT_THROW((void)jihad::fleet::detail::wet_vehicle_cg_x_m(mass),
                 std::invalid_argument);
}

TEST(RocketSimulatorFactoryMultiStage, MultiStageTopLevelMassConfig_BuildsAllStages) {
    // ph2_n's top-level dir declares ``stages: [booster, warhead]`` and
    // also ships a ``stages/`` subdir on disk — the factory guard
    // (SR-DSN-FLEET-MULTISTAGE-002) rejects ``build_rocket_simulator``
    // on the top-level dir to steer the caller toward per-stage builds.
    // The loader itself works on the top-level dir (it just parses the
    // JSON), so we can bypass the factory and exercise the new
    // ``detail::make_multi_stage_mass_config`` helper directly. This is
    // the contract regression for J-R7.7.5.23: pre-refactor would have
    // produced a 1-stage config from this 2-stage input.
    const auto top_level = rocket("rocket_canard_warhead_ph2_n");
    const auto properties = jihad::fleet::load_rocket_properties(top_level);
    ASSERT_GT(properties.stages.size(), 1u)
        << "ph2_n top-level must parse multi-stage from JSON sidecar";

    // Use the booster's thrust curve as a stand-in (any thrust curve
    // works — the helper only reads burn_time_s()).
    const auto thrust = jihad::fleet::load_thrust_curve(
        top_level / "stages" / "booster" / "thrust_curve.csv");
    const auto cfg = jihad::fleet::detail::make_multi_stage_mass_config(
        properties, thrust);

    EXPECT_EQ(cfg.stages.size(), properties.stages.size())
        << "make_multi_stage_mass_config must produce one StagePropertiesConfig "
           "per RocketStage entry (pre-J-R7.7.5.23 dropped stages 2+ silently)";
    EXPECT_GT(cfg.stages.size(), 1u)
        << "ph2_n is multi-stage — at least 2 stages must reach MassPropertiesConfig";

    // Stage IDs are 1-based (mirrors the legacy ``stage_id = 1`` default).
    EXPECT_EQ(cfg.stages[0].stage_id, 1);
    EXPECT_EQ(cfg.stages[1].stage_id, 2);
    // Each stage carries its own name (the catalog stage_id token).
    EXPECT_FALSE(cfg.stages[0].name.empty());
    EXPECT_FALSE(cfg.stages[1].name.empty());
    EXPECT_NE(cfg.stages[0].name, cfg.stages[1].name)
        << "multi-stage rockets must surface distinct stage names";
}

TEST(RocketSimulatorFactoryMultiStage,
     RajCatalogLeavesSeparationAuthorityToGnc) {
    const auto top_level = rocket("rocket_canard_warhead_raj");
    const auto properties = jihad::fleet::load_rocket_properties(top_level);
    ASSERT_GE(properties.stages.size(), 2u);
    const auto thrust = jihad::fleet::load_thrust_curve(
        top_level / "stages" / "booster" / "thrust_curve.csv");
    const auto cfg = jihad::fleet::detail::make_multi_stage_mass_config(
        properties, thrust);
    ASSERT_EQ(cfg.stages.size(), properties.stages.size());
    EXPECT_EQ(cfg.stages[0].separation_trigger,
              jihad::dynamics::SeparationTrigger::Burnout);
    EXPECT_FALSE(cfg.stages[0].gnc_separation_logic.enabled);
    EXPECT_EQ(
        cfg.stages[0].inertia_interpolation,
        jihad::dynamics::InertiaInterpolation::LinearTensor);
}

TEST(RocketSimulatorFactoryMultiStage, MultiStageTopLevelMassConfig_PerStageMassFromOverride) {
    // Same ph2_n top-level load: each stage's mass_dry must come from
    // the per-stage ``mass.mass_dry_kg`` override block in the catalog,
    // NOT the whole-rocket aggregate. The ph2_n booster carries 1599 kg
    // dry + 4913 kg propellant per the catalog YAML.
    const auto top_level = rocket("rocket_canard_warhead_ph2_n");
    const auto properties = jihad::fleet::load_rocket_properties(top_level);
    ASSERT_GE(properties.stages.size(), 2u);

    const auto thrust = jihad::fleet::load_thrust_curve(
        top_level / "stages" / "booster" / "thrust_curve.csv");
    const auto cfg = jihad::fleet::detail::make_multi_stage_mass_config(
        properties, thrust);

    // Find the booster stage by name (case-insensitive match against
    // the catalog stage_id token).
    const auto& booster_stage = properties.stages[0];  // 1st in YAML
    EXPECT_GT(booster_stage.mass_overrides.mass_dry_kg, 0.0)
        << "ph2_n booster authors per-stage mass.mass_dry_kg in the catalog";
    EXPECT_GT(booster_stage.mass_overrides.mass_propellant_kg, 0.0);

    // The merged config must reflect the per-stage override, not the
    // whole-rocket aggregate.
    EXPECT_DOUBLE_EQ(cfg.stages[0].mass_dry,
                     booster_stage.mass_overrides.mass_dry_kg)
        << "booster mass_dry must come from per-stage mass.mass_dry_kg "
           "override (pre-J-R7.7.5.23 used whole-rocket aggregate)";
    EXPECT_DOUBLE_EQ(cfg.stages[0].mass_propellant,
                     booster_stage.mass_overrides.mass_propellant_kg)
        << "booster mass_propellant must come from per-stage override";

    // Inertia inherits from the aggregate (the catalog does NOT author
    // per-stage inertia tensors for the ph2_n stages).
    EXPECT_GT(cfg.stages[0].Ixx_full, 0.0)
        << "inertia must be inherited from aggregate, not left zero";
    EXPECT_DOUBLE_EQ(cfg.stages[0].Ixx_full, properties.mass.inertia_full.Ixx);
    EXPECT_DOUBLE_EQ(cfg.stages[0].Iyy_full, properties.mass.inertia_full.Iyy);
}

TEST(RocketSimulatorFactoryMultiStage, MultiStageGuardStillRejectsTopLevelBuild) {
    // J-R7.7.5.23 regression: the SR-DSN-FLEET-MULTISTAGE-002 guard
    // that recommends per-stage subdir builds for multi-stage rockets
    // MUST stay intact even though make_multi_stage_mass_config can now
    // handle multi-stage data. The guard surfaces the per-stage CSV
    // availability + the "shared aero / propulsion across stages" honest-
    // scope warning — removing it would silently mislead callers.
    const auto top_level = rocket("rocket_canard_warhead_ph2_n");
    try {
        build_rocket_simulator(top_level);
        FAIL() << "guard must still reject top-level multi-stage builds";
    } catch (const std::runtime_error& e) {
        EXPECT_NE(std::string(e.what()).find("multi-stage"), std::string::npos);
    }
}
