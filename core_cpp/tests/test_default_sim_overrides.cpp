// SPDX-License-Identifier: Apache-2.0
// test_default_sim_overrides.cpp — J-CINEMA.1.1 (option (د) pragmatic-swap).
//
// Locks the contract that build_default_simulator's DefaultSimOverrides path
// swaps the four DesignSpec scalars (mass_dry+payload / propellant / peak
// thrust / burn time) into the in-browser Simulator, AND that the default
// factory still produces the legacy Qabthah1 constants (Rule #20). This is the
// host-side half of the WASM `createSimulatorFromSpec` binding — both paths go
// through the same shared helper `design_spec_to_overrides` (Rule #23), so the
// host test pins the physics the Cinema Live mode will show.
//
// @req SR-PER-005 (native ↔ WASM parity contract reuse)

#include <gtest/gtest.h>

#include <algorithm>
#include <array>

#include "jihad/common/types.hpp"
#include "jihad/design/design_spec.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;
using jihad::design::DesignSpec;

namespace {

constexpr std::array<Scalar, 4> kNoCmd{0.0, 0.0, 0.0, 0.0};

// Initialise a 1 km / 50 m/s vertical climb (identity attitude) and step to
// t_target. Starting above ground avoids any t=0 ground-impact edge.
SimSnapshot run_to_time(DefaultSimBundle& b, Scalar t_target) {
    b.simulator->initialize(Vector3(0.0, 0.0, -1000.0), Vector3(0.0, 0.0, -50.0),
                            Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    while (b.simulator->time() < t_target) {
        if (!b.simulator->step(kNoCmd)) break;
    }
    return b.simulator->snapshot();
}

// Peak thrust over a [0, t_end] sweep.
Scalar peak_thrust(DefaultSimBundle& b, Scalar t_end) {
    b.simulator->initialize(Vector3(0.0, 0.0, -1000.0), Vector3(0.0, 0.0, -50.0),
                            Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    Scalar peak = 0.0;
    while (b.simulator->time() < t_end) {
        if (!b.simulator->step(kNoCmd)) break;
        peak = std::max(peak, b.simulator->snapshot().thrust);
    }
    return peak;
}

SimConfig long_cfg() {
    SimConfig cfg;
    cfg.duration = 30.0;  // long enough for the 6 s burn + coast checks
    return cfg;
}

}  // namespace

// (a) design_spec_to_overrides maps the four scalars; mass_dry_kg is
//     passed through directly (warhead already included, payload NOT added).
TEST(DefaultSimOverrides, DesignSpecToOverridesMapsScalars) {
    DesignSpec spec;
    spec.mass_dry_kg = 12.5;
    spec.payload_mass_kg = 3.0;  // metadata only — NOT added to mass_dry
    spec.mass_propellant_kg = 4.0;
    spec.thrust_max_N = 500.0;
    spec.burn_time_s = 3.0;

    const auto ov = design_spec_to_overrides(spec);
    ASSERT_TRUE(ov.mass_dry_kg.has_value());
    ASSERT_TRUE(ov.mass_propellant_kg.has_value());
    ASSERT_TRUE(ov.thrust_max_N.has_value());
    ASSERT_TRUE(ov.burn_time_s.has_value());
    EXPECT_DOUBLE_EQ(*ov.mass_dry_kg, 12.5);  // payload NOT added
    EXPECT_DOUBLE_EQ(*ov.mass_propellant_kg, 4.0);
    EXPECT_DOUBLE_EQ(*ov.thrust_max_N, 500.0);
    EXPECT_DOUBLE_EQ(*ov.burn_time_s, 3.0);
}

// (b) Overridden mass shows up in the live snapshot (12.5 dry + 4.0 prop =
//     16.5 kg at liftoff vs the 130 kg default factory rocket).
TEST(DefaultSimOverrides, OverridesChangeLiftoffMass) {
    const SimConfig cfg = long_cfg();
    DefaultSimOverrides ov;
    ov.mass_dry_kg = 12.5;
    ov.mass_propellant_kg = 4.0;
    auto custom = build_default_simulator(cfg, false, 0.025, ov);
    EXPECT_NEAR(run_to_time(custom, 0.02).mass, 16.5, 0.5);

    auto def = build_default_simulator(cfg);
    EXPECT_NEAR(run_to_time(def, 0.02).mass, 130.0, 0.5);
}

// (c) Peak thrust scales linearly with spec.thrust_max_N (profile shape kept).
TEST(DefaultSimOverrides, ThrustScalesWithSpec) {
    const SimConfig cfg = long_cfg();
    auto def = build_default_simulator(cfg);
    const Scalar def_peak = peak_thrust(def, 2.0);

    DefaultSimOverrides ov;
    ov.thrust_max_N = 950.0;  // half of the 1900 N default peak
    auto half = build_default_simulator(cfg, false, 0.025, ov);
    const Scalar half_peak = peak_thrust(half, 2.0);

    ASSERT_GT(def_peak, 1.0);
    EXPECT_NEAR(half_peak / def_peak, 0.5, 0.02);
}

// (d) A shorter burn_time turns the motor off earlier (time axis scaled).
TEST(DefaultSimOverrides, BurnTimeShortensMotorOn) {
    const SimConfig cfg = long_cfg();
    DefaultSimOverrides ov;
    ov.burn_time_s = 3.0;  // half the 6.0 s default
    auto shortb = build_default_simulator(cfg, false, 0.025, ov);
    EXPECT_LT(run_to_time(shortb, 3.6).thrust, 1.0);  // burned out by t=3.6

    auto def = build_default_simulator(cfg);
    EXPECT_GT(run_to_time(def, 3.6).thrust, 100.0);  // default still burning
}

// (e) The default factory still produces the legacy Qabthah1 constants
//     (Rule #20 regression guard — proves the overrides plumbing did not
//     perturb the empty-override path).
TEST(DefaultSimOverrides, DefaultFactoryUnchangedConstants) {
    const SimConfig cfg = long_cfg();
    auto def = build_default_simulator(cfg);
    EXPECT_NEAR(run_to_time(def, 0.02).mass, 130.0, 0.5);  // 80 dry + 50 prop
    auto def2 = build_default_simulator(cfg);
    EXPECT_NEAR(peak_thrust(def2, 2.0), 1900.0, 50.0);     // legacy peak thrust
}

// (f) Determinism — the same spec yields identical trajectories (Rule #20).
TEST(DefaultSimOverrides, DeterministicForSameSpec) {
    const SimConfig cfg = long_cfg();
    DesignSpec spec;
    spec.mass_dry_kg = 12.5;
    spec.mass_propellant_kg = 4.0;
    spec.thrust_max_N = 500.0;
    spec.burn_time_s = 3.0;
    const auto ov = design_spec_to_overrides(spec);

    auto a = build_default_simulator(cfg, false, 0.025, ov);
    auto b = build_default_simulator(cfg, false, 0.025, ov);
    const auto sa = run_to_time(a, 1.0);
    const auto sb = run_to_time(b, 1.0);
    EXPECT_EQ(sa.mass, sb.mass);
    EXPECT_EQ(sa.thrust, sb.thrust);
    EXPECT_EQ(sa.pos_ned.z(), sb.pos_ned.z());
    EXPECT_EQ(sa.vel_ned.z(), sb.vel_ned.z());
}
