// SPDX-License-Identifier: Apache-2.0
// test_gload_specific_force.cpp — J-CINEMA.2.1 + J-CINEMA.2.3.
//
// The Cinema HUD's `SnapshotJs.specificForceBodyMS2` is projected as
// `forces_body / mass` and `SnapshotJs.dynamicPressurePa` as the aero model's
// `dynamic_pressure`. This host test pins the PHYSICS those projections rely
// on (the WASM project() is Embind-only, not host-linkable):
//
//   * specific force = forces_body / mass EXCLUDES gravity → the true
//     accelerometer g-load. A free-fall coast reads ~0 g (a gravity-included
//     bug would read ~1 g). This is the F-EXPERT-2 correctness fix: the old
//     HUD used thrust/(mass·g0) (T/W ratio), not the specific force.
//   * |forces_body/mass|/g0 is the SAME quantity the simulator's certified
//     g-load envelope tracks as peak_g_load() (Rule #23 — one source of
//     truth, so the HUD g-load == the SR-CONS-GLOAD-001 envelope value).
//   * dynamic_pressure is airspeed-based (0.5·ρ·|V_air|²) — with zero wind it
//     equals 0.5·ρ·speed² (F-EXPERT-8: the old HUD recomputed from
//     groundspeed in TS).
//
// @req SR-CONS-GLOAD-001 SR-AER-WIND-001

#include <gtest/gtest.h>

#include <array>
#include <cmath>

#include "jihad/common/types.hpp"
#include "jihad/sim/default_sim_factory.hpp"
#include "jihad/sim/simulator.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

constexpr Scalar G0 = 9.80665;
constexpr std::array<Scalar, 4> kNoCmd{0.0, 0.0, 0.0, 0.0};

Scalar g_load_of(const SimSnapshot& s) {
    const Scalar m = s.mass > 1e-9 ? s.mass : 1e-9;
    return (s.forces_body / m).norm() / G0;
}

DefaultSimBundle fresh() {
    SimConfig cfg;
    cfg.duration = 30.0;
    auto b = build_default_simulator(cfg);
    b.simulator->initialize(Vector3(0.0, 0.0, -2000.0), Vector3(0.0, 0.0, -100.0),
                            Vector4(1.0, 0.0, 0.0, 0.0), Vector3::Zero());
    return b;
}

}  // namespace

// (a) The HUD g-load (|forces_body/mass|/g0) is exactly the quantity the
//     simulator's certified envelope tracks as peak_g_load() (Rule #23).
TEST(GLoadSpecificForce, MatchesPeakGLoadEnvelope) {
    auto b = fresh();
    Scalar my_peak = 0.0;
    for (int i = 0; i < 1500; ++i) {
        if (!b.simulator->step(kNoCmd)) break;
        my_peak = std::max(my_peak, g_load_of(b.simulator->snapshot()));
    }
    EXPECT_GT(my_peak, 0.5);  // it did accelerate
    EXPECT_NEAR(my_peak, b.simulator->peak_g_load(), 1e-6);
}

// (b) Specific force EXCLUDES gravity: a post-burnout free-fall coast reads
//     well under 1 g (a gravity-included bug would read ~1.0). This is the
//     core F-EXPERT-2 correctness property.
TEST(GLoadSpecificForce, CoastFreeFallReadsNearZero) {
    auto b = fresh();
    bool saw_thrust = false;
    bool checked = false;
    for (int i = 0; i < 2000; ++i) {
        if (!b.simulator->step(kNoCmd)) break;
        const auto s = b.simulator->snapshot();
        if (s.thrust > 1.0) saw_thrust = true;
        // First clean coast frame after burnout, still high + thin air.
        if (saw_thrust && s.thrust < 1e-6 && s.t > 8.0) {
            EXPECT_LT(g_load_of(s), 0.8)
                << "free-fall g-load should be ~0 (gravity excluded), got "
                << g_load_of(s) << " at t=" << s.t;
            checked = true;
            break;
        }
    }
    EXPECT_TRUE(saw_thrust);
    EXPECT_TRUE(checked) << "never reached a post-burnout coast frame";
}

// (c) During powered flight the specific force is thrust-dominated: at
//     near-peak thrust the g-load is substantial (> 0.5). (The very first
//     thrust frame is excluded — thrust is still ramping while drag is high.)
TEST(GLoadSpecificForce, PoweredFlightGLoadPositive) {
    auto b = fresh();
    Scalar best_at_high_thrust = 0.0;
    bool saw_high_thrust = false;
    for (int i = 0; i < 600; ++i) {
        if (!b.simulator->step(kNoCmd)) break;
        const auto s = b.simulator->snapshot();
        if (s.thrust > 1500.0) {
            saw_high_thrust = true;
            best_at_high_thrust = std::max(best_at_high_thrust, g_load_of(s));
        }
    }
    EXPECT_TRUE(saw_high_thrust);
    EXPECT_GT(best_at_high_thrust, 0.5);
}

// (d) dynamic_pressure is airspeed-based: with zero wind it equals
//     0.5·ρ·speed² (the value the HUD now reads instead of recomputing).
TEST(GLoadSpecificForce, DynamicPressureIsAirspeedBased) {
    auto b = fresh();
    bool checked = false;
    for (int i = 0; i < 300; ++i) {
        if (!b.simulator->step(kNoCmd)) break;
        const auto s = b.simulator->snapshot();
        if (s.dynamic_pressure > 1.0) {
            const Scalar speed = s.vel_ned.norm();
            const Scalar q_expected = 0.5 * s.density * speed * speed;
            EXPECT_NEAR(s.dynamic_pressure, q_expected, q_expected * 0.05 + 1.0);
            checked = true;
            break;
        }
    }
    EXPECT_TRUE(checked);
}

// (e) Determinism — same run reproduces the same specific force (Rule #20).
TEST(GLoadSpecificForce, DeterministicSpecificForce) {
    auto a = fresh();
    auto b = fresh();
    for (int i = 0; i < 200; ++i) {
        const bool ca = a.simulator->step(kNoCmd);
        const bool cb = b.simulator->step(kNoCmd);
        ASSERT_EQ(ca, cb);
        if (!ca) break;
    }
    EXPECT_EQ(g_load_of(a.simulator->snapshot()),
              g_load_of(b.simulator->snapshot()));
}
