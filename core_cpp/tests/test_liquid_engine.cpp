// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_liquid_engine.cpp — R3.7.1 unit tests.
// @req SR-LE-001..006

#include "jihad/dynamics/liquid_engine.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::dynamics::LiquidEngine;
using jihad::dynamics::LiquidEngineInputs;
using jihad::dynamics::LiquidEngineMode;
using jihad::dynamics::LiquidEngineSpec;
using jihad::dynamics::LiquidEngineVerdict;

namespace {

LiquidEngineSpec pressure_fed_spec()
{
    LiquidEngineSpec s;
    s.name = "pf-test";
    s.mode = LiquidEngineMode::PressureFed;
    s.nominal_thrust_sl_N      = 1000.0;
    s.nominal_thrust_vac_N     = 1100.0;
    s.isp_sl_s                 = 250.0;
    s.isp_vac_s                = 280.0;
    s.nominal_chamber_pressure_Pa = 2.0e6;
    s.mixture_ratio            = 2.30;
    s.min_throttle             = 0.40;
    s.max_throttle             = 1.00;
    s.throttle_rate_per_s      = 5.0;
    s.pump_spool_tau_s         = 0.0;
    s.throat_area_m2           = 5.0e-4;
    s.thrust_coefficient_cf    = 1.55;
    s.thermal_efficiency       = 1.0;
    return s;
}

LiquidEngineSpec pump_fed_spec()
{
    auto s = pressure_fed_spec();
    s.mode = LiquidEngineMode::PumpFed;
    s.pump_spool_tau_s = 0.20;
    return s;
}

LiquidEngineInputs full_throttle_sl()
{
    LiquidEngineInputs in;
    in.throttle_command = 1.0;
    in.ambient_pressure_Pa = 101325.0;
    return in;
}

}  // namespace

// ─────────────────────── Spec validation ─────────────────────────────

TEST(LiquidEngineSpec, RejectsZeroSeaLevelThrust)
{
    auto s = pressure_fed_spec();
    s.nominal_thrust_sl_N = 0.0;
    EXPECT_THROW(LiquidEngine{s}, std::invalid_argument);
}

TEST(LiquidEngineSpec, RejectsVacuumLessThanSeaLevel)
{
    auto s = pressure_fed_spec();
    s.nominal_thrust_vac_N = 500.0;     // < 1000
    EXPECT_THROW(LiquidEngine{s}, std::invalid_argument);
}

TEST(LiquidEngineSpec, RejectsIspSlGreaterThanVac)
{
    auto s = pressure_fed_spec();
    s.isp_sl_s = 300.0; s.isp_vac_s = 280.0;
    EXPECT_THROW(LiquidEngine{s}, std::invalid_argument);
}

TEST(LiquidEngineSpec, RejectsMinAboveMaxThrottle)
{
    auto s = pressure_fed_spec();
    s.min_throttle = 0.9; s.max_throttle = 0.5;
    EXPECT_THROW(LiquidEngine{s}, std::invalid_argument);
}

TEST(LiquidEngineSpec, RejectsNegativeRate)
{
    auto s = pressure_fed_spec();
    s.throttle_rate_per_s = -1.0;
    EXPECT_THROW(LiquidEngine{s}, std::invalid_argument);
}

TEST(LiquidEngineSpec, RejectsZeroThroatArea)
{
    auto s = pressure_fed_spec();
    s.throat_area_m2 = 0.0;
    EXPECT_THROW(LiquidEngine{s}, std::invalid_argument);
}

TEST(LiquidEngine, StepBeforeLoadingThrows)
{
    LiquidEngine e{pressure_fed_spec()};
    EXPECT_THROW(e.step(full_throttle_sl(), 0.01), std::runtime_error);
}

TEST(LiquidEngine, LoadPropellantRejectsZeroMass)
{
    LiquidEngine e{pressure_fed_spec()};
    EXPECT_THROW(e.load_propellant(0.0), std::invalid_argument);
}

TEST(LiquidEngine, StepRejectsZeroDt)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    EXPECT_THROW(e.step(full_throttle_sl(), 0.0), std::invalid_argument);
}

TEST(LiquidEngine, StepRejectsNonFiniteInputs)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    LiquidEngineInputs bad;
    bad.throttle_command = std::nan("");
    EXPECT_THROW(e.step(bad, 0.01), std::invalid_argument);
}

// ─────────────────────── Pure helpers ────────────────────────────────

TEST(LiquidEngineHelpers, IspInterpAtSeaLevel)
{
    EXPECT_NEAR(LiquidEngine::isp_at_ambient_pressure(250.0, 280.0, 101325.0),
                250.0, 1e-9);
}

TEST(LiquidEngineHelpers, IspInterpAtVacuum)
{
    EXPECT_NEAR(LiquidEngine::isp_at_ambient_pressure(250.0, 280.0, 0.0),
                280.0, 1e-9);
}

TEST(LiquidEngineHelpers, IspMidwayBetweenLevels)
{
    Scalar v = LiquidEngine::isp_at_ambient_pressure(250.0, 280.0,
                                                      101325.0 / 2.0);
    EXPECT_NEAR(v, 265.0, 1e-9);
}

TEST(LiquidEngineHelpers, ThrottleClampsAtZeroAndOne)
{
    EXPECT_DOUBLE_EQ(LiquidEngine::thrust_at_ambient(
        -1.0, 1000.0, 1100.0, 101325.0), 0.0);
    EXPECT_NEAR(LiquidEngine::thrust_at_ambient(
        2.0, 1000.0, 1100.0, 101325.0), 1000.0, 1e-9);
}

TEST(LiquidEngineHelpers, ThrustVacIsHigherThanSL)
{
    Scalar F_sl  = LiquidEngine::thrust_at_ambient(1.0, 1000.0, 1100.0,
                                                    101325.0);
    Scalar F_vac = LiquidEngine::thrust_at_ambient(1.0, 1000.0, 1100.0,
                                                    0.0);
    EXPECT_GT(F_vac, F_sl);
    EXPECT_NEAR(F_sl,  1000.0, 1e-9);
    EXPECT_NEAR(F_vac, 1100.0, 1e-9);
}

TEST(LiquidEngineHelpers, SlewLimitObeyed)
{
    EXPECT_DOUBLE_EQ(
        LiquidEngine::slew_throttle(0.0, 1.0, 5.0, 0.05), 0.25);
    EXPECT_DOUBLE_EQ(
        LiquidEngine::slew_throttle(0.5, 0.0, 5.0, 0.05), 0.25);
}

TEST(LiquidEngineHelpers, SlewReachesCommandWhenStepLargeEnough)
{
    // dt large enough → reach command this tick.
    EXPECT_DOUBLE_EQ(
        LiquidEngine::slew_throttle(0.0, 0.5, 10.0, 0.10), 0.5);
}

// ─────────────────────── Disarmed / armed gate ───────────────────────

TEST(LiquidEngine, DisarmedDoesNotProduceThrust)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    auto& s = e.step(full_throttle_sl(), 0.01);
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_FALSE(s.is_running);
}

TEST(LiquidEngine, ArmedAtFullThrottleProducesNominalThrustAtSL)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    e.arm();
    // Several steps to slew up to 1.0 (rate 5/s, dt 0.01 → 0.05 per tick).
    for (int i = 0; i < 30; ++i) e.step(full_throttle_sl(), 0.01);
    auto s = e.state();
    EXPECT_NEAR(s.throttle_actual, 1.0, 1e-9);
    EXPECT_NEAR(s.thrust_N, 1000.0, 1e-3);
    EXPECT_TRUE(s.is_running);
    EXPECT_GT(s.cumulative_impulse_Ns, 0.0);
}

TEST(LiquidEngine, DisarmDuringBurnZerosThrust)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    e.arm();
    for (int i = 0; i < 30; ++i) e.step(full_throttle_sl(), 0.01);
    e.disarm();
    auto& s = e.step(full_throttle_sl(), 0.01);
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_FALSE(s.is_running);
}

// ─────────────────────── Throttle envelope ───────────────────────────

TEST(LiquidEngine, BelowMinThrottleStopsCombustion)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    e.arm();
    // Spin up to full first.
    for (int i = 0; i < 30; ++i) e.step(full_throttle_sl(), 0.01);
    LiquidEngineInputs cmd;
    cmd.throttle_command = 0.20;                  // below min 0.40
    cmd.ambient_pressure_Pa = 101325.0;
    for (int i = 0; i < 30; ++i) e.step(cmd, 0.01);
    auto s = e.state();
    EXPECT_DOUBLE_EQ(s.thrust_N, 0.0);
    EXPECT_FALSE(s.is_running);
}

TEST(LiquidEngine, AtMinThrottleVerdictIsLowThrottle)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    e.arm();
    LiquidEngineInputs cmd;
    cmd.throttle_command = 0.40;
    cmd.ambient_pressure_Pa = 101325.0;
    for (int i = 0; i < 50; ++i) e.step(cmd, 0.01);
    EXPECT_EQ(e.verdict(), LiquidEngineVerdict::LowThrottle);
}

TEST(LiquidEngine, ThrottleSlewLimitIsRespected)
{
    auto spec = pressure_fed_spec();
    spec.throttle_rate_per_s = 1.0;               // slow slew
    LiquidEngine e{spec};
    e.load_propellant(10.0);
    e.arm();
    e.step(full_throttle_sl(), 0.10);             // command 1.0
    auto s = e.state();
    // After one 0.1 s tick at 1/s rate, actual ≤ 0.1.
    EXPECT_LE(s.throttle_actual, 0.10 + 1e-9);
}

// ─────────────────────── Altitude & Isp ──────────────────────────────

TEST(LiquidEngine, ThrustAndIspIncreaseWithAltitude)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    e.arm();

    LiquidEngineInputs sl = full_throttle_sl();
    LiquidEngineInputs vac;
    vac.throttle_command = 1.0;
    vac.ambient_pressure_Pa = 0.0;

    // Spin up at SL.
    for (int i = 0; i < 30; ++i) e.step(sl, 0.01);
    auto sl_state = e.state();
    Scalar F_sl = sl_state.thrust_N;
    Scalar mdot_sl = sl_state.mass_flow_kg_s;

    // Same throttle, vacuum.
    e.step(vac, 0.01);
    auto vac_state = e.state();
    Scalar F_vac = vac_state.thrust_N;
    Scalar mdot_vac = vac_state.mass_flow_kg_s;

    EXPECT_GT(F_vac, F_sl);
    // Higher Isp + higher F → mdot doesn't grow as fast: F/Isp ratio.
    // Sanity: F/(Isp·g0) is what we computed.
    Scalar isp_vac = LiquidEngine::isp_at_ambient_pressure(250.0, 280.0, 0.0);
    Scalar isp_sl  = LiquidEngine::isp_at_ambient_pressure(250.0, 280.0,
                                                             101325.0);
    EXPECT_NEAR(mdot_sl,  F_sl  / (isp_sl  * 9.80665), 1e-9);
    EXPECT_NEAR(mdot_vac, F_vac / (isp_vac * 9.80665), 1e-9);
}

// ─────────────────────── Pump-fed dynamics ───────────────────────────

TEST(LiquidEngine, PumpFedSpoolLagsBehindActual)
{
    LiquidEngine pf{pressure_fed_spec()};
    LiquidEngine pmp{pump_fed_spec()};
    pf.load_propellant(10.0);  pf.arm();
    pmp.load_propellant(10.0); pmp.arm();

    LiquidEngineInputs cmd = full_throttle_sl();
    pf.step(cmd, 0.05);
    pmp.step(cmd, 0.05);
    // Pressure-fed has no spool lag → pump_speed == throttle_actual.
    EXPECT_NEAR(pf.state().pump_speed_norm, pf.state().throttle_actual, 1e-9);
    // Pump-fed lags behind throttle_actual due to first-order spool.
    EXPECT_LT(pmp.state().pump_speed_norm, pmp.state().throttle_actual);
}

TEST(LiquidEngine, PumpFedReachesSteadyStateAfterEnoughSpool)
{
    LiquidEngine pmp{pump_fed_spec()};
    pmp.load_propellant(10.0); pmp.arm();
    for (int i = 0; i < 200; ++i) pmp.step(full_throttle_sl(), 0.01);
    EXPECT_NEAR(pmp.state().pump_speed_norm,
                pmp.state().throttle_actual, 1e-3);
}

// ─────────────────────── Depletion ───────────────────────────────────

TEST(LiquidEngine, EmptyTankCutsOff)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(0.5);                       // small charge
    e.arm();
    for (int i = 0; i < 1000; ++i) e.step(full_throttle_sl(), 0.05);
    EXPECT_DOUBLE_EQ(e.state().propellant_mass_kg, 0.0);
    EXPECT_FALSE(e.state().is_running);
    EXPECT_EQ(e.verdict(), LiquidEngineVerdict::Depleted);
}

TEST(LiquidEngine, CumulativeImpulseMonotonic)
{
    LiquidEngine e{pressure_fed_spec()};
    e.load_propellant(10.0);
    e.arm();
    Scalar last = 0.0;
    for (int i = 0; i < 50; ++i) {
        e.step(full_throttle_sl(), 0.01);
        EXPECT_GE(e.state().cumulative_impulse_Ns, last - 1e-12);
        last = e.state().cumulative_impulse_Ns;
    }
}

// ─────────────────────── Verdict labels ──────────────────────────────

TEST(LiquidEngineLabels, ModeLabelsNonEmpty)
{
    using jihad::dynamics::liquid_engine_mode_name;
    EXPECT_STRNE(liquid_engine_mode_name(LiquidEngineMode::PressureFed), "");
    EXPECT_STRNE(liquid_engine_mode_name(LiquidEngineMode::PumpFed), "");
}

TEST(LiquidEngineLabels, VerdictLabelsNonEmpty)
{
    using jihad::dynamics::liquid_engine_verdict_label;
    EXPECT_STRNE(liquid_engine_verdict_label(LiquidEngineVerdict::Idle), "");
    EXPECT_STRNE(liquid_engine_verdict_label(LiquidEngineVerdict::Nominal), "");
    EXPECT_STRNE(liquid_engine_verdict_label(LiquidEngineVerdict::LowThrottle), "");
    EXPECT_STRNE(liquid_engine_verdict_label(LiquidEngineVerdict::Depleted), "");
}
