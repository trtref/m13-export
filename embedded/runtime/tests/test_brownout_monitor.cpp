// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_brownout_monitor.cpp
// @req SR-PWR-BROWNOUT-001

#include <gtest/gtest.h>

#include <vector>

#include "jihad/runtime/brownout_monitor.hpp"

namespace jr = jihad::runtime;

// ============================================================================
// Mock implementations of the driver interfaces.
// ============================================================================
class MockPwrDriver : public jr::IPwrDriver {
public:
    uint32_t supply_mv     = 3300;
    uint32_t armed_mv      = 0;
    bool     arm_succeeds  = true;
    int      reset_calls   = 0;

    uint32_t read_supply_mv() noexcept override { return supply_mv; }
    bool arm_pvd(uint32_t mv) noexcept override {
        armed_mv = mv;
        return arm_succeeds;
    }
    void request_reset() noexcept override { ++reset_calls; }
};

class CapturingSink : public jr::IBrownoutBreadcrumbSink {
public:
    std::vector<jr::BrownoutBreadcrumb> log;
    void persist(const jr::BrownoutBreadcrumb& bc) noexcept override {
        log.push_back(bc);
    }
};

// ============================================================================
// (a) validate_thresholds()
// ============================================================================

TEST(BrownoutLogic, ValidateThresholdsAcceptsNominal33V) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_TRUE(jr::validate_thresholds(t));
}

TEST(BrownoutLogic, ValidateThresholdsRejectsWarningBelowCritical) {
    jr::BrownoutThresholds t{2700, 3000, 50};
    EXPECT_FALSE(jr::validate_thresholds(t));
}

TEST(BrownoutLogic, ValidateThresholdsRejectsEqualWarningAndCritical) {
    jr::BrownoutThresholds t{3000, 3000, 50};
    EXPECT_FALSE(jr::validate_thresholds(t));
}

TEST(BrownoutLogic, ValidateThresholdsRejectsHysteresisGreaterThanGap) {
    // gap = 300 mv, hysteresis = 350 mv → should reject.
    jr::BrownoutThresholds t{3000, 2700, 350};
    EXPECT_FALSE(jr::validate_thresholds(t));
}

TEST(BrownoutLogic, ValidateThresholdsRejectsOutOfElectricalRange) {
    EXPECT_FALSE(jr::validate_thresholds({500, 100, 50}));   // below 800 mV
    EXPECT_FALSE(jr::validate_thresholds({6000, 5000, 50})); // above 5500 mV
}

TEST(BrownoutLogic, ValidateThresholdsAccepts18VRail) {
    jr::BrownoutThresholds t{1700, 1500, 30};
    EXPECT_TRUE(jr::validate_thresholds(t));
}

TEST(BrownoutLogic, ValidateThresholdsAccepts50VRail) {
    jr::BrownoutThresholds t{4700, 4300, 50};
    EXPECT_TRUE(jr::validate_thresholds(t));
}

// ============================================================================
// (b) classify_voltage()
// ============================================================================

TEST(BrownoutLogic, ClassifyAboveWarningIsNominal) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_EQ(jr::classify_voltage(3300, t, jr::BrownoutState::Nominal),
              jr::BrownoutState::Nominal);
}

TEST(BrownoutLogic, ClassifyBelowCriticalIsCritical) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_EQ(jr::classify_voltage(2500, t, jr::BrownoutState::Nominal),
              jr::BrownoutState::Critical);
    EXPECT_EQ(jr::classify_voltage(2700, t, jr::BrownoutState::Nominal),
              jr::BrownoutState::Critical);  // boundary inclusive
}

TEST(BrownoutLogic, ClassifyBetweenIsWarning) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_EQ(jr::classify_voltage(2900, t, jr::BrownoutState::Nominal),
              jr::BrownoutState::Warning);
    EXPECT_EQ(jr::classify_voltage(3000, t, jr::BrownoutState::Nominal),
              jr::BrownoutState::Warning);  // boundary inclusive
}

TEST(BrownoutLogic, ClassifyHysteresisPreventsChatterAtNominalBoundary) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    // After Warning, must clear 3050 to recover.
    EXPECT_EQ(jr::classify_voltage(3030, t, jr::BrownoutState::Warning),
              jr::BrownoutState::Warning);
    // Above hysteresis floor → Recovered.
    EXPECT_EQ(jr::classify_voltage(3060, t, jr::BrownoutState::Warning),
              jr::BrownoutState::Recovered);
}

TEST(BrownoutLogic, ClassifyRecoveryFromCriticalRequiresHysteresis) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_EQ(jr::classify_voltage(2950, t, jr::BrownoutState::Critical),
              jr::BrownoutState::Warning);
    EXPECT_EQ(jr::classify_voltage(3060, t, jr::BrownoutState::Critical),
              jr::BrownoutState::Recovered);
}

TEST(BrownoutLogic, ClassifyIsDeterministicForSameInputs) {
    jr::BrownoutThresholds t{3000, 2700, 50};
    for (uint32_t mv : {1500u, 2500u, 2700u, 2800u, 3000u, 3100u, 4000u}) {
        const auto a = jr::classify_voltage(mv, t, jr::BrownoutState::Nominal);
        const auto b = jr::classify_voltage(mv, t, jr::BrownoutState::Nominal);
        EXPECT_EQ(a, b);
    }
}

// ============================================================================
// (c) should_persist_breadcrumb()
// ============================================================================

TEST(BrownoutLogic, ShouldPersistOnTransition) {
    EXPECT_TRUE(jr::should_persist_breadcrumb(
        jr::BrownoutState::Nominal, jr::BrownoutState::Warning));
    EXPECT_TRUE(jr::should_persist_breadcrumb(
        jr::BrownoutState::Warning, jr::BrownoutState::Critical));
    EXPECT_TRUE(jr::should_persist_breadcrumb(
        jr::BrownoutState::Critical, jr::BrownoutState::Recovered));
}

TEST(BrownoutLogic, ShouldNotPersistOnSameState) {
    EXPECT_FALSE(jr::should_persist_breadcrumb(
        jr::BrownoutState::Nominal, jr::BrownoutState::Nominal));
    EXPECT_FALSE(jr::should_persist_breadcrumb(
        jr::BrownoutState::Warning, jr::BrownoutState::Warning));
}

// ============================================================================
// (d) compute_recovery_delay_ms()
// ============================================================================

TEST(BrownoutLogic, RecoveryDelayBaseline100ms) {
    EXPECT_EQ(jr::compute_recovery_delay_ms(0), 100u);
    EXPECT_EQ(jr::compute_recovery_delay_ms(500), 100u);  // <1ms critical
}

TEST(BrownoutLogic, RecoveryDelayLinearRamp) {
    EXPECT_EQ(jr::compute_recovery_delay_ms(50'000), 150u);   // 50 ms critical
    EXPECT_EQ(jr::compute_recovery_delay_ms(1'000'000), 1100u); // 1 s critical
}

TEST(BrownoutLogic, RecoveryDelayClampsAt5000ms) {
    EXPECT_EQ(jr::compute_recovery_delay_ms(60'000'000), 5000u); // 60 s critical
    EXPECT_EQ(jr::compute_recovery_delay_ms(UINT64_MAX), 5000u);
}

// ============================================================================
// MANAGER — initialize() rejection paths.
// ============================================================================

TEST(BrownoutMonitor, InitializeRejectsNullDriver) {
    jr::BrownoutMonitor m;
    jr::BrownoutThresholds t{3000, 2700, 50};
    CapturingSink sink;
    EXPECT_FALSE(m.initialize(t, nullptr, &sink));
}

TEST(BrownoutMonitor, InitializeRejectsBadThresholds) {
    jr::BrownoutMonitor m;
    MockPwrDriver pwr;
    CapturingSink sink;
    jr::BrownoutThresholds bad{2700, 3000, 50};  // inverted
    EXPECT_FALSE(m.initialize(bad, &pwr, &sink));
}

TEST(BrownoutMonitor, InitializeAcceptsNullSink) {
    // Sink is optional — host tests run without BBSRAM.
    jr::BrownoutMonitor m;
    MockPwrDriver pwr;
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_TRUE(m.initialize(t, &pwr, nullptr));
    EXPECT_EQ(pwr.armed_mv, 3000u);
}

TEST(BrownoutMonitor, InitializeFailsWhenDriverFailsToArm) {
    jr::BrownoutMonitor m;
    MockPwrDriver pwr;
    pwr.arm_succeeds = false;
    CapturingSink sink;
    jr::BrownoutThresholds t{3000, 2700, 50};
    EXPECT_FALSE(m.initialize(t, &pwr, &sink));
}

// ============================================================================
// MANAGER — state transitions + breadcrumb persistence.
// ============================================================================

class BrownoutMonitorTest : public ::testing::Test {
protected:
    void SetUp() override {
        ASSERT_TRUE(monitor.initialize({3000, 2700, 50}, &pwr, &sink));
    }
    jr::BrownoutMonitor monitor;
    MockPwrDriver       pwr;
    CapturingSink       sink;
};

TEST_F(BrownoutMonitorTest, NominalReadingIsSilent) {
    monitor.poll(1000, 3300);
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Nominal);
    EXPECT_EQ(sink.log.size(), 0u);
    EXPECT_EQ(monitor.total_warning_events(), 0u);
}

TEST_F(BrownoutMonitorTest, NominalToWarningEmitsBreadcrumb) {
    monitor.poll(1000, 2900);
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Warning);
    ASSERT_EQ(sink.log.size(), 1u);
    EXPECT_EQ(sink.log[0].state,      jr::BrownoutState::Warning);
    EXPECT_EQ(sink.log[0].prev_state, jr::BrownoutState::Nominal);
    EXPECT_EQ(sink.log[0].voltage_mv, 2900u);
    EXPECT_EQ(monitor.total_warning_events(),  1u);
    EXPECT_EQ(monitor.total_critical_events(), 0u);
}

TEST_F(BrownoutMonitorTest, RepeatedWarningIsDeduped) {
    monitor.poll(1000, 2900);
    monitor.poll(2000, 2950);
    monitor.poll(3000, 2880);
    EXPECT_EQ(sink.log.size(), 1u);  // single transition
    EXPECT_EQ(monitor.total_warning_events(), 1u);
}

TEST_F(BrownoutMonitorTest, CriticalTriggersResetAndBreadcrumb) {
    monitor.poll(1000, 2500);
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Critical);
    ASSERT_EQ(sink.log.size(), 1u);
    EXPECT_EQ(sink.log[0].state, jr::BrownoutState::Critical);
    EXPECT_EQ(monitor.total_critical_events(), 1u);
    EXPECT_EQ(pwr.reset_calls, 1);
}

TEST_F(BrownoutMonitorTest, NominalToCriticalDirect) {
    monitor.poll(1000, 2400);
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Critical);
    EXPECT_EQ(monitor.total_warning_events(),  0u);
    EXPECT_EQ(monitor.total_critical_events(), 1u);
}

TEST_F(BrownoutMonitorTest, RecoveryFromCritical) {
    monitor.poll(1000, 2500);   // → Critical
    monitor.poll(2000, 3500);   // → Recovered (above warning + hysteresis)
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Recovered);
    EXPECT_EQ(sink.log.size(), 2u);
    EXPECT_EQ(sink.log[1].state,      jr::BrownoutState::Recovered);
    EXPECT_EQ(sink.log[1].prev_state, jr::BrownoutState::Critical);
}

TEST_F(BrownoutMonitorTest, IrqAndPollAreEquivalent) {
    monitor.on_pvd_irq(1000, 2900);
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Warning);
    EXPECT_EQ(sink.log.size(), 1u);
}

TEST_F(BrownoutMonitorTest, LastVoltageReflectsLastReading) {
    monitor.poll(1000, 3300);
    EXPECT_EQ(monitor.last_voltage_mv(), 3300u);
    monitor.poll(2000, 2900);
    EXPECT_EQ(monitor.last_voltage_mv(), 2900u);
}

TEST_F(BrownoutMonitorTest, ResetStatsClearsCounters) {
    monitor.poll(1000, 2500);
    EXPECT_EQ(monitor.total_critical_events(), 1u);
    monitor.reset_stats();
    EXPECT_EQ(monitor.total_critical_events(), 0u);
    EXPECT_EQ(monitor.current_state(), jr::BrownoutState::Nominal);
}

TEST_F(BrownoutMonitorTest, UninitializedMonitorIgnoresReadings) {
    jr::BrownoutMonitor fresh;
    fresh.poll(1000, 1500);   // would be Critical if armed
    EXPECT_EQ(fresh.current_state(), jr::BrownoutState::Nominal);
    EXPECT_EQ(fresh.total_critical_events(), 0u);
}
