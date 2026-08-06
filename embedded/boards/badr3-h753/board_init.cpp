/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/badr3-h753/board_init.cpp — Peripheral bring-up
// orchestrator for the Badr3 H753 (custom single-MCU H7) flight target.
// @req SR-BRD-BADR3-H753-001 SR-BOOT-001 SR-DRV-015
//      SR-DRV-FAULT-DUMP-001 SR-FAULT-001 SR-DRV-PYRO-001
//
// Called by firmware main() after Reset_Handler. Bring-up order:
//   1. clock_init()        — SYSCLK 400 MHz / VOS1 (badr3 runs the
//                            conservative point vs 480 MHz on the PX4 H7s).
//   2. flight_boot()       — IWDG (200 ms) + MPU (H7 layout) + fault-persist
//                            registration, via the shared orchestrator.
//                            NOTE: the native badr3 firmware used a SOFTWARE
//                            "computer-OK" heartbeat and NO hardware IWDG;
//                            JIHAD arms the silicon IWDG instead (strictly
//                            safer + the SOLE failsafe — single-MCU board,
//                            no IO coprocessor). Reflect in board.yaml
//                            watchdogs.iwdg_timeout_ms when DAL is claimed.
//   3. fault_dump.check_on_boot() — recover any prior crash from BBSRAM.
//   4. brown-out monitor init (late-binding; attached in step 6).
//   5. config_store_init() — FM25V05 FRAM (SPI5) ready for calibration/config.
//   6. power_monitor_init() — INA228 (I²C1) + attach to the brown-out monitor.
//   7. pyro_disarm_init()  — drive the safe-and-arm relay box SAFE (DAL-A
//                            interlock open). FATAL if a supplied pyro
//                            driver cannot be confirmed disarmed.
//
// The application drivers in steps 5-7 are INJECTED (BoardPeripherals) —
// see board_init.hpp for why (MMIO bus construction is HIL work). The
// FOUNDATION (steps 1-4) is constructed real here and host-tested.
//
// Provenance: JIHAD-authored. Mirrors micoair-h743/board_init.cpp (same
// STM32H7 family foundation); the badr3 delta is the 400 MHz point, the
// direct-SWD boot (no vendor bootloader), and the injected config-store /
// power / pyro wiring. PROVENANCE.md §3.

#include "board_init.hpp"

#include <cstdint>

#include "drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp"
#include "jihad/platform/stm32/fault_dump.hpp"
#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/platform/stm32/mpu.hpp"
#include "jihad/runtime/brownout_monitor.hpp"
#include "jihad/runtime/flight_boot.hpp"
#include "sensor_buses_init.hpp"

namespace jihad::boards::badr3_h753 {

// Defined in clock_init.cpp.
extern int clock_init() noexcept;

namespace {

// ── Foundation singletons (function-local statics; ctor runs after the
//    clock is up). Identical pattern + H7 layout to micoair-h743. ──────
platform::stm32::iwdg::Iwdg& iwdg_singleton() noexcept {
    static platform::stm32::iwdg::Iwdg drv;
    return drv;
}
platform::stm32::mpu::Mpu& mpu_singleton() noexcept {
    static platform::stm32::mpu::Mpu drv;
    return drv;
}

// BBSRAM crash-dump store — STM32H7 Backup SRAM (4 KB @ 0x38800000, D3
// power domain; survives reset). Same region as the PX4 H7 boards.
constexpr std::uintptr_t kBbsramBase = 0x38800000u;
constexpr std::size_t    kBbsramSize = 4096u;

#if defined(JIHAD_BOARD_BADR3_H753) && defined(__ARM_ARCH)
volatile uint8_t* bbsram_base_ptr() noexcept {
    return reinterpret_cast<volatile uint8_t*>(kBbsramBase);
}
#else
volatile uint8_t* bbsram_base_ptr() noexcept {
    static uint8_t storage[kBbsramSize] = {};
    return reinterpret_cast<volatile uint8_t*>(storage);
}
#endif

struct RecoveredCrashInfo {
    bool     valid {false};
    uint32_t pc    {0};
    uint32_t cfsr  {0};
    uint64_t ts_us {0};
};
RecoveredCrashInfo g_recovered_crash;

void on_recovered_crash(const platform::stm32::fault::CrashDump& d, void*) noexcept {
    g_recovered_crash.valid = true;
    g_recovered_crash.pc    = d.frame.pc;
    g_recovered_crash.cfsr  = d.status.cfsr;
    g_recovered_crash.ts_us = d.timestamp_us;
}

drivers::fault::Stm32H7FaultDumpDriver& fault_dump_singleton() noexcept {
    static drivers::fault::Stm32H7FaultDumpConfig cfg = []() {
        drivers::fault::Stm32H7FaultDumpConfig c;
        c.hooks.beacon_emit      = &on_recovered_crash;
        c.hooks.user             = nullptr;
        c.auto_clear_on_recovery = true;
        c.auto_clear_invalid     = true;
        return c;
    }();
    static drivers::fault::Stm32H7FaultDumpDriver drv(bbsram_base_ptr(), kBbsramSize, cfg);
    return drv;
}

// Brown-out scaffold — late-binding IPower (mirrors micoair-h743). On a
// single-MCU board with no IO coprocessor, the brown-out path + the IWDG
// are the only failsafes; the INA228 is attached in step 6.
// NOTE: reuses the INA226 brown-out adapter's monitor; the INA228 driver
// satisfies the same IPower contract so the monitor is part-agnostic.
runtime::BrownoutMonitor& brownout_monitor_singleton() noexcept {
    static runtime::BrownoutMonitor mon;
    return mon;
}

// Late-bound IPower source for brown-out sensing. Null until step 6
// attaches the INA228 (or a test attaches a fake).
jihad::hal::IPower* g_brownout_source = nullptr;

// BrownoutMonitor::initialize() rejects a null IPwrDriver, so this adapter
// wraps the late-bound IPower into the millivolt supply interface. No PVD
// is wired on this board rev (arm_pvd is a no-op); a Critical reset is the
// IWDG's job, so request_reset() is a no-op here.
class BrownoutPowerAdapter final : public runtime::IPwrDriver {
public:
    uint32_t read_supply_mv() noexcept override {
        if (g_brownout_source == nullptr) return 5000u;   // boot default
        const auto s = g_brownout_source->read();
        if (s.status != jihad::hal::HalStatus::OK || s.voltage_v <= 0.0) return 0u;
        return static_cast<uint32_t>(s.voltage_v * 1000.0);
    }
    bool arm_pvd(uint32_t /*threshold_mv*/) noexcept override { return true; }
    void request_reset() noexcept override {}
};
BrownoutPowerAdapter& brownout_adapter() noexcept {
    static BrownoutPowerAdapter a;
    return a;
}

constexpr runtime::BrownoutThresholds kBootBrownoutThresholds = {
    /*warning_mv*/    1000u,
    /*critical_mv*/   900u,
    /*hysteresis_mv*/ 50u,
};

// IWDG timeout (ms). JIHAD hardening over the native software heartbeat.
constexpr uint32_t kIwdgTimeoutMs = 200;

// MPU layout — STM32H753 memory map (board.yaml §memory_map). Bit-identical
// to micoair/pixhawk (same H7 family primary RAM): 2 MB flash, 512 KB AXI
// SRAM, stack top at the AXI top. The 288 KB RAM_D2 (0x30000000) is left to
// DMA staging set up by the bus drivers, out of foundation scope.
constexpr platform::stm32::mpu::StandardLayout kMpuLayout = {
    /*flash_base*/      0x08000000u,
    /*flash_size*/      0x00200000u,   // 2 MB
    /*sram_base*/       0x24000000u,
    /*sram_size*/       0x00080000u,   // 512 kB AXI SRAM
    /*peripheral_base*/ 0x40000000u,
    /*peripheral_size*/ 0x20000000u,   // 512 MB peripheral window
    /*stack_top*/       0x24080000u,
    /*stack_guard_size*/256u,
};

// Wired application drivers + last report (function-local-static lifetime).
jihad::hal::IStorage* g_config_store  = nullptr;
jihad::hal::IPower*   g_power_monitor = nullptr;
jihad::hal::IPyro*    g_pyro          = nullptr;
jihad::hal::IBaro*    g_baro          = nullptr;
BoardInitReport       g_report;
SensorBusFactory*     g_sensor_bus_factory = nullptr;
SensorBusInitReport   g_last_sensor_bus_report = {};

bool has_injected_peripheral(const BoardPeripherals& deps) noexcept {
    return deps.config_store != nullptr
        || deps.power_monitor != nullptr
        || deps.pyro != nullptr
        || deps.baro != nullptr;
}

void mark_config_store_init(bool ok) noexcept {
    if (!g_last_sensor_bus_report.config_store.driver_present) {
        return;
    }
    g_last_sensor_bus_report.config_store.driver_init_ok = ok;
    g_last_sensor_bus_report.config_store.attached = ok;
    if (!ok) {
        g_last_sensor_bus_report.config_store.fail_reason =
            "fm25v05-init-failed";
    }
}

void mark_power_monitor_init(bool ok) noexcept {
    if (!g_last_sensor_bus_report.power_monitor.driver_present) {
        return;
    }
    g_last_sensor_bus_report.power_monitor.driver_init_ok = ok;
    g_last_sensor_bus_report.power_monitor.attached = ok;
    if (!ok) {
        g_last_sensor_bus_report.power_monitor.fail_reason =
            "ina228-init-failed";
    }
}

void mark_baro_init(bool ok) noexcept {
    if (!g_last_sensor_bus_report.baro.driver_present) {
        return;
    }
    g_last_sensor_bus_report.baro.driver_init_ok = ok;
    g_last_sensor_bus_report.baro.attached = ok;
    if (!ok) {
        g_last_sensor_bus_report.baro.fail_reason = "bmp388-init-failed";
    }
}

}  // namespace

// ── Brown-out accessors (mirror micoair-h743) ───────────────────────────
void attach_brownout_power_source(jihad::hal::IPower* p) noexcept {
    g_brownout_source = p;
}
void brownout_tick(uint64_t now_us) noexcept {
    brownout_monitor_singleton().poll(now_us, brownout_adapter().read_supply_mv());
}
runtime::BrownoutState brownout_state() noexcept {
    return brownout_monitor_singleton().current_state();
}
uint32_t brownout_last_voltage_mv() noexcept {
    return brownout_adapter().read_supply_mv();
}
bool brownout_is_power_source_attached() noexcept { return g_brownout_source != nullptr; }

const BoardInitReport& board_init_report() noexcept { return g_report; }
jihad::hal::IStorage* config_store()  noexcept { return g_config_store; }
jihad::hal::IPower*   power_monitor() noexcept { return g_power_monitor; }
jihad::hal::IPyro*    pyro()          noexcept { return g_pyro; }
jihad::hal::IBaro*    baro()          noexcept { return g_baro; }
void set_sensor_bus_factory(SensorBusFactory* f) noexcept {
    g_sensor_bus_factory = f;
}
const SensorBusInitReport& last_sensor_bus_report() noexcept {
    return g_last_sensor_bus_report;
}

int board_init_with_peripherals(const BoardPeripherals& deps,
                                bool auto_wire) noexcept;

int board_init() noexcept {
    return board_init_with_peripherals(BoardPeripherals{}, true);
}

// ─────────────────────────────────────────────────────────────────────
int board_init(const BoardPeripherals& deps) noexcept {
    return board_init_with_peripherals(deps, false);
}

int board_init_with_peripherals(const BoardPeripherals& deps,
                                bool auto_wire) noexcept {
    g_report = BoardInitReport{};
    g_last_sensor_bus_report = SensorBusInitReport{};

    // 1. Clock — every later step assumes 400 MHz SYSCLK.
    if (int rc = clock_init(); rc != 0) { g_report.rc = rc; return rc; }

    // 2. Foundation: IWDG + MPU + fault-persist via the shared orchestrator.
    auto& fault_drv = fault_dump_singleton();
    drivers::fault::Stm32H7FaultDumpDriver::bind_singleton(&fault_drv);

    runtime::FlightBootInputs in;
    in.iwdg                   = &iwdg_singleton();
    in.iwdg_config.timeout_ms = kIwdgTimeoutMs;
    in.iwdg_config.lsi_hz     = platform::stm32::iwdg::kLsiHzNominal;
    in.mpu                    = &mpu_singleton();
    in.mpu_layout             = kMpuLayout;
    in.fault_persist          = &drivers::fault::Stm32H7FaultDumpDriver::persist_callback;

    runtime::FlightBootOutputs out;
    const auto boot = runtime::flight_boot(in, &out);
    if (boot != runtime::BootStatus::OK) {
        g_report.rc = 100 + runtime::to_int(boot);
        return g_report.rc;
    }

    // 3. Recover any prior crash from BBSRAM (informational).
    (void)fault_drv.check_on_boot();

    // 4. Brown-out monitor (late-binding; source attached in step 6).
    if (!brownout_monitor_singleton().initialize(
            kBootBrownoutThresholds, &brownout_adapter(), /*sink=*/nullptr)) {
        g_report.rc = 105;
        return 105;
    }
    g_report.foundation_ok = true;

    BoardPeripherals active_deps = deps;
    if (auto_wire && !has_injected_peripheral(deps)) {
        g_last_sensor_bus_report =
            sensor_buses_init_impl(g_sensor_bus_factory, &active_deps);
        if (g_last_sensor_bus_report.has_configuration_error()) {
            g_report.rc = 107;
            return g_report.rc;
        }
    }

    // 5. Config store (FM25V05 FRAM, SPI5). Non-fatal: absence degrades to
    //    in-RAM defaults — a missing config store must not brick boot.
    g_config_store = active_deps.config_store;
    if (active_deps.config_store != nullptr &&
        active_deps.config_store->init() == jihad::hal::HalStatus::OK) {
        g_report.config_store_ready = true;
    }
    if (auto_wire && active_deps.config_store != nullptr) {
        mark_config_store_init(g_report.config_store_ready);
    }

    // 6. Power monitor (INA228, I²C1) + attach to brown-out. Non-fatal.
    g_power_monitor = active_deps.power_monitor;
    if (active_deps.power_monitor != nullptr &&
        active_deps.power_monitor->init() == jihad::hal::HalStatus::OK) {
        g_report.power_monitor_ready = true;
        attach_brownout_power_source(active_deps.power_monitor);
    }
    if (auto_wire && active_deps.power_monitor != nullptr) {
        mark_power_monitor_init(g_report.power_monitor_ready);
    }

    // 7. Pyro SAFE at boot (DAL-A). FATAL if supplied but not confirmable
    //    disarmed — we never boot with the ordnance in an unknown state.
    g_pyro = active_deps.pyro;
    if (active_deps.pyro != nullptr) {
        g_report.pyro_present = true;
        if (active_deps.pyro->init() != jihad::hal::HalStatus::OK) {
            g_report.rc = 110;
            return 110;   // cannot drive SAFE — refuse to boot
        }
        bool all_safe = true;
        const unsigned n = active_deps.pyro->num_channels();
        for (unsigned ch = 0; ch < n; ++ch) {
            const auto st = active_deps.pyro->status(static_cast<uint8_t>(ch));
            if (st.armed || st.fired) { all_safe = false; }
        }
        if (!all_safe) { g_report.rc = 111; return 111; }
        g_report.pyro_disarmed = true;
    }

    // 8. Barometer (BMP388 over I²C2 @ 0x76). Non-fatal: absence degrades
    //    the EKF to GPS+IMU-only altitude — a missing baro must not brick
    //    boot. Board.yaml confirms the part (chip-id 0x50 in BMP388.cpp).
    g_baro = active_deps.baro;
    if (active_deps.baro != nullptr &&
        active_deps.baro->init() == jihad::hal::HalStatus::OK) {
        g_report.baro_ready = true;
    }
    if (auto_wire && active_deps.baro != nullptr) {
        mark_baro_init(g_report.baro_ready);
    }

    g_report.rc = 0;
    return 0;
}

}  // namespace jihad::boards::badr3_h753
