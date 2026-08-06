/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/stm32/stm32_hal_registrations.hpp — DAL-A driver dispatch registration
// for the STM32 platform family.
//
// @req SR-HAL-DISP-002
// @req SR-HAL-DISP-005
// @req SR-HW-IMU-WIRE-001
//
// J-HAL-STM32-WIRE (2026-06-02) — Closes the audit finding F40
// "create_stm32_hal() returns stubs only" by populating the
// HalDriverRegistry under PlatformId::STM32_{F4,L4,H7} with the canonical
// BSP driver-id slots referenced by every STM32 board manifest
// (e.g. embedded/boards/pixhawk-6x/default.bsp uses
// `drivers_imu_icm45686_pending`, `drivers_baro_bmp388_pending`, ...).
//
// What this provides
// ───────────────────
//   * register_stm32_drivers(variant) — registers fail-loud STUB factories
//     (Linux*Stub + StmSpi/StmUart/StmCan/StmGpio/StmTimer/StmAdc) for every
//     canonical Pixhawk-6X BSP slot. The STM32 platform is then known to
//     build_hal_from_bsp(PlatformId::STM32_H7, ...) — what was a silent
//     nullptr in `create_stm32_hal(variant)` is now an explicit
//     HalStatus::DEVICE_ABSENT report on every sensor read (Rule #13
//     fail-loud).
//
// What this is NOT
// ────────────────
// Production wiring of the real chip drivers (Bmi088Driver, Icm42688pDriver,
// Icm45686Driver, Bmp388Driver, ...) is **board-specific** because every
// driver requires SPI/I2C bus instances injected at construction time.
// The registry's `Factory = std::unique_ptr<IT> (*)()` signature is
// intentionally zero-arg so static-init is auditable; baking a bus pointer
// into a captureless function pointer is not possible. The production
// pattern lives in:
//
//     embedded/boards/<board>/sensor_buses_init.cpp
//
// where the board owns the SPI/I2C bus factories AND constructs the chip
// driver singletons with those buses (see pixhawk-6x for the canonical
// 3-IMU bring-up). After board init, the registry-driven HalBundle is
// post-processed by the board to swap stub pointers for the real ones.
// This file's job is just to make the registry+BSP path RESOLVE — it
// gives every BSP slot a non-null pointer so the dispatch test passes
// and downstream code receives explicit DEVICE_ABSENT errors instead of
// segfaulting on null.

#pragma once

#include <cstddef>

#include "../hal/hal_types.hpp"

namespace jihad::hal::stm32 {

// Register the canonical Pixhawk-6X BSP slot ↔ stub-driver mapping under
// `platform`. Pass `PlatformId::STM32_H7` for the FMU; pass
// `PlatformId::STM32_F4` or `_L4` for legacy boards that share the same
// slot taxonomy.
//
// Returns the number of successful new registrations. Re-invocations
// after the first return 0 (idempotent, by design — the registry's
// duplicate guard suppresses repeated entries).
//
// Thread-safety: same contract as register_mock_drivers — call once
// during static-init or test setup, never from a hot path.
std::size_t register_stm32_drivers(PlatformId platform = PlatformId::STM32_H7) noexcept;

}  // namespace jihad::hal::stm32
