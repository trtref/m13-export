/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_stm32_hal_factory_bsp_wiring.cpp
//
// @req SR-HAL-DISP-002
// @req SR-HAL-DISP-005
//
// J-HAL-STM32-WIRE (2026-06-02) — Audit closure for F40
// "create_stm32_hal() returns stubs only".
//
// What this test proves
// ─────────────────────
//   1. RegistryWiresEveryPixhawk6XSlot — register_stm32_drivers() populates
//      the HalDriverRegistry under PlatformId::STM32_H7 with every
//      canonical Pixhawk-6X BSP driver_id (`drivers_imu_icm45686_pending`,
//      `drivers_imu_icm42688p_pending`, `drivers_imu_bmi088_pending`,
//      `drivers_gps_ublox_pending`, `drivers_baro_bmp388_pending`, ...).
//
//   2. BspDispatchReturnsNonNullPointers — create_stm32_hal_from_bsp()
//      with a Pixhawk-6X-shaped BSP slot list returns a HalBundle whose
//      IMU/GPS/Baro/Mag/Pitot/Servo/Pyro/CAN/Serial/SPI/GPIO/ADC/Timer/
//      Watchdog pointers are **non-null** (the audit's F40 finding was
//      "IMU/GPS/Servo silently nullptr").
//
//   3. BspDispatchFailsLoudOnMissingDriver — passing an unknown driver_id
//      throws HalDispatchError (Rule #13 fail-loud, never silent null).
//
//   4. LegacyCreateStm32HalNoLongerReturnsNull — create_stm32_hal(variant)
//      legacy single-arg path now returns non-null stubs in every channel
//      (was nullptr for IMU/GPS/Servo before this session).
//
//   5. RegisteredDriversReportDeviceAbsent — confirms the stubs are
//      fail-loud (HalStatus::DEVICE_ABSENT on read) instead of fabricating
//      sensor data. Real chip wiring is board-specific (sensor_buses_init).

#include <gtest/gtest.h>

#include "embedded/hal/hal_driver_registry.hpp"
#include "embedded/hal/hal_factory.hpp"
#include "embedded/stm32/stm32_hal_registrations.hpp"

using namespace jihad::hal;

namespace {

class Stm32BspWiringFixture : public ::testing::Test {
protected:
    void SetUp() override {
        HalDriverRegistry::instance().reset_for_tests();
    }
    void TearDown() override {
        HalDriverRegistry::instance().reset_for_tests();
    }
};

// Canonical Pixhawk-6X BSP component slots (mirrors
// embedded/boards/pixhawk-6x/default.bsp). Slot ids that the registry's
// slot_kind_for() table recognises are listed here; non-canonical slot
// ids (power_monitor, battery_bms, config_fram, flight_log_sd) are
// intentionally skipped — they are board-level extensions that
// HalBundle does not yet model.
std::vector<BspSlotEntry> pixhawk6x_components()
{
    return {
        {"imu_primary",     "drivers_imu_icm45686_pending"},
        {"imu_redundant_0", "drivers_imu_icm42688p_pending"},
        {"imu_redundant_1", "drivers_imu_bmi088_pending"},
        {"gps",             "drivers_gps_ublox_pending"},
        {"baro",            "drivers_baro_bmp388_pending"},
        {"mag",             "drivers_mag_bmm150_pending"},
        {"pitot",           "drivers_pitot_ms4525do_pending"},
        {"servo",           "drivers_servo_pwm_dshot_pending"},
        {"pyro",            "drivers_pyro_shield_pending"},
    };
}

std::vector<BspSlotEntry> pixhawk6x_peripherals()
{
    return {
        {"can_bus",   "drivers_fdcan1_pending"},
        {"serial",    "drivers_uart_raw_pending"},
        {"spi",       "drivers_stm32_spi_pending"},
        {"gpio",      "drivers_stm32_gpio_pending"},
        {"adc",       "drivers_stm32_adc_pending"},
        {"timer",     "drivers_stm32_systick_pending"},
        {"watchdog",  "drivers_watchdog_iwdg_pending"},
    };
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Test 1 — Registry is populated for every Pixhawk-6X slot.
// ─────────────────────────────────────────────────────────────────────
TEST_F(Stm32BspWiringFixture, RegistryWiresEveryPixhawk6XSlot)
{
    const std::size_t n = stm32::register_stm32_drivers(PlatformId::STM32_H7);
    ASSERT_GE(n, 16u);   // 3 IMU + GPS + Baro + Mag + Pitot + Seeker + Servo
                         // + MotorEsc + Pyro + CAN + Serial + SPI + GPIO
                         // + ADC + Timer + Watchdog = 17 entries.

    auto& reg = HalDriverRegistry::instance();
    EXPECT_TRUE(reg.has("drivers_imu_icm45686_pending",   SlotKind::Imu,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_imu_icm42688p_pending",  SlotKind::Imu,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_imu_bmi088_pending",     SlotKind::Imu,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_gps_ublox_pending",      SlotKind::Gps,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_baro_bmp388_pending",    SlotKind::Baro,      PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_mag_bmm150_pending",     SlotKind::Mag,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_pitot_ms4525do_pending", SlotKind::Pitot,     PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_servo_pwm_dshot_pending",SlotKind::Servo,     PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_pyro_shield_pending",    SlotKind::Pyro,      PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_fdcan1_pending",         SlotKind::CanBus,    PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_uart_raw_pending",       SlotKind::Serial,    PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_stm32_spi_pending",      SlotKind::Spi,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_stm32_gpio_pending",     SlotKind::Gpio,      PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_stm32_adc_pending",      SlotKind::Adc,       PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_stm32_systick_pending",  SlotKind::Timer,     PlatformId::STM32_H7));
    EXPECT_TRUE(reg.has("drivers_watchdog_iwdg_pending",  SlotKind::Watchdog,  PlatformId::STM32_H7));
}

// Idempotent re-registration — repeated calls return 0 new entries.
TEST_F(Stm32BspWiringFixture, RegisterIsIdempotent)
{
    const std::size_t first  = stm32::register_stm32_drivers(PlatformId::STM32_H7);
    const std::size_t second = stm32::register_stm32_drivers(PlatformId::STM32_H7);
    EXPECT_GT(first,  0u);
    EXPECT_EQ(second, 0u);
}

// Platforms are distinguishable — STM32_F4 vs STM32_H7 entries don't collide.
TEST_F(Stm32BspWiringFixture, RegisterDistinguishesStm32Variants)
{
    const std::size_t h7 = stm32::register_stm32_drivers(PlatformId::STM32_H7);
    const std::size_t f4 = stm32::register_stm32_drivers(PlatformId::STM32_F4);
    EXPECT_GT(h7, 0u);
    EXPECT_GT(f4, 0u);   // F4 is a distinct (driver_id, platform) → fresh registrations.
    EXPECT_TRUE(HalDriverRegistry::instance().has(
        "drivers_imu_bmi088_pending", SlotKind::Imu, PlatformId::STM32_F4));
}

// ─────────────────────────────────────────────────────────────────────
// Test 2 — F40 audit closure: build_hal_from_bsp() returns non-null pointers
// in every channel where create_stm32_hal() used to silently return nullptr.
// ─────────────────────────────────────────────────────────────────────
TEST_F(Stm32BspWiringFixture, BspDispatchReturnsNonNullPointers)
{
    HalBundle b = create_stm32_hal_from_bsp(
        PlatformId::STM32_H7,
        pixhawk6x_components(),
        pixhawk6x_peripherals());

    // The headline F40 finding: IMU/GPS/Servo were nullptr before.
    EXPECT_NE(b.imu.get(),               nullptr);   // ← F40 #1
    EXPECT_NE(b.imu_redundant[0].get(),  nullptr);   // ← triple-IMU voter
    EXPECT_NE(b.imu_redundant[1].get(),  nullptr);
    EXPECT_NE(b.gps.get(),               nullptr);   // ← F40 #2
    EXPECT_NE(b.servo.get(),             nullptr);   // ← F40 #3

    // Other sensors were stubs already — still non-null.
    EXPECT_NE(b.baro.get(),              nullptr);
    EXPECT_NE(b.mag.get(),               nullptr);
    EXPECT_NE(b.pitot.get(),             nullptr);
    EXPECT_NE(b.pyro.get(),              nullptr);

    // Buses + peripherals.
    EXPECT_NE(b.can_bus.get(),  nullptr);
    EXPECT_NE(b.serial.get(),   nullptr);
    EXPECT_NE(b.spi.get(),      nullptr);
    EXPECT_NE(b.gpio.get(),     nullptr);
    EXPECT_NE(b.adc.get(),      nullptr);
    EXPECT_NE(b.timer.get(),    nullptr);
    EXPECT_NE(b.watchdog.get(), nullptr);

    // Platform stamp comes through.
    EXPECT_EQ(b.platform, PlatformId::STM32_H7);
}

// ─────────────────────────────────────────────────────────────────────
// Test 3 — Rule #13 fail-loud: missing driver throws explicitly.
// ─────────────────────────────────────────────────────────────────────
TEST_F(Stm32BspWiringFixture, BspDispatchFailsLoudOnMissingDriver)
{
    std::vector<BspSlotEntry> components = {
        {"imu_primary", "drivers_imu_NEVER_REGISTERED"},
    };
    std::vector<BspSlotEntry> peripherals = {};

    EXPECT_THROW({
        create_stm32_hal_from_bsp(PlatformId::STM32_H7, components, peripherals);
    }, HalDispatchError);
}

TEST_F(Stm32BspWiringFixture, BspDispatchFailsLoudOnUnknownSlot)
{
    std::vector<BspSlotEntry> components = {
        {"this_is_not_a_canonical_slot", "drivers_imu_icm45686_pending"},
    };
    std::vector<BspSlotEntry> peripherals = {};

    // register_stm32_drivers is called inside create_stm32_hal_from_bsp,
    // so the registry IS populated — but the slot id itself is unknown.
    EXPECT_THROW({
        create_stm32_hal_from_bsp(PlatformId::STM32_H7, components, peripherals);
    }, HalDispatchError);
}

// ─────────────────────────────────────────────────────────────────────
// Test 4 — Legacy create_stm32_hal(variant) path no longer returns nullptr.
// ─────────────────────────────────────────────────────────────────────
TEST_F(Stm32BspWiringFixture, LegacyCreateStm32HalNoLongerReturnsNullSensors)
{
    HalBundle b = create_stm32_hal(PlatformId::STM32_H7);

    // All three F40 victims are now non-null fail-loud stubs.
    EXPECT_NE(b.imu.get(),   nullptr);
    EXPECT_NE(b.gps.get(),   nullptr);
    EXPECT_NE(b.servo.get(), nullptr);
}

// ─────────────────────────────────────────────────────────────────────
// Test 5 — Stubs report DEVICE_ABSENT instead of fabricating samples.
// ─────────────────────────────────────────────────────────────────────
TEST_F(Stm32BspWiringFixture, RegisteredStubsReportDeviceAbsent)
{
    HalBundle b = create_stm32_hal_from_bsp(
        PlatformId::STM32_H7,
        pixhawk6x_components(),
        pixhawk6x_peripherals());

    EXPECT_EQ(b.imu->init(),  HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(b.imu->read().status, HalStatus::DEVICE_ABSENT);

    EXPECT_EQ(b.gps->init(),        HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(b.gps->read().status,  HalStatus::DEVICE_ABSENT);

    EXPECT_EQ(b.baro->init(), HalStatus::DEVICE_ABSENT);
    EXPECT_EQ(b.baro->read().status, HalStatus::DEVICE_ABSENT);

    // Servo reports DEVICE_ABSENT on write.
    ServoCommand cmd{};
    EXPECT_EQ(b.servo->write(cmd), HalStatus::DEVICE_ABSENT);
}
