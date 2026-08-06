// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-004

#include <gtest/gtest.h>

#include "embedded/hal/hal_factory.hpp"

using namespace jihad::hal;

TEST(HalFactory, MockAlwaysAvailable)
{
    auto b = create_hal(PlatformId::MOCK);
    EXPECT_EQ(b.platform, PlatformId::MOCK);
    EXPECT_NE(b.imu.get(), nullptr);
    EXPECT_NE(b.timer.get(), nullptr);
}

TEST(HalFactory, LinuxBundleHasTimer)
{
    auto b = create_hal(PlatformId::LINUX);
    // Linux implementation guarded by JIHAD_HAL_LINUX; if unavailable falls
    // back to mock.
    EXPECT_NE(b.timer.get(), nullptr);
}

TEST(HalFactory, Stm32BundleNeverNullTimer)
{
    auto b = create_hal(PlatformId::STM32_H7);
    EXPECT_NE(b.timer.get(), nullptr);
}

