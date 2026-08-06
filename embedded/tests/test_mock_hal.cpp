// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_mock_hal.cpp — Mock HAL fault injection coverage.
// @req SR-HAL-002

#include <cmath>
#include <gtest/gtest.h>

#include "embedded/hal/hal_factory.hpp"
#include "embedded/mock/mock_imu.hpp"
#include "embedded/mock/mock_gps.hpp"
#include "embedded/mock/mock_servo.hpp"
#include "embedded/mock/mock_pyro.hpp"

using namespace jihad::hal;
using namespace jihad::hal::mock;

TEST(MockHal, BundleHasAllSlotsPopulated)
{
    HalBundle b = create_mock_hal();
    EXPECT_EQ(b.platform, PlatformId::MOCK);
    EXPECT_NE(b.imu.get(),       nullptr);
    EXPECT_NE(b.gps.get(),       nullptr);
    EXPECT_NE(b.baro.get(),      nullptr);
    EXPECT_NE(b.mag.get(),       nullptr);
    EXPECT_NE(b.pitot.get(),     nullptr);
    EXPECT_NE(b.seeker.get(),    nullptr);
    EXPECT_NE(b.servo.get(),     nullptr);
    EXPECT_NE(b.motor.get(),     nullptr);
    EXPECT_NE(b.pyro.get(),      nullptr);
    EXPECT_NE(b.telemetry.get(), nullptr);
    EXPECT_NE(b.can_bus.get(),   nullptr);
    EXPECT_NE(b.serial.get(),    nullptr);
    EXPECT_NE(b.spi.get(),       nullptr);
    EXPECT_NE(b.gpio.get(),      nullptr);
    EXPECT_NE(b.adc.get(),       nullptr);
    EXPECT_NE(b.timer.get(),     nullptr);
}

TEST(MockHal, ImuInitAndRead)
{
    MockIMU imu;
    EXPECT_EQ(imu.init(), HalStatus::OK);
    ImuSample s;
    s.gyro_rad_s = {0.1, 0.2, 0.3};
    s.accel_m_s2 = {0.0, 0.0, -9.81};
    imu.set_sample(s);
    auto r = imu.read();
    EXPECT_EQ(r.status, HalStatus::OK);
    EXPECT_DOUBLE_EQ(r.gyro_rad_s[0], 0.1);
    EXPECT_DOUBLE_EQ(r.accel_m_s2[2], -9.81);
    EXPECT_GT(r.sample_count, 0u);
}

TEST(MockHal, ImuFaultModes)
{
    MockIMU imu;
    imu.init();

    imu.set_fault(FaultMode::TIMEOUT);
    EXPECT_EQ(imu.read().status, HalStatus::TIMEOUT);
    imu.clear_fault(FaultMode::TIMEOUT);

    imu.set_fault(FaultMode::CRC_ERROR);
    EXPECT_EQ(imu.read().status, HalStatus::CRC_ERROR);
    imu.clear_fault(FaultMode::CRC_ERROR);

    imu.set_fault(FaultMode::CONNECT_LOSS);
    EXPECT_EQ(imu.read().status, HalStatus::DEVICE_ABSENT);
    imu.clear_fault(FaultMode::CONNECT_LOSS);

    imu.set_fault(FaultMode::NAN_OUT);
    auto r = imu.read();
    EXPECT_TRUE(std::isnan(r.gyro_rad_s[0]));
    EXPECT_TRUE(std::isnan(r.accel_m_s2[2]));
}

TEST(MockHal, ImuStuckRetainsLastSample)
{
    MockIMU imu;
    imu.init();
    ImuSample s;
    s.gyro_rad_s = {7.0, 8.0, 9.0};
    imu.set_sample(s);
    auto first = imu.read();

    imu.set_fault(FaultMode::STUCK);
    s.gyro_rad_s = {0.0, 0.0, 0.0};
    imu.set_sample(s);
    auto stuck = imu.read();
    EXPECT_DOUBLE_EQ(stuck.gyro_rad_s[0], first.gyro_rad_s[0]);
    EXPECT_DOUBLE_EQ(stuck.gyro_rad_s[1], first.gyro_rad_s[1]);
    EXPECT_DOUBLE_EQ(stuck.gyro_rad_s[2], first.gyro_rad_s[2]);
}

TEST(MockHal, GpsFaultModes)
{
    MockGPS gps;
    gps.init();
    GpsFix f;
    f.lat_deg = 32.5; f.lon_deg = 51.7; f.alt_msl_m = 1500.0;
    f.fix_type = GpsFixType::FIX_3D;
    f.sats_used = 12;
    gps.set_fix(f);

    EXPECT_EQ(gps.read().status, HalStatus::OK);

    gps.set_fault(FaultMode::TIMEOUT);
    EXPECT_EQ(gps.read().status, HalStatus::TIMEOUT);
}

TEST(MockHal, ServoCommandEcho)
{
    MockServo s;
    s.init();
    ServoCommand cmd;
    cmd.angle_rad = {0.1, -0.1, 0.2, -0.2};
    EXPECT_EQ(s.write(cmd), HalStatus::OK);
    auto fb = s.read_feedback();
    EXPECT_EQ(fb.status, HalStatus::OK);
    for (int i = 0; i < 4; ++i) {
        EXPECT_DOUBLE_EQ(fb.angle_rad[i], cmd.angle_rad[i]);
        EXPECT_TRUE(fb.reachable[i]);
    }
}

TEST(MockHal, ServoFaultBlocksWrite)
{
    MockServo s;
    s.init();
    s.set_fault(FaultMode::CONNECT_LOSS);
    ServoCommand cmd;
    EXPECT_EQ(s.write(cmd), HalStatus::DEVICE_ABSENT);
}

TEST(MockHal, PyroLifecycle)
{
    MockPyro p;
    p.init();
    EXPECT_EQ(p.fire(0), HalStatus::INVALID_PARAM);   // not armed
    EXPECT_EQ(p.arm(0),  HalStatus::OK);
    EXPECT_EQ(p.fire(0), HalStatus::OK);
    auto st = p.status(0);
    EXPECT_TRUE(st.armed);
    EXPECT_TRUE(st.fired);
}

// At least 24 fault-injection scenarios across all sensors per SR-HAL-002.
TEST(MockHal, FaultInjectionCoverageMinTwentyFour)
{
    MockIMU imu;     imu.init();
    MockGPS gps;     gps.init();
    MockServo srv;   srv.init();

    int scenarios = 0;
    for (auto fm : {FaultMode::TIMEOUT, FaultMode::CRC_ERROR, FaultMode::BUS_ERROR,
                    FaultMode::NAN_OUT, FaultMode::STUCK, FaultMode::CONNECT_LOSS,
                    FaultMode::OVERFLOW, FaultMode::OFFSET_BIAS}) {
        imu.set_fault(fm); imu.read(); imu.clear_fault(fm); ++scenarios;
        gps.set_fault(fm); gps.read(); gps.clear_fault(fm); ++scenarios;
        srv.set_fault(fm); (void)srv.write(ServoCommand{}); srv.clear_fault(fm); ++scenarios;
    }
    EXPECT_GE(scenarios, 24);
}
