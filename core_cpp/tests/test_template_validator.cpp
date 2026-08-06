// SPDX-License-Identifier: Apache-2.0
// test_template_validator.cpp — C1..C14 clause validator (14 clauses + entry)
// @req SR-MIS-011 @req SR-DES-001

#include <gtest/gtest.h>

#include "jihad/template/template_validator.hpp"

namespace jt = jihad::templates;
using jihad::Scalar;

// A known-good template — all clauses should PASS against this.
static jt::TemplateInput good_template() {
    jt::TemplateInput in;
    in.name = "Qabthah-test";
    in.family = "sounding-rocket";
    in.stages = 1;
    in.mass_dry = 80.0;
    in.mass_propellant = 50.0;
    in.Ixx_full = 5.0; in.Iyy_full = 60.0; in.Izz_full = 60.0;
    in.Ixx_empty = 3.5; in.Iyy_empty = 35.0; in.Izz_empty = 35.0;
    in.xcg_full = 1.5; in.xcg_empty = 1.2;
    in.S_ref = 0.0314;           // π × 0.1² ≈ circle of D=0.2 m
    in.L_ref = 0.20;
    in.D_body = 0.20;
    in.xcp_full = 1.8; in.xcp_empty = 1.5;  // positive static margin
    in.thrust_times_s = {0.0, 0.1, 1.0, 4.0, 5.5, 6.0};
    in.thrust_newton  = {0.0, 1500.0, 1900.0, 1700.0, 200.0, 0.0};
    in.burn_time_s = 6.0;
    in.fin_count = 4;
    in.actuator_count = 4;
    in.loop_rate_hz = 100.0;
    in.dt_sim_s = 0.01;
    in.duration_s = 30.0;
    in.frame_ned_declared = true;
    in.frame_body_declared = true;
    in.seeker_enabled = false;
    return in;
}

// ===========================================================================
// Entry-point: known-good template passes every clause
// ===========================================================================
TEST(TemplateValidator, GoodTemplatePassesAllClauses) {
    const jt::TemplateInput in = good_template();
    const auto report = jt::validate_template(in);
    EXPECT_TRUE(report.valid);
    EXPECT_EQ(report.error_count, 0);
    EXPECT_EQ(report.results.size(), 14u);
}

// ===========================================================================
// C1 — Required fields
// ===========================================================================
TEST(TemplateValidator, C1_EmptyNameIsError) {
    auto in = good_template();
    in.name = "";
    const auto r = jt::clause_c1_required_fields(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C1_NAME_MISSING");
}

TEST(TemplateValidator, C1_ZeroStagesIsError) {
    auto in = good_template();
    in.stages = 0;
    const auto r = jt::clause_c1_required_fields(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C2 — Mass balance
// ===========================================================================
TEST(TemplateValidator, C2_NegativeMassDryIsError) {
    auto in = good_template();
    in.mass_dry = -1.0;
    const auto r = jt::clause_c2_mass_balance(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C2_MASS_DRY_NONPOS");
}

TEST(TemplateValidator, C2_ZeroPropellantIsAllowed) {
    auto in = good_template();
    in.mass_propellant = 0.0;  // inert test vehicle
    const auto r = jt::clause_c2_mass_balance(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Info);
}

// ===========================================================================
// C3 — Inertia SPD
// ===========================================================================
TEST(TemplateValidator, C3_NonPositiveDiagonalIsError) {
    auto in = good_template();
    in.Ixx_full = -5.0;
    const auto r = jt::clause_c3_inertia_spd(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

TEST(TemplateValidator, C3_TriangleInequalityViolatedIsError) {
    auto in = good_template();
    // Ixx + Iyy = 65 but Izz = 100 — triangle violated.
    in.Ixx_full = 5.0; in.Iyy_full = 60.0; in.Izz_full = 100.0;
    const auto r = jt::clause_c3_inertia_spd(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C3_INERTIA_TRIANGLE");
}

// ===========================================================================
// C4 — Aero coverage
// ===========================================================================
TEST(TemplateValidator, C4_ZeroSRefIsError) {
    auto in = good_template();
    in.S_ref = 0.0;
    const auto r = jt::clause_c4_aero_coverage(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C5 — Static margin
// ===========================================================================
TEST(TemplateValidator, C5_NegativeStaticMarginIsError) {
    auto in = good_template();
    in.xcp_full = 1.0;  // xcg is 1.5 → negative margin
    const auto r = jt::clause_c5_static_margin(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C5_STATIC_MARGIN_NEG_FULL");
}

TEST(TemplateValidator, C5_UnsetXCPIsWarning) {
    auto in = good_template();
    in.xcp_full = 0.0;
    in.xcp_empty = 0.0;
    const auto r = jt::clause_c5_static_margin(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Warning);
}

// ===========================================================================
// C6 — Thrust profile
// ===========================================================================
TEST(TemplateValidator, C6_NonMonotonicTimeIsError) {
    auto in = good_template();
    in.thrust_times_s = {0.0, 0.1, 0.1, 1.0, 2.0, 6.0};  // duplicate
    in.thrust_newton  = {0.0, 1000.0, 1500.0, 1800.0, 800.0, 0.0};
    const auto r = jt::clause_c6_thrust_profile(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C6_THRUST_TIME_NONMONOTONIC");
}

TEST(TemplateValidator, C6_NegativeThrustIsError) {
    auto in = good_template();
    in.thrust_newton[2] = -100.0;
    const auto r = jt::clause_c6_thrust_profile(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C6_THRUST_NEGATIVE");
}

TEST(TemplateValidator, C6_ShortProfileIsError) {
    auto in = good_template();
    in.thrust_times_s = {0.0};
    in.thrust_newton = {100.0};
    const auto r = jt::clause_c6_thrust_profile(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C6_THRUST_TOO_SHORT");
}

// ===========================================================================
// C7 — Fin / actuator consistency
// ===========================================================================
TEST(TemplateValidator, C7_FinsWithoutActuatorsIsError) {
    auto in = good_template();
    in.fin_count = 4;
    in.actuator_count = 0;
    const auto r = jt::clause_c7_fin_actuator_consistency(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

TEST(TemplateValidator, C7_CountMismatchIsWarning) {
    auto in = good_template();
    in.fin_count = 4;
    in.actuator_count = 3;
    const auto r = jt::clause_c7_fin_actuator_consistency(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Warning);
}

// ===========================================================================
// C8 — Finite numerics
// ===========================================================================
TEST(TemplateValidator, C8_NanInMassIsError) {
    auto in = good_template();
    in.mass_dry = std::nan("");
    const auto r = jt::clause_c8_finite_numerics(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C9 — Scalar bounds
// ===========================================================================
TEST(TemplateValidator, C9_LoopRateOutOfRangeIsError) {
    auto in = good_template();
    in.loop_rate_hz = 20000.0;
    const auto r = jt::clause_c9_scalar_bounds(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C10 — Frame conventions
// ===========================================================================
TEST(TemplateValidator, C10_UndeclaredNedIsError) {
    auto in = good_template();
    in.frame_ned_declared = false;
    const auto r = jt::clause_c10_frame_conventions(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C11 — Seeker consistency
// ===========================================================================
TEST(TemplateValidator, C11_EnabledWithoutKindIsError) {
    auto in = good_template();
    in.seeker_enabled = true;
    in.seeker_kind = "";
    const auto r = jt::clause_c11_seeker_consistency(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

TEST(TemplateValidator, C11_UnknownKindIsError) {
    auto in = good_template();
    in.seeker_enabled = true;
    in.seeker_kind = "ultrasonic";
    const auto r = jt::clause_c11_seeker_consistency(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C12 — CG consistency
// ===========================================================================
TEST(TemplateValidator, C12_NegativeXCGIsError) {
    auto in = good_template();
    in.xcg_full = -0.5;
    const auto r = jt::clause_c12_cg_consistency(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
}

// ===========================================================================
// C13 — Duration vs cadence
// ===========================================================================
TEST(TemplateValidator, C13_RunawayStepCountIsError) {
    auto in = good_template();
    in.duration_s = 1.0e6;  // 1 Ms × 100 Hz = 1e8 steps
    const auto r = jt::clause_c13_duration_vs_cadence(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C13_STEPS_TOO_LARGE");
}

// ===========================================================================
// C14 — Timing budget
// ===========================================================================
TEST(TemplateValidator, C14_LoopFasterThanSimDtIsError) {
    auto in = good_template();
    in.loop_rate_hz = 5000.0;  // loop dt = 0.0002 s
    in.dt_sim_s     = 0.01;    // sim  dt = 0.01  s
    const auto r = jt::clause_c14_timing_budget(in);
    EXPECT_EQ(r.severity, jt::ClauseSeverity::Error);
    EXPECT_EQ(r.code, "C14_LOOP_FASTER_THAN_DT");
}

// ===========================================================================
// Aggregate: bad template accumulates multiple errors
// ===========================================================================
TEST(TemplateValidator, MultipleErrorsAggregateInReport) {
    auto in = good_template();
    in.name = "";                 // C1
    in.mass_dry = -1.0;            // C2
    in.thrust_newton[0] = -10.0;   // C6
    const auto report = jt::validate_template(in);
    EXPECT_FALSE(report.valid);
    EXPECT_GE(report.error_count, 3);
}
