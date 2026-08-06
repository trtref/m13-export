// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_hal_factory.cpp — Provides create_mock_hal().
// @req SR-HAL-002
// @req SR-HAL-004

#include "../hal/hal_factory.hpp"

#include "mock_baro.hpp"
#include "mock_comm.hpp"
#include "mock_gps.hpp"
#include "mock_imu.hpp"
#include "mock_lowlevel.hpp"
#include "mock_mag.hpp"
#include "mock_motor_esc.hpp"
#include "mock_pitot.hpp"
#include "mock_pyro.hpp"
#include "mock_seeker.hpp"
#include "mock_servo.hpp"
#include "mock_watchdog.hpp"

namespace jihad::hal {

HalBundle create_mock_hal()
{
    HalBundle b;
    b.platform = PlatformId::MOCK;

    b.imu      = std::make_unique<mock::MockIMU>();
    // Triple-IMU redundancy (Phase 9.3 — SR-FDI-003).  Two extra mocks; the
    // voter consumes all three at once.  Tests can drive each independently.
    b.imu_redundant[0] = std::make_unique<mock::MockIMU>();
    b.imu_redundant[1] = std::make_unique<mock::MockIMU>();
    b.gps      = std::make_unique<mock::MockGPS>();
    b.baro     = std::make_unique<mock::MockBaro>();
    b.mag      = std::make_unique<mock::MockMag>();
    b.pitot    = std::make_unique<mock::MockPitot>();
    b.seeker   = std::make_unique<mock::MockSeeker>();

    b.servo    = std::make_unique<mock::MockServo>();
    b.motor    = std::make_unique<mock::MockMotorESC>();
    b.pyro     = std::make_unique<mock::MockPyro>();

    b.telemetry= std::make_unique<mock::MockComm>(LinkRole::TELEMETRY_DOWNLINK);
    b.can_bus  = std::make_unique<mock::MockCanBus>();
    b.serial   = std::make_unique<mock::MockSerial>();

    b.spi      = std::make_unique<mock::MockSpi>();
    b.gpio     = std::make_unique<mock::MockGpio>();
    b.adc      = std::make_unique<mock::MockAdc>();
    b.timer    = std::make_unique<mock::MockTimer>();

    b.watchdog = std::make_unique<mock::MockWatchdog>();

    return b;
}

}  // namespace jihad::hal
