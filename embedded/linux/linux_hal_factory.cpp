// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_hal_factory.cpp — Provides create_linux_hal().
// @req SR-HAL-001
// @req SR-HAL-004

#include "../hal/hal_factory.hpp"
#include "../hal/hal_bus_config.hpp"

#include "linux_can.hpp"
#include "linux_comm_serial.hpp"
#include "linux_gpio.hpp"
#include "linux_gps_ubx.hpp"
#include "linux_imu_serial.hpp"
#include "linux_serial.hpp"
#include "linux_servo_canopen.hpp"
#include "linux_spi.hpp"
#include "linux_stubs.hpp"
#include "linux_timer.hpp"
#include "linux_watchdog.hpp"

namespace jihad::hal {

HalBundle create_linux_hal()
{
    HalBundle b;
    b.platform = PlatformId::LINUX;

    using namespace jihad::hal::config::linux_defaults;

    b.imu      = std::make_unique<linux_impl::LinuxImuSerial>("/dev/ttyUSB0", 38400);
    b.gps      = std::make_unique<linux_impl::LinuxGpsUbx>(UART_GPS, 115200);
    b.baro     = std::make_unique<linux_impl::LinuxBaroStub>();
    b.mag      = std::make_unique<linux_impl::LinuxMagStub>();
    b.pitot    = std::make_unique<linux_impl::LinuxPitotStub>();
    b.seeker   = std::make_unique<linux_impl::LinuxSeekerStub>();

    b.servo    = std::make_unique<linux_impl::LinuxServoCanopen>(CAN_INTERFACE);
    b.motor    = std::make_unique<linux_impl::LinuxMotorEscStub>();
    b.pyro     = std::make_unique<linux_impl::LinuxPyroStub>();

    b.telemetry= std::make_unique<linux_impl::LinuxCommSerial>(UART_TELEM, 115200,
                                                               LinkRole::TELEMETRY_DOWNLINK);
    b.can_bus  = std::make_unique<linux_impl::LinuxCanBus>(CAN_INTERFACE);
    b.serial   = std::make_unique<linux_impl::LinuxSerial>();

    b.spi      = std::make_unique<linux_impl::LinuxSpi>();
    b.gpio     = std::make_unique<linux_impl::LinuxGpio>();
    b.adc      = std::make_unique<linux_impl::LinuxAdcStub>();
    b.timer    = std::make_unique<linux_impl::LinuxTimer>();

    b.watchdog = std::make_unique<linux_impl::LinuxWatchdog>();

    return b;
}

}  // namespace jihad::hal
