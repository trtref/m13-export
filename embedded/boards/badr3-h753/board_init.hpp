/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/board_init.hpp — peripheral bring-up contract.
// @req SR-BRD-BADR3-H753-001
//
// board_init() brings the Badr3 H753 up in a strict order and wires the
// application-level HAL drivers it is handed. The FOUNDATION (clock → IWDG
// + MPU + fault-persist via the shared flight_boot() orchestrator → crash
// recovery → brown-out scaffold) is constructed REAL inside board_init and
// is fully host-tested.
//
// The application drivers (FRAM config store, INA228 power monitor, pyro
// safe-and-arm) are INJECTED via BoardPeripherals rather than constructed
// here: their construction needs the board's MMIO buses (SPI5 / I²C1 /
// FDCAN + GPIO), which is HIL work. firmware main() builds them from the
// stm32 platform bus drivers + pin_map.hpp and passes them in; host tests
// pass fakes. Either way board_init performs the SAME wiring: init() each,
// attach the power monitor to the brown-out monitor, and drive the pyro
// SAFE at boot (DAL-A interlock stays open).
//
// SAFETY (Rule #2): pyro is the only step whose failure is FATAL — if a
// pyro driver is supplied and cannot be confirmed disarmed, board_init
// refuses to boot. A flight claim still requires HIL + an independent
// DAL-A reviewer (PENDING_PLAN.md J-R2.1-BADR3.5).

#pragma once

#include <cstdint>

#include "hal/i_baro.hpp"
#include "hal/i_power.hpp"
#include "hal/i_pyro.hpp"
#include "hal/i_storage.hpp"
#include "jihad/runtime/brownout_monitor.hpp"

namespace jihad::boards::badr3_h753 {

// Application drivers handed to board_init. All optional: a null slot is
// recorded as "deferred (HIL bus bring-up)" and skipped — boot still
// succeeds (a missing sensor must not brick the board), EXCEPT a supplied
// pyro driver that fails to confirm SAFE (that IS fatal).
//
// `baro` was added 2026-06-02 (J-R7.BADR3-WIRE): the BMP388 driver
// (embedded/drivers/baro/bmp388) is production-grade and board.yaml
// confirms the part (chip-id 0x50, Core/Src/BMP388.cpp). Like
// config_store/power_monitor, the I²C2 bus construction is HIL work, so
// the instance is injected by firmware main() — board_init only calls
// init() + records readiness. host tests pass fakes.
struct BoardPeripherals {
    jihad::hal::IStorage* config_store  {nullptr};   // FM25V05 FRAM (SPI5)
    jihad::hal::IPower*   power_monitor {nullptr};    // INA228 (I²C1)
    jihad::hal::IPyro*    pyro          {nullptr};    // CAN-relay S&A
    jihad::hal::IBaro*    baro          {nullptr};    // BMP388 (I²C2 @ 0x76)
};

// Per-subsystem outcome of the last board_init() call.
struct BoardInitReport {
    bool foundation_ok        {false};   // clock + flight_boot + brown-out
    bool config_store_ready   {false};
    bool power_monitor_ready  {false};
    bool pyro_present          {false};
    bool pyro_disarmed        {false};
    bool baro_ready            {false};
    int  rc                   {0};
};

// Bring the board up. Returns 0 on success; non-zero is a fatal boot
// failure (the caller blinks the fault LED and halts).
//   100 + BootStatus : foundation (clock / IWDG / MPU / fault registration)
//   105              : brown-out monitor init
//   110              : pyro driver init failed (cannot confirm SAFE)
//   111              : pyro reported a channel armed/fired after init
// baro init failure is NON-fatal (missing sensor must not brick boot;
// the EKF will pick GPS+IMU only if baro never reports OK).
int board_init() noexcept;
int board_init(const BoardPeripherals& deps) noexcept;

const BoardInitReport& board_init_report() noexcept;

// Accessors to the wired application drivers (null until board_init wires
// a supplied instance). Let the scheduler / GNC layer reach them.
jihad::hal::IStorage* config_store()  noexcept;
jihad::hal::IPower*   power_monitor() noexcept;
jihad::hal::IPyro*    pyro()          noexcept;
jihad::hal::IBaro*    baro()          noexcept;

// Brown-out subsystem (late-binding, mirrors pixhawk-6x / micoair-h743).
void attach_brownout_power_source(jihad::hal::IPower* p) noexcept;
void brownout_tick(uint64_t now_us) noexcept;
jihad::runtime::BrownoutState brownout_state() noexcept;
uint32_t brownout_last_voltage_mv() noexcept;
bool brownout_is_power_source_attached() noexcept;

}  // namespace jihad::boards::badr3_h753
