/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/hal_factory.hpp — Per-platform HAL bundle creation.
// @req SR-HAL-004
//
// A `HalBundle` aggregates std::unique_ptr<I*> for every concrete sensor /
// actuator / bus the platform exposes.  A HAL implementation that lacks a
// particular interface (e.g., STM32 board with no pitot) shall leave the
// pointer null; consumers must check for null before dereferencing.
//
// Use:
//     auto bundle = jihad::hal::create_hal(PlatformId::MOCK);
//     if (bundle.imu) bundle.imu->init();

#pragma once

#include <array>
#include <memory>
#include <vector>

#include "hal_types.hpp"
#include "i_imu.hpp"
#include "i_gps.hpp"
#include "i_baro.hpp"
#include "i_mag.hpp"
#include "i_pitot.hpp"
#include "i_seeker.hpp"
#include "i_servo.hpp"
#include "i_motor_esc.hpp"
#include "i_pyro.hpp"
#include "i_comm.hpp"
#include "i_can_bus.hpp"
#include "i_serial.hpp"
#include "i_spi.hpp"
#include "i_gpio.hpp"
#include "i_adc.hpp"
#include "i_timer.hpp"
#include "i_watchdog.hpp"

namespace jihad::hal {

struct HalBundle {
    PlatformId platform {PlatformId::MOCK};

    // Sensors
    // ── Primary IMU + 2 redundant channels for triple-IMU voting (Phase 9.3).
    // `imu` stays the canonical primary so existing single-channel callers
    // (Phase 6 sensor_pipeline, etc.) keep compiling unchanged.  The
    // `imu_redundant` slots are nullable — platforms with a single IMU leave
    // them null and the voter degrades to single-channel.
    // @req SR-FDI-003
    std::unique_ptr<IIMU>                  imu;
    std::array<std::unique_ptr<IIMU>, 2>   imu_redundant;
    std::unique_ptr<IGPS>     gps;
    std::unique_ptr<IBaro>    baro;
    std::unique_ptr<IMag>     mag;
    std::unique_ptr<IPitot>   pitot;
    std::unique_ptr<ISeeker>  seeker;

    // Actuators
    std::unique_ptr<IServo>    servo;
    std::unique_ptr<IMotorESC> motor;
    std::unique_ptr<IPyro>     pyro;

    // Communication
    std::unique_ptr<IComm>    telemetry;
    std::unique_ptr<ICanBus>  can_bus;
    std::unique_ptr<ISerial>  serial;

    // Low-level (typically the platform exposes one shared instance)
    std::unique_ptr<ISpi>     spi;
    std::unique_ptr<IGpio>    gpio;
    std::unique_ptr<IAdc>     adc;
    std::unique_ptr<ITimer>   timer;

    // Watchdog (per-module heartbeat — required by Phase 7 RT scheduler)
    std::unique_ptr<IWatchdog> watchdog;
};

// Top-level factory — dispatches to per-platform creators.
// Returns a partially-populated bundle for unsupported platforms; callers
// must null-check each interface.
HalBundle create_hal(PlatformId platform);

// Per-platform factories — defined in their respective implementation
// directories (mock/, linux/, stm32/).
HalBundle create_mock_hal();
HalBundle create_linux_hal();

// STM32 platform factories — two flavors.
//
//   create_stm32_hal(variant)
//     Legacy single-arg path. Returns a HalBundle with Linux-style stubs
//     for sensors/actuators and Stm* stubs for low-level buses. Emits a
//     Rule #13 stderr warning so the operator sees that no BSP has been
//     wired — drivers will report DEVICE_ABSENT until either:
//       (a) the caller switches to create_stm32_hal_from_bsp(), OR
//       (b) the board's sensor_buses_init.cpp swaps in real driver pointers.
//
//   create_stm32_hal_from_bsp(variant, components, peripherals)
//     DAL-A entry — populates the HalBundle via the
//     HalDriverRegistry + build_hal_from_bsp() dispatch table. The slot
//     ↔ driver-id mappings come from a board manifest (e.g.
//     embedded/boards/pixhawk-6x/default.bsp). Requires that
//     register_stm32_drivers(variant) has been called once before
//     (idempotent — safe to call from setup code on every invocation).
//
//     `component_slots` MUST resolve every slot to a registered driver
//     (throws HalDispatchError on miss — never silent). `peripheral_slots`
//     are best-effort: unknown slot ids are skipped silently for
//     forward-compat. See hal_driver_registry.hpp for the contract.
//
// @req SR-HAL-DISP-002 (J-HAL-STM32-WIRE)
HalBundle create_stm32_hal(PlatformId stm32_variant);   // F4 / L4 / H7

struct BspSlotEntry;   // forward decl from hal_driver_registry.hpp
HalBundle create_stm32_hal_from_bsp(
    PlatformId                           stm32_variant,
    const std::vector<BspSlotEntry>&     component_slots,
    const std::vector<BspSlotEntry>&     peripheral_slots);

}  // namespace jihad::hal
