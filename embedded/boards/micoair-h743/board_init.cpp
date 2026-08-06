// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/micoair-h743/board_init.cpp — Peripheral bring-up
// orchestrator for MicoAir H743 (single-MCU H7) flight target.
// @req SR-BRD-007 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001
//      SR-FAULT-001 SR-BRD-MICOAIR-H743-001
//
// Called by firmware main() after Reset_Handler. Brings the board up
// in a strict order; any non-zero return propagates back to main()
// which treats it as a fatal boot failure (LED red blink + halt).
//
// Bring-up order (MicoAir H743 variant — single MCU, NO IO coproc):
//   1. clock_init()           — SYSCLK 480 MHz, FLASH 4 WS, caches on
//   2. status_led_init()      — RED/GREEN/BLUE on PE4..6
//   3. flight_boot()          — IWDG arm + MPU configure + fault persist
//                               registration via the shared
//                               `jihad::runtime::flight_boot()`
//                               orchestrator (Sprint B.4/B.5/B.6).
//                               Wires the **production** drivers:
//                                 * Iwdg primitive (200 ms timeout — IWDG
//                                   is the SOLE failsafe path on this
//                                   board because there is NO PX4IO
//                                   failsafe-PWM coprocessor; if the
//                                   main loop hangs, only IWDG can
//                                   save runaway servos).
//                                 * Mpu primitive (4-region default
//                                   layout covering MicoAir H743 memory).
//                                 * Stm32H7FaultDumpDriver as the
//                                   `IFaultPersist` for the global
//                                   `jihad_fault_dispatch` C-linkage hook.
//   4. fault_dump_check_on_boot()
//                             — recover any prior crash from BBSRAM
//                               (4 KB @ 0x38800000, D3 power domain).
//                               Same hardware region as pixhawk-6x —
//                               STM32H7 family commonality.
//   5. pyro_disarm_init()     — pyro shield brought up DISARMED (DAL A).
//                               Same shield as pixhawk-6x.
//   6. sensor_buses_init()    — SPI2 + I²C{1,2} + USART{1,3} +
//                               FDCAN1/TIM1 selected installation paths
//                               NOTE: NO px4io_link_init() step —
//                               single-MCU board has no IO coproc.
//   7. uart_telemetry_init()  — ground-station downlink (TELEM1 = ttyS0)
//
// Brown-out monitoring is constructed with a null source, then late-bound by
// sensor_buses_init() only when the authored external INA226/INA228 assignment
// initializes successfully. An uninstalled monitor is never presented as an
// on-board device.
//
// Compared to pixhawk-6x board_init.cpp:
//   * NO `px4io_link_init()` step — single-MCU board has no IO coproc.
//   * Step 6 enumerates fewer buses (SPI2 only vs SPI1/2/3/5/6 + I2C2/4).
//   * IWDG plays a more critical safety role here (no hardware
//     failsafe path, only software watchdog can save runaway servos).
//   * Same MPU layout (STM32H743 family — 2 MB flash + 512 KB AXI SRAM
//     identical to pixhawk-6x).
//   * Same BBSRAM region (4 KB @ 0x38800000, D3 power domain).
//
// PX4-REF (silicon datasheet, read-only):
//   <px4-vendor>/PX4-Autopilot/boards/micoair/h743/src/init.c
// JIHAD-authored body — no PX4 source code copied.
// Provenance row: docs/system/PROVENANCE.md §3.

#include <cstdint>
#include <optional>

#include "drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp"
#include "drivers/power/ina226_brownout/ina226_brownout.hpp"
#include "hal/i_baro.hpp"
#include "hal/i_gps.hpp"
#include "hal/i_imu.hpp"
#include "hal/i_mag.hpp"
#include "hal/i_power.hpp"
#include "hal/i_servo.hpp"
#include "jihad/gnc/triple_imu_voter.hpp"
#include "jihad/platform/stm32/fault_dump.hpp"
#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/platform/stm32/mpu.hpp"
#include "jihad/runtime/brownout_monitor.hpp"
#include "jihad/runtime/calibrated_imu_adapter.hpp"
#include "jihad/runtime/calibration_loader.hpp"
#include "jihad/runtime/flight_boot.hpp"
#include "jihad/runtime/hal_imu_source.hpp"
#include "jihad/runtime/telemetry_init.hpp"
#include "pin_map.hpp"
#include "sensor_buses_init.hpp"

namespace jihad::boards::micoair_h743 {

// External symbols — defined in clock_init.cpp.
extern int      clock_init() noexcept;
extern uint32_t get_sysclk_hz() noexcept;

namespace {

// ─────────────────────────────────────────────────────────────────────
// Foundation drivers — instantiated as function-local statics so the
// constructors don't run before clock_init() (which would attempt MMIO
// reads with the wrong clock domain). The function is called once per
// boot and the same instance is referenced throughout the rest of the
// firmware lifetime.
//
// IDENTICAL pattern to pixhawk-6x/board_init.cpp — these two boards
// share the entire STM32H7 family ROM/RAM layout, so the foundation
// drivers can be parameterised the same way.
// ─────────────────────────────────────────────────────────────────────

platform::stm32::iwdg::Iwdg& iwdg_singleton() noexcept {
    static platform::stm32::iwdg::Iwdg drv;   // default real-MMIO accessor
    return drv;
}

platform::stm32::mpu::Mpu& mpu_singleton() noexcept {
    static platform::stm32::mpu::Mpu drv;     // default real-MMIO accessor
    return drv;
}

// ─────────────────────────────────────────────────────────────────────
// CrashDump persistence — STM32H7 Backup SRAM (same address as Pixhawk)
// ─────────────────────────────────────────────────────────────────────
//
// MicoAir H743 uses the STM32H743VIT6's Backup SRAM at 0x38800000
// (4 KB, D3 power domain). The region is preserved across warm reset
// and across cold reset iff VBAT remains powered.
// RM0433 §39.4.4 (BKPSRAM access).
//
// On a host build (no STM32 silicon), we route the dump to a heap
// allocation so the integration test can exercise the same code paths.
constexpr std::uintptr_t kBbsramBase = 0x38800000u;
constexpr std::size_t    kBbsramSize = 4096u;

#if defined(JIHAD_BOARD_MICOAIR_H743) && defined(__ARM_ARCH)
// Cross-compile: the linker doesn't reserve BBSRAM (it's in the D3
// power domain, accessed through a memory-mapped peripheral window),
// so we just cast the absolute address.
volatile uint8_t* bbsram_base_ptr() noexcept {
    return reinterpret_cast<volatile uint8_t*>(kBbsramBase);
}
#else
// Host build: stand-in heap region so the integration test can run
// the same drivers end-to-end. Sized to match real BBSRAM (4 KB).
volatile uint8_t* bbsram_base_ptr() noexcept {
    static uint8_t storage[kBbsramSize] = {};
    return reinterpret_cast<volatile uint8_t*>(storage);
}
#endif

// Beacon hook — installed in the FaultDumpDriver Config so that, on
// boot, a recovered dump can be logged to the downlink telemetry path
// (via `uart_telemetry_init()` in step 7 of board_init).
//
// At this stage of the boot we don't have UART up yet, so we just
// stash the dump's PC into a static for the post-boot stage to read.
// This is a deliberate design: the beacon emission has to be
// allocation-free + UART-free at recovery time, since check_on_boot()
// runs BEFORE step 6's sensor_buses_init.
struct RecoveredCrashInfo {
    bool        valid = false;
    uint32_t    pc    = 0;
    uint32_t    cfsr  = 0;
    uint64_t    ts_us = 0;
};
RecoveredCrashInfo g_recovered_crash;

void on_recovered_crash(const platform::stm32::fault::CrashDump& d,
                        void* /*user*/) noexcept {
    g_recovered_crash.valid = true;
    g_recovered_crash.pc    = d.frame.pc;
    g_recovered_crash.cfsr  = d.status.cfsr;
    g_recovered_crash.ts_us = d.timestamp_us;
}

// Singleton FaultDumpDriver. Lives across the whole firmware lifetime
// because (a) `bind_singleton()` stores a pointer to it for
// `persist_callback()` to dispatch onto, and (b) `check_on_boot()`
// is called from board_init after flight_boot() registered the
// callback.
drivers::fault::Stm32H7FaultDumpDriver& fault_dump_singleton() noexcept {
    static drivers::fault::Stm32H7FaultDumpConfig cfg = []() {
        drivers::fault::Stm32H7FaultDumpConfig c;
        c.hooks.beacon_emit          = &on_recovered_crash;
        c.hooks.user                 = nullptr;
        c.auto_clear_on_recovery     = true;
        c.auto_clear_invalid         = true;
        return c;
    }();
    static drivers::fault::Stm32H7FaultDumpDriver drv(
        bbsram_base_ptr(),
        kBbsramSize,
        cfg);
    return drv;
}

// ──────────────────────────────────────────────────────────────────────
// Brown-out subsystem singletons (v1.22 — late-binding scaffold)
// ──────────────────────────────────────────────────────────────────────
//
// IDENTICAL to pixhawk-6x: the Ina226BrownoutDriver is constructed
// EAGERLY at boot with a null IPower source. It returns the
// 5000 mV boot default until `sensor_buses_init()` brings up the
// INA226 driver and calls `attach_brownout_power_source()` below.
//
// CRITICAL on MicoAir: combined with the SOLE-failsafe IWDG, the
// brown-out path is the only thing that can detect rail droop on
// this board (no PX4IO to monitor independently). When sensor_buses_init
// lands, brown-out monitoring becomes the second redundant safety net.

drivers::power::Ina226BrownoutDriver& brownout_driver_singleton() noexcept {
    static drivers::power::Ina226BrownoutConfig cfg{};
    static drivers::power::Ina226BrownoutDriver drv(
        /*ina226=*/nullptr,   // late-attached by sensor_buses_init
        cfg);
    return drv;
}

runtime::BrownoutMonitor& brownout_monitor_singleton() noexcept {
    static runtime::BrownoutMonitor mon;
    return mon;
}

// ─────────────────────────────────────────────────────────────────────
// Dual-IMU voter scaffold (MicoAir H743)
// ─────────────────────────────────────────────────────────────────────
//
// MicoAir has two physical IMUs (BMI270 + BMI088). The runtime voter
// interface is the shared TripleImuVoter, so we materialise source C as
// an inert null-driver slot. With A+B valid and C stale, the voter uses
// the normal 2-of-3 mean path; with one physical IMU missing, the BSP
// boot policy below treats the board as critical.
runtime::HalImuSource& imu_source_a_singleton() noexcept {
    static runtime::HalImuSource src(/*driver=*/nullptr,
                                     &runtime::system_clock_seconds);
    return src;
}

runtime::HalImuSource& imu_source_b_singleton() noexcept {
    static runtime::HalImuSource src(/*driver=*/nullptr,
                                     &runtime::system_clock_seconds);
    return src;
}

runtime::HalImuSource& imu_source_c_singleton() noexcept {
    static runtime::HalImuSource src(/*driver=*/nullptr,
                                     &runtime::system_clock_seconds);
    return src;
}

gnc::TripleImuVoter& imu_voter_singleton() noexcept {
    static gnc::TripleImuVoter voter{};
    return voter;
}

// ─────────────────────────────────────────────────────────────────────
// IMU calibration slot (J-CRT Phase 2 / @req SR-CAL-001 SR-HW-IMU-VOTE-001)
//
// Mirror of the pixhawk-6x board (single shared pattern). A future verified
// calibration boot binding calls `set_imu_calibration(record)` after parsing
// CAL and BEFORE `sensor_buses_init()` late-binds the raw
// drivers; `attach_imu_a/b/c()` then wrap each raw `IIMU*` in a
// `CalibratedImuAdapter` (stored per-channel below so it outlives every
// `read()`). With no record loaded the attach path is raw passthrough —
// the Rule #20 bit-identical default-off baseline.
// ─────────────────────────────────────────────────────────────────────

runtime::CalibrationRecord& imu_calibration_singleton() noexcept {
    static runtime::CalibrationRecord record{};   // default → zero bias / unit scale
    return record;
}

bool& imu_calibration_loaded_singleton() noexcept {
    static bool loaded = false;
    return loaded;
}

std::optional<runtime::CalibratedImuAdapter>& cal_adapter_a_singleton() noexcept {
    static std::optional<runtime::CalibratedImuAdapter> adapter;
    return adapter;
}

std::optional<runtime::CalibratedImuAdapter>& cal_adapter_b_singleton() noexcept {
    static std::optional<runtime::CalibratedImuAdapter> adapter;
    return adapter;
}

std::optional<runtime::CalibratedImuAdapter>& cal_adapter_c_singleton() noexcept {
    static std::optional<runtime::CalibratedImuAdapter> adapter;
    return adapter;
}

jihad::hal::IIMU*& raw_imu_a_singleton() noexcept {
    static jihad::hal::IIMU* driver = nullptr;
    return driver;
}

jihad::hal::IIMU*& raw_imu_b_singleton() noexcept {
    static jihad::hal::IIMU* driver = nullptr;
    return driver;
}

jihad::hal::IIMU*& raw_imu_c_singleton() noexcept {
    static jihad::hal::IIMU* driver = nullptr;
    return driver;
}

// Single decision point (Rule #23 SSOT) shared by all three
// `attach_imu_*` hooks. See the pixhawk-6x board for the full rationale:
//   * raw == nullptr         → clear adapter + detach.
//   * calibration NOT loaded → raw pointer verbatim (Rule #20).
//   * calibration loaded     → (re)build adapter around raw, return it.
jihad::hal::IIMU* wrap_calibrated(
    std::optional<runtime::CalibratedImuAdapter>& slot,
    jihad::hal::IIMU*                             raw) noexcept {
    if (raw == nullptr) {
        slot.reset();
        return nullptr;
    }
    if (!imu_calibration_loaded_singleton()) {
        slot.reset();
        return raw;
    }
    slot.emplace(
        runtime::apply_calibration_to_imu(*raw, imu_calibration_singleton()));
    return &slot.value();
}

hal::IBaro*& baro_primary_slot() noexcept {
    static hal::IBaro* drv = nullptr;
    return drv;
}

hal::IMag*& mag_internal_slot() noexcept {
    static hal::IMag* drv = nullptr;
    return drv;
}

hal::IGPS*& gps_primary_slot() noexcept {
    static hal::IGPS* drv = nullptr;
    return drv;
}

hal::IServo*& servo_primary_slot() noexcept {
    static hal::IServo* drv = nullptr;
    return drv;
}

// Conservative boot-time thresholds. Any rail with >= 1 V reading
// classifies as Nominal — the boot default (5000 mV) trivially passes.
constexpr runtime::BrownoutThresholds kBootBrownoutThresholds = {
    /*warning_mv*/    1000u,   // 1.0V — far below any real rail
    /*critical_mv*/   900u,    // 0.9V — within validate_thresholds range
    /*hysteresis_mv*/ 50u,
};

// Per board.yaml `watchdogs.iwdg_timeout_ms` (200 ms).
// CRITICAL on MicoAir: no hardware failsafe path exists (no PX4IO),
// so this watchdog is the SOLE protection against runaway servos
// if the main loop hangs.
constexpr uint32_t kIwdgTimeoutMs = 200;

// MPU layout — MicoAir H743 memory map (board.yaml §memory_map).
// flash:    2 MB at 0x08000000  (STM32H743VIT6 — same as pixhawk-6x)
// ram:    512 KB at 0x24000000  (AXI SRAM — same as pixhawk-6x)
// stack_top:           0x24080000  (top of AXI SRAM, MSP grows down)
// peripheral block:    0x40000000 + 512 MB
// stack_guard_size:    256 B (matches Sprint v1.11 stack_guard.cpp)
//
// NOTE: this layout is bit-identical to pixhawk-6x because both boards
// use the same STM32H7 family with the same primary RAM region. The
// 288 KB axi_ram region (0x30000000) is NOT in the MPU layout because
// it's a secondary SRAM that's set up by sensor_buses_init() if the
// drivers need DMA buffers there — out of foundation scope.
constexpr platform::stm32::mpu::StandardLayout kMpuLayout = {
    /*flash_base*/      0x08000000u,
    /*flash_size*/      0x00200000u,   // 2 MB flash
    /*sram_base*/       0x24000000u,
    /*sram_size*/       0x00080000u,   // 512 kB AXI SRAM
    /*peripheral_base*/ 0x40000000u,
    /*peripheral_size*/ 0x20000000u,   // 512 MB peripheral window
    /*stack_top*/       0x24080000u,
    /*stack_guard_size*/256u,
};

// ─────────────────────────────────────────────────────────────────────
// R2.1.X-micoair baseline: stub bring-up steps that document the contract.
// Real implementations land in:
//   * status_led_init()       — R2.2.6 HIL (LED blink as boot heartbeat)
//   * pyro_disarm_init()      — R2.5.2 (DAL-A pyro shield, REUSED from
//                                       pixhawk-6x — same jihad-pyro-
//                                       shield-v1 hardware)
//   * sensor_buses_init()     — R2.3.X-bmi270 + R2.3.X-dps310 + reused
//                                R2.3.3 BMI088 + R2.3.7b IST8310 factories
//   * uart_telemetry_init()   — R2.6.3 (downlink telemetry, REUSED)
//
// Each stub returns 0 so the host build links and the boot smoke-test
// can verify ordering without real silicon. HIL bench (R2.2.6) flips
// each one to a real implementation behind the same signature.
// ─────────────────────────────────────────────────────────────────────

int status_led_init() noexcept                                  { return 0; }
int pyro_disarm_init() noexcept                                 { return 0; }

// SR-HW-MICOAIR-SENSOR-BUS-001 — factory + last report storage. Host
// default is nullptr, so sensor_buses_init_impl uses its inert factory
// and board_init smoke tests still exercise boot order without MMIO.
SensorBusFactory*   g_sensor_bus_factory      = nullptr;
SensorBusInitReport g_last_sensor_bus_report  = {};

// J-R2.6.3 — UART downlink bring-up + recovered-crash telemetry.
// See pixhawk-6x/board_init.cpp for the design rationale; the contract is
// identical: best-effort, never fails boot, and an absent authored RFD900x
// installation remains an explicit no-op.
runtime::telemetry::TelemetryWriter g_uart_telemetry_writer = nullptr;
void*                               g_uart_telemetry_user   = nullptr;

}  // namespace

// Forward decl of the public accessor; defined further below.
const RecoveredCrashInfo& recovered_crash_info() noexcept;

namespace {

int uart_telemetry_init() noexcept
{
    const auto& crash = recovered_crash_info();
    const uint64_t now_us = crash.ts_us;

    runtime::telemetry::RecoveredCrashSummary info;
    info.valid = crash.valid;
    info.pc    = crash.pc;
    info.cfsr  = crash.cfsr;
    info.ts_us = crash.ts_us;

    (void)runtime::telemetry::init_telemetry_emit_recovered_crash(
            info, now_us,
            g_uart_telemetry_writer, g_uart_telemetry_user);
    return 0;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Public accessor — lets the post-boot stage (e.g. uart_telemetry_init)
// read whether we recovered from a prior crash and forward the relevant
// fields to the ground station. Cleared by the beacon hook on the next
// successful boot.
//
// J-R2.6.3 (closed): consumed by `uart_telemetry_init()` above to
// forward a `bridge_v1::StatusTextFrame` describing any recovered prior
// crash to the ground station. Cleared by the beacon hook on the next
// successful boot.
// ─────────────────────────────────────────────────────────────────────
const RecoveredCrashInfo& recovered_crash_info() noexcept {
    return g_recovered_crash;
}

// ──────────────────────────────────────────────────────────────────────
// Brown-out subsystem accessors (v1.22) — identical to pixhawk-6x.
//
// `sensor_buses_init()` (R2.3.X) will eventually:
//   1. Open the I²C bus that talks to the INA226
//   2. Construct an `Ina226Driver` on that bus + init() it
//   3. Call `attach_brownout_power_source(&ina226_driver)` below
// ──────────────────────────────────────────────────────────────────────

void attach_brownout_power_source(jihad::hal::IPower* p) noexcept {
    brownout_driver_singleton().attach_power_source(p);
}

void brownout_tick(uint64_t now_us) noexcept {
    auto& drv = brownout_driver_singleton();
    auto& mon = brownout_monitor_singleton();
    mon.poll(now_us, drv.read_supply_mv());
}

[[maybe_unused]] runtime::BrownoutState brownout_state() noexcept {
    return brownout_monitor_singleton().current_state();
}

[[maybe_unused]] uint32_t brownout_last_voltage_mv() noexcept {
    return brownout_driver_singleton().last_valid_mv();
}

[[maybe_unused]] bool brownout_is_power_source_attached() noexcept {
    return brownout_driver_singleton().attached_power_source() != nullptr;
}

// ─────────────────────────────────────────────────────────────────────
// MicoAir sensor consumer accessors
// ─────────────────────────────────────────────────────────────────────

void attach_imu_a(jihad::hal::IIMU* drv) noexcept {
    raw_imu_a_singleton() = drv;
    imu_source_a_singleton().set_driver(
        wrap_calibrated(cal_adapter_a_singleton(), drv));
}

void attach_imu_b(jihad::hal::IIMU* drv) noexcept {
    raw_imu_b_singleton() = drv;
    imu_source_b_singleton().set_driver(
        wrap_calibrated(cal_adapter_b_singleton(), drv));
}

void attach_imu_c(jihad::hal::IIMU* drv) noexcept {
    raw_imu_c_singleton() = drv;
    imu_source_c_singleton().set_driver(
        wrap_calibrated(cal_adapter_c_singleton(), drv));
}

// ─────────────────────────────────────────────────────────────────────
// set_imu_calibration / clear_imu_calibration (J-CRT Phase 2 /
// @req SR-CAL-001) — mirror of the pixhawk-6x board. Install (or clear)
// the on-flash CalibrationRecord into the board's calibration slot. Raw driver
// identity is retained so an already-attached channel is rebound immediately;
// no record loaded still means Rule #20 bit-identical raw passthrough.
// ─────────────────────────────────────────────────────────────────────
void set_imu_calibration(const runtime::CalibrationRecord& record) noexcept {
    imu_calibration_singleton()        = record;
    imu_calibration_loaded_singleton() = true;
    attach_imu_a(raw_imu_a_singleton());
    attach_imu_b(raw_imu_b_singleton());
    attach_imu_c(raw_imu_c_singleton());
}

[[maybe_unused]] bool imu_calibration_loaded() noexcept {
    return imu_calibration_loaded_singleton();
}

[[maybe_unused]] void clear_imu_calibration() noexcept {
    imu_calibration_singleton()        = runtime::CalibrationRecord{};
    imu_calibration_loaded_singleton() = false;
    attach_imu_a(raw_imu_a_singleton());
    attach_imu_b(raw_imu_b_singleton());
    attach_imu_c(raw_imu_c_singleton());
}

runtime::IImuSource* imu_source_a() noexcept {
    return &imu_source_a_singleton();
}

runtime::IImuSource* imu_source_b() noexcept {
    return &imu_source_b_singleton();
}

runtime::IImuSource* imu_source_c() noexcept {
    return &imu_source_c_singleton();
}

gnc::TripleImuVoter* imu_voter() noexcept {
    return &imu_voter_singleton();
}

[[maybe_unused]] bool imu_a_attached() noexcept {
    return imu_source_a_singleton().driver() != nullptr;
}

[[maybe_unused]] bool imu_b_attached() noexcept {
    return imu_source_b_singleton().driver() != nullptr;
}

[[maybe_unused]] bool imu_c_attached() noexcept {
    return imu_source_c_singleton().driver() != nullptr;
}

void attach_baro_primary(jihad::hal::IBaro* drv) noexcept {
    baro_primary_slot() = drv;
}

void attach_mag_internal(jihad::hal::IMag* drv) noexcept {
    mag_internal_slot() = drv;
}

void attach_primary_gps(jihad::hal::IGPS* drv) noexcept {
    gps_primary_slot() = drv;
}

void attach_primary_servo(jihad::hal::IServo* drv) noexcept {
    servo_primary_slot() = drv;
}

void install_uart_telemetry_writer(
    runtime::telemetry::TelemetryWriter writer, void* user) noexcept {
    g_uart_telemetry_writer = writer;
    g_uart_telemetry_user = user;
}

runtime::telemetry::TelemetryWriter uart_telemetry_writer() noexcept {
    return g_uart_telemetry_writer;
}

void* uart_telemetry_writer_user() noexcept {
    return g_uart_telemetry_user;
}

[[maybe_unused]] jihad::hal::IBaro* baro_primary() noexcept {
    return baro_primary_slot();
}

[[maybe_unused]] jihad::hal::IMag* mag_internal() noexcept {
    return mag_internal_slot();
}

[[maybe_unused]] jihad::hal::IGPS* primary_gps() noexcept {
    return gps_primary_slot();
}

[[maybe_unused]] jihad::hal::IServo* primary_servo() noexcept {
    return servo_primary_slot();
}

[[maybe_unused]] bool baro_primary_attached() noexcept {
    return baro_primary_slot() != nullptr;
}

[[maybe_unused]] bool mag_internal_attached() noexcept {
    return mag_internal_slot() != nullptr;
}

void set_sensor_bus_factory(SensorBusFactory* f) noexcept {
    g_sensor_bus_factory = f;
}

const SensorBusInitReport& last_sensor_bus_report() noexcept {
    return g_last_sensor_bus_report;
}

int sensor_buses_init() noexcept {
    g_last_sensor_bus_report =
        sensor_buses_init_impl(g_sensor_bus_factory);
#if !defined(__ARM_ARCH) && !defined(__ARM_ARCH_7EM__)
    // Host-only smoke tests intentionally have no materialized hardware
    // configuration.  This branch is absent from ARM flight builds, which
    // remain fail-closed on every authored assignment mismatch.
    if (g_last_sensor_bus_report.configuration.code
        == firmware::HardwareConfigurationValidationCode::NoGeneratedConfiguration) {
        return 0;
    }
#endif
    if (g_last_sensor_bus_report.has_configuration_error()) {
        return 107;
    }
    return g_last_sensor_bus_report.is_critical() ? 106 : 0;
}

// ─────────────────────────────────────────────────────────────────────
// @req SR-BRD-005, SR-BRD-007, SR-BOOT-001, SR-DRV-015,
//      SR-DRV-FAULT-DUMP-001, SR-BRD-MICOAIR-H743-001
// ─────────────────────────────────────────────────────────────────────
int board_init() noexcept {
    // 1. Clock tree — every later step assumes 480 MHz SYSCLK.
    if (int rc = clock_init(); rc != 0) {
        return rc;
    }

    // 2. LEDs first so subsequent failures can be communicated visually.
    if (int rc = status_led_init(); rc != 0) {
        return rc;
    }

    // 3. Tier-1 foundation (IWDG + MPU + fault-persist registration)
    //    via the shared orchestrator. MUST complete BEFORE any
    //    subsequent peripheral init that could hang or trigger a fault.
    //
    //    Wiring:
    //      * IWDG: 200 ms timeout — SOLE failsafe path on MicoAir
    //              (no PX4IO coprocessor), so this is the only thing
    //              that can save runaway servos if main loop hangs.
    //      * MPU:  4-region layout per the H7 memory map (bit-identical
    //              to pixhawk-6x because both boards share STM32H7).
    //      * Fault persist: Stm32H7FaultDumpDriver::persist_callback,
    //                      bound to the singleton above. The callback
    //                      writes the CrashDump to BBSRAM in O(88 B)
    //                      byte-wise volatile copies — ISR-safe.
    auto& fault_drv = fault_dump_singleton();
    drivers::fault::Stm32H7FaultDumpDriver::bind_singleton(&fault_drv);

    runtime::FlightBootInputs in;
    in.iwdg                   = &iwdg_singleton();
    in.iwdg_config.timeout_ms = kIwdgTimeoutMs;
    in.iwdg_config.lsi_hz     = platform::stm32::iwdg::kLsiHzNominal;
    in.mpu                    = &mpu_singleton();
    in.mpu_layout             = kMpuLayout;
    in.fault_persist =
        &drivers::fault::Stm32H7FaultDumpDriver::persist_callback;

    runtime::FlightBootOutputs out;
    const auto boot = runtime::flight_boot(in, &out);
    if (boot != runtime::BootStatus::OK) {
        // 100=clock or LED, 101=IWDG, 102=MPU layout encode, 103=MPU
        // configure, 104=fault registration. (101..104 mirror
        // BootStatus enum in flight_boot.hpp.)
        return 100 + runtime::to_int(boot);
    }

    // 4. Fault-recovery check — read BBSRAM, validate, optionally fire
    //    the beacon hook (which stashes the dump's PC/CFSR for the
    //    post-boot stage to forward via uart_telemetry_init).
    //
    //    Result codes are informational only — even on InvalidDumpCleared
    //    we proceed with normal boot; the corrupted dump has been
    //    cleared so it won't haunt us next reset.
    (void)fault_drv.check_on_boot();

    // 4b. Brown-out subsystem (v1.22 late-binding scaffold).
    //     Constructs the Ina226BrownoutDriver + BrownoutMonitor as
    //     unattached singletons. `sensor_buses_init()` (step 5, R2.3.x)
    //     will call `attach_brownout_power_source(&real_ina226)` once
    //     the I²C bus is open.
    if (!brownout_monitor_singleton().initialize(
            kBootBrownoutThresholds,
            &brownout_driver_singleton(),
            /*sink=*/nullptr)) {
        return 105;   // SR-PWR-BROWNOUT-001 init failure
    }

    // 4c. MicoAir dual-IMU voter scaffold. Source C is intentionally
    // inert because the board has no third IMU; the shared runtime
    // TripleImuVoter handles A+B valid + C stale as its normal 2-sensor
    // mean path. `sensor_buses_init()` late-binds A/B after the real
    // BMI270/BMI088 drivers initialise.
    (void)imu_source_a_singleton();
    (void)imu_source_b_singleton();
    (void)imu_source_c_singleton();
    (void)imu_voter_singleton();

    // 5. Pyro brought up DISARMED (DAL-A interlock chain stays open).
    //    Same shield as pixhawk-6x (jihad-pyro-shield-v1).
    if (int rc = pyro_disarm_init(); rc != 0) {
        return rc;
    }

    // 6. Sensor buses (SPI2 + I²C1/2 + FDCAN1). After this step,
    //    brown-out monitoring can be started in a follow-up session
    //    (Ina226BrownoutDriver depends on the I²C bus being open).
    //    NOTE: NO px4io_link_init() — single-MCU board, no IO coproc.
    if (int rc = sensor_buses_init(); rc != 0) {
        return rc;
    }

    // 7. Ground-station downlink telemetry. This stage reads
    //    `recovered_crash_info()` and, if `valid`, prepends a
    //    STATUSTEXT packet describing the prior crash.
    if (int rc = uart_telemetry_init(); rc != 0) {
        return rc;
    }

    return 0;
}

}  // namespace jihad::boards::micoair_h743
