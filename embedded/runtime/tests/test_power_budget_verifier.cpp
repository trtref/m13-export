// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_power_budget_verifier.cpp
// @req SR-PWR-BUDGET-001

#include "jihad/runtime/power_budget_verifier.hpp"

#include "hal/i_battery.hpp"
#include "hal/i_power.hpp"

#include <gtest/gtest.h>

#include <cmath>

using jihad::runtime::MissionPhase;
using jihad::runtime::MissionProfile;
using jihad::runtime::PhaseActual;
using jihad::runtime::PowerBudgetReport;
using jihad::runtime::PowerBudgetVerifier;

using jihad::hal::BatterySample;
using jihad::hal::HalStatus;
using jihad::hal::IBattery;
using jihad::hal::IPower;
using jihad::hal::PowerSample;

namespace {

class MockPower : public IPower {
public:
    HalStatus init() override { return HalStatus::OK; }
    PowerSample read() override { return next_; }
    double nominal_rate_hz() const override { return 10.0; }
    const char* name() const override { return name_; }
    void set_next(double v, double i, HalStatus st = HalStatus::OK) {
        next_.voltage_v = v;
        next_.current_a = i;
        next_.power_w   = v * i;
        next_.status    = st;
    }
    void set_status(HalStatus st) { next_.status = st; }
    void rename(const char* n) { name_ = n; }
private:
    PowerSample next_ {};
    const char* name_ {"mock-power"};
};

class MockBattery : public IBattery {
public:
    HalStatus init() override { return HalStatus::OK; }
    BatterySample read() override { return next_; }
    double nominal_rate_hz() const override { return 1.0; }
    const char* name() const override { return "mock-battery"; }
    void set_state(double soc, double current_a, double remaining_mah,
                    HalStatus st = HalStatus::OK) {
        next_.soc_percent     = soc;
        next_.current_a       = current_a;
        next_.remaining_mah   = remaining_mah;
        next_.full_capacity_mah = 3'000.0;
        next_.voltage_pack_v  = 16.8;
        next_.cells           = 4;
        next_.status          = st;
    }
private:
    BatterySample next_ {};
};

// Sample profile: short two-phase mission for synthetic timing.
MissionProfile make_profile_two_phase(double dur1 = 1.0, double dur2 = 2.0,
                                      double e1 = 1.0,  double e2 = 1.0,
                                      double p1 = 100.0, double p2 = 100.0) {
    MissionProfile mp;
    mp.phase_count                = 2;
    mp.phases[0].name             = "boost";
    mp.phases[0].duration_s       = dur1;
    mp.phases[0].max_energy_wh    = e1;
    mp.phases[0].max_power_w      = p1;
    mp.phases[1].name             = "coast";
    mp.phases[1].duration_s       = dur2;
    mp.phases[1].max_energy_wh    = e2;
    mp.phases[1].max_power_w      = p2;
    mp.total_energy_budget_wh     = e1 + e2;
    return mp;
}

// Drive the verifier for `n` steps of `dt_s` with constant power on
// rail 0. Returns the final wall-clock time.
double drive_constant(PowerBudgetVerifier& v, MockPower& pw,
                      double v_volts, double i_amps,
                      double t0, double dt_s, int n) {
    double t = t0;
    for (int i = 0; i < n; ++i) {
        pw.set_next(v_volts, i_amps);
        v.update(t);
        t += dt_s;
    }
    return t;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction + start guards
// ─────────────────────────────────────────────────────────────────────
TEST(PowerBudgetVerifier, NewIsIdle) {
    PowerBudgetVerifier v;
    EXPECT_EQ(v.state(), PowerBudgetVerifier::State::IDLE);
    EXPECT_EQ(v.rail_count(), 0);
    EXPECT_DOUBLE_EQ(v.total_energy_wh(), 0.0);
}

TEST(PowerBudgetVerifier, StartFailsWithoutPowerSources) {
    PowerBudgetVerifier v;
    EXPECT_FALSE(v.start(make_profile_two_phase(), 0.0));
    EXPECT_EQ(v.state(), PowerBudgetVerifier::State::IDLE);
}

TEST(PowerBudgetVerifier, StartFailsWithEmptyMission) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);
    MissionProfile empty;
    EXPECT_FALSE(v.start(empty, 0.0));
}

TEST(PowerBudgetVerifier, AddPowerSourceRespectsRailCap) {
    PowerBudgetVerifier v;
    MockPower a, b, c, d, e;
    EXPECT_TRUE(v.add_power_source(&a));
    EXPECT_TRUE(v.add_power_source(&b));
    EXPECT_TRUE(v.add_power_source(&c));
    EXPECT_TRUE(v.add_power_source(&d));
    EXPECT_FALSE(v.add_power_source(&e));   // 5th rejected
    EXPECT_EQ(v.rail_count(), 4);
}

TEST(PowerBudgetVerifier, AddPowerSourceRejectsNull) {
    PowerBudgetVerifier v;
    EXPECT_FALSE(v.add_power_source(nullptr));
    EXPECT_EQ(v.rail_count(), 0);
}

// ─────────────────────────────────────────────────────────────────────
// Single-rail single-phase happy paths
// ─────────────────────────────────────────────────────────────────────
TEST(PowerBudgetVerifier, ConstantPowerIntegratesEnergyCorrectly) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    // 5 W for 60 s = 0.0833 Wh.
    MissionProfile mp;
    mp.phase_count             = 1;
    mp.phases[0].name          = "burn";
    mp.phases[0].duration_s    = 60.0;
    mp.phases[0].max_energy_wh = 0.1;
    mp.phases[0].max_power_w   = 10.0;

    pw.set_next(5.0, 1.0);   // 5 V × 1 A = 5 W
    ASSERT_TRUE(v.start(mp, 0.0));

    drive_constant(v, pw, 5.0, 1.0, 0.0, 0.5, 122);
    auto report = v.finalize(61.0);
    EXPECT_EQ(report.phase_count, 1);
    EXPECT_NEAR(report.phases[0].energy_wh, 5.0 * 60.0 / 3600.0, 1e-3);
    EXPECT_NEAR(report.phases[0].peak_power_w, 5.0, 1e-6);
    EXPECT_TRUE(report.phases[0].energy_pass);
    EXPECT_TRUE(report.phases[0].peak_pass);
    EXPECT_TRUE(report.overall_pass);
}

TEST(PowerBudgetVerifier, EnergyExceedsBudgetFails) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    MissionProfile mp;
    mp.phase_count             = 1;
    mp.phases[0].duration_s    = 60.0;
    mp.phases[0].max_energy_wh = 0.05;   // tight: 0.05 Wh
    mp.phases[0].max_power_w   = 20.0;
    mp.total_energy_budget_wh  = 0.05;

    pw.set_next(10.0, 1.0);   // 10 W → 0.167 Wh in 60 s
    ASSERT_TRUE(v.start(mp, 0.0));
    drive_constant(v, pw, 10.0, 1.0, 0.0, 0.5, 122);
    auto report = v.finalize(61.0);
    EXPECT_FALSE(report.phases[0].energy_pass);
    EXPECT_FALSE(report.total_energy_pass);
    EXPECT_FALSE(report.overall_pass);
}

TEST(PowerBudgetVerifier, PeakPowerExceedsBudgetFails) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    MissionProfile mp;
    mp.phase_count             = 1;
    mp.phases[0].duration_s    = 5.0;
    mp.phases[0].max_energy_wh = 100.0;   // generous
    mp.phases[0].max_power_w   = 5.0;     // tight peak

    pw.set_next(2.0, 1.0);   // start at 2 W
    ASSERT_TRUE(v.start(mp, 0.0));
    drive_constant(v, pw, 2.0, 1.0, 0.0, 0.1, 20);
    pw.set_next(15.0, 1.0);  // spike to 15 W
    v.update(2.5);
    drive_constant(v, pw, 2.0, 1.0, 2.6, 0.1, 24);

    auto report = v.finalize(5.1);
    EXPECT_GE(report.phases[0].peak_power_w, 15.0 - 0.5);
    EXPECT_FALSE(report.phases[0].peak_pass);
    EXPECT_FALSE(report.overall_pass);
}

TEST(PowerBudgetVerifier, NoEnergyBudgetMeansNoCheck) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    MissionProfile mp;
    mp.phase_count             = 1;
    mp.phases[0].duration_s    = 5.0;
    mp.phases[0].max_energy_wh = 0.0;   // disabled
    mp.phases[0].max_power_w   = 0.0;   // disabled
    mp.total_energy_budget_wh  = 0.0;

    pw.set_next(50.0, 5.0);   // 250 W
    ASSERT_TRUE(v.start(mp, 0.0));
    drive_constant(v, pw, 50.0, 5.0, 0.0, 0.1, 60);
    auto report = v.finalize(6.0);
    EXPECT_TRUE(report.phases[0].energy_pass);
    EXPECT_TRUE(report.phases[0].peak_pass);
    EXPECT_TRUE(report.overall_pass);
}

// ─────────────────────────────────────────────────────────────────────
// Multi-rail summation
// ─────────────────────────────────────────────────────────────────────
TEST(PowerBudgetVerifier, MultiRailSumsPower) {
    PowerBudgetVerifier v;
    MockPower main_bus, servo_rail;
    v.add_power_source(&main_bus);
    v.add_power_source(&servo_rail);

    MissionProfile mp;
    mp.phase_count             = 1;
    mp.phases[0].duration_s    = 10.0;
    mp.phases[0].max_energy_wh = 100.0;
    mp.phases[0].max_power_w   = 100.0;

    // 3 W + 2 W = 5 W combined.
    main_bus.set_next(5.0, 0.6);    // 3.0 W
    servo_rail.set_next(5.0, 0.4);  // 2.0 W
    ASSERT_TRUE(v.start(mp, 0.0));

    double t = 0.0;
    for (int i = 0; i < 100; ++i) {
        main_bus.set_next(5.0, 0.6);
        servo_rail.set_next(5.0, 0.4);
        v.update(t);
        t += 0.1;
    }
    auto report = v.finalize(10.1);
    // 5 W × 10 s = 50 J = 50/3600 Wh ≈ 0.01389
    EXPECT_NEAR(report.phases[0].energy_wh, 5.0 * 10.0 / 3600.0, 5e-4);
    EXPECT_NEAR(report.phases[0].peak_power_w, 5.0, 1e-3);
}

TEST(PowerBudgetVerifier, RailWithBadStatusIsSkipped) {
    PowerBudgetVerifier v;
    MockPower main_bus, broken;
    v.add_power_source(&main_bus);
    v.add_power_source(&broken);

    MissionProfile mp;
    mp.phase_count          = 1;
    mp.phases[0].duration_s = 1.0;
    main_bus.set_next(5.0, 1.0);                          // 5 W OK
    broken.set_next(99.0, 99.0, HalStatus::BUS_ERROR);    // ignored

    ASSERT_TRUE(v.start(mp, 0.0));
    for (int i = 0; i < 10; ++i) {
        main_bus.set_next(5.0, 1.0);
        broken.set_next(99.0, 99.0, HalStatus::BUS_ERROR);
        v.update(i * 0.1);
    }
    auto report = v.finalize(1.1);
    // Only main_bus contributed.
    EXPECT_NEAR(report.phases[0].peak_power_w, 5.0, 1e-3);
}

TEST(PowerBudgetVerifier, AllRailsBadIncrementsSkipCounter) {
    PowerBudgetVerifier v;
    MockPower a;
    v.add_power_source(&a);
    a.set_status(HalStatus::TIMEOUT);

    MissionProfile mp;
    mp.phase_count          = 1;
    mp.phases[0].duration_s = 1.0;
    ASSERT_TRUE(v.start(mp, 0.0));
    for (int i = 0; i < 5; ++i) v.update(i * 0.1);
    EXPECT_GT(v.counters().samples_skipped, 0u);
}

// ─────────────────────────────────────────────────────────────────────
// Multi-phase + transitions
// ─────────────────────────────────────────────────────────────────────
TEST(PowerBudgetVerifier, AutoAdvancesByTimeBoundary) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    MissionProfile mp = make_profile_two_phase(/*d1=*/1.0, /*d2=*/1.0,
                                                /*e1=*/1.0, /*e2=*/1.0,
                                                /*p1=*/100.0, /*p2=*/100.0);
    pw.set_next(10.0, 1.0);
    ASSERT_TRUE(v.start(mp, 0.0));
    EXPECT_EQ(v.current_phase(), 0);

    // Drive past phase-0 boundary.
    drive_constant(v, pw, 10.0, 1.0, 0.0, 0.1, 12);
    EXPECT_EQ(v.current_phase(), 1);
    EXPECT_GT(v.counters().auto_transitions, 0u);
}

TEST(PowerBudgetVerifier, ManualTransitionAdvancesPhase) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    MissionProfile mp = make_profile_two_phase(60.0, 60.0);   // long phases
    pw.set_next(10.0, 1.0);
    ASSERT_TRUE(v.start(mp, 0.0));
    EXPECT_EQ(v.current_phase(), 0);

    drive_constant(v, pw, 10.0, 1.0, 0.0, 0.1, 5);
    EXPECT_TRUE(v.transition_to_phase(1, 0.5));
    EXPECT_EQ(v.current_phase(), 1);
    EXPECT_EQ(v.counters().manual_transitions, 1u);
}

TEST(PowerBudgetVerifier, ManualTransitionRejectsOutOfRange) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);
    ASSERT_TRUE(v.start(make_profile_two_phase(), 0.0));
    EXPECT_FALSE(v.transition_to_phase(-1, 0.0));
    EXPECT_FALSE(v.transition_to_phase(99, 0.0));
}

TEST(PowerBudgetVerifier, EnergyAccumulatedPerPhase) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);

    // Phase 0: 10 W for ~1 s. Phase 1: 2 W for ~2 s.
    MissionProfile mp = make_profile_two_phase(/*d1=*/1.0, /*d2=*/2.0,
                                                /*e1=*/0.005, /*e2=*/0.005,
                                                /*p1=*/100.0, /*p2=*/100.0);

    ASSERT_TRUE(v.start(mp, 0.0));
    drive_constant(v, pw, 10.0, 1.0, 0.0, 0.1, 12);   // through phase 0
    drive_constant(v, pw,  2.0, 1.0, 1.2, 0.1, 22);   // phase 1

    auto report = v.finalize(3.5);
    EXPECT_EQ(report.phase_count, 2);
    // Phase 0 ≈ 10 W × 1 s = 0.00278 Wh
    EXPECT_NEAR(report.phases[0].energy_wh, 10.0 / 3600.0, 1e-3);
    // Phase 1 ≈ 2 W × 2 s = 0.00111 Wh
    EXPECT_NEAR(report.phases[1].energy_wh, 4.0 / 3600.0, 1e-3);
}

// ─────────────────────────────────────────────────────────────────────
// Battery integration
// ─────────────────────────────────────────────────────────────────────
TEST(PowerBudgetVerifier, SocDropTrackedFromBattery) {
    PowerBudgetVerifier v;
    MockPower pw;
    MockBattery batt;
    v.add_power_source(&pw);
    v.set_battery_source(&batt);

    pw.set_next(20.0, 1.0);
    batt.set_state(/*soc=*/100.0, /*current=*/1.0, /*remaining=*/3'000.0);

    MissionProfile mp;
    mp.phase_count                = 1;
    mp.phases[0].duration_s       = 1.0;
    mp.max_soc_drop_percent       = 5.0;
    ASSERT_TRUE(v.start(mp, 0.0));

    for (int i = 0; i < 10; ++i) {
        v.update(i * 0.1);
    }
    // Drop SOC to 97% before finalizing.
    batt.set_state(97.0, 1.0, 2'910.0);
    v.update(0.95);
    auto report = v.finalize(1.05);
    EXPECT_TRUE(report.battery_present);
    EXPECT_NEAR(report.initial_soc_percent, 100.0, 1e-6);
    EXPECT_NEAR(report.final_soc_percent,   97.0,  1e-6);
    EXPECT_NEAR(report.soc_drop_percent,     3.0,  1e-6);
    EXPECT_TRUE(report.soc_pass);   // 3% ≤ 5% budget
}

TEST(PowerBudgetVerifier, SocOverDropFails) {
    PowerBudgetVerifier v;
    MockPower pw;
    MockBattery batt;
    v.add_power_source(&pw);
    v.set_battery_source(&batt);

    pw.set_next(20.0, 1.0);
    batt.set_state(80.0, 1.0, 2'400.0);

    MissionProfile mp;
    mp.phase_count                = 1;
    mp.phases[0].duration_s       = 1.0;
    mp.max_soc_drop_percent       = 5.0;
    ASSERT_TRUE(v.start(mp, 0.0));
    for (int i = 0; i < 10; ++i) v.update(i * 0.1);
    batt.set_state(60.0, 1.0, 1'800.0);
    v.update(0.95);
    auto report = v.finalize(1.05);
    EXPECT_NEAR(report.soc_drop_percent, 20.0, 1e-6);
    EXPECT_FALSE(report.soc_pass);
    EXPECT_FALSE(report.overall_pass);
}

TEST(PowerBudgetVerifier, TimeToEmptyComputed) {
    PowerBudgetVerifier v;
    MockPower pw;
    MockBattery batt;
    v.add_power_source(&pw);
    v.set_battery_source(&batt);

    pw.set_next(20.0, 1.0);
    batt.set_state(50.0, /*current=*/2.0, /*remaining=*/1'000.0);   // 1000 mAh @ 2 A

    MissionProfile mp;
    mp.phase_count          = 1;
    mp.phases[0].duration_s = 0.5;
    ASSERT_TRUE(v.start(mp, 0.0));
    for (int i = 0; i < 5; ++i) v.update(i * 0.1);
    auto report = v.finalize(0.5);

    // 1000 mAh / 2000 mA = 0.5 h = 1800 s
    EXPECT_NEAR(report.est_time_to_empty_s, 1'800.0, 1.0);
}

TEST(PowerBudgetVerifier, ChargingReturnsNegativeSentinel) {
    PowerBudgetVerifier v;
    MockPower pw;
    MockBattery batt;
    v.add_power_source(&pw);
    v.set_battery_source(&batt);

    pw.set_next(20.0, 1.0);
    batt.set_state(50.0, /*current=*/-1.5, /*remaining=*/1'000.0);

    MissionProfile mp;
    mp.phase_count          = 1;
    mp.phases[0].duration_s = 0.5;
    ASSERT_TRUE(v.start(mp, 0.0));
    for (int i = 0; i < 5; ++i) v.update(i * 0.1);
    auto report = v.finalize(0.5);
    EXPECT_LT(report.est_time_to_empty_s, 0.0);   // sentinel
}

TEST(PowerBudgetVerifier, NoBatterySoftFallback) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);   // no battery
    pw.set_next(5.0, 1.0);

    MissionProfile mp;
    mp.phase_count            = 1;
    mp.phases[0].duration_s   = 1.0;
    mp.max_soc_drop_percent   = 10.0;   // would normally check
    ASSERT_TRUE(v.start(mp, 0.0));
    for (int i = 0; i < 10; ++i) v.update(i * 0.1);
    auto report = v.finalize(1.05);
    EXPECT_FALSE(report.battery_present);
    EXPECT_TRUE(report.soc_pass);   // soft pass when no battery
}

// ─────────────────────────────────────────────────────────────────────
// Finalize idempotence + state guards
// ─────────────────────────────────────────────────────────────────────
TEST(PowerBudgetVerifier, FinalizeIsIdempotent) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);
    pw.set_next(5.0, 1.0);
    ASSERT_TRUE(v.start(make_profile_two_phase(), 0.0));
    drive_constant(v, pw, 5.0, 1.0, 0.0, 0.1, 30);

    auto r1 = v.finalize(3.1);
    auto r2 = v.finalize(3.5);
    EXPECT_EQ(r1.overall_pass, r2.overall_pass);
    EXPECT_NEAR(r1.total_energy_wh, r2.total_energy_wh, 1e-6);
}

TEST(PowerBudgetVerifier, UpdateIsNoOpAfterFinalize) {
    PowerBudgetVerifier v;
    MockPower pw;
    v.add_power_source(&pw);
    pw.set_next(5.0, 1.0);
    ASSERT_TRUE(v.start(make_profile_two_phase(), 0.0));
    drive_constant(v, pw, 5.0, 1.0, 0.0, 0.1, 5);
    v.finalize(0.6);
    EXPECT_NE(v.state(), PowerBudgetVerifier::State::RUNNING);
    auto before = v.total_energy_wh();
    drive_constant(v, pw, 5.0, 1.0, 0.6, 0.1, 5);
    EXPECT_DOUBLE_EQ(v.total_energy_wh(), before);
}

TEST(PowerBudgetVerifier, ManualTransitionRejectedWhenNotRunning) {
    PowerBudgetVerifier v;
    EXPECT_FALSE(v.transition_to_phase(0, 0.0));
}
