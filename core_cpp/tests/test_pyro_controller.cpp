// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_pyro_controller.cpp
// @req SR-HW-IGNITER-001

#include <gtest/gtest.h>

#include "jihad/safety/pyro_controller.hpp"

namespace js = jihad::safety;

// ============================================================================
// Mocks
// ============================================================================

class MockPyroDriver : public js::IPyroDriver {
public:
    js::InterlockVote      vote        {true, true, true};
    js::ContinuityReading  reading     {1500, true};
    bool                   fire_succeeds = true;
    int                    fire_calls    = 0;
    int                    safe_calls    = 0;
    uint32_t               last_pulse_us = 0;

    js::InterlockVote read_interlock() noexcept override { return vote; }
    js::ContinuityReading run_continuity_check() noexcept override { return reading; }
    bool fire_pulse(uint32_t us) noexcept override {
        ++fire_calls; last_pulse_us = us; return fire_succeeds;
    }
    void drive_safe() noexcept override { ++safe_calls; }
};

struct CapturingAudit : public js::IPyroAuditSink {
    int  arm_calls = 0;
    int  attempt_calls = 0;
    int  success_calls = 0;
    js::FireRefusalCode last_attempt = js::FireRefusalCode::None;
    void on_arm(uint64_t, const js::InterlockVote&) noexcept override { ++arm_calls; }
    void on_fire_attempt(uint64_t, js::FireRefusalCode r) noexcept override {
        ++attempt_calls; last_attempt = r;
    }
    void on_fire_success(uint64_t, uint32_t) noexcept override { ++success_calls; }
};

// ============================================================================
// Pure-LOGIC tests
// ============================================================================

TEST(PyroLogic, ValidateConfigDefaults) {
    EXPECT_TRUE(js::validate_pyro_config({}));
}

TEST(PyroLogic, ValidateConfigRejectsZeroMinPulse) {
    js::PyroConfig c{}; c.fire_pulse_min_us = 0;
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroLogic, ValidateConfigRejectsMaxLessThanMin) {
    js::PyroConfig c{}; c.fire_pulse_min_us = 100; c.fire_pulse_max_us = 50;
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroLogic, ValidateConfigRejectsContinuityInverted) {
    js::PyroConfig c{}; c.continuity_lo_milliohms = 5000; c.continuity_hi_milliohms = 200;
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroLogic, InterlockVoteRequiresThreeOfThree) {
    EXPECT_TRUE (js::evaluate_interlock_vote({true,  true,  true}));
    EXPECT_FALSE(js::evaluate_interlock_vote({true,  true,  false}));
    EXPECT_FALSE(js::evaluate_interlock_vote({true,  false, true}));
    EXPECT_FALSE(js::evaluate_interlock_vote({false, true,  true}));
    EXPECT_FALSE(js::evaluate_interlock_vote({false, false, false}));
}

TEST(PyroLogic, ContinuityClassifyHonoursWindow) {
    js::PyroConfig c{};   // 200..5000 mΩ
    EXPECT_TRUE (js::classify_continuity({1000, true},  c));
    EXPECT_FALSE(js::classify_continuity({100,  true},  c));     // below
    EXPECT_FALSE(js::classify_continuity({6000, true},  c));     // above
    EXPECT_FALSE(js::classify_continuity({1000, false}, c));     // out_of_range
}

TEST(PyroLogic, FireAuthFlagsEachRefusalCode) {
    js::PyroConfig c{};
    js::FireAuthInputs in;
    in.now_us = 1'000'000; in.auth_granted_at_us = 1'000'000;

    in.armed = false; in.interlock_ok = true; in.launch_auth_ok = true;
    in.continuity_ok = true; in.not_already_fired = true;
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::NotArmed);

    in.armed = true; in.interlock_ok = false;
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::InterlockVoteFailed);

    in.interlock_ok = true; in.launch_auth_ok = false;
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::LaunchAuthorityMissing);

    in.launch_auth_ok = true; in.continuity_ok = false;
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::ContinuityFault);

    in.continuity_ok = true; in.not_already_fired = false;
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::AlreadyFired);
}

TEST(PyroLogic, FireAuthRejectsStaleAuthorization) {
    js::PyroConfig c{}; c.auth_max_age_us = 30'000'000;
    js::FireAuthInputs in;
    in.armed = in.interlock_ok = in.launch_auth_ok = in.continuity_ok = in.not_already_fired = true;
    in.auth_granted_at_us = 1'000'000;
    in.now_us             = 1'000'000 + 30'000'001;
    EXPECT_EQ(js::is_fire_authorized(in, c),
              js::FireRefusalCode::StaleAuthorization);
}

TEST(PyroLogic, FireAuthAcceptsHappyPath) {
    js::PyroConfig c{};
    js::FireAuthInputs in;
    in.armed = in.interlock_ok = in.launch_auth_ok = in.continuity_ok = in.not_already_fired = true;
    in.now_us = 1'000'000; in.auth_granted_at_us = 1'000'000;
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::None);
}

TEST(PyroLogic, ComputePulseClampsToWindow) {
    js::PyroConfig c{};   // 50_000..250_000
    EXPECT_EQ(js::compute_min_fire_pulse_us(10'000,  c), 50'000u);
    EXPECT_EQ(js::compute_min_fire_pulse_us(100'000, c), 100'000u);
    EXPECT_EQ(js::compute_min_fire_pulse_us(1'000'000, c), 250'000u);
}

// ============================================================================
// MANAGER tests
// ============================================================================

class PyroFixture : public ::testing::Test {
protected:
    void SetUp() override {
        ASSERT_TRUE(controller.initialize({}, &drv, &audit));
    }
    js::PyroController controller;
    MockPyroDriver     drv;
    CapturingAudit     audit;
};

TEST_F(PyroFixture, InitializeDrivesSafe) {
    EXPECT_GE(drv.safe_calls, 1);
    EXPECT_EQ(controller.current_state(), js::PyroState::Safed);
    EXPECT_FALSE(controller.is_armed());
    EXPECT_FALSE(controller.is_fired());
}

TEST_F(PyroFixture, InitializeRejectsNullDriver) {
    js::PyroController c2;
    EXPECT_FALSE(c2.initialize({}, nullptr, &audit));
}

TEST_F(PyroFixture, InitializeRejectsBadConfig) {
    js::PyroController c2;
    js::PyroConfig bad; bad.fire_pulse_min_us = 0;
    EXPECT_FALSE(c2.initialize(bad, &drv, &audit));
}

TEST_F(PyroFixture, ArmHonoursInterlockVote) {
    drv.vote = {true, true, false};   // shorting plug not removed
    EXPECT_FALSE(controller.arm(1000));
    EXPECT_EQ(controller.current_state(), js::PyroState::Safed);
    EXPECT_EQ(controller.stats().interlock_breaks, 1u);
    EXPECT_EQ(audit.arm_calls, 0);

    drv.vote = {true, true, true};
    EXPECT_TRUE(controller.arm(2000));
    EXPECT_TRUE(controller.is_armed());
    EXPECT_EQ(controller.stats().arm_count, 1u);
    EXPECT_EQ(audit.arm_calls, 1);
}

TEST_F(PyroFixture, ContinuityCheckOnlyWhenArmed) {
    EXPECT_FALSE(controller.check_continuity(1000));   // not armed yet
    controller.arm(2000);
    EXPECT_TRUE(controller.check_continuity(3000));
    EXPECT_EQ(controller.current_state(), js::PyroState::Armed);
}

TEST_F(PyroFixture, ContinuityFailMovesToFault) {
    controller.arm(1000);
    drv.reading = {50, true};   // below 200 mΩ window
    EXPECT_FALSE(controller.check_continuity(2000));
    EXPECT_EQ(controller.current_state(), js::PyroState::Fault);
    EXPECT_EQ(controller.stats().continuity_failures, 1u);
}

TEST_F(PyroFixture, FireRefusedWhenNotArmed) {
    EXPECT_EQ(controller.fire(1000, 100'000), js::FireRefusalCode::NotArmed);
    EXPECT_EQ(audit.last_attempt, js::FireRefusalCode::NotArmed);
    EXPECT_EQ(controller.stats().fire_refused_count, 1u);
}

TEST_F(PyroFixture, FireRefusedWithoutLaunchAuthority) {
    controller.arm(1000);
    controller.check_continuity(2000);
    EXPECT_EQ(controller.fire(3000, 100'000),
              js::FireRefusalCode::LaunchAuthorityMissing);
}

TEST_F(PyroFixture, FireRefusedWithoutContinuity) {
    controller.arm(1000);
    // Skip continuity check.
    controller.mark_launch_authority(2000);
    EXPECT_EQ(controller.fire(3000, 100'000),
              js::FireRefusalCode::ContinuityFault);
}

TEST_F(PyroFixture, FireSuccessHappyPath) {
    controller.arm(1000);
    EXPECT_TRUE(controller.check_continuity(2000));
    controller.mark_launch_authority(3000);
    EXPECT_EQ(controller.fire(4000, 100'000), js::FireRefusalCode::None);
    EXPECT_TRUE(controller.is_fired());
    EXPECT_EQ(drv.fire_calls, 1);
    EXPECT_EQ(drv.last_pulse_us, 100'000u);
    EXPECT_GE(drv.safe_calls, 2);   // init + post-fire
    EXPECT_EQ(controller.current_state(), js::PyroState::Fired);
    EXPECT_EQ(audit.success_calls, 1);
}

TEST_F(PyroFixture, FirePulseClampedToConfigWindow) {
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    controller.fire(4000, 5'000);   // below min
    EXPECT_EQ(drv.last_pulse_us, 50'000u);
}

TEST_F(PyroFixture, AlreadyFiredIsSticky) {
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    EXPECT_EQ(controller.fire(4000, 100'000), js::FireRefusalCode::None);
    // Second fire — sticky AlreadyFired.
    EXPECT_EQ(controller.fire(5000, 100'000), js::FireRefusalCode::AlreadyFired);
    EXPECT_EQ(drv.fire_calls, 1);   // no second pulse
}

TEST_F(PyroFixture, VendorDriverFaultMovesToFault) {
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    drv.fire_succeeds = false;
    EXPECT_EQ(controller.fire(4000, 100'000),
              js::FireRefusalCode::VendorDriverFault);
    EXPECT_EQ(controller.current_state(), js::PyroState::Fault);
    EXPECT_FALSE(controller.is_fired());
}

TEST_F(PyroFixture, DisarmReturnsToSafed) {
    controller.arm(1000);
    controller.disarm(1500);
    EXPECT_EQ(controller.current_state(), js::PyroState::Safed);
    EXPECT_FALSE(controller.is_armed());
}

TEST_F(PyroFixture, ResetClearsFiredAndCounters) {
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    controller.fire(4000, 100'000);
    EXPECT_TRUE(controller.is_fired());
    controller.reset();
    EXPECT_FALSE(controller.is_fired());
    EXPECT_EQ(controller.current_state(), js::PyroState::Safed);
    EXPECT_EQ(controller.stats().fire_count, 0u);
}

TEST_F(PyroFixture, CannotReArmAfterFire) {
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    controller.fire(4000, 100'000);
    EXPECT_FALSE(controller.arm(5000));
}

TEST_F(PyroFixture, StaleAuthorizationRefusesFire) {
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    // Default auth window 30 s. Fire 31 s later.
    EXPECT_EQ(controller.fire(3000ULL + 31'000'000ULL, 100'000),
              js::FireRefusalCode::StaleAuthorization);
}

// ============================================================================
// J-R2.5.5 — branch-coverage gap fillers (validate_pyro_config edge cases,
// null audit, uninitialized paths, fire-already-fired audit branch).
// ============================================================================

TEST(PyroLogicGap, ValidateConfigRejectsPulseMaxAboveSecond) {
    // Hits `if (c.fire_pulse_max_us > 1'000'000) return false;`
    js::PyroConfig c{}; c.fire_pulse_max_us = 1'500'000;
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroLogicGap, ValidateConfigRejectsZeroContinuityLo) {
    // Hits `if (c.continuity_lo_milliohms == 0) return false;`
    js::PyroConfig c{}; c.continuity_lo_milliohms = 0;
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroLogicGap, ValidateConfigRejectsZeroAuthMaxAge) {
    // Hits `if (c.auth_max_age_us == 0) return false;`
    js::PyroConfig c{}; c.auth_max_age_us = 0;
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroManagerGap, MethodsBeforeInitAreNoOpsOrRefusals) {
    // arm() / check_continuity() / fire() / disarm() / reset() must each
    // reach their `!initialized_` branch.
    js::PyroController c2;
    EXPECT_FALSE(c2.arm(1000));
    EXPECT_FALSE(c2.check_continuity(1000));
    EXPECT_EQ(c2.fire(1000, 100'000), js::FireRefusalCode::ConfigInvalid);
    c2.disarm(1000);                 // must not crash
    c2.reset();                      // hits `driver_ != nullptr` false branch
    EXPECT_EQ(c2.current_state(), js::PyroState::Safed);
}

TEST(PyroManagerGap, ArmWhilePreviouslyArmedAndInterlockLost) {
    // Hits the `if (current_state() == PyroState::Armed) set_state_(Safed);`
    // branch inside arm() when re-arming and the vote drops.
    js::PyroController c2;
    MockPyroDriver     drv;
    CapturingAudit     audit;
    ASSERT_TRUE(c2.initialize({}, &drv, &audit));
    drv.vote = {true, true, true};
    ASSERT_TRUE(c2.arm(1000));
    EXPECT_TRUE(c2.is_armed());
    // Now lose the vote and re-arm — must drop to Safed via the inner branch.
    drv.vote = {true, true, false};
    EXPECT_FALSE(c2.arm(2000));
    EXPECT_EQ(c2.current_state(), js::PyroState::Safed);
    EXPECT_EQ(c2.stats().interlock_breaks, 1u);
}

class NullAuditPyroFixture : public ::testing::Test {
protected:
    void SetUp() override {
        ASSERT_TRUE(controller.initialize({}, &drv, /*audit=*/nullptr));
    }
    js::PyroController controller;
    MockPyroDriver     drv;
};

TEST_F(NullAuditPyroFixture, ArmFireFullCycleNullAudit) {
    drv.vote = {true, true, true};
    ASSERT_TRUE(controller.arm(1000));
    ASSERT_TRUE(controller.check_continuity(2000));
    controller.mark_launch_authority(3000);
    EXPECT_EQ(controller.fire(4000, 100'000), js::FireRefusalCode::None);
    EXPECT_TRUE(controller.is_fired());
}

TEST_F(NullAuditPyroFixture, FireAlreadyFiredNullAudit) {
    drv.vote = {true, true, true};
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    ASSERT_EQ(controller.fire(4000, 100'000), js::FireRefusalCode::None);
    // Second fire — hits AlreadyFired audit branch with audit=null.
    EXPECT_EQ(controller.fire(5000, 100'000), js::FireRefusalCode::AlreadyFired);
}

TEST_F(NullAuditPyroFixture, FireRefusedNotArmedNullAudit) {
    EXPECT_EQ(controller.fire(1000, 100'000), js::FireRefusalCode::NotArmed);
}

TEST_F(NullAuditPyroFixture, VendorDriverFaultNullAudit) {
    drv.vote = {true, true, true};
    drv.fire_succeeds = false;
    controller.arm(1000);
    controller.check_continuity(2000);
    controller.mark_launch_authority(3000);
    EXPECT_EQ(controller.fire(4000, 100'000),
              js::FireRefusalCode::VendorDriverFault);
}

// ============================================================================
// Mutation-surfaced boundary tests (2026-06-02 campaign).
// MCDC drove every branch true/false but never with the operands EQUAL, so
// an off-by-one edit (< vs <=, > vs >=) on these safety guards was invisible
// to the suite. Each test pins the exact boundary value so the mutant dies.
// ============================================================================

TEST(PyroLogicBoundary, ValidateConfigAcceptsMaxEqualsMin) {
    // pyro_controller.cpp:19  `fire_pulse_max < fire_pulse_min`
    // A degenerate (max == min) pulse window is legal — must stay VALID.
    js::PyroConfig c{};
    c.fire_pulse_min_us = 50'000;
    c.fire_pulse_max_us = 50'000;            // == min
    EXPECT_TRUE(js::validate_pyro_config(c));
}

TEST(PyroLogicBoundary, ValidateConfigAcceptsPulseMaxAtOneSecondCeiling) {
    // pyro_controller.cpp:20  `fire_pulse_max > 1'000'000`
    // Exactly 1 s is allowed; only strictly > 1 s is rejected.
    js::PyroConfig c{};
    c.fire_pulse_max_us = 1'000'000;         // == ceiling
    EXPECT_TRUE(js::validate_pyro_config(c));
}

TEST(PyroLogicBoundary, ValidateConfigRejectsContinuityHiEqualsLo) {
    // pyro_controller.cpp:22  `continuity_hi <= continuity_lo`
    // A zero-width continuity window (hi == lo) is rejected.
    js::PyroConfig c{};
    c.continuity_lo_milliohms = 1000;
    c.continuity_hi_milliohms = 1000;        // == lo
    EXPECT_FALSE(js::validate_pyro_config(c));
}

TEST(PyroLogicBoundary, ContinuityAcceptsResistanceAtLowEdge) {
    // pyro_controller.cpp:35  `resistance >= continuity_lo`
    js::PyroConfig c{};                       // lo == 200
    EXPECT_TRUE(js::classify_continuity({200, true}, c));    // == lo
}

TEST(PyroLogicBoundary, ContinuityAcceptsResistanceAtHighEdge) {
    // pyro_controller.cpp:36  `resistance <= continuity_hi`
    js::PyroConfig c{};                       // hi == 5000
    EXPECT_TRUE(js::classify_continuity({5000, true}, c));   // == hi
}

TEST(PyroLogicBoundary, FireAuthAcceptsAuthorizationAtExactMaxAge) {
    // pyro_controller.cpp:48  `(now_us - auth_granted_at_us) > auth_max_age_us`
    // Age EXACTLY == auth_max_age_us is still fresh; only strictly older stales.
    js::PyroConfig c{};                       // auth_max_age_us == 30 s
    js::FireAuthInputs in;
    in.armed = in.interlock_ok = in.launch_auth_ok =
        in.continuity_ok = in.not_already_fired = true;
    in.auth_granted_at_us = 1'000'000;
    in.now_us             = 1'000'000 + 30'000'000;   // age == max_age
    EXPECT_EQ(js::is_fire_authorized(in, c), js::FireRefusalCode::None);
}
