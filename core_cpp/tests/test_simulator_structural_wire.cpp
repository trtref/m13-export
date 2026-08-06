// SPDX-License-Identifier: Apache-2.0
// test_simulator_structural_wire.cpp — Rule #16 wire-up test.
//
// @req SR-STR-WIRE-001
//
// Proves the J-R7.7.5.24 chain end-to-end:
//
//   YAML wall_thickness_m  →  RocketGeometry  →  rocket_simulator_factory
//   →  StructuralSpec  →  Simulator::set_structural_model
//   →  SimSnapshot.structural_enabled / bending_stress_margin / σ_b
//
// Before this fix, the wizard's "wall thickness" slider was a Rule #16
// F12 orphan: the field traveled all the way to ``VehicleDraft.frame``
// and ``rocket_properties.yaml`` but the simulator never consumed it.
// This test asserts the converse: a non-default wall thickness drives
// observable changes in the snapshot diagnostics.

#include <gtest/gtest.h>

#include <cmath>
#include <memory>

#include "jihad/dynamics/structural_model.hpp"
#include "jihad/sim/simulator.hpp"

#include "jihad/gnc/allocation.hpp"
#include "jihad/sim/closed_loop_runner.hpp"
#include "jihad/sim/default_sim_factory.hpp"

using namespace jihad;
using namespace jihad::sim;

namespace {

struct WireFixture {
    DefaultSimBundle bundle;

    explicit WireFixture() : bundle(build_default_simulator(SimConfig{})) {
        bundle.simulator->initialize(
            Vector3::Zero(),
            Vector3(0.0, 0.0, -50.0),
            Vector4(1.0, 0.0, 0.0, 0.0),
            Vector3::Zero());
    }

    void attach(Scalar wall_m, Scalar outer_r_m = 0.065) {
        jihad::dynamics::StructuralSpec ss{};
        ss.wall_thickness_m = wall_m;
        ss.tube_outer_radius_m = outer_r_m;
        bundle.simulator->set_structural_model(
            std::make_unique<jihad::dynamics::StructuralModel>(std::move(ss)));
    }
};

}  // namespace

// ===========================================================================
// Default path — no structural model → snapshot fields stay at defaults.
// (Rule #16 legacy compatibility — older rockets without wall_thickness
//  must remain bit-exact.)
// ===========================================================================

TEST(SimulatorStructuralWire, NoModelKeepsSnapshotDefaults) {
    WireFixture fix;
    EXPECT_FALSE(fix.bundle.simulator->has_structural_model());

    fix.bundle.simulator->step({0.0, 0.0, 0.0, 0.0});
    const auto& s = fix.bundle.simulator->snapshot();

    EXPECT_FALSE(s.structural_enabled);
    EXPECT_FALSE(s.structural_envelope_violated);
    EXPECT_DOUBLE_EQ(s.bending_stress_margin, 0.0);
    EXPECT_DOUBLE_EQ(s.bending_stress_pa, 0.0);
}

// ===========================================================================
// Attach path — wall_thickness > 0 → snapshot.structural_enabled = true.
// ===========================================================================

TEST(SimulatorStructuralWire, AttachEnablesSnapshotFlag) {
    WireFixture fix;
    fix.attach(0.002, 0.065);  // 2 mm wall on 130 mm OD (Qabthah1 baseline)

    EXPECT_TRUE(fix.bundle.simulator->has_structural_model());

    fix.bundle.simulator->step({0.0, 0.0, 0.0, 0.0});
    const auto& s = fix.bundle.simulator->snapshot();

    // The Rule #16 wire is up: the snapshot's structural_enabled flag is
    // true after a single tick. The actual stress value depends on aero
    // moments which are non-zero even with neutral fins — that's exactly
    // the point of the wire, the field is no longer vapor.
    EXPECT_TRUE(s.structural_enabled);
    EXPECT_TRUE(s.structural_estimate_advisory);
    EXPECT_FALSE(s.structural_margin_available);
    EXPECT_TRUE(std::isfinite(s.bending_stress_pa));
    EXPECT_GE(s.bending_stress_pa, Scalar{0});
    EXPECT_DOUBLE_EQ(s.bending_stress_margin, Scalar{0});
    EXPECT_TRUE(std::isfinite(s.axial_stress_pa));
    EXPECT_TRUE(std::isfinite(s.torsional_shear_pa));
    EXPECT_TRUE(std::isfinite(s.combined_von_mises_stress_pa));
    EXPECT_GE(s.combined_von_mises_stress_pa, s.bending_stress_pa);
    EXPECT_DOUBLE_EQ(s.structural_wall_thickness_m, 0.002);
    EXPECT_DOUBLE_EQ(s.structural_outer_radius_m, 0.065);
    EXPECT_EQ(s.structural_stage_index, 0);
}

// ===========================================================================
// Wall thickness sweep — thicker wall ⇒ higher inertia ⇒ lower σ_b for
// the same bending moment. Tests the formula chain end-to-end.
// ===========================================================================

TEST(SimulatorStructuralWire, ThickerWallReducesBendingStress) {
    // Hand-roll a bending moment via a step with cranked fins so the moment
    // body field is non-trivial. We compare two runs side-by-side.
    auto run_with_wall = [](Scalar wall_m) -> Scalar {
        WireFixture fix;
        fix.attach(wall_m, 0.065);
        // Several steps with fins commanded asymmetrically so the lateral
        // moment is non-zero.
        for (int i = 0; i < 5; ++i) {
            fix.bundle.simulator->step({0.05, -0.05, 0.05, -0.05});
        }
        return fix.bundle.simulator->snapshot().bending_stress_pa;
    };

    const Scalar sigma_thin   = run_with_wall(0.001);  // 1 mm
    const Scalar sigma_normal = run_with_wall(0.002);  // 2 mm
    const Scalar sigma_thick  = run_with_wall(0.004);  // 4 mm

    // σ_b is finite + non-negative on every wall.
    EXPECT_TRUE(std::isfinite(sigma_thin));
    EXPECT_TRUE(std::isfinite(sigma_normal));
    EXPECT_TRUE(std::isfinite(sigma_thick));
    EXPECT_GE(sigma_thin,   Scalar{0});
    EXPECT_GE(sigma_normal, Scalar{0});
    EXPECT_GE(sigma_thick,  Scalar{0});

    // Monotonic decrease: thinner wall ⇒ higher stress on the same moment.
    // This is the physical contract Rule #16 was missing — without the wire,
    // changing wall_thickness produced ZERO downstream effect.
    if (sigma_normal > 0.0) {
        EXPECT_GT(sigma_thin, sigma_normal)
            << "Thin wall must produce higher bending stress than baseline.";
        EXPECT_LT(sigma_thick, sigma_normal)
            << "Thick wall must produce lower bending stress than baseline.";
    }
}

// ===========================================================================
// Rule #12 adversarial — NaN / Inf wall thickness rejected at construction.
// ===========================================================================

TEST(SimulatorStructuralWire, NaNWallThicknessRejected) {
    jihad::dynamics::StructuralSpec ss{};
    ss.wall_thickness_m = std::numeric_limits<Scalar>::quiet_NaN();
    ss.tube_outer_radius_m = 0.065;
    EXPECT_THROW(jihad::dynamics::StructuralModel(std::move(ss)),
                 std::invalid_argument);
}

TEST(SimulatorStructuralWire, InfWallThicknessRejected) {
    jihad::dynamics::StructuralSpec ss{};
    ss.wall_thickness_m = std::numeric_limits<Scalar>::infinity();
    ss.tube_outer_radius_m = 0.065;
    EXPECT_THROW(jihad::dynamics::StructuralModel(std::move(ss)),
                 std::invalid_argument);
}

TEST(SimulatorStructuralWire, WallExceedsRadiusRejected) {
    jihad::dynamics::StructuralSpec ss{};
    ss.wall_thickness_m = 0.1;        // 100 mm wall
    ss.tube_outer_radius_m = 0.065;   // 65 mm radius
    EXPECT_THROW(jihad::dynamics::StructuralModel(std::move(ss)),
                 std::invalid_argument);
}

// ===========================================================================
// Idempotent setter — replacing the model with nullptr disables the path.
// ===========================================================================

TEST(SimulatorStructuralWire, SetterIsIdempotent) {
    WireFixture fix;
    fix.attach(0.002, 0.065);
    EXPECT_TRUE(fix.bundle.simulator->has_structural_model());

    // Reset to nullptr — disables the envelope check.
    fix.bundle.simulator->set_structural_model(nullptr);
    EXPECT_FALSE(fix.bundle.simulator->has_structural_model());

    fix.bundle.simulator->step({0.0, 0.0, 0.0, 0.0});
    const auto& s = fix.bundle.simulator->snapshot();
    EXPECT_FALSE(s.structural_enabled);
}
