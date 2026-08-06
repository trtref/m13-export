/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/stm32/stm32_hal_registrations.cpp — STM32 platform driver registration.
//
// @req SR-HAL-DISP-002
// @req SR-HAL-DISP-005
//
// J-HAL-STM32-WIRE (2026-06-02) — see stm32_hal_registrations.hpp header
// comment for the full design rationale. In short: this TU is the
// platform-side bridge between the canonical Pixhawk-6X BSP slot ↔ driver-id
// table (embedded/boards/pixhawk-6x/default.bsp) and the
// HalDriverRegistry. Real chip wiring is board-specific; this file
// guarantees the registry+BSP dispatch path RESOLVES under
// PlatformId::STM32_{F4,L4,H7} so the audit finding F40 (silent nullptr
// in IMU/GPS/Servo channels via create_stm32_hal()) is honestly closed.

#include "stm32_hal_registrations.hpp"

#include "../hal/hal_driver_registry.hpp"
#include "../linux/linux_stubs.hpp"
#include "../linux/linux_watchdog.hpp"
#include "stm32_hal_stubs.hpp"

namespace jihad::hal::stm32 {

namespace {

// ─────────────────────────────────────────────────────────────────────
// Stub factories — each returns a fail-loud HalStatus::DEVICE_ABSENT on
// every operation. Production wiring (real chip driver + bus instance)
// is board-specific (sensor_buses_init.cpp pattern). The stubs here
// guarantee the registry+BSP dispatch path RESOLVES so consumers get a
// non-null pointer that fails the SR-HAL-001 read contract explicitly.
// ─────────────────────────────────────────────────────────────────────

std::unique_ptr<IIMU>     make_stub_imu()     { return std::make_unique<linux_impl::LinuxImuStub>(); }
std::unique_ptr<IGPS>     make_stub_gps()     { return std::make_unique<linux_impl::LinuxGpsStub>(); }
std::unique_ptr<IBaro>    make_stub_baro()    { return std::make_unique<linux_impl::LinuxBaroStub>(); }
std::unique_ptr<IMag>     make_stub_mag()     { return std::make_unique<linux_impl::LinuxMagStub>(); }
std::unique_ptr<IPitot>   make_stub_pitot()   { return std::make_unique<linux_impl::LinuxPitotStub>(); }
std::unique_ptr<ISeeker>  make_stub_seeker()  { return std::make_unique<linux_impl::LinuxSeekerStub>(); }
std::unique_ptr<IServo>   make_stub_servo()   { return std::make_unique<linux_impl::LinuxServoStub>(); }
std::unique_ptr<IMotorESC>make_stub_motor()   { return std::make_unique<linux_impl::LinuxMotorEscStub>(); }
std::unique_ptr<IPyro>    make_stub_pyro()    { return std::make_unique<linux_impl::LinuxPyroStub>(); }
std::unique_ptr<IComm>    make_stub_comm()    { return nullptr; }  // Comm has no shipping stub
std::unique_ptr<ICanBus>  make_stm32_can()    { return std::make_unique<stm32_impl::StmCan>(); }
std::unique_ptr<ISerial>  make_stm32_uart()   { return std::make_unique<stm32_impl::StmUart>(); }
std::unique_ptr<ISpi>     make_stm32_spi()    { return std::make_unique<stm32_impl::StmSpi>(); }
std::unique_ptr<IGpio>    make_stm32_gpio()   { return std::make_unique<stm32_impl::StmGpio>(); }
std::unique_ptr<IAdc>     make_stm32_adc()    { return std::make_unique<stm32_impl::StmAdc>(); }
std::unique_ptr<ITimer>   make_stm32_timer()  { return std::make_unique<stm32_impl::StmTimer>(); }
std::unique_ptr<IWatchdog>make_stub_watchdog(){ return std::make_unique<linux_impl::LinuxWatchdog>(); }

}  // namespace

std::size_t register_stm32_drivers(PlatformId platform) noexcept
{
    auto& reg = jihad::hal::HalDriverRegistry::instance();
    std::size_t n = 0;

    // ───────── Sensors (mirror embedded/boards/pixhawk-6x/default.bsp) ─────────
    //
    // IMU: 3 driver_ids (icm45686, icm42688p, bmi088) all resolve to the same
    // stub class because the registry signature can't bake a bus into a
    // captureless function pointer. The board's sensor_buses_init.cpp does
    // the real per-chip wiring (see embedded/boards/pixhawk-6x/sensor_buses_init.cpp).
    n += reg.register_imu      ("drivers_imu_icm45686_pending",  platform, &make_stub_imu);
    n += reg.register_imu      ("drivers_imu_icm42688p_pending", platform, &make_stub_imu);
    n += reg.register_imu      ("drivers_imu_bmi088_pending",    platform, &make_stub_imu);

    n += reg.register_gps      ("drivers_gps_ublox_pending",     platform, &make_stub_gps);
    n += reg.register_baro     ("drivers_baro_bmp388_pending",   platform, &make_stub_baro);
    n += reg.register_mag      ("drivers_mag_bmm150_pending",    platform, &make_stub_mag);
    n += reg.register_pitot    ("drivers_pitot_ms4525do_pending",platform, &make_stub_pitot);
    n += reg.register_seeker   ("drivers_seeker_serial_pending", platform, &make_stub_seeker);

    // ───────── Actuators ─────────
    n += reg.register_servo    ("drivers_servo_pwm_dshot_pending", platform, &make_stub_servo);
    n += reg.register_motor_esc("drivers_motor_esc_pending",       platform, &make_stub_motor);
    n += reg.register_pyro     ("drivers_pyro_shield_pending",     platform, &make_stub_pyro);

    // ───────── Comms ─────────
    // Telemetry has no Linux/STM32 stub class today — board init must wire
    // a real serial-over-UART comm driver if telemetry is required. Leave
    // the registry empty for telemetry so build_hal_from_bsp() throws an
    // explicit error if a BSP references it before a real driver is wired
    // (Rule #13 fail-loud — better than silently registering a nullptr).
    //
    // CAN + Serial use the existing host-buildable Stm* stubs.
    n += reg.register_can_bus  ("drivers_fdcan1_pending",         platform, &make_stm32_can);
    n += reg.register_serial   ("drivers_uart_raw_pending",       platform, &make_stm32_uart);

    // ───────── Low-level peripherals (Stm* stubs) ─────────
    n += reg.register_spi      ("drivers_stm32_spi_pending",      platform, &make_stm32_spi);
    n += reg.register_gpio     ("drivers_stm32_gpio_pending",     platform, &make_stm32_gpio);
    n += reg.register_adc      ("drivers_stm32_adc_pending",      platform, &make_stm32_adc);
    n += reg.register_timer    ("drivers_stm32_systick_pending",  platform, &make_stm32_timer);

    // ───────── Watchdog ─────────
    // LinuxWatchdog is the host-buildable software watchdog. A real STM32
    // build replaces this entry with an IWDG/WWDG-backed driver via a
    // dedicated registration TU (per HARDWARE_MASTER_PLAN R2.4.5).
    n += reg.register_watchdog ("drivers_watchdog_iwdg_pending",  platform, &make_stub_watchdog);

    // Silence unused warning when register_telemetry would have been called.
    (void)&make_stub_comm;

    return n;
}

}  // namespace jihad::hal::stm32
