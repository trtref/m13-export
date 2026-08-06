// SPDX-License-Identifier: Apache-2.0
// test_rate_scheduler.cpp — Track B unit tests for RateScheduler.
//
// Covers the multi-rate stride calculator: integer-divisor enforcement,
// per-stage fire predicates, defaults match Garnell tactical hierarchy.

#include <gtest/gtest.h>

#include <stdexcept>
#include <string>

#include "jihad/sim/rate_scheduler.hpp"

using namespace jihad::sim;

TEST(RateScheduler, DefaultsBuildAt1msTickWith100_200_1000Hz) {
    // Default cfg: nav 100, guidance 200, control 1000, alloc 1000.
    RateScheduler rs(RateConfig{}, 0.001);
    EXPECT_EQ(rs.nav_stride(), 10);          // 1000/100
    EXPECT_EQ(rs.guidance_stride(), 5);      // 1000/200
    EXPECT_EQ(rs.control_stride(), 1);       // 1000/1000
    EXPECT_EQ(rs.allocation_stride(), 1);    // 1000/1000
}

TEST(RateScheduler, NavTicksAtConfiguredStride) {
    RateScheduler rs(RateConfig{}, 0.001);
    EXPECT_TRUE(rs.should_tick_nav(0));   // tick 0 fires every stage
    EXPECT_FALSE(rs.should_tick_nav(1));
    EXPECT_FALSE(rs.should_tick_nav(9));
    EXPECT_TRUE(rs.should_tick_nav(10));  // 10/10 = 1 → fires
    EXPECT_TRUE(rs.should_tick_nav(20));
    EXPECT_FALSE(rs.should_tick_nav(15));
}

TEST(RateScheduler, GuidanceTicksAtConfiguredStride) {
    RateScheduler rs(RateConfig{}, 0.001);
    EXPECT_TRUE(rs.should_tick_guidance(0));
    EXPECT_FALSE(rs.should_tick_guidance(1));
    EXPECT_FALSE(rs.should_tick_guidance(4));
    EXPECT_TRUE(rs.should_tick_guidance(5));
    EXPECT_TRUE(rs.should_tick_guidance(10));
    EXPECT_TRUE(rs.should_tick_guidance(15));
}

TEST(RateScheduler, ControlAlwaysTicksWhenStrideIs1) {
    RateScheduler rs(RateConfig{}, 0.001);
    for (int i = 0; i < 25; ++i) {
        EXPECT_TRUE(rs.should_tick_control(i));
        EXPECT_TRUE(rs.should_tick_allocation(i));
    }
}

TEST(RateScheduler, ZerothTickFiresEveryStage) {
    RateScheduler rs(RateConfig{}, 0.001);
    EXPECT_TRUE(rs.should_tick_nav(0));
    EXPECT_TRUE(rs.should_tick_guidance(0));
    EXPECT_TRUE(rs.should_tick_control(0));
    EXPECT_TRUE(rs.should_tick_allocation(0));
}

TEST(RateScheduler, RejectsNonIntegerDivisorRate) {
    // 333 Hz with 1 ms ticks → ratio 1000/333 ≈ 3.003, not integer.
    RateConfig cfg;
    cfg.guidance_rate_hz = 333.0;
    EXPECT_THROW(RateScheduler(cfg, 0.001), std::invalid_argument);
}

TEST(RateScheduler, RejectsRateAboveTickRate) {
    // 2 kHz with 1 ms ticks → impossible (would need stride < 1).
    RateConfig cfg;
    cfg.control_rate_hz = 2000.0;
    EXPECT_THROW(RateScheduler(cfg, 0.001), std::invalid_argument);
}

TEST(RateScheduler, RejectsNonPositiveDtAndRates) {
    EXPECT_THROW(RateScheduler(RateConfig{}, 0.0), std::invalid_argument);
    EXPECT_THROW(RateScheduler(RateConfig{}, -0.001), std::invalid_argument);

    RateConfig cfg;
    cfg.nav_rate_hz = 0.0;
    EXPECT_THROW(RateScheduler(cfg, 0.001), std::invalid_argument);

    cfg = RateConfig{};
    cfg.guidance_rate_hz = -100.0;
    EXPECT_THROW(RateScheduler(cfg, 0.001), std::invalid_argument);
}

// J-R7.CH7.11 — the latent landmine: the default RateConfig assumes a >= 1 kHz
// tick (dt <= 1e-3). Wiring it at the 100 Hz default tick (dt=0.01) MUST fail
// loud with an ACTIONABLE message (Rule #13 / #25), not a cryptic one.
TEST(RateScheduler, DefaultConfigAtCoarseDtThrowsActionableMessage) {
    try {
        RateScheduler rs(RateConfig{}, 0.01);  // 100 Hz tick vs 200 Hz guidance
        FAIL() << "expected std::invalid_argument (200 Hz > 100 Hz tick)";
    } catch (const std::invalid_argument& e) {
        const std::string msg = e.what();
        // Names the offending stage + the failure class.
        EXPECT_NE(msg.find("guidance"), std::string::npos) << msg;
        EXPECT_NE(msg.find("exceeds the tick rate"), std::string::npos) << msg;
        // Names dt so the tick-rate relationship is visible (not cryptic).
        EXPECT_NE(msg.find("dt"), std::string::npos) << msg;
        // Offers a concrete remedy + names the default-config assumption.
        EXPECT_NE(msg.find("1 kHz tick"), std::string::npos) << msg;
        EXPECT_NE(msg.find("Fix:"), std::string::npos) << msg;
    }
}

TEST(RateScheduler, NonDivisorRateThrowsActionableMessage) {
    RateConfig cfg;
    cfg.guidance_rate_hz = 333.0;  // 1000/333 ≈ 3.003, not an integer stride
    try {
        RateScheduler rs(cfg, 0.001);
        FAIL() << "expected std::invalid_argument (333 Hz non-divisor)";
    } catch (const std::invalid_argument& e) {
        const std::string msg = e.what();
        EXPECT_NE(msg.find("does not divide"), std::string::npos) << msg;
        EXPECT_NE(msg.find("dt"), std::string::npos) << msg;
        EXPECT_NE(msg.find("Fix:"), std::string::npos) << msg;
    }
}

TEST(RateScheduler, AlternateDtRespectsRatio) {
    // 0.005 s tick (200 Hz) with 100 Hz nav → stride 2.
    RateConfig cfg;
    cfg.nav_rate_hz = 100.0;
    cfg.guidance_rate_hz = 200.0;     // matches tick rate → stride 1
    cfg.control_rate_hz = 200.0;
    cfg.allocation_rate_hz = 200.0;
    RateScheduler rs(cfg, 0.005);
    EXPECT_EQ(rs.nav_stride(), 2);
    EXPECT_EQ(rs.guidance_stride(), 1);
    EXPECT_TRUE(rs.should_tick_nav(0));
    EXPECT_FALSE(rs.should_tick_nav(1));
    EXPECT_TRUE(rs.should_tick_nav(2));
}
