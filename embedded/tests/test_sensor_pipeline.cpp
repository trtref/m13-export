// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-005

#include <gtest/gtest.h>

#include "embedded/bus/sensor_pipeline.hpp"
#include "embedded/hal/hal_factory.hpp"
#include "embedded/mock/mock_imu.hpp"
#include "embedded/mock/mock_servo.hpp"

using namespace jihad::hal;
using namespace jihad::bus;

namespace {

struct PipelineUserData {
    bool nav_called {false};
    bool guidance_called {false};
    bool control_called {false};
    bool allocate_called {false};
    ServoCommand last_cmd;
};

void update_nav(const ImuSample&, const GpsFix&, const BaroSample&, void* ud)
{ static_cast<PipelineUserData*>(ud)->nav_called = true; }
void compute_guidance(void* ud)
{ static_cast<PipelineUserData*>(ud)->guidance_called = true; }
void compute_control(void* ud)
{ static_cast<PipelineUserData*>(ud)->control_called = true; }
void allocate(ServoCommand* out, void* ud)
{
    auto* p = static_cast<PipelineUserData*>(ud);
    p->allocate_called = true;
    out->angle_rad = {0.05, -0.05, 0.10, -0.10};
    p->last_cmd = *out;
}

}  // namespace

TEST(SensorPipeline, OneStepHitsAllHooks)
{
    HalBundle bundle = create_mock_hal();
    bundle.imu->init();
    bundle.servo->init();

    PipelineHooks hooks;
    PipelineUserData ud;
    hooks.update_nav       = update_nav;
    hooks.compute_guidance = compute_guidance;
    hooks.compute_control  = compute_control;
    hooks.allocate         = allocate;
    hooks.user_data        = &ud;

    SensorPipeline p(bundle);
    p.set_hooks(hooks);
    auto r = p.step();

    EXPECT_TRUE(ud.nav_called);
    EXPECT_TRUE(ud.guidance_called);
    EXPECT_TRUE(ud.control_called);
    EXPECT_TRUE(ud.allocate_called);
    EXPECT_EQ(r.cycle, 1u);

    auto fb = bundle.servo->read_feedback();
    EXPECT_DOUBLE_EQ(fb.angle_rad[0], 0.05);
    EXPECT_DOUBLE_EQ(fb.angle_rad[3], -0.10);
}

TEST(SensorPipeline, CycleCounterIncrements)
{
    HalBundle bundle = create_mock_hal();
    bundle.imu->init();
    bundle.servo->init();
    SensorPipeline p(bundle);
    PipelineHooks h; p.set_hooks(h);
    p.step(); p.step(); p.step();
    EXPECT_EQ(p.cycle(), 3u);
}
