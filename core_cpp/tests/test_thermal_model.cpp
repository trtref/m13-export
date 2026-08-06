// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_thermal_model.cpp — R3.6.1 unit tests.
// @req SR-ENV-001, SR-ENV-002, SR-ENV-003

#include "jihad/dynamics/thermal_model.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::dynamics::ThermalCheck;
using jihad::dynamics::ThermalComponentSpec;
using jihad::dynamics::ThermalConfig;
using jihad::dynamics::ThermalModel;
using jihad::dynamics::ThermalState;
using jihad::dynamics::ThermalVerdict;

namespace {

// Tiny helper: avionics-class component with sane defaults.
ThermalComponentSpec make_avionics(const std::string& name = "avionics")
{
    ThermalComponentSpec c;
    c.name = name;
    c.mass_kg = 0.5;
    c.specific_heat_J_kgK = 900.0;     // typical aluminum / electronics
    c.emissivity = 0.85;
    c.absorptivity_solar = 0.30;
    c.exposed_area_m2 = 0.02;          // 200 cm^2
    c.t_min_K = 233.15;                // -40 C
    c.t_max_K = 344.15;                // +71 C
    c.aero_heat_fraction = 0.05;       // mostly internal
    return c;
}

ThermalComponentSpec make_nose_tip(const std::string& name = "nose_tip")
{
    ThermalComponentSpec c;
    c.name = name;
    c.mass_kg = 0.10;                  // small mass, light
    c.specific_heat_J_kgK = 700.0;     // composite
    c.emissivity = 0.85;
    c.absorptivity_solar = 0.30;
    c.exposed_area_m2 = 0.01;
    c.t_min_K = 218.15;                // -55 C
    c.t_max_K = 523.15;                // +250 C (motor case-class material)
    c.aero_heat_fraction = 1.0;        // stagnation point
    return c;
}

}  // namespace

// ─────────────────────────── Sutton-Graves ───────────────────────────

TEST(ThermalModel, SuttonGravesAtApolloPeakHeatingMatchesReference)
{
    // Apollo CM peak heating ~60 km altitude on lunar return:
    //   V    ≈ 11 km/s
    //   rho  ≈ 3.0e-4 kg/m^3 (US-76 standard atmosphere @ 60 km)
    //   R_n  = 0.50 m (Apollo CM nose radius)
    // Sutton-Graves predicts:
    //   q = 1.7415e-4 * sqrt(3e-4/0.50) * 11000^3
    //     ≈ 5.68 MW/m^2
    // Anderson "Hypersonic and High Temperature Gas Dynamics" 2nd ed.,
    // §6.7 cites ~5–6 MW/m^2 for the same regime.
    const Scalar q = ThermalModel::sutton_graves_flux(3.0e-4, 11000.0, 0.50);
    EXPECT_NEAR(q, 5.68e6, 0.10e6);   // within ±2% of the analytical value
}

TEST(ThermalModel, SuttonGravesScalesWithSqrtRhoOverRn)
{
    const Scalar q1 = ThermalModel::sutton_graves_flux(1.0, 1000.0, 0.10);
    const Scalar q2 = ThermalModel::sutton_graves_flux(4.0, 1000.0, 0.10);
    // q ~ sqrt(rho), so 4x rho → 2x q.
    EXPECT_NEAR(q2 / q1, 2.0, 1e-9);

    const Scalar q3 = ThermalModel::sutton_graves_flux(1.0, 1000.0, 0.40);
    // q ~ 1/sqrt(R_n), so 4x R_n → q/2.
    EXPECT_NEAR(q1 / q3, 2.0, 1e-9);
}

TEST(ThermalModel, SuttonGravesScalesWithVCubed)
{
    const Scalar q1 = ThermalModel::sutton_graves_flux(1.0, 1000.0, 0.10);
    const Scalar q2 = ThermalModel::sutton_graves_flux(1.0, 2000.0, 0.10);
    // q ~ V^3, so 2x V → 8x q.
    EXPECT_NEAR(q2 / q1, 8.0, 1e-9);
}

TEST(ThermalModel, SuttonGravesNonNegativeInputsReturnsZero)
{
    EXPECT_EQ(ThermalModel::sutton_graves_flux(-1.0, 1000.0, 0.10), 0.0);
    EXPECT_EQ(ThermalModel::sutton_graves_flux(1.0, -1.0, 0.10), 0.0);
    EXPECT_EQ(ThermalModel::sutton_graves_flux(1.0, 1000.0, 0.0), 0.0);
    EXPECT_EQ(ThermalModel::sutton_graves_flux(1.0, 1000.0, -0.10), 0.0);
}

// ─────────────────────────── Construction ───────────────────────────

TEST(ThermalModel, RejectsEmptyComponentList)
{
    EXPECT_THROW(ThermalModel({}), std::invalid_argument);
}

TEST(ThermalModel, RejectsZeroMass)
{
    auto c = make_avionics();
    c.mass_kg = 0.0;
    EXPECT_THROW(ThermalModel({c}), std::invalid_argument);
}

TEST(ThermalModel, RejectsZeroSpecificHeat)
{
    auto c = make_avionics();
    c.specific_heat_J_kgK = 0.0;
    EXPECT_THROW(ThermalModel({c}), std::invalid_argument);
}

TEST(ThermalModel, RejectsInvertedTemperatureBounds)
{
    auto c = make_avionics();
    c.t_min_K = 400.0;
    c.t_max_K = 300.0;
    EXPECT_THROW(ThermalModel({c}), std::invalid_argument);
}

TEST(ThermalModel, RejectsNegativeNoseRadius)
{
    auto c = make_avionics();
    ThermalConfig cfg;
    cfg.nose_radius_m = -1.0;
    EXPECT_THROW(ThermalModel({c}, cfg), std::invalid_argument);
}

TEST(ThermalModel, ConductanceIndexOutOfRangeThrows)
{
    ThermalModel m({make_avionics(), make_nose_tip()});
    EXPECT_THROW(m.add_conductance(0, 5, 1.0), std::out_of_range);
}

TEST(ThermalModel, ConductanceSelfThrows)
{
    ThermalModel m({make_avionics(), make_nose_tip()});
    EXPECT_THROW(m.add_conductance(0, 0, 1.0), std::invalid_argument);
}

TEST(ThermalModel, ConductanceAfterStepThrows)
{
    ThermalModel m({make_avionics(), make_nose_tip()});
    m.initialize(Eigen::Vector2d(288.0, 288.0));
    ThermalModel::StepInputs in;
    in.airspeed_m_s = 0.0;
    in.density_kg_m3 = 0.0;
    m.step(in, 0.01);
    EXPECT_THROW(m.add_conductance(0, 1, 5.0), std::logic_error);
}

// ─────────────────────────── Stepping ────────────────────────────────

TEST(ThermalModel, StaticZeroFluxKeepsTemperatureNearStart)
{
    // No aero, no solar, sink at ambient — temp should drift slowly to sink.
    ThermalConfig cfg;
    cfg.solar_flux_W_m2 = 0.0;
    cfg.sink_temperature_K = 288.15;
    auto c = make_avionics();
    ThermalModel m({c}, cfg);
    Eigen::VectorXd T0(1);
    T0 << 290.0;
    m.initialize(T0);

    ThermalModel::StepInputs in;  // all zeros except sim picks from cfg
    for (int i = 0; i < 100; ++i) {
        m.step(in, 0.1);
    }
    // Should drift slightly toward 288.15 K via radiation.
    EXPECT_LT(m.state().component_temps_K(0), 290.0);
    EXPECT_GT(m.state().component_temps_K(0), 287.0);
}

TEST(ThermalModel, AeroHeatingHeatsStagnationPoint)
{
    auto nose = make_nose_tip();
    ThermalModel m({nose});
    Eigen::VectorXd T0(1);
    T0 << 288.15;
    m.initialize(T0);

    ThermalModel::StepInputs in;
    in.airspeed_m_s = 1500.0;          // hypersonic-ish
    in.density_kg_m3 = 0.5;            // ~5 km altitude
    in.solar_zenith_rad = 0.0;

    // 10 seconds of integration.
    for (int i = 0; i < 1000; ++i) {
        m.step(in, 0.01);
    }
    // Stagnation temperature must rise meaningfully.
    EXPECT_GT(m.state().component_temps_K(0), 290.0);
    EXPECT_GT(m.state().stagnation_flux_W_m2, 0.0);
}

TEST(ThermalModel, ConductanceCouplesNeighbouringComponents)
{
    // Two components, one starts hot, one cold; high conductance equalizes.
    auto a = make_avionics("a");
    auto b = make_avionics("b");
    ThermalModel m({a, b});
    m.add_conductance(0, 1, 100.0);   // strong coupling

    Eigen::VectorXd T0(2);
    T0 << 320.0, 280.0;
    m.initialize(T0);

    ThermalModel::StepInputs in;       // no aero, no solar
    for (int i = 0; i < 1000; ++i) {
        m.step(in, 0.1);
    }
    // Temperatures should converge toward each other.
    EXPECT_NEAR(m.state().component_temps_K(0), m.state().component_temps_K(1),
                5.0);
}

TEST(ThermalModel, SolarHeatingRaisesTemperature)
{
    ThermalConfig cfg;
    cfg.solar_flux_W_m2 = 1361.0;
    cfg.sink_temperature_K = 200.0;    // cold space-like sink
    auto c = make_avionics();
    c.absorptivity_solar = 0.80;       // dark surface
    c.exposed_area_m2 = 0.5;           // larger panel
    c.emissivity = 0.30;               // poor radiator
    ThermalModel m({c}, cfg);

    Eigen::VectorXd T0(1);
    T0 << 250.0;
    m.initialize(T0);

    ThermalModel::StepInputs in;
    in.solar_zenith_rad = 0.0;         // sun directly overhead
    for (int i = 0; i < 5000; ++i) {
        m.step(in, 0.1);
    }
    // Temperature must rise (selective surface absorbs > radiates).
    EXPECT_GT(m.state().component_temps_K(0), 280.0);
}

TEST(ThermalModel, NightSideZeroSolarGain)
{
    ThermalConfig cfg;
    cfg.solar_flux_W_m2 = 1361.0;
    cfg.sink_temperature_K = 250.0;
    auto c = make_avionics();
    ThermalModel m({c}, cfg);
    Eigen::VectorXd T0(1);
    T0 << 290.0;
    m.initialize(T0);

    ThermalModel::StepInputs in;
    in.solar_zenith_rad = 3.14;        // ~pi (sun behind earth)
    for (int i = 0; i < 1000; ++i) {
        m.step(in, 0.1);
    }
    // No solar gain → must drift toward sink (cooler than start).
    EXPECT_LT(m.state().component_temps_K(0), 290.0);
}

// ─────────────────────────── Envelope check ──────────────────────────

TEST(ThermalModel, EnvelopeNominalWhenInsideSpec)
{
    auto c = make_avionics();
    ThermalModel m({c});
    Eigen::VectorXd T0(1);
    T0 << 288.15;
    m.initialize(T0);
    auto chk = m.check_envelope();
    EXPECT_FALSE(chk.envelope_violated);
    EXPECT_EQ(chk.per_component[0], ThermalVerdict::Nominal);
    EXPECT_TRUE(chk.violated_components.empty());
}

TEST(ThermalModel, EnvelopeWarningNearLimit)
{
    auto c = make_avionics();
    // 5% of width below upper limit:
    // width = 344.15 - 233.15 = 111; 5% = 5.55; 344.15 - 5.55 = 338.6
    Scalar near_max = c.t_max_K - 0.025 * (c.t_max_K - c.t_min_K);
    ThermalModel m({c});
    Eigen::VectorXd T0(1);
    T0 << near_max;
    m.initialize(T0);
    auto chk = m.check_envelope();
    EXPECT_FALSE(chk.envelope_violated);
    EXPECT_EQ(chk.per_component[0], ThermalVerdict::Warning);
}

TEST(ThermalModel, EnvelopeExceededAboveLimit)
{
    auto c = make_avionics();
    ThermalModel m({c});
    Eigen::VectorXd T0(1);
    T0 << c.t_max_K + 5.0;
    m.initialize(T0);
    auto chk = m.check_envelope();
    EXPECT_TRUE(chk.envelope_violated);
    EXPECT_EQ(chk.per_component[0], ThermalVerdict::Exceeded);
    EXPECT_GT(chk.worst_margin, 1.0);
    EXPECT_EQ(chk.violated_components.size(), 1u);
}

TEST(ThermalModel, EnvelopeCatastrophicFarBelowLimit)
{
    auto c = make_avionics();
    ThermalModel m({c});
    Eigen::VectorXd T0(1);
    T0 << 100.0;                       // way below T_min
    m.initialize(T0);
    auto chk = m.check_envelope();
    EXPECT_TRUE(chk.envelope_violated);
    EXPECT_EQ(chk.per_component[0], ThermalVerdict::Catastrophic);
}

// ─────────────────────────── Stiffness ───────────────────────────────

TEST(ThermalModel, StiffnessRatioInfWhenUncoupled)
{
    ThermalModel m({make_avionics()});
    EXPECT_TRUE(std::isinf(m.stiffness_ratio(0.01)));
}

TEST(ThermalModel, StiffnessRatioFiniteWhenCoupled)
{
    ThermalModel m({make_avionics(), make_avionics("b")});
    m.add_conductance(0, 1, 50.0);
    Scalar r = m.stiffness_ratio(0.01);
    EXPECT_TRUE(std::isfinite(r));
    EXPECT_GT(r, 0.0);
}

// ─────────────────────────── Initialization guards ───────────────────

TEST(ThermalModel, InitializeWrongSizeThrows)
{
    ThermalModel m({make_avionics(), make_nose_tip()});
    Eigen::VectorXd T(3);
    T << 280.0, 290.0, 300.0;
    EXPECT_THROW(m.initialize(T), std::invalid_argument);
}

TEST(ThermalModel, InitializeNonPositiveTemperatureThrows)
{
    ThermalModel m({make_avionics()});
    Eigen::VectorXd T(1);
    T << -10.0;
    EXPECT_THROW(m.initialize(T), std::invalid_argument);
}

TEST(ThermalModel, NegativeDtThrows)
{
    ThermalModel m({make_avionics()});
    m.initialize(Eigen::VectorXd::Constant(1, 288.0));
    ThermalModel::StepInputs in;
    EXPECT_THROW(m.step(in, -0.1), std::invalid_argument);
}

TEST(ThermalModel, ZeroDtIsNoOp)
{
    ThermalModel m({make_avionics()});
    Eigen::VectorXd T0(1);
    T0 << 290.0;
    m.initialize(T0);
    ThermalModel::StepInputs in;
    in.airspeed_m_s = 1000.0;
    in.density_kg_m3 = 1.0;
    auto& s = m.step(in, 0.0);
    EXPECT_DOUBLE_EQ(s.component_temps_K(0), 290.0);
}
