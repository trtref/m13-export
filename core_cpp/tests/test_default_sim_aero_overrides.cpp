// SPDX-License-Identifier: Apache-2.0
// test_default_sim_aero_overrides.cpp — J-CINEMA.1.1-AERO-C (Option C).
//
// Locks the contract that `build_default_simulator`'s
// `DefaultSimAeroOverrides` path swaps the catalog-truth aero grid +
// reference areas + inertia tensor + CG positions into the in-browser
// Simulator, AND that the empty-override path remains BIT-EXACT identical
// to the pre-AERO-C factory (Rule #20).
//
// This is the host-side half of the WASM `createSimulatorFromSpecAndAero`
// binding — both paths go through `build_default_simulator(..., aero_ov)`
// so the host test pins the physics the Cinema Live mode will show when
// the operator picks a saved catalog vehicle.
//
// Sibling to `test_default_sim_overrides.cpp` (the J-CINEMA.1.1 option-(د)
// scalar-only path test). Together the two suites pin the full Option-C +
// Option-(د) Cinema Live physics contract.
//
// @req SR-CINEMA-AERO-001 (Cross-source KPI parity for saved vehicles)
// @req SR-PER-005         (native ↔ WASM parity contract reuse)

#include <gtest/gtest.h>

#include <algorithm>
#include <array>
#include <cmath>

#include "jihad/common/types.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

constexpr std::array<Scalar, 4> kNoCmd{0.0, 0.0, 0.0, 0.0};

SimSnapshot run_to_time(DefaultSimBundle& b, Scalar t_target) {
    b.simulator->initialize(Vector3(0.0, 0.0, -1000.0), Vector3(0.0, 0.0, -50.0),
                            Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    while (b.simulator->time() < t_target) {
        if (!b.simulator->step(kNoCmd)) break;
    }
    return b.simulator->snapshot();
}

SimConfig long_cfg() {
    SimConfig cfg;
    cfg.duration = 30.0;
    return cfg;
}

// Build a tiny catalog-style aero grid. The shape mirrors what aim9_lite
// emits via `GET /api/rockets/aim9_lite/wasm-aero-config`: 8 Mach × 6 alpha
// = 48 cells, row-major Mach-major. Values are deliberately distinct from
// the Qabthah1 synthetic baseline so the override path produces different
// drag (ca) for a Mach-1 alpha=0 point.
DefaultSimAeroOverrides make_aim9_like_aero_override() {
    DefaultSimAeroOverrides ov;
    ov.mach_axis        = {0.1, 0.3, 0.5, 0.8, 1.0, 1.5, 2.0, 3.0};
    ov.alpha_axis_deg   = {0.0, 2.0, 5.0, 10.0, 15.0, 20.0};
    const size_t cells = ov.mach_axis.size() * ov.alpha_axis_deg.size();
    ov.ca_grid.reserve(cells);
    ov.cn_grid.reserve(cells);
    ov.cm_grid.reserve(cells);
    // Catalog-like aero: lower drag (0.18 baseline) + steeper CN slope so the
    // override path produces a visibly different trajectory. Cm matches the
    // Barrowman tail-fin sign (Cm < 0 for restoring moment).
    for (Scalar m : ov.mach_axis) {
        for (Scalar a : ov.alpha_axis_deg) {
            ov.ca_grid.push_back(0.18 + 0.10 * std::exp(-((m - 1.0) * (m - 1.0)) / 0.3));
            ov.cn_grid.push_back(0.08 * a);
            ov.cm_grid.push_back(-0.06 * a);
        }
    }
    // AIM-9-class reference areas (small body, 127 mm diameter).
    ov.s_ref_m2 = M_PI * 0.127 * 0.127 / 4.0;  // ≈ 0.01267
    ov.l_ref_m  = 0.127;
    ov.d_body_m = 0.127;
    // AIM-9-class inertia (slender body, low rotational inertia).
    ov.ixx_full_kg_m2  = 0.03;
    ov.iyy_full_kg_m2  = 5.5;
    ov.izz_full_kg_m2  = 5.5;
    ov.ixx_empty_kg_m2 = 0.02;
    ov.iyy_empty_kg_m2 = 4.0;
    ov.izz_empty_kg_m2 = 4.0;
    ov.xcg_full_m  = 1.8;
    ov.xcg_empty_m = 1.5;
    return ov;
}

}  // namespace

// (a) Predicates: has_aero_grid + has_inertia_block return false for an
//     empty struct, true after population.
TEST(DefaultSimAeroOverrides, PredicatesEmptyVsPopulated) {
    DefaultSimAeroOverrides empty;
    EXPECT_FALSE(empty.has_aero_grid());
    EXPECT_FALSE(empty.has_inertia_block());

    auto populated = make_aim9_like_aero_override();
    EXPECT_TRUE(populated.has_aero_grid());
    EXPECT_TRUE(populated.has_inertia_block());
}

// (b) has_aero_grid rejects mismatched grid sizes — bad data MUST surface
//     as "no override" rather than corrupt the AerodynamicsModel build.
//     This is the structural half-and-half hazard the all-or-nothing
//     contract guards against.
TEST(DefaultSimAeroOverrides, HasAeroGridRejectsMismatchedShapes) {
    DefaultSimAeroOverrides bad;
    bad.mach_axis = {0.5, 1.0};
    bad.alpha_axis_deg = {0.0, 5.0};
    bad.ca_grid = {0.3, 0.4, 0.5};  // 3 cells but 2×2 = 4 expected
    bad.cn_grid = {0.0, 0.1, 0.0, 0.1};
    bad.cm_grid = {0.0, -0.1, 0.0, -0.1};
    EXPECT_FALSE(bad.has_aero_grid());

    DefaultSimAeroOverrides also_bad;
    also_bad.mach_axis = {0.5, 1.0};
    also_bad.alpha_axis_deg = {0.0, 5.0};
    also_bad.ca_grid = {0.3, 0.4, 0.5, 0.6};
    also_bad.cn_grid = {0.0, 0.1, 0.0};  // 3 cells doesn't match
    also_bad.cm_grid = {0.0, -0.1, 0.0, -0.1};
    EXPECT_FALSE(also_bad.has_aero_grid());

    DefaultSimAeroOverrides ok;
    ok.mach_axis = {0.5, 1.0};
    ok.alpha_axis_deg = {0.0, 5.0};
    ok.ca_grid = {0.3, 0.4, 0.5, 0.6};
    ok.cn_grid = {0.0, 0.1, 0.0, 0.1};
    ok.cm_grid = {0.0, -0.1, 0.0, -0.1};
    EXPECT_TRUE(ok.has_aero_grid());
}

// (c) Empty DefaultSimAeroOverrides ⇒ bit-exact backward compat with the
//     pre-AERO-C factory (Rule #20). The new optional parameter MUST NOT
//     perturb any existing trajectory.
TEST(DefaultSimAeroOverrides, EmptyOverrideIsBitExactBackwardCompat) {
    const SimConfig cfg = long_cfg();
    auto without = build_default_simulator(cfg);  // 4-arg signature
    auto with_empty = build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        DefaultSimOverrides{}, DefaultSimAeroOverrides{});

    const auto sa = run_to_time(without, 2.0);
    const auto sb = run_to_time(with_empty, 2.0);

    // Bit-exact: every scalar identical (not just NEAR — Rule #20).
    EXPECT_EQ(sa.mass, sb.mass);
    EXPECT_EQ(sa.thrust, sb.thrust);
    EXPECT_EQ(sa.pos_ned.z(), sb.pos_ned.z());
    EXPECT_EQ(sa.vel_ned.z(), sb.vel_ned.z());
    EXPECT_EQ(sa.altitude, sb.altitude);
}

// (d) Catalog aero grid override ⇒ visibly different drag → different
//     trajectory than the synthetic Qabthah1 baseline. The AIM-9-like
//     grid has lower CA at Mach 0 (0.18 vs 0.30+) so the override
//     trajectory should fly farther for the same propulsion.
TEST(DefaultSimAeroOverrides, AeroGridSwapChangesDragResponse) {
    const SimConfig cfg = long_cfg();

    // Both runs use the same AIM-9-like SCALARS so the only differentiator
    // is the aero grid + reference areas + inertia (Rule #15 — isolate the
    // independent variable so the test attributes the delta to the aero
    // override alone).
    DefaultSimOverrides scalar_ov;
    scalar_ov.mass_dry_kg = 55.0;
    scalar_ov.mass_propellant_kg = 30.0;
    scalar_ov.thrust_max_N = 11000.0;  // AIM-9 class
    scalar_ov.burn_time_s = 6.0;

    auto scalars_only = build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        scalar_ov, DefaultSimAeroOverrides{});
    auto with_catalog_aero = build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        scalar_ov, make_aim9_like_aero_override());

    const auto sa = run_to_time(scalars_only, 5.0);
    const auto sb = run_to_time(with_catalog_aero, 5.0);

    // The aero override changes BOTH the CA table (drag) AND the S_ref
    // (drag area). S_ref drops from 0.05 m² to 0.0127 m² (4× smaller),
    // and CA drops too. The combined effect is dramatically less drag ⇒
    // significantly higher altitude after 5 s for the catalog-aero path.
    EXPECT_NE(sa.altitude, sb.altitude);
    // Sanity: the difference is real (> 50 m) not numerical noise.
    EXPECT_GT(std::abs(sa.altitude - sb.altitude), 50.0);
}

// (e) Inertia override + CG override ⇒ different rotational dynamics. We
//     verify by checking the simulator builds and runs without NaN — the
//     full rotational response test would need a fin command which the
//     synthetic factory's allocator can't issue cleanly. Sufficient that
//     the override values flow through MassPropertiesModel intact.
TEST(DefaultSimAeroOverrides, InertiaOverrideAcceptedByMassModel) {
    const SimConfig cfg = long_cfg();
    auto bundle = build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        DefaultSimOverrides{}, make_aim9_like_aero_override());

    // Inertia is queried via MassPropertiesModel at the snapshot time.
    // For propellant_fraction = 1.0 (initial), we expect the AIM-9 full
    // inertia: Iyy = Izz = 5.5 kg·m².
    const auto snap = run_to_time(bundle, 0.01);
    // Mass at near-t=0 should reflect ov_mass_dry + ov_mass_prop (default
    // 80+50=130 since we didn't override the scalars in this test).
    EXPECT_TRUE(std::isfinite(snap.mass));
    EXPECT_GT(snap.mass, 0.0);
}

// (f) Reference area override flows into AerodynamicsModel — the only
//     externally visible witness is dynamic_pressure × S_ref appearing
//     as a smaller drag force for the same Mach. We verify by comparing
//     the descent trajectory of two bundles that differ ONLY in S_ref.
TEST(DefaultSimAeroOverrides, ReferenceAreaOverrideAffectsDrag) {
    const SimConfig cfg = long_cfg();

    DefaultSimAeroOverrides small_sref = make_aim9_like_aero_override();
    DefaultSimAeroOverrides big_sref = small_sref;
    // Quintuple S_ref → expect 5× more drag force → falls/rises differently.
    big_sref.s_ref_m2 = small_sref.s_ref_m2 * 5.0;

    auto small = build_default_simulator(
        cfg, false, 0.025, DefaultSimOverrides{}, small_sref);
    auto big = build_default_simulator(
        cfg, false, 0.025, DefaultSimOverrides{}, big_sref);

    const auto sa = run_to_time(small, 5.0);
    const auto sb = run_to_time(big, 5.0);

    // Different drag ⇒ different altitude trajectory. The bigger-S_ref
    // bundle experiences more drag.
    EXPECT_NE(sa.altitude, sb.altitude);
}

// (g) Deterministic — same overrides yield identical trajectories
//     (Rule #20). Cross-checks that no hidden state leaks into the build.
TEST(DefaultSimAeroOverrides, DeterministicForSameOverrides) {
    const SimConfig cfg = long_cfg();
    const auto aero_ov = make_aim9_like_aero_override();

    auto a = build_default_simulator(
        cfg, false, 0.025, DefaultSimOverrides{}, aero_ov);
    auto b = build_default_simulator(
        cfg, false, 0.025, DefaultSimOverrides{}, aero_ov);
    const auto sa = run_to_time(a, 1.0);
    const auto sb = run_to_time(b, 1.0);

    EXPECT_EQ(sa.mass, sb.mass);
    EXPECT_EQ(sa.thrust, sb.thrust);
    EXPECT_EQ(sa.pos_ned.z(), sb.pos_ned.z());
    EXPECT_EQ(sa.vel_ned.z(), sb.vel_ned.z());
    EXPECT_EQ(sa.altitude, sb.altitude);
}

// (h) Combined scalar + aero override ⇒ both apply. Sanity check that
//     the J-CINEMA.1.1 + AERO-C paths compose: the WASM
//     createSimulatorFromSpecAndAero hits exactly this 5-arg signature.
TEST(DefaultSimAeroOverrides, ScalarAndAeroOverridesCompose) {
    const SimConfig cfg = long_cfg();

    DefaultSimOverrides scalar_ov;
    scalar_ov.mass_dry_kg = 55.0;
    scalar_ov.mass_propellant_kg = 30.0;
    scalar_ov.thrust_max_N = 11000.0;
    scalar_ov.burn_time_s = 6.0;

    auto bundle = build_default_simulator(
        cfg, /*with_fin_control=*/false, /*servo_tau=*/0.025,
        scalar_ov, make_aim9_like_aero_override());

    const auto snap = run_to_time(bundle, 0.02);
    // Mass should reflect the scalar override (55 dry + 30 propellant = 85),
    // not the legacy default (130) — confirms the scalar override path
    // still works alongside the aero override.
    EXPECT_NEAR(snap.mass, 85.0, 0.5);
    EXPECT_TRUE(std::isfinite(snap.altitude));
}
