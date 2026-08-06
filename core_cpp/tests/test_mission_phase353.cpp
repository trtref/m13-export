// SPDX-License-Identifier: Apache-2.0
// Phase 3.5.3 unit tests — boost_cutoff + energy_manager + footprint_envelope.

#include "jihad/mission/boost_cutoff.hpp"
#include "jihad/mission/energy_manager.hpp"
#include "jihad/mission/footprint_envelope.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::mission;

// ---------------------------------------------------------------------------
// boost_cutoff
// ---------------------------------------------------------------------------

TEST(BoostCutoff, ModeName) {
    EXPECT_STREQ("velocity", cutoff_mode_name(CutoffMode::Velocity));
    EXPECT_STREQ("mass", cutoff_mode_name(CutoffMode::Mass));
    EXPECT_STREQ("gamma", cutoff_mode_name(CutoffMode::Gamma));
    EXPECT_STREQ("ibar", cutoff_mode_name(CutoffMode::Ibar));
}

TEST(BoostCutoff, PicksVelocityWhenSpeedTargetIsAchievable) {
    LaunchParams tgt;
    tgt.v_cutoff_mps = 1500.0;
    tgt.gamma_cutoff_rad = 0.5;
    auto spec = pick_cutoff(tgt, /*m0=*/200.0, /*mp=*/120.0,
                              /*Itot=*/2.7e5);
    EXPECT_EQ(CutoffMode::Velocity, spec.mode);
    EXPECT_DOUBLE_EQ(1500.0, spec.target_velocity_mps);
    EXPECT_DOUBLE_EQ(0.5,   spec.target_gamma_rad);
    EXPECT_GT(spec.target_propellant_remaining_kg, 0.0);
    EXPECT_LT(spec.target_propellant_remaining_kg, 120.0);
}

TEST(BoostCutoff, PicksMassWhenSpeedTargetIsZero) {
    LaunchParams tgt;
    tgt.v_cutoff_mps = 0.0;
    auto spec = pick_cutoff(tgt, 200.0, 120.0, 2.7e5);
    EXPECT_EQ(CutoffMode::Mass, spec.mode);
}

TEST(BoostCutoff, PicksGammaWhenPreferred) {
    LaunchParams tgt;
    tgt.v_cutoff_mps = 1500.0;
    tgt.gamma_cutoff_rad = 0.4;
    auto spec = pick_cutoff(tgt, 200.0, 120.0, 2.7e5,
                              /*prefer_gamma=*/true);
    EXPECT_EQ(CutoffMode::Gamma, spec.mode);
    EXPECT_DOUBLE_EQ(0.4, spec.target_gamma_rad);
}

TEST(BoostCutoff, ReachedVelocity) {
    CutoffSpec spec;
    spec.mode = CutoffMode::Velocity;
    spec.target_velocity_mps = 1500.0;
    EXPECT_FALSE(cutoff_reached(spec, 1499.0, 0.0, 0.0, 0.0));
    EXPECT_TRUE(cutoff_reached(spec, 1500.0, 0.0, 0.0, 0.0));
    EXPECT_TRUE(cutoff_reached(spec, 1600.0, 0.0, 0.0, 0.0));
}

TEST(BoostCutoff, ReachedGamma) {
    CutoffSpec spec;
    spec.mode = CutoffMode::Gamma;
    spec.target_gamma_rad = 0.5;
    // gamma decreases during ascent — reached when ≤ target.
    EXPECT_FALSE(cutoff_reached(spec, 0.0, 0.6, 0.0, 0.0));
    EXPECT_TRUE(cutoff_reached(spec, 0.0, 0.5, 0.0, 0.0));
    EXPECT_TRUE(cutoff_reached(spec, 0.0, 0.4, 0.0, 0.0));
}

TEST(BoostCutoff, ReachedMass) {
    CutoffSpec spec;
    spec.mode = CutoffMode::Mass;
    spec.target_propellant_remaining_kg = 10.0;
    EXPECT_FALSE(cutoff_reached(spec, 0.0, 0.0, 11.0, 0.0));
    EXPECT_TRUE(cutoff_reached(spec, 0.0, 0.0, 10.0, 0.0));
    EXPECT_TRUE(cutoff_reached(spec, 0.0, 0.0,  5.0, 0.0));
}

TEST(BoostCutoff, ReachedImpulse) {
    CutoffSpec spec;
    spec.mode = CutoffMode::Ibar;
    spec.target_impulse_ns = 1.5e5;
    EXPECT_FALSE(cutoff_reached(spec, 0.0, 0.0, 0.0, 1.4e5));
    EXPECT_TRUE(cutoff_reached(spec, 0.0, 0.0, 0.0, 1.5e5));
    EXPECT_TRUE(cutoff_reached(spec, 0.0, 0.0, 0.0, 2.0e5));
}

// ---------------------------------------------------------------------------
// energy_manager
// ---------------------------------------------------------------------------

TEST(EnergyManager, StrategyName) {
    EXPECT_STREQ("none",          disposal_strategy_name(DisposalStrategy::None));
    EXPECT_STREQ("sturn",         disposal_strategy_name(DisposalStrategy::Sturn));
    EXPECT_STREQ("pitch_up",      disposal_strategy_name(DisposalStrategy::PitchUp));
    EXPECT_STREQ("late_ignition", disposal_strategy_name(DisposalStrategy::LateIgnition));
}

TEST(EnergyManager, SmallOverEnergyReturnsNone) {
    MissionConstraints cons;
    auto sch = plan_disposal(/*over=*/0.001, /*q_marg=*/1e5, /*g_marg=*/10.0,
                                /*tof=*/200.0, cons);
    EXPECT_EQ(DisposalStrategy::None, sch.strategy);
    EXPECT_TRUE(sch.feasible);
}

TEST(EnergyManager, ModerateOverEnergyTriggersPitchUp) {
    MissionConstraints cons;
    auto sch = plan_disposal(0.02, 1e5, 10.0, 200.0, cons);
    EXPECT_EQ(DisposalStrategy::PitchUp, sch.strategy);
    EXPECT_TRUE(sch.feasible);
    EXPECT_GT(sch.t_end_s, sch.t_start_s);
    EXPECT_GT(sch.amplitude_rad, 0.0);
}

TEST(EnergyManager, LargeOverEnergyTriggersSturn) {
    MissionConstraints cons;
    auto sch = plan_disposal(0.06, 1e5, 30.0, 300.0, cons);
    EXPECT_EQ(DisposalStrategy::Sturn, sch.strategy);
    EXPECT_TRUE(sch.feasible);
    EXPECT_GT(sch.period_s, 0.0);
}

TEST(EnergyManager, VeryLargeOverEnergyTriggersLateIgnition) {
    MissionConstraints cons;
    auto sch = plan_disposal(0.12, 1e5, 30.0, 300.0, cons);
    EXPECT_EQ(DisposalStrategy::LateIgnition, sch.strategy);
}

TEST(EnergyManager, ExceedsCapInfeasible) {
    MissionConstraints cons;
    auto sch = plan_disposal(0.20, 1e5, 30.0, 300.0, cons);
    EXPECT_FALSE(sch.feasible);
    EXPECT_NE(std::string::npos, sch.reason.find("15%"));
}

TEST(EnergyManager, NegativeMarginsInfeasible) {
    MissionConstraints cons;
    auto sch = plan_disposal(0.05, -1.0, -1.0, 200.0, cons);
    EXPECT_FALSE(sch.feasible);
}

TEST(EnergyManager, ZeroGBudgetInfeasible) {
    MissionConstraints cons;
    cons.max_g = 0.0;
    auto sch = plan_disposal(0.05, 1e5, 10.0, 200.0, cons);
    EXPECT_FALSE(sch.feasible);
}

// ---------------------------------------------------------------------------
// footprint_envelope
// ---------------------------------------------------------------------------

TEST(FootprintEnvelope, ProducesRingsWithDefaultParams) {
    FootprintInputs inp;
    inp.site.lat_rad = 33.0 * M_PI / 180.0;
    inp.site.lon_rad = 35.0 * M_PI / 180.0;
    inp.n_azimuth_samples = 12;
    auto env = compute_footprint(inp);
    ASSERT_TRUE(env.ok);
    EXPECT_EQ(12U, env.inner_ring.size());
    EXPECT_EQ(12U, env.outer_ring.size());
}

TEST(FootprintEnvelope, OuterRangeExceedsInnerRange) {
    FootprintInputs inp;
    inp.site.lat_rad = 33.0 * M_PI / 180.0;
    inp.site.lon_rad = 35.0 * M_PI / 180.0;
    inp.n_azimuth_samples = 8;
    auto env = compute_footprint(inp);
    ASSERT_TRUE(env.ok);
    int feas = 0;
    for (size_t i = 0; i < env.inner_ring.size(); ++i) {
        if (env.inner_ring[i].feasible && env.outer_ring[i].feasible) {
            EXPECT_GT(env.outer_ring[i].range_m, env.inner_ring[i].range_m)
                << "azimuth idx " << i;
            ++feas;
        }
    }
    EXPECT_GT(feas, 0);
}

TEST(FootprintEnvelope, AzimuthSweepCoversFullCircle) {
    FootprintInputs inp;
    inp.site.lat_rad = 0.0;
    inp.site.lon_rad = 0.0;
    inp.n_azimuth_samples = 36;
    auto env = compute_footprint(inp);
    ASSERT_TRUE(env.ok);
    // First sample at az=0, last at 2π·(N-1)/N. Range should cycle back.
    EXPECT_NEAR(0.0, env.inner_ring.front().azimuth_rad, 1e-12);
    EXPECT_NEAR(2.0 * M_PI * 35.0 / 36.0, env.inner_ring.back().azimuth_rad, 1e-9);
}

TEST(FootprintEnvelope, RejectsTooFewSamples) {
    FootprintInputs inp;
    inp.n_azimuth_samples = 2;
    auto env = compute_footprint(inp);
    EXPECT_FALSE(env.ok);
    EXPECT_NE(std::string::npos, env.error_message.find(">= 4"));
}

TEST(FootprintEnvelope, RejectsInvalidSpeedBounds) {
    FootprintInputs inp;
    inp.v_burnout_min_mps = 1500.0;
    inp.v_burnout_max_mps = 1000.0;
    auto env = compute_footprint(inp);
    EXPECT_FALSE(env.ok);
}

TEST(FootprintEnvelope, BandAreaIsPositive) {
    FootprintInputs inp;
    inp.site.lat_rad = 33.0 * M_PI / 180.0;
    inp.site.lon_rad = 35.0 * M_PI / 180.0;
    auto env = compute_footprint(inp);
    ASSERT_TRUE(env.ok);
    EXPECT_GT(env.area_km2, 0.0);
}

TEST(FootprintEnvelope, DestinationLatLonInValidRange) {
    FootprintInputs inp;
    inp.site.lat_rad = 33.0 * M_PI / 180.0;
    inp.site.lon_rad = 35.0 * M_PI / 180.0;
    auto env = compute_footprint(inp);
    ASSERT_TRUE(env.ok);
    for (const auto& s : env.outer_ring) {
        if (s.feasible) {
            EXPECT_GE(s.lat_rad, -M_PI / 2.0);
            EXPECT_LE(s.lat_rad,  M_PI / 2.0);
            EXPECT_GE(s.lon_rad, -2.0 * M_PI);
            EXPECT_LE(s.lon_rad,  2.0 * M_PI);
        }
    }
}
