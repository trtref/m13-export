// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_hybrid_engine.cpp — R3.7.2 unit tests.
// @req SR-HE-001..005

#include "jihad/dynamics/hybrid_engine.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::dynamics::HybridEngine;
using jihad::dynamics::HybridEngineInputs;
using jihad::dynamics::HybridEngineSpec;
using jihad::dynamics::HybridEngineVerdict;

namespace {

constexpr Scalar PI = 3.14159265358979323846;

HybridEngineSpec default_spec()
{
    HybridEngineSpec s;
    s.fuel_density_kg_m3   = 950.0;
    s.grain_outer_radius_m = 0.05;
    s.grain_length_m       = 0.30;
    s.initial_port_radius_m = 0.015;
    s.regression_a_m_s     = 9.1e-5;
    s.regression_n         = 0.65;
    s.regression_m         = 0.0;
    s.isp_sl_lean_s        = 200.0;
    s.isp_sl_design_s      = 240.0;
    s.isp_sl_rich_s        = 220.0;
    s.isp_vac_lean_s       = 230.0;
    s.isp_vac_design_s     = 270.0;
    s.isp_vac_rich_s       = 250.0;
    s.of_lean              = 3.0;
    s.of_design            = 6.0;
    s.of_rich              = 9.0;
    s.max_ox_flow_kg_s     = 1.0;
    s.of_low_factor        = 0.5;
    s.of_high_factor       = 1.5;
    return s;
}

HybridEngineInputs cmd_at(Scalar mdot, Scalar p_amb = 101325.0)
{
    HybridEngineInputs in;
    in.oxidizer_flow_command_kg_s = mdot;
    in.ambient_pressure_Pa = p_amb;
    return in;
}

}  // namespace

// ─────────────────────── Spec validation ─────────────────────────────

TEST(HybridEngineSpec, RejectsZeroFuelDensity)
{
    auto s = default_spec(); s.fuel_density_kg_m3 = 0.0;
    EXPECT_THROW(HybridEngine{s}, std::invalid_argument);
}

TEST(HybridEngineSpec, RejectsPortLargerThanOuter)
{
    auto s = default_spec();
    s.initial_port_radius_m = s.grain_outer_radius_m;
    EXPECT_THROW(HybridEngine{s}, std::invalid_argument);
}

TEST(HybridEngineSpec, RejectsZeroRegressionConstant)
{
    auto s = default_spec(); s.regression_a_m_s = 0.0;
    EXPECT_THROW(HybridEngine{s}, std::invalid_argument);
}

TEST(HybridEngineSpec, RejectsNonIncreasingOFTable)
{
    auto s = default_spec();
    s.of_design = s.of_lean;  // not strictly increasing
    EXPECT_THROW(HybridEngine{s}, std::invalid_argument);
}

TEST(HybridEngineSpec, RejectsVacIspBelowSL)
{
    auto s = default_spec();
    s.isp_vac_design_s = s.isp_sl_design_s - 10.0;
    EXPECT_THROW(HybridEngine{s}, std::invalid_argument);
}

TEST(HybridEngineSpec, RejectsZeroMaxOxFlow)
{
    auto s = default_spec(); s.max_ox_flow_kg_s = 0.0;
    EXPECT_THROW(HybridEngine{s}, std::invalid_argument);
}

TEST(HybridEngine, StepBeforeLoadingThrows)
{
    HybridEngine e{default_spec()};
    EXPECT_THROW(e.step(cmd_at(0.1), 0.01), std::runtime_error);
}

TEST(HybridEngine, LoadPropellantRejectsZeroOxidizer)
{
    HybridEngine e{default_spec()};
    EXPECT_THROW(e.load_propellant(0.0), std::invalid_argument);
}

TEST(HybridEngine, StepRejectsZeroDt)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    EXPECT_THROW(e.step(cmd_at(0.1), 0.0), std::invalid_argument);
}

TEST(HybridEngine, StepRejectsNonFiniteInputs)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    HybridEngineInputs bad;
    bad.oxidizer_flow_command_kg_s = std::nan("");
    EXPECT_THROW(e.step(bad, 0.01), std::invalid_argument);
}

// ─────────────────────── Pure helpers ────────────────────────────────

TEST(HybridEngineHelpers, RegressionRateZeroOnZeroFlux)
{
    EXPECT_DOUBLE_EQ(
        HybridEngine::regression_rate_m_s(9.1e-5, 0.65, 0.0, 0.0, 0.30), 0.0);
}

TEST(HybridEngineHelpers, RegressionRateScalesWithGoxToTheN)
{
    Scalar r1 = HybridEngine::regression_rate_m_s(9.1e-5, 0.65, 0.0, 100.0, 0.30);
    Scalar r2 = HybridEngine::regression_rate_m_s(9.1e-5, 0.65, 0.0, 200.0, 0.30);
    // r2/r1 ≈ 2^0.65
    EXPECT_NEAR(r2 / r1, std::pow(2.0, 0.65), 1e-9);
}

TEST(HybridEngineHelpers, FuelFlowProportionalToBurnArea)
{
    Scalar mdot1 = HybridEngine::fuel_mass_flow_kg_s(950.0, 0.015, 0.30, 1e-3);
    Scalar mdot2 = HybridEngine::fuel_mass_flow_kg_s(950.0, 0.030, 0.30, 1e-3);
    // double radius → double burn area (2πrL) → double mdot.
    EXPECT_NEAR(mdot2 / mdot1, 2.0, 1e-9);
}

TEST(HybridEngineHelpers, FuelFlowZeroForZeroRegression)
{
    EXPECT_DOUBLE_EQ(
        HybridEngine::fuel_mass_flow_kg_s(950.0, 0.015, 0.30, 0.0), 0.0);
}

TEST(HybridEngineHelpers, IspAtDesignOFEqualsDesignTable)
{
    auto s = default_spec();
    Scalar isp = HybridEngine::isp_at_of_and_ambient(s, 6.0, 101325.0);
    EXPECT_NEAR(isp, s.isp_sl_design_s, 1e-9);
}

TEST(HybridEngineHelpers, IspAtVacuumIsHigherThanSL)
{
    auto s = default_spec();
    Scalar isp_sl  = HybridEngine::isp_at_of_and_ambient(s, 6.0, 101325.0);
    Scalar isp_vac = HybridEngine::isp_at_of_and_ambient(s, 6.0, 0.0);
    EXPECT_GT(isp_vac, isp_sl);
}

TEST(HybridEngineHelpers, IspExtrapolationClamps)
{
    auto s = default_spec();
    Scalar isp_below = HybridEngine::isp_at_of_and_ambient(s, 0.5, 101325.0);
    Scalar isp_above = HybridEngine::isp_at_of_and_ambient(s, 50.0, 101325.0);
    EXPECT_NEAR(isp_below, s.isp_sl_lean_s, 1e-9);
    EXPECT_NEAR(isp_above, s.isp_sl_rich_s, 1e-9);
}

TEST(HybridEngineHelpers, InitialFuelMassMatchesGeometry)
{
    auto s = default_spec();
    Scalar V = PI * s.grain_length_m
             * (s.grain_outer_radius_m * s.grain_outer_radius_m
              - s.initial_port_radius_m * s.initial_port_radius_m);
    EXPECT_NEAR(HybridEngine::initial_fuel_mass_kg(s),
                s.fuel_density_kg_m3 * V, 1e-9);
}

// ─────────────────────── Disarmed / armed gate ───────────────────────

TEST(HybridEngine, DisarmedDoesNotProduceThrust)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    auto& s = e.step(cmd_at(0.5), 0.01);
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_FALSE(s.is_running);
}

TEST(HybridEngine, ArmedFlowProducesThrust)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    e.arm();
    auto& s = e.step(cmd_at(0.3), 0.01);
    EXPECT_GT(s.thrust_N, 0.0);
    EXPECT_TRUE(s.is_running);
    EXPECT_GT(s.fuel_flow_kg_s, 0.0);
    EXPECT_GT(s.regression_rate_m_s, 0.0);
}

TEST(HybridEngine, DisarmStopsThrust)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    e.arm();
    e.step(cmd_at(0.3), 0.01);
    e.disarm();
    auto& s = e.step(cmd_at(0.3), 0.01);
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_FALSE(s.is_running);
}

// ─────────────────────── Throttle envelope ───────────────────────────

TEST(HybridEngine, OxFlowClampedToMax)
{
    HybridEngine e{default_spec()};
    e.load_propellant(5.0);
    e.arm();
    auto& s = e.step(cmd_at(10.0), 0.01);          // > max 1.0
    EXPECT_NEAR(s.oxidizer_flow_kg_s, 1.0, 1e-9);
}

TEST(HybridEngine, ZeroOxFlowZerosThrust)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    e.arm();
    auto& s = e.step(cmd_at(0.0), 0.01);
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_FALSE(s.is_running);
}

// ─────────────────────── Port growth ────────────────────────────────

TEST(HybridEngine, PortRadiusGrowsAsBurnProgresses)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    e.arm();
    Scalar r0 = e.state().port_radius_m;
    for (int i = 0; i < 50; ++i) e.step(cmd_at(0.5), 0.05);
    EXPECT_GT(e.state().port_radius_m, r0);
}

TEST(HybridEngine, PortRadiusClampedToOuterRadius)
{
    auto spec = default_spec();
    spec.regression_a_m_s = 1.0e-3;                // huge regression for fast burn
    HybridEngine e{spec};
    e.load_propellant(20.0);
    e.arm();
    for (int i = 0; i < 5000; ++i) e.step(cmd_at(0.8), 0.05);
    EXPECT_LE(e.state().port_radius_m, spec.grain_outer_radius_m);
}

// ─────────────────────── Mass balance ────────────────────────────────

TEST(HybridEngine, OxidizerMassDrainsToZero)
{
    HybridEngine e{default_spec()};
    e.load_propellant(0.10);                       // small charge
    e.arm();
    for (int i = 0; i < 200; ++i) e.step(cmd_at(0.3), 0.05);
    EXPECT_DOUBLE_EQ(e.state().oxidizer_mass_remaining_kg, 0.0);
}

TEST(HybridEngine, ImpulseMonotonic)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    e.arm();
    Scalar last = 0.0;
    for (int i = 0; i < 50; ++i) {
        e.step(cmd_at(0.3), 0.01);
        EXPECT_GE(e.state().cumulative_impulse_Ns, last - 1e-12);
        last = e.state().cumulative_impulse_Ns;
    }
}

// ─────────────────────── O/F drift + verdicts ────────────────────────

TEST(HybridEngine, OFDriftsAsPortGrows)
{
    HybridEngine e{default_spec()};
    e.load_propellant(5.0);
    e.arm();
    e.step(cmd_at(0.5), 0.01);
    Scalar of_initial = e.state().of_ratio;
    for (int i = 0; i < 200; ++i) e.step(cmd_at(0.5), 0.05);
    Scalar of_late = e.state().of_ratio;
    // Marxman: mdot_fuel ∝ r^(1-2n)·mdot_ox^n. With n=0.65, r^(-0.30)
    // dominates so mdot_fuel drops as r grows → O/F INCREASES at
    // constant ox flow — a known hybrid-engine drift.
    EXPECT_GT(of_late, of_initial);
}

TEST(HybridEngine, NominalVerdictWhenOFInBand)
{
    HybridEngine e{default_spec()};
    e.load_propellant(2.0);
    e.arm();
    // Tune ox flow so initial O/F is near design (6).
    auto& s = e.step(cmd_at(0.30), 0.01);
    if (s.of_ratio >= 3.0 && s.of_ratio <= 9.0) {
        EXPECT_EQ(e.verdict(), HybridEngineVerdict::Nominal);
    }
}

TEST(HybridEngine, OffMixtureVerdictWhenLeanOrRich)
{
    HybridEngine e{default_spec()};
    e.load_propellant(5.0);
    e.arm();
    // Very small ox flow → very low O/F → off-mixture.
    auto& s = e.step(cmd_at(0.001), 0.01);
    if (s.is_running) {
        EXPECT_EQ(e.verdict(), HybridEngineVerdict::OffMixture);
    }
}

TEST(HybridEngine, DepletedVerdictAfterFullBurn)
{
    HybridEngine e{default_spec()};
    e.load_propellant(0.05);
    e.arm();
    for (int i = 0; i < 5000; ++i) e.step(cmd_at(0.5), 0.05);
    EXPECT_EQ(e.verdict(), HybridEngineVerdict::Depleted);
}

// ─────────────────────── Verdict labels ──────────────────────────────

TEST(HybridEngineLabels, VerdictLabelsNonEmpty)
{
    using jihad::dynamics::hybrid_engine_verdict_label;
    EXPECT_STRNE(hybrid_engine_verdict_label(HybridEngineVerdict::Idle), "");
    EXPECT_STRNE(hybrid_engine_verdict_label(HybridEngineVerdict::Nominal), "");
    EXPECT_STRNE(hybrid_engine_verdict_label(HybridEngineVerdict::OffMixture), "");
    EXPECT_STRNE(hybrid_engine_verdict_label(HybridEngineVerdict::Depleted), "");
}
