// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for the TPS ablation model (R3.8.2 — `AblationModel`).
//
// Reference values are sanity-checked against Tauber NASA-TM-103178
// §4 worked examples (PICA at 5 MW/m² ⇒ ṁ ≈ 0.067 kg/m²/s; C-C at
// 5 MW/m² ⇒ ṁ ≈ 0.175 kg/m²/s).
//
// @req SR-AER-ABL-001
// @req SR-AER-ABL-002
// @req SR-AER-ABL-003
// @req SR-AER-ABL-004

#include <gtest/gtest.h>

#include "jihad/dynamics/ablation_model.hpp"

#include <cmath>

using jihad::dynamics::AblationError;
using jihad::dynamics::AblationGeometry;
using jihad::dynamics::AblationMaterial;
using jihad::dynamics::AblationMode;
using jihad::dynamics::AblationModel;
using jihad::dynamics::AblationState;
using jihad::dynamics::AblationStepInputs;
using jihad::Scalar;

namespace {

AblationMaterial carbon_carbon() {
    AblationMaterial m;
    m.heat_of_ablation_J_kg = 2.0e7;     // C-C heat of ablation
    m.density_kg_m3 = 1750.0;
    m.efficiency = 0.7;
    m.mode = AblationMode::Sublimation;
    return m;
}

AblationMaterial pica() {
    AblationMaterial m;
    m.heat_of_ablation_J_kg = 4.5e7;
    m.density_kg_m3 = 240.0;
    m.efficiency = 0.6;
    m.mode = AblationMode::Charring;
    m.t_pyrolysis_K = 870.0;
    return m;
}

AblationGeometry default_geom() {
    AblationGeometry g;
    g.x_nose_m = 0.50;
    g.exposed_area_m2 = 0.01;          // 100 cm²
    g.total_mass_initial_kg = 100.0;
    return g;
}

}  // namespace

// ---------------------------------------------------------------------------
// (1) Construction + validation.
// ---------------------------------------------------------------------------

TEST(AblationModel, ConstructsWithValidSpec) {
    AblationModel m(carbon_carbon(), default_geom());
    EXPECT_EQ(m.state().mass_loss_kg, 0.0);
    EXPECT_EQ(m.state().recession_m, 0.0);
    EXPECT_EQ(m.state().cg_shift_x_m, 0.0);
}

TEST(AblationModel, RejectsNegativeHeatOfAblation) {
    auto mat = carbon_carbon();
    mat.heat_of_ablation_J_kg = -1.0;
    EXPECT_THROW(AblationModel(mat, default_geom()), AblationError);
}

TEST(AblationModel, RejectsBadEfficiency) {
    auto mat = carbon_carbon();
    mat.efficiency = 0.0;
    EXPECT_THROW(AblationModel(mat, default_geom()), AblationError);
    mat.efficiency = 1.5;
    EXPECT_THROW(AblationModel(mat, default_geom()), AblationError);
}

TEST(AblationModel, RejectsZeroExposedArea) {
    auto geom = default_geom();
    geom.exposed_area_m2 = 0.0;
    EXPECT_THROW(AblationModel(carbon_carbon(), geom), AblationError);
}

TEST(AblationModel, RejectsZeroInitialMass) {
    auto geom = default_geom();
    geom.total_mass_initial_kg = 0.0;
    EXPECT_THROW(AblationModel(carbon_carbon(), geom), AblationError);
}

TEST(AblationModel, RejectsNonFiniteXNose) {
    auto geom = default_geom();
    geom.x_nose_m = std::numeric_limits<Scalar>::infinity();
    EXPECT_THROW(AblationModel(carbon_carbon(), geom), AblationError);
}

// ---------------------------------------------------------------------------
// (2) Mass-loss rate static helper.
// ---------------------------------------------------------------------------

// Tauber Table-2 sanity: C-C at 5 MW/m² ⇒ η q / Q = 0.7·5e6 / 2.0e7
// = 0.175 kg/(s·m²).
TEST(AblationModel, MassFluxMatchesTauberCC) {
    const Scalar mdot_per_area = AblationModel::mass_flux_kg_s_m2(
        carbon_carbon(), 5.0e6, 1500.0);
    EXPECT_NEAR(mdot_per_area, 0.175, 1e-9);
}

// PICA at 5 MW/m², T_w = 1500 K (above pyrolysis):
//   ṁ" = 0.6 · 5e6 / 4.5e7 = 0.0667 kg/(s·m²)
TEST(AblationModel, MassFluxMatchesTauberPICA) {
    const Scalar mdot = AblationModel::mass_flux_kg_s_m2(
        pica(), 5.0e6, 1500.0);
    EXPECT_NEAR(mdot, 5.0e6 * 0.6 / 4.5e7, 1e-9);
}

// PICA below pyrolysis ⇒ no ablation.
TEST(AblationModel, ChargingMaterialBelowPyrolysisGivesZero) {
    const Scalar mdot = AblationModel::mass_flux_kg_s_m2(
        pica(), 5.0e6, 500.0);   // wall < 870 K
    EXPECT_EQ(mdot, 0.0);
}

// Negative / zero flux ⇒ no ablation.
TEST(AblationModel, NoFluxNoAblation) {
    EXPECT_EQ(AblationModel::mass_flux_kg_s_m2(carbon_carbon(), 0.0, 1500.0),
              0.0);
    EXPECT_EQ(AblationModel::mass_flux_kg_s_m2(carbon_carbon(), -1e6, 1500.0),
              0.0);
}

// ---------------------------------------------------------------------------
// (3) Forward-Euler integration.
// ---------------------------------------------------------------------------

// One 1 s step at q=5 MW/m², C-C, A=0.01 m²:
//   ṁ = 0.7·5e6/2e7 · 0.01 = 1.75e-3 kg/s
//   Δm = 1.75e-3 · 1.0 = 1.75e-3 kg
//   Δs = 1.75e-3 / (1750 · 0.01) = 1e-4 m
//   ΔCG = -1.75e-3 · 0.5 / 100 = -8.75e-6 m
TEST(AblationModel, OneSecondStepReferenceCase) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;
    const auto& s = m.step(in, 1.0);

    EXPECT_NEAR(s.mass_loss_kg, 1.75e-3, 1e-12);
    EXPECT_NEAR(s.recession_m, 1.0e-4, 1e-12);
    EXPECT_NEAR(s.cg_shift_x_m, -8.75e-6, 1e-12);
    EXPECT_NEAR(s.last_mdot_kg_s, 1.75e-3, 1e-12);
    EXPECT_NEAR(s.simulation_time_s, 1.0, 1e-12);
}

// 10 steps of 0.1 s should equal 1 step of 1.0 s for *constant* flux.
TEST(AblationModel, IntegrationLinearAccumulation) {
    AblationModel a(carbon_carbon(), default_geom());
    AblationModel b(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;

    a.step(in, 1.0);
    for (int k = 0; k < 10; ++k) b.step(in, 0.1);

    EXPECT_NEAR(a.state().mass_loss_kg, b.state().mass_loss_kg, 1e-12);
    EXPECT_NEAR(a.state().recession_m, b.state().recession_m, 1e-12);
    EXPECT_NEAR(a.state().cg_shift_x_m, b.state().cg_shift_x_m, 1e-12);
}

// CG shift sign: nose ablating ⇒ Δx_CG < 0 (CG moves aft).
TEST(AblationModel, CgShiftIsNegativeWhenNoseAblates) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;
    m.step(in, 5.0);
    EXPECT_LT(m.state().cg_shift_x_m, 0.0);
}

// Zero flux for many steps ⇒ no ablation, no recession, no CG shift.
TEST(AblationModel, ZeroFluxStepsDoNothing) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;  // q = 0
    in.surface_temperature_K = 1500.0;
    for (int k = 0; k < 100; ++k) m.step(in, 0.01);
    EXPECT_EQ(m.state().mass_loss_kg, 0.0);
    EXPECT_EQ(m.state().recession_m, 0.0);
    EXPECT_EQ(m.state().cg_shift_x_m, 0.0);
    EXPECT_EQ(m.state().last_mdot_kg_s, 0.0);
}

// step() must reject dt <= 0.
TEST(AblationModel, RejectsNonPositiveDt) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;
    EXPECT_THROW(m.step(in, 0.0), AblationError);
    EXPECT_THROW(m.step(in, -0.1), AblationError);
}

// ---------------------------------------------------------------------------
// (4) Reset + accessors.
// ---------------------------------------------------------------------------

TEST(AblationModel, ResetReturnsZero) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;
    m.step(in, 1.0);
    EXPECT_GT(m.state().mass_loss_kg, 0.0);
    m.reset();
    EXPECT_EQ(m.state().mass_loss_kg, 0.0);
    EXPECT_EQ(m.state().recession_m, 0.0);
    EXPECT_EQ(m.state().cg_shift_x_m, 0.0);
    EXPECT_EQ(m.state().simulation_time_s, 0.0);
}

TEST(AblationModel, FractionRemainingMonotonic) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;
    const Scalar limit = 0.005;   // 5 mm TPS thickness
    Scalar prev = m.fraction_remaining(limit);
    EXPECT_NEAR(prev, 1.0, 1e-12);
    for (int k = 0; k < 30; ++k) {
        m.step(in, 1.0);
        const Scalar curr = m.fraction_remaining(limit);
        EXPECT_LE(curr, prev);
        prev = curr;
    }
    EXPECT_LT(prev, 1.0);
}

TEST(AblationModel, FractionRemainingClampsAtZero) {
    AblationModel m(carbon_carbon(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e7;   // 10× harder
    in.surface_temperature_K = 1500.0;
    for (int k = 0; k < 1000; ++k) m.step(in, 1.0);
    EXPECT_EQ(m.fraction_remaining(0.001), 0.0);
}

TEST(AblationModel, FractionRemainingRejectsBadLimit) {
    AblationModel m(carbon_carbon(), default_geom());
    EXPECT_THROW(m.fraction_remaining(0.0), AblationError);
    EXPECT_THROW(m.fraction_remaining(-1e-3), AblationError);
}

// ---------------------------------------------------------------------------
// (5) Charring vs sublimation switching.
// ---------------------------------------------------------------------------

// Charring material below threshold for a long time ⇒ no recession.
TEST(AblationModel, CharringMaterialBelowThresholdAccumulatesNothing) {
    AblationModel m(pica(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 1.0e7;     // high flux
    in.surface_temperature_K = 500.0;          // below 870 K pyrolysis
    for (int k = 0; k < 100; ++k) m.step(in, 0.1);
    EXPECT_EQ(m.state().mass_loss_kg, 0.0);
    EXPECT_EQ(m.state().recession_m, 0.0);
}

// Charring above threshold ⇒ ablation begins (mass loss > 0).
TEST(AblationModel, CharringMaterialAboveThresholdAblates) {
    AblationModel m(pica(), default_geom());
    AblationStepInputs in;
    in.stagnation_heat_flux_W_m2 = 5.0e6;
    in.surface_temperature_K = 1500.0;        // above pyrolysis
    m.step(in, 1.0);
    EXPECT_GT(m.state().mass_loss_kg, 0.0);
}
