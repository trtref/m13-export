// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_cold_gas_rcs.cpp — R3.6.5 unit tests.
// @req SR-RCS-001..004

#include "jihad/dynamics/cold_gas_rcs.hpp"

#include <gtest/gtest.h>

using jihad::Scalar;
using jihad::dynamics::ColdGasRcsModel;
using jihad::dynamics::RcsConfig;
using jihad::dynamics::RcsThrusterSpec;
using jihad::dynamics::RcsVerdict;

namespace {

RcsThrusterSpec yaw_plus()
{
    RcsThrusterSpec t;
    t.name = "yaw+";
    t.direction_body << 0.0, 1.0, 0.0;            // body +Y
    t.position_body  << 1.0, 0.0, 0.0;            // 1 m forward of CG
    t.nominal_thrust_N   = 5.0;
    t.specific_impulse_s = 70.0;
    t.min_pulse_width_s  = 0.020;
    t.impulse_bit_Ns     = 0.05;
    return t;
}

RcsThrusterSpec yaw_minus()
{
    RcsThrusterSpec t = yaw_plus();
    t.name = "yaw-";
    t.direction_body << 0.0, -1.0, 0.0;
    return t;
}

RcsConfig default_cfg()
{
    RcsConfig c;
    c.tank_volume_m3        = 0.003;
    c.regulator_pressure_Pa = 2.0e6;
    c.shutoff_pressure_Pa   = 0.5e6;
    c.gamma_adiabatic       = 1.0;
    return c;
}

}  // namespace

// ─────────────────────── Construction guards ────────────────────────

TEST(ColdGasRcs, RejectsEmptyThrusterList)
{
    EXPECT_THROW(ColdGasRcsModel({}, default_cfg()), std::invalid_argument);
}

TEST(ColdGasRcs, RejectsZeroTankVolume)
{
    auto cfg = default_cfg();
    cfg.tank_volume_m3 = 0.0;
    EXPECT_THROW(ColdGasRcsModel({yaw_plus()}, cfg), std::invalid_argument);
}

TEST(ColdGasRcs, RejectsShutoffAboveRegulator)
{
    auto cfg = default_cfg();
    cfg.shutoff_pressure_Pa = cfg.regulator_pressure_Pa + 1.0;
    EXPECT_THROW(ColdGasRcsModel({yaw_plus()}, cfg), std::invalid_argument);
}

TEST(ColdGasRcs, RejectsZeroThrust)
{
    auto t = yaw_plus(); t.nominal_thrust_N = 0.0;
    EXPECT_THROW(ColdGasRcsModel({t}, default_cfg()), std::invalid_argument);
}

TEST(ColdGasRcs, RejectsZeroIsp)
{
    auto t = yaw_plus(); t.specific_impulse_s = 0.0;
    EXPECT_THROW(ColdGasRcsModel({t}, default_cfg()), std::invalid_argument);
}

TEST(ColdGasRcs, RejectsZeroDirectionVector)
{
    auto t = yaw_plus();
    t.direction_body.setZero();
    EXPECT_THROW(ColdGasRcsModel({t}, default_cfg()), std::invalid_argument);
}

TEST(ColdGasRcs, StepBeforeInitializeThrows)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    EXPECT_THROW(m.step({true}, 0.05), std::runtime_error);
}

TEST(ColdGasRcs, InitializeRejectsZeroMass)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    EXPECT_THROW(m.initialize(0.0), std::invalid_argument);
}

// ─────────────────────── Pure helpers ────────────────────────────────

TEST(ColdGasRcsHelpers, ThrustScalesWithPressure)
{
    EXPECT_DOUBLE_EQ(
        ColdGasRcsModel::thrust_at_pressure(5.0, 2.0e6, 2.0e6), 5.0);
    EXPECT_DOUBLE_EQ(
        ColdGasRcsModel::thrust_at_pressure(5.0, 1.0e6, 2.0e6), 2.5);
    EXPECT_DOUBLE_EQ(
        ColdGasRcsModel::thrust_at_pressure(5.0, 0.0, 2.0e6), 0.0);
}

TEST(ColdGasRcsHelpers, MassFlowFromIsp)
{
    // F=5 N, Isp=70 s → m_dot = 5/(70*9.80665) ≈ 7.281e-3 kg/s
    Scalar mdot = ColdGasRcsModel::mass_flow_from_thrust(5.0, 70.0);
    EXPECT_NEAR(mdot, 5.0 / (70.0 * 9.80665), 1e-12);

    EXPECT_DOUBLE_EQ(
        ColdGasRcsModel::mass_flow_from_thrust(0.0, 70.0), 0.0);
    EXPECT_DOUBLE_EQ(
        ColdGasRcsModel::mass_flow_from_thrust(5.0, 0.0), 0.0);
}

TEST(ColdGasRcsHelpers, BlowdownIsothermal)
{
    // γ=1: P_new/P_old = m_new/m_old.
    Scalar p = ColdGasRcsModel::pressure_after_blowdown(2.0e6, 1.0, 0.5, 1.0);
    EXPECT_NEAR(p, 1.0e6, 1e-6);
}

TEST(ColdGasRcsHelpers, BlowdownAdiabatic)
{
    // γ=1.4: P_new/P_old = (m_new/m_old)^1.4
    Scalar p = ColdGasRcsModel::pressure_after_blowdown(2.0e6, 1.0, 0.5, 1.4);
    Scalar expected = 2.0e6 * std::pow(0.5, 1.4);
    EXPECT_NEAR(p, expected, expected * 1e-9);
    // Adiabatic drops faster than isothermal.
    EXPECT_LT(p, 1.0e6);
}

TEST(ColdGasRcsHelpers, BlowdownNoLossPreservesPressure)
{
    Scalar p = ColdGasRcsModel::pressure_after_blowdown(2.0e6, 1.0, 1.0, 1.0);
    EXPECT_DOUBLE_EQ(p, 2.0e6);
}

// ─────────────────────── Step behaviour ──────────────────────────────

TEST(ColdGasRcs, IdleStepNoForce)
{
    ColdGasRcsModel m({yaw_plus(), yaw_minus()}, default_cfg());
    m.initialize(0.5);
    auto& s = m.step({false, false}, 0.05);
    EXPECT_DOUBLE_EQ(s.last_thrust_total_N, 0.0);
    EXPECT_DOUBLE_EQ(s.last_mass_flow_kg_s, 0.0);
    EXPECT_DOUBLE_EQ(s.last_force_body_N.norm(), 0.0);
    EXPECT_DOUBLE_EQ(s.propellant_mass_kg, 0.5);
}

TEST(ColdGasRcs, SingleThrusterFiresInDirection)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.5);
    auto& s = m.step({true}, 0.05);
    // F = 5 N along +Y at full pressure.
    EXPECT_NEAR(s.last_force_body_N[0], 0.0, 1e-12);
    EXPECT_NEAR(s.last_force_body_N[1], 5.0, 1e-9);
    EXPECT_NEAR(s.last_force_body_N[2], 0.0, 1e-12);
    // Moment = arm × F = (1,0,0) × (0,5,0) = (0,0,5)
    EXPECT_NEAR(s.last_moment_body_Nm[2], 5.0, 1e-9);
    EXPECT_GT(s.last_mass_flow_kg_s, 0.0);
    EXPECT_GT(s.cumulative_impulse_Ns, 0.0);
    EXPECT_EQ(s.firing_counts[0], 1u);
}

TEST(ColdGasRcs, OpposingThrustersCancelLinearForce)
{
    ColdGasRcsModel m({yaw_plus(), yaw_minus()}, default_cfg());
    m.initialize(0.5);
    auto& s = m.step({true, true}, 0.05);
    // Linear force should cancel; moment doubled (couples).
    EXPECT_NEAR(s.last_force_body_N.norm(), 0.0, 1e-9);
    // Both arms = (1,0,0); F_+ × → (0,0,5), F_- × → (0,0,-5) → sum 0
    EXPECT_NEAR(s.last_moment_body_Nm.norm(), 0.0, 1e-9);
}

TEST(ColdGasRcs, MinPulseWidthSuppressesShortFires)
{
    auto t = yaw_plus(); t.min_pulse_width_s = 0.030;
    ColdGasRcsModel m({t}, default_cfg());
    m.initialize(0.5);
    auto& s = m.step({true}, 0.020);              // dt < min_pulse_width
    EXPECT_FALSE(s.last_active[0]);
    EXPECT_DOUBLE_EQ(s.last_thrust_total_N, 0.0);
}

TEST(ColdGasRcs, TankDepletesPressureAndMass)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.05);                            // small charge
    Scalar p_init = m.state().tank_pressure_Pa;
    Scalar m_init = m.state().propellant_mass_kg;
    for (int i = 0; i < 50; ++i) {
        m.step({true}, 0.05);
    }
    EXPECT_LT(m.state().propellant_mass_kg, m_init);
    EXPECT_LT(m.state().tank_pressure_Pa, p_init);
    EXPECT_GE(m.state().firing_counts[0], 50u);
}

TEST(ColdGasRcs, ThrustScalesAsTankBlowsDown)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.05);
    auto& s0 = m.step({true}, 0.05);
    Scalar F0 = s0.last_thrust_total_N;
    for (int i = 0; i < 30; ++i) m.step({true}, 0.05);
    auto& sN = m.step({true}, 0.05);
    EXPECT_LT(sN.last_thrust_total_N, F0);
}

TEST(ColdGasRcs, EmptyTankProducesNoForce)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.001);                           // 1 g — depletes fast
    for (int i = 0; i < 1000; ++i) {
        m.step({true}, 0.05);
    }
    auto& s = m.step({true}, 0.05);
    EXPECT_DOUBLE_EQ(s.last_thrust_total_N, 0.0);
}

// ─────────────────────── Verdicts ────────────────────────────────────

TEST(ColdGasRcs, NominalAtFullPressure)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.5);
    EXPECT_EQ(m.pressure_verdict(), RcsVerdict::Nominal);
}

TEST(ColdGasRcs, WarningBelowEightyPercent)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.5);
    // Run until pressure drops below 0.8 of regulator (= 1.6 MPa).
    for (int i = 0; i < 200 && m.pressure_verdict() == RcsVerdict::Nominal;
         ++i) {
        m.step({true}, 0.10);
    }
    EXPECT_NE(m.pressure_verdict(), RcsVerdict::Nominal);
}

TEST(ColdGasRcs, DepletedBelowShutoff)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.05);
    for (int i = 0; i < 5000; ++i) m.step({true}, 0.05);
    EXPECT_EQ(m.pressure_verdict(), RcsVerdict::Depleted);
}

TEST(ColdGasRcs, VerdictLabelsNonEmpty)
{
    using jihad::dynamics::rcs_verdict_label;
    EXPECT_STRNE(rcs_verdict_label(RcsVerdict::Nominal),  "");
    EXPECT_STRNE(rcs_verdict_label(RcsVerdict::Warning),  "");
    EXPECT_STRNE(rcs_verdict_label(RcsVerdict::Depleted), "");
}

// ─────────────────────── Validation in step ──────────────────────────

TEST(ColdGasRcs, StepRejectsZeroDt)
{
    ColdGasRcsModel m({yaw_plus()}, default_cfg());
    m.initialize(0.5);
    EXPECT_THROW(m.step({true}, 0.0), std::invalid_argument);
}

TEST(ColdGasRcs, StepRejectsCommandSizeMismatch)
{
    ColdGasRcsModel m({yaw_plus(), yaw_minus()}, default_cfg());
    m.initialize(0.5);
    EXPECT_THROW(m.step({true}, 0.05), std::invalid_argument);
}
