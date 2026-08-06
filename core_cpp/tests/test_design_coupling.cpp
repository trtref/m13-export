// SPDX-License-Identifier: Apache-2.0
// test_design_coupling.cpp — Unit tests for cross-stage coupling checker (N7).

#include <gtest/gtest.h>
#include "jihad/design/cross_stage_coupling.hpp"

using namespace jihad::design;

static DesignSpec make_good_vehicle() {
    DesignSpec s;
    s.nose.shape = NoseShape::Ogive;
    s.nose.length_m = 0.30;
    s.nose.base_diameter_m = 0.155;
    s.body.length_m = 1.50;
    s.body.diameter_m = 0.155;
    s.fins_tail.count = 4;
    s.fins_tail.root_chord_m = 0.20;
    s.fins_tail.tip_chord_m = 0.10;
    s.fins_tail.semi_span_m = 0.12;
    s.fins_tail.sweep_length_m = 0.05;
    s.fins_tail.position_from_nose_m = 1.60;
    s.has_canard = false;
    s.mass_dry_kg = 80.0;
    s.mass_propellant_kg = 50.0;
    s.xcg_dry_m = 0.80;
    s.xcg_full_m = 0.90;
    s.thrust_max_N = 5000.0;
    s.burn_time_s = 6.0;
    return s;
}

static MissionSummary make_vertical_mission() {
    return {90.0, true, false, 0.0};
}

static GncSummary make_basic_gnc() {
    return {false, false, 3.0, 3.0};
}

// ── R01: High bandwidth + low static margin ────────────────────────────

TEST(Coupling, R01_HighBandwidthLowSM_Fires) {
    auto v = make_good_vehicle();
    // Force low SM by moving CG far aft
    v.xcg_full_m = 1.70;
    v.xcg_dry_m = 1.60;
    auto m = make_vertical_mission();
    GncSummary g = {false, false, 8.0, 3.0};  // bandwidth 8 Hz
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R01") found = true;
    }
    EXPECT_TRUE(found) << "R01 should fire for high bandwidth + low SM";
}

TEST(Coupling, R01_HighBandwidthGoodSM_NoFire) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    GncSummary g = {false, false, 8.0, 3.0};
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R01") found = true;
    }
    EXPECT_FALSE(found) << "R01 should NOT fire when SM is adequate";
}

// ── R03: Vertical launch + low T/W ────────────────────────────────────

TEST(Coupling, R03_VerticalLowTW_Fires) {
    auto v = make_good_vehicle();
    v.thrust_max_N = 1000.0;  // very low T/W
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R03") found = true;
    }
    EXPECT_TRUE(found);
}

TEST(Coupling, R03_VerticalGoodTW_NoFire) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R03") found = true;
    }
    EXPECT_FALSE(found);
}

// ── R05: Terminal guidance without target ──────────────────────────────

TEST(Coupling, R05_TerminalGuidanceNoTarget_Fires) {
    auto v = make_good_vehicle();
    MissionSummary m = {90.0, false, false, 0.0};  // no target
    GncSummary g = {true, false, 3.0, 3.0};        // terminal guidance ON
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R05") found = true;
    }
    EXPECT_TRUE(found);
}

TEST(Coupling, R05_TerminalGuidanceWithTarget_NoFire) {
    auto v = make_good_vehicle();
    MissionSummary m = {90.0, true, true, 5000.0};
    GncSummary g = {true, false, 3.0, 3.0};
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R05") found = true;
    }
    EXPECT_FALSE(found);
}

// ── R07: Canard control without canards on vehicle ────────────────────

TEST(Coupling, R07_CanardsMismatch_Fires) {
    auto v = make_good_vehicle();
    v.has_canard = false;
    auto m = make_vertical_mission();
    GncSummary g = {false, true, 3.0, 3.0};  // uses_canards = true
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R07") found = true;
    }
    EXPECT_TRUE(found);
}

TEST(Coupling, R07_CanardsMatch_NoFire) {
    auto v = make_good_vehicle();
    v.has_canard = true;
    v.fins_canard.count = 4;
    auto m = make_vertical_mission();
    GncSummary g = {false, true, 3.0, 3.0};
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R07") found = true;
    }
    EXPECT_FALSE(found);
}

// ── R11: Insufficient fins ─────────────────────────────────────────────

TEST(Coupling, R11_TooFewFins_Fires) {
    auto v = make_good_vehicle();
    v.fins_tail.count = 2;
    v.has_canard = false;
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    auto violations = check_couplings(v, m, g);
    bool found = false;
    for (auto& viol : violations) {
        if (viol.rule_id == "R11") found = true;
    }
    EXPECT_TRUE(found);
}

// ── Clean config has zero errors ───────────────────────────────────────

TEST(Coupling, CleanConfig_NoErrors) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    auto violations = check_couplings(v, m, g);
    // Filter only errors
    int errors = 0;
    for (auto& viol : violations) {
        if (viol.severity == Severity::Error) errors++;
    }
    EXPECT_EQ(errors, 0) << "A well-configured rocket should have 0 error violations";
}

// ─── Sprint 2 — R13/R14/R15 (GAPS §1.6 + §5.4 + §7.2) ─────────────────────

namespace {
bool has_rule(const std::vector<CouplingViolation>& vs, const std::string& id) {
    for (auto& v : vs) if (v.rule_id == id) return true;
    return false;
}
}

// ── R13: Blended allocation requires canard surfaces ───────────────────────

TEST(Coupling, R13_BlendedNoCanard_Fires) {
    auto v = make_good_vehicle();
    v.has_canard = false;
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.allocation_backend = "blended";
    EXPECT_TRUE(has_rule(check_couplings(v, m, g), "R13"));
}

TEST(Coupling, R13_BlendedWithCanard_Silent) {
    auto v = make_good_vehicle();
    v.has_canard = true;
    v.fins_canard.count                = 4;
    v.fins_canard.root_chord_m         = 0.10;
    v.fins_canard.tip_chord_m          = 0.05;
    v.fins_canard.semi_span_m          = 0.06;
    v.fins_canard.position_from_nose_m = 0.4;
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.allocation_backend = "blended";
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R13"));
}

TEST(Coupling, R13_NonBlendedAllocation_Silent) {
    auto v = make_good_vehicle();
    v.has_canard = false;
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.allocation_backend = "fins";
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R13"));
}

// ── R14: Unstable + passive guidance ───────────────────────────────────────

TEST(Coupling, R14_UnstablePassive_Fires) {
    auto v = make_good_vehicle();
    // Move CG far back to push SM_dry below 1.0 cal.
    v.xcg_dry_m  = v.nose.length_m + v.body.length_m * 0.95;
    v.xcg_full_m = v.xcg_dry_m;
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.passive_guidance_backend = "passive";
    EXPECT_TRUE(has_rule(check_couplings(v, m, g), "R14"));
}

TEST(Coupling, R14_StablePassive_Silent) {
    auto v = make_good_vehicle();  // SM_dry well above 1.0 by construction
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.passive_guidance_backend = "passive";
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R14"));
}

TEST(Coupling, R14_UnstableActive_Silent) {
    auto v = make_good_vehicle();
    v.xcg_dry_m  = v.nose.length_m + v.body.length_m * 0.95;
    v.xcg_full_m = v.xcg_dry_m;
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.passive_guidance_backend = "";  // active backend → R14 disabled
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R14"));
}

// ── R15: Guidance demands exceed achievable g ──────────────────────────────

TEST(Coupling, R15_DemandExceedsAchievable_Fires) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.n_demanded_g   = 25.0;
    g.n_achievable_g = 15.0;
    auto vs = check_couplings(v, m, g);
    EXPECT_TRUE(has_rule(vs, "R15"));
    // Severity must be Warn (graceful degradation, not hard fail).
    for (auto& viol : vs) {
        if (viol.rule_id == "R15") {
            EXPECT_EQ(viol.severity, Severity::Warn);
        }
    }
}

TEST(Coupling, R15_DemandWithinAchievable_Silent) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.n_demanded_g   = 10.0;
    g.n_achievable_g = 15.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R15"));
}

TEST(Coupling, R15_ZeroAchievable_Silent) {
    // Disabled when controller hasn't reported a value yet.
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.n_demanded_g   = 25.0;
    g.n_achievable_g = 0.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R15"));
}

// ─── Sprint 3 — R16/R17 (GAPS §4.3 + §8 actuator_vs_hinge_moment) ─────────

// ── R16: Actuator torque < required (1.5 × hinge moment) ──────────────────

TEST(Coupling, R16_TorqueUndersize_Fires) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.hinge_moment_per_fin_Nm = 4.0;       // required = 1.5 × 4 = 6 N·m
    g.actuator_torque_max_Nm  = 3.0;       // < 6 → FIRE
    auto vs = check_couplings(v, m, g);
    EXPECT_TRUE(has_rule(vs, "R16"));
    for (auto& viol : vs) {
        if (viol.rule_id == "R16") {
            EXPECT_EQ(viol.severity, Severity::Error);
            EXPECT_NEAR(viol.required, 6.0, 1e-9);
            EXPECT_NEAR(viol.actual,   3.0, 1e-9);
        }
    }
}

TEST(Coupling, R16_TorqueExactlyAtRequired_Silent) {
    // capability == required → margin 0, but strict < check ⇒ silent.
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.hinge_moment_per_fin_Nm = 2.0;
    g.actuator_torque_max_Nm  = 3.0;       // = 1.5 × 2 (exactly required)
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R16"));
}

TEST(Coupling, R16_TorqueAdequate_Silent) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.hinge_moment_per_fin_Nm = 2.0;
    g.actuator_torque_max_Nm  = 5.0;       // > 1.5 × 2
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R16"));
}

TEST(Coupling, R16_ZeroActuatorTorque_Silent) {
    // No actuator picked yet → rule must NOT fire.
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.hinge_moment_per_fin_Nm = 4.0;
    g.actuator_torque_max_Nm  = 0.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R16"));
}

TEST(Coupling, R16_ZeroHingeMoment_Silent) {
    // No hinge moment computed yet → rule must NOT fire.
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.hinge_moment_per_fin_Nm = 0.0;
    g.actuator_torque_max_Nm  = 3.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R16"));
}

TEST(Coupling, R16_CustomSafetyFactor_Honoured) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.hinge_moment_per_fin_Nm           = 2.0;
    g.actuator_torque_max_Nm            = 4.5;     // > 1.5×2 (3) but < 2.5×2 (5)
    g.actuator_torque_safety_factor     = 2.5;
    auto vs = check_couplings(v, m, g);
    EXPECT_TRUE(has_rule(vs, "R16"));
}

// ── R17: Actuator slew rate < required for the autopilot bandwidth ────────

TEST(Coupling, R17_RateUndersize_Fires) {
    // BW_ctrl = 5 Hz → ω_act_req = 5·2π·5 = 50π rad/s
    // δ=20° → rate_req = 20·50π ≈ 3141.59 deg/s. 600 dps actuator FAILS.
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.control_bandwidth_hz       = 5.0;
    g.actuator_rate_max_dps      = 600.0;
    g.actuator_delta_max_deg     = 20.0;
    auto vs = check_couplings(v, m, g);
    EXPECT_TRUE(has_rule(vs, "R17"));
    for (auto& viol : vs) {
        if (viol.rule_id == "R17") {
            EXPECT_EQ(viol.severity, Severity::Error);
        }
    }
}

TEST(Coupling, R17_RateAdequate_Silent) {
    // BW_ctrl = 1 Hz → ω = 5·2π ≈ 31.4 rad/s, rate_req = 20·31.4 ≈ 628 dps.
    // Use a 1000 dps actuator → silent.
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.control_bandwidth_hz       = 1.0;
    g.actuator_rate_max_dps      = 1000.0;
    g.actuator_delta_max_deg     = 20.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R17"));
}

TEST(Coupling, R17_ZeroActuatorRate_Silent) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.control_bandwidth_hz       = 5.0;
    g.actuator_rate_max_dps      = 0.0;    // not picked yet
    g.actuator_delta_max_deg     = 20.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R17"));
}

TEST(Coupling, R17_ZeroControlBandwidth_Silent) {
    auto v = make_good_vehicle();
    auto m = make_vertical_mission();
    auto g = make_basic_gnc();
    g.control_bandwidth_hz       = 0.0;    // autopilot not configured yet
    g.actuator_rate_max_dps      = 100.0;
    g.actuator_delta_max_deg     = 20.0;
    EXPECT_FALSE(has_rule(check_couplings(v, m, g), "R17"));
}
