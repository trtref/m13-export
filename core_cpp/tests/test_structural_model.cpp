// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_structural_model.cpp — R3.6.2 unit tests.
// @req SR-PER-002, SR-STR-001, SR-STR-002, SR-STR-003

#include "jihad/dynamics/structural_model.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::Scalar;
using jihad::dynamics::StructuralAxis;
using jihad::dynamics::StructuralCheck;
using jihad::dynamics::StructuralLoads;
using jihad::dynamics::StructuralModel;
using jihad::dynamics::StructuralSpec;
using jihad::dynamics::StructuralVerdict;

namespace {

StructuralSpec default_spec()
{
    StructuralSpec s;
    s.airframe_material = "aluminum_6061_t6";
    s.material_strength_source = "qualified_test_fixture";
    s.material_strengths_qualified = true;
    s.q_alpha_limit_pa_rad = 5.0e5;
    s.axial_g_limit = 25.0;
    s.lateral_g_limit = 18.0;
    s.bending_moment_limit_Nm = 0.0;       // disabled by default
    s.ultimate_stress_pa = 310.0e6;
    s.yield_stress_pa = 276.0e6;
    s.wall_thickness_m = 0.0025;
    s.tube_outer_radius_m = 0.075;
    s.safety_factor_ultimate = 1.5;
    s.safety_factor_yield = 1.25;
    return s;
}

}  // namespace

// ─────────────────────────── Construction guards ─────────────────────

TEST(StructuralModel, ZeroQAlphaLimitExplicitlyDisablesAxis)
{
    auto s = default_spec();
    s.q_alpha_limit_pa_rad = 0.0;
    StructuralModel m{s};
    StructuralLoads l;
    l.dynamic_pressure_pa = 1.0e9;
    l.angle_of_attack_rad = 1.0;
    EXPECT_EQ(m.check_envelope(l).q_alpha_verdict,
              StructuralVerdict::Disabled);
}

TEST(StructuralModel, ZeroAxialGLimitExplicitlyDisablesAxis)
{
    auto s = default_spec();
    s.axial_g_limit = 0.0;
    StructuralModel m{s};
    StructuralLoads l;
    l.axial_g = 1.0e6;
    EXPECT_EQ(m.check_envelope(l).axial_g_verdict,
              StructuralVerdict::Disabled);
}

TEST(StructuralModel, DefaultsContainNoHiddenMaterialOrEnvelopeLimits)
{
    StructuralSpec s;
    EXPECT_EQ(s.airframe_material, "unspecified");
    EXPECT_FALSE(s.material_strengths_qualified);
    EXPECT_DOUBLE_EQ(s.yield_stress_pa, 0.0);
    EXPECT_DOUBLE_EQ(s.ultimate_stress_pa, 0.0);
    EXPECT_DOUBLE_EQ(s.q_alpha_limit_pa_rad, 0.0);
    EXPECT_DOUBLE_EQ(s.axial_g_limit, 0.0);
    EXPECT_DOUBLE_EQ(s.lateral_g_limit, 0.0);
}

TEST(StructuralModel, RejectsStrengthNumbersWithoutQualificationSource)
{
    StructuralSpec s;
    s.ultimate_stress_pa = 310.0e6;
    s.yield_stress_pa = 276.0e6;
    EXPECT_THROW(StructuralModel{s}, std::invalid_argument);
}

TEST(StructuralModel, RejectsQualifiedStrengthWithoutExplicitSource)
{
    StructuralSpec s;
    s.airframe_material = "aluminum_6061_t6";
    s.material_strengths_qualified = true;
    s.ultimate_stress_pa = 310.0e6;
    s.yield_stress_pa = 276.0e6;
    EXPECT_THROW(StructuralModel{s}, std::invalid_argument);
}

TEST(StructuralModel, RejectsNegativeBendingMomentLimit)
{
    auto s = default_spec();
    s.bending_moment_limit_Nm = -1.0;
    EXPECT_THROW(StructuralModel{s}, std::invalid_argument);
}

TEST(StructuralModel, RejectsWallThicker_ThanRadius)
{
    auto s = default_spec();
    s.wall_thickness_m = 0.10;
    s.tube_outer_radius_m = 0.05;
    EXPECT_THROW(StructuralModel{s}, std::invalid_argument);
}

// ─────────────────────────── Section properties ──────────────────────

TEST(StructuralModel, SectionAreaThinWallApproximation)
{
    // Thin-wall: A ≈ 2*pi*R*t.
    const Scalar R = 0.075;
    const Scalar t = 0.0025;
    const Scalar A = StructuralModel::tube_section_area_m2(R, t);
    const Scalar A_thin = 2.0 * 3.14159265358979 * R * t;
    EXPECT_NEAR(A, A_thin, 0.05 * A_thin);  // within 5% (thin-wall is approx)
}

TEST(StructuralModel, SectionInertiaThinWallApproximation)
{
    // Thin-wall: I ≈ pi*R^3*t.
    const Scalar R = 0.075;
    const Scalar t = 0.0025;
    const Scalar I = StructuralModel::tube_section_inertia_m4(R, t);
    const Scalar I_thin = 3.14159265358979 * R * R * R * t;
    EXPECT_NEAR(I, I_thin, 0.10 * I_thin);  // within 10%
}

TEST(StructuralModel, SolidRodInertiaIsPiR4Over4)
{
    // Treat as solid: wall = outer radius.
    const Scalar R = 0.05;
    const Scalar I = StructuralModel::tube_section_inertia_m4(R, R);
    const Scalar I_solid = 3.14159265358979 / 4.0 * R * R * R * R;
    EXPECT_NEAR(I, I_solid, 1e-12);
}

TEST(StructuralModel, CircularAnnulusPolarInertiaIsTwicePlanarInertia)
{
    const Scalar R = 0.05;
    const Scalar t = 0.01;
    const Scalar I = StructuralModel::tube_section_inertia_m4(R, t);
    const Scalar J = StructuralModel::tube_polar_inertia_m4(R, t);
    EXPECT_NEAR(J, 2.0 * I, 1e-15);
}

TEST(StructuralModel, ZeroOrInvalidGeometryReturnsZero)
{
    EXPECT_EQ(StructuralModel::tube_section_area_m2(0.0, 0.0025), 0.0);
    EXPECT_EQ(StructuralModel::tube_section_area_m2(0.05, 0.0), 0.0);
    EXPECT_EQ(StructuralModel::tube_section_area_m2(0.05, 0.10), 0.0);
    EXPECT_EQ(StructuralModel::tube_section_inertia_m4(-0.1, 0.005), 0.0);
}

// ─────────────────────────── Q-alpha axis ────────────────────────────

TEST(StructuralModel, QAlphaNominalUnderLimit)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.dynamic_pressure_pa = 50000.0;       // 50 kPa
    l.angle_of_attack_rad = 0.05;          // ~2.9 deg
    // q*alpha = 2500 Pa·rad << 5e5 → margin >> 1.
    auto chk = m.check_envelope(l);
    EXPECT_FALSE(chk.envelope_violated);
    EXPECT_EQ(chk.q_alpha_verdict, StructuralVerdict::Nominal);
    EXPECT_GT(chk.q_alpha_margin, 1.5);
}

TEST(StructuralModel, QAlphaWarningCloseToLimit)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    // q*alpha = 4.5e5 → margin = 5e5 / 4.5e5 ≈ 1.11 → Warning.
    l.dynamic_pressure_pa = 4.5e5;
    l.angle_of_attack_rad = 1.0;
    auto chk = m.check_envelope(l);
    EXPECT_FALSE(chk.envelope_violated);
    EXPECT_EQ(chk.q_alpha_verdict, StructuralVerdict::Warning);
}

TEST(StructuralModel, QAlphaExceeded)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.dynamic_pressure_pa = 1.0e6;         // 1 MPa
    l.angle_of_attack_rad = 1.0;           // q*alpha = 1e6 → margin = 0.5
    auto chk = m.check_envelope(l);
    EXPECT_TRUE(chk.envelope_violated);
    // 0.5 < 0.7 → Catastrophic, not Exceeded.
    EXPECT_EQ(chk.q_alpha_verdict, StructuralVerdict::Catastrophic);
    EXPECT_EQ(chk.violated_axes.size(), 1u);
    EXPECT_EQ(chk.violated_axes[0], StructuralAxis::QAlpha);
}

TEST(StructuralModel, QAlphaSignAgnostic)
{
    StructuralModel m{default_spec()};
    StructuralLoads l_pos, l_neg;
    l_pos.dynamic_pressure_pa = 1.0e5;
    l_pos.angle_of_attack_rad = 0.5;
    l_neg = l_pos;
    l_neg.angle_of_attack_rad = -0.5;
    auto chk_pos = m.check_envelope(l_pos);
    auto chk_neg = m.check_envelope(l_neg);
    EXPECT_DOUBLE_EQ(chk_pos.q_alpha_margin, chk_neg.q_alpha_margin);
}

// ─────────────────────────── Axial / lateral G ───────────────────────

TEST(StructuralModel, AxialGUnderLimit)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.axial_g = 10.0;                      // limit 25 → margin 2.5
    auto chk = m.check_envelope(l);
    EXPECT_FALSE(chk.envelope_violated);
    EXPECT_EQ(chk.axial_g_verdict, StructuralVerdict::Nominal);
}

TEST(StructuralModel, AxialGNegativeAlsoChecked)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.axial_g = -30.0;                     // |·| = 30 > 25 → exceeded
    auto chk = m.check_envelope(l);
    EXPECT_TRUE(chk.envelope_violated);
    EXPECT_NE(chk.axial_g_verdict, StructuralVerdict::Nominal);
}

TEST(StructuralModel, LateralGExceededReportsAxis)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.lateral_g = 20.0;                    // limit 18 → margin 0.9 → Exceeded
    auto chk = m.check_envelope(l);
    EXPECT_TRUE(chk.envelope_violated);
    EXPECT_EQ(chk.lateral_g_verdict, StructuralVerdict::Exceeded);
    bool found = false;
    for (auto a : chk.violated_axes) {
        if (a == StructuralAxis::LateralG) found = true;
    }
    EXPECT_TRUE(found);
}

// ─────────────────────────── Bending moment ──────────────────────────

TEST(StructuralModel, BendingMomentDisabledByDefault)
{
    // Disable the stress axis too (zero geometry) so we isolate the
    // bending-moment axis behaviour from the (independent) stress axis.
    auto s = default_spec();
    s.tube_outer_radius_m = 0.0;
    s.wall_thickness_m = 0.0;
    StructuralModel m{s};
    StructuralLoads l;
    l.bending_moment_Nm = 1e9;             // huge — but axis is disabled
    auto chk = m.check_envelope(l);
    EXPECT_EQ(chk.bending_moment_verdict, StructuralVerdict::Disabled);
    EXPECT_EQ(chk.stress_verdict, StructuralVerdict::Disabled);
    EXPECT_FALSE(chk.envelope_violated);
}

TEST(StructuralModel, BendingMomentEnabledFlagsBreach)
{
    auto s = default_spec();
    s.bending_moment_limit_Nm = 1000.0;
    StructuralModel m{s};
    StructuralLoads l;
    l.bending_moment_Nm = 1500.0;          // > limit
    l.section_resultants_qualified = true;
    auto chk = m.check_envelope(l);
    EXPECT_TRUE(chk.envelope_violated);
    EXPECT_NE(chk.bending_moment_verdict, StructuralVerdict::Nominal);
}

// ─────────────────────────── Stress ──────────────────────────────────

TEST(StructuralModel, StressDisabledWhenGeometryAbsent)
{
    auto s = default_spec();
    s.tube_outer_radius_m = 0.0;
    s.wall_thickness_m = 0.0;
    StructuralModel m{s};
    StructuralLoads l;
    l.bending_moment_Nm = 100.0;
    auto chk = m.check_envelope(l);
    EXPECT_EQ(chk.stress_verdict, StructuralVerdict::Disabled);
}

TEST(StructuralModel, StressMarginShrinksWithBendingMoment)
{
    StructuralModel m{default_spec()};
    StructuralLoads small, large;
    small.section_resultants_qualified = true;
    large.section_resultants_qualified = true;
    small.bending_moment_Nm = 1000.0;
    large.bending_moment_Nm = 50000.0;
    auto small_chk = m.check_envelope(small);
    auto large_chk = m.check_envelope(large);
    EXPECT_GT(small_chk.stress_margin, large_chk.stress_margin);
}

TEST(StructuralModel, RigidBodyProxyProducesRawStressButNoSafetyMargin)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.axial_force_N = 10000.0;
    l.bending_moment_Nm = 5000.0;
    l.torsional_moment_Nm = 200.0;
    l.section_resultants_qualified = false;
    const auto chk = m.check_envelope(l);
    EXPECT_GT(chk.axial_stress_pa, 0.0);
    EXPECT_GT(chk.bending_stress_pa, 0.0);
    EXPECT_GT(chk.torsional_shear_pa, 0.0);
    EXPECT_GT(chk.von_mises_stress_pa, chk.bending_stress_pa);
    EXPECT_FALSE(chk.stress_margin_available);
    EXPECT_EQ(chk.stress_verdict, StructuralVerdict::Disabled);
    EXPECT_FALSE(chk.envelope_violated);
}

TEST(StructuralModel, QualifiedSectionLoadsCombineAxialBendingAndTorsion)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.axial_force_N = 12000.0;
    l.bending_moment_Nm = 2500.0;
    l.torsional_moment_Nm = 300.0;
    l.section_resultants_qualified = true;
    const auto chk = m.check_envelope(l);

    const Scalar A = StructuralModel::tube_section_area_m2(0.075, 0.0025);
    const Scalar I = StructuralModel::tube_section_inertia_m4(0.075, 0.0025);
    const Scalar J = 2.0 * I;
    const Scalar sigma_n = std::abs(l.axial_force_N) / A
                         + std::abs(l.bending_moment_Nm) * 0.075 / I;
    const Scalar tau = std::abs(l.torsional_moment_Nm) * 0.075 / J;
    const Scalar expected_vm = std::sqrt(sigma_n * sigma_n + 3.0 * tau * tau);
    EXPECT_NEAR(chk.von_mises_stress_pa, expected_vm,
                1e-12 * expected_vm);
    EXPECT_TRUE(chk.stress_margin_available);
}

TEST(StructuralModel, AxialStressFormulaIsForceOverArea)
{
    const Scalar mass = 100.0;
    const Scalar a_m_s2 = 25.0 * 9.80665;  // 25 g
    const Scalar A = 0.001;
    Scalar sigma = StructuralModel::axial_stress_pa(mass, a_m_s2, A);
    EXPECT_NEAR(sigma, mass * a_m_s2 / A, 1e-9);
}

TEST(StructuralModel, BendingStressFormulaIsMrOverI)
{
    const Scalar M = 500.0;
    const Scalar R = 0.05;
    const Scalar I = StructuralModel::tube_section_inertia_m4(R, 0.005);
    Scalar sigma = StructuralModel::bending_stress_pa(M, R, I);
    EXPECT_NEAR(sigma, M * R / I, 1e-9);
}

TEST(StructuralModel, NasaCircularTubeBenchmarkPinsClosedFormValues)
{
    // Independent numeric pin of the hollow-circular section equations used
    // in NASA CR-112002, p.84 (I = pi/4*(R^4-r^4), sigma = M*R/I).
    // https://ntrs.nasa.gov/api/citations/19720005397/downloads/19720005397.pdf
    const Scalar R = 0.05;
    const Scalar t = 0.01;  // inner radius = 0.04 m
    const Scalar A = StructuralModel::tube_section_area_m2(R, t);
    const Scalar I = StructuralModel::tube_section_inertia_m4(R, t);
    const Scalar sigma = StructuralModel::bending_stress_pa(500.0, R, I);
    EXPECT_NEAR(A, 2.827433388230814e-3, 1e-15);
    EXPECT_NEAR(I, 2.898119222936585e-6, 1e-18);
    EXPECT_NEAR(sigma, 8.626284178422509e6, 1e-6);
}

// ─────────────────────────── Multi-axis composite ────────────────────

TEST(StructuralModel, MultipleAxesViolatedReportedTogether)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    l.dynamic_pressure_pa = 1.0e6;
    l.angle_of_attack_rad = 1.0;           // q*alpha way over
    l.axial_g = 30.0;                      // axial over
    l.lateral_g = 30.0;                    // lateral over
    auto chk = m.check_envelope(l);
    EXPECT_TRUE(chk.envelope_violated);
    EXPECT_GE(chk.violated_axes.size(), 3u);
}

TEST(StructuralModel, NominalLoadsProduceWorstMarginAtLeastOne)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;                     // all zeros
    auto chk = m.check_envelope(l);
    EXPECT_FALSE(chk.envelope_violated);
    EXPECT_GE(chk.worst_margin, 1.0);
}

TEST(StructuralModel, WorstMarginTracksTightestAxis)
{
    StructuralModel m{default_spec()};
    StructuralLoads l;
    // Q-alpha at margin 5; axial at margin 1.5; lateral at margin 4.
    l.dynamic_pressure_pa = 1.0e5;
    l.angle_of_attack_rad = 1.0;           // q*alpha=1e5 → margin=5
    l.axial_g = 16.0;                      // 25/16 ≈ 1.56
    l.lateral_g = 4.5;                     // 18/4.5 = 4
    auto chk = m.check_envelope(l);
    EXPECT_NEAR(chk.worst_margin, chk.axial_g_margin, 1e-9);
}

// ─────────────────────────── Verdict labels ──────────────────────────

TEST(StructuralModel, VerdictLabelsAreNonEmpty)
{
    using jihad::dynamics::verdict_label;
    EXPECT_STRNE(verdict_label(StructuralVerdict::Nominal), "");
    EXPECT_STRNE(verdict_label(StructuralVerdict::Warning), "");
    EXPECT_STRNE(verdict_label(StructuralVerdict::Exceeded), "");
    EXPECT_STRNE(verdict_label(StructuralVerdict::Catastrophic), "");
    EXPECT_STRNE(verdict_label(StructuralVerdict::Disabled), "");
}

TEST(StructuralModel, AxisLabelsAreNonEmpty)
{
    using jihad::dynamics::axis_label;
    EXPECT_STRNE(axis_label(StructuralAxis::QAlpha), "");
    EXPECT_STRNE(axis_label(StructuralAxis::AxialG), "");
    EXPECT_STRNE(axis_label(StructuralAxis::LateralG), "");
    EXPECT_STRNE(axis_label(StructuralAxis::BendingMoment), "");
    EXPECT_STRNE(axis_label(StructuralAxis::Stress), "");
}
