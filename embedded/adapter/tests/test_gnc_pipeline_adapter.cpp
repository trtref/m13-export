// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/adapter/tests/test_gnc_pipeline_adapter.cpp
// @req SR-HAL-005
// @req SR-PER-005
//
// Smoke + integration test for the GNC ↔ HAL adapter.

#include <cmath>
#include <memory>
#include <gtest/gtest.h>

#include "embedded/adapter/gnc_pipeline_adapter.hpp"
#include "embedded/bus/sensor_pipeline.hpp"
#include "embedded/hal/hal_factory.hpp"
#include "embedded/mock/mock_imu.hpp"
#include "embedded/mock/mock_servo.hpp"

#include "jihad/gnc/navigation.hpp"
#include "jihad/gnc/guidance.hpp"
#include "jihad/gnc/control.hpp"
#include "jihad/gnc/allocation.hpp"

using namespace jihad;
using namespace jihad::adapter;

namespace {

// Tiny stub guidance: requests a constant attitude.
class ZeroGuidance : public gnc::GuidanceLaw {
public:
    gnc::GuidanceCmd compute(const gnc::NavState&,
                              const std::optional<gnc::TargetState>&,
                              int) override
    {
        gnc::GuidanceCmd cmd;
        cmd.mode = gnc::MissionMode::Standby;
        return cmd;
    }
};

}  // namespace

TEST(GncAdapter, BuildsHooksAndStepsWithoutCrash)
{
    auto hal = hal::create_mock_hal();
    hal.imu->init();
    hal.gps->init();
    hal.baro->init();
    hal.servo->init();

    // Provide a known IMU sample so update_nav has data.
    hal::ImuSample imu;
    imu.gyro_rad_s  = {0.01, -0.02, 0.03};
    imu.accel_m_s2  = {0.1, 0.2, -9.8};
    imu.timestamp_us = 1'000'000;
    static_cast<hal::mock::MockIMU*>(hal.imu.get())->set_sample(imu);

    auto nav    = std::make_shared<gnc::TruthNavigation>();
    auto guid   = std::make_shared<ZeroGuidance>();
    auto ctrl   = std::make_shared<gnc::PassthroughAutopilot>();
    auto alloc  = std::make_shared<gnc::BallisticPassthroughAllocator>(
                       Vector4(0.0, 0.0, 0.0, 0.0));

    GncPipelineAdapter adapter(nav, guid, ctrl, alloc);

    bus::SensorPipeline pipeline(hal);
    pipeline.set_hooks(adapter.hooks());

    auto r = pipeline.step();
    EXPECT_EQ(r.status, hal::HalStatus::OK);
    EXPECT_EQ(r.cycle, 1u);
    EXPECT_EQ(adapter.cycle(), 1u);

    auto fb = hal.servo->read_feedback();
    EXPECT_EQ(fb.status, hal::HalStatus::OK);
}

TEST(GncAdapter, AccumulatesCyclesAndPushesServoCommands)
{
    auto hal = hal::create_mock_hal();
    hal.imu->init();
    hal.gps->init();
    hal.baro->init();
    hal.servo->init();

    auto nav    = std::make_shared<gnc::TruthNavigation>();
    auto guid   = std::make_shared<ZeroGuidance>();
    auto ctrl   = std::make_shared<gnc::PassthroughAutopilot>();
    auto alloc  = std::make_shared<gnc::BallisticPassthroughAllocator>(
                       Vector4(0.05, -0.05, 0.10, -0.10));

    GncPipelineAdapter adapter(nav, guid, ctrl, alloc);

    bus::SensorPipeline pipeline(hal);
    pipeline.set_hooks(adapter.hooks());

    for (int i = 0; i < 25; ++i) pipeline.step();
    EXPECT_EQ(adapter.cycle(), 25u);

    auto fb = hal.servo->read_feedback();
    EXPECT_NEAR(fb.angle_rad[0],  0.05, 1e-9);
    EXPECT_NEAR(fb.angle_rad[1], -0.05, 1e-9);
    EXPECT_NEAR(fb.angle_rad[2],  0.10, 1e-9);
    EXPECT_NEAR(fb.angle_rad[3], -0.10, 1e-9);
}

TEST(GncAdapter, TargetAndPhaseUpdateBetweenSteps)
{
    auto hal = hal::create_mock_hal();
    hal.imu->init(); hal.gps->init(); hal.baro->init(); hal.servo->init();

    auto nav    = std::make_shared<gnc::TruthNavigation>();
    auto guid   = std::make_shared<ZeroGuidance>();
    auto ctrl   = std::make_shared<gnc::PassthroughAutopilot>();
    auto alloc  = std::make_shared<gnc::BallisticPassthroughAllocator>(
                       Vector4::Zero());

    GncPipelineAdapter adapter(nav, guid, ctrl, alloc);
    bus::SensorPipeline pipeline(hal);
    pipeline.set_hooks(adapter.hooks());

    pipeline.step();
    EXPECT_EQ(adapter.last_nav_state().flight_phase, 0);
    EXPECT_FALSE(adapter.last_nav_state().has_previous_q_dynamic_pa);
    EXPECT_DOUBLE_EQ(adapter.last_nav_state().previous_q_dynamic_pa, 0.0);

    adapter.set_flight_phase(2);
    pipeline.step();
    EXPECT_EQ(adapter.last_nav_state().flight_phase, 2);
    EXPECT_TRUE(adapter.last_nav_state().has_previous_q_dynamic_pa);
    EXPECT_TRUE(
        std::isfinite(adapter.last_nav_state().previous_q_dynamic_pa));
    EXPECT_GE(adapter.last_nav_state().previous_q_dynamic_pa, 0.0);

    gnc::TargetState t; t.lat = 32.0; t.lon = 51.0; t.alt = 0.0;
    adapter.set_target(t);
    pipeline.step();   // must not crash with target set
    EXPECT_EQ(adapter.cycle(), 3u);
}
