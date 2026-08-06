// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/boards/pixhawk-6x/board_init.cpp — Peripheral bring-up
// orchestrator for Pixhawk 6X (FMUv6X) flight target.
// @req SR-BRD-007 SR-BOOT-001 SR-DRV-015 SR-DRV-FAULT-DUMP-001 SR-FAULT-001
//
// Called by firmware main() after Reset_Handler.  Brings the board up
// in a strict order; any non-zero return propagates back to main()
// which treats it as a fatal boot failure (LED red blink + halt).
//
// Bring-up order (Pixhawk 6X variant):
//   1. clock_init()           — SYSCLK 480 MHz, FLASH 4 WS, caches on
//   2. status_led_init()      — RED/GREEN/BLUE on PE3..5 (LEDs FIRST so
//                               every later step can blink a code)
//   3. flight_boot()          — IWDG arm + MPU configure + fault persist
//                               registration via the shared
//                               `jihad::runtime::flight_boot()`
//                               orchestrator (Sprint B.4/B.5/B.6).
//                               Wires the **production** drivers:
//                                 * Iwdg primitive (200 ms timeout)
//                                 * Mpu primitive (4-region default layout
//                                   covering the Pixhawk 6X memory map)
//                                 * Stm32H7FaultDumpDriver as the
//                                   `IFaultPersist` for the global
//                                   `jihad_fault_dispatch` C-linkage hook.
//   4. fault_dump_check_on_boot()
//                             — recover any prior crash from BBSRAM
//                               (4 KB @ 0x38800000, D3 power domain).
//                               Fires the beacon hook if a valid dump is
//                               found and clears the storage.
//   5. pyro_disarm_init()     — pyro shield brought up DISARMED (DAL A)
//   6. px4io_link_init()      — PX4IO failsafe-PWM coprocessor link
//                               (USART6 @ 1.5 Mbps; vendor protocol)
//   7. sensor_buses_init()    — revision-bound SPI/I2C/UART/CAN/PWM tuple
//   8. uart_telemetry_init()  — ground-station downlink on authored TELEM UART
//
// Brown-out monitoring (Ina226BrownoutDriver, J-R2.4.7) is intentionally
// NOT instantiated here: it depends on `sensor_buses_init()` having
// brought up the I²C bus that talks to the INA226. Wiring the brown-out
// poll task is a follow-up session that runs after sensor_buses_init().
//
// No in-flight termination receiver or command is initialized by this board.
//
// PX4-REF (silicon datasheet, read-only):
//   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/src/init.cpp  (sequence)
//   /home/yoga/PX4-Autopilot/boards/px4/fmu-v6x/src/board_config.h
//   (BBSRAM region: NuttX `stm32_bbsraminitialize(...)` mounts the same
//    4 KB region at 0x38800000 as `/fs/bbr/0..4`. JIHAD writes the
//    `CrashDump` struct directly at offset 0 — no FS layer.)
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
#include "hal/i_serial.hpp"
#include "hal/i_servo.hpp"
#include "sensor_buses_init.hpp"
#include "stm32_board_revision_io.hpp"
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

namespace jihad::boards::pixhawk_6x {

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
// CrashDump persistence — STM32H753 Backup SRAM
// ─────────────────────────────────────────────────────────────────────
//
// Pixhawk 6X uses the STM32H753II's Backup SRAM at 0x38800000 (4 KB,
// D3 power domain). The region is preserved across warm reset and across
// cold reset iff VBAT remains powered. RM0433 §39.4.4 (BKPSRAM access).
//
// On a host build (no STM32 silicon), we route the dump to a heap
// allocation so the integration test can exercise the same code paths.
constexpr std::uintptr_t kBbsramBase = 0x38800000u;
constexpr std::size_t    kBbsramSize = 4096u;

#if defined(JIHAD_BOARD_PIXHAWK_6X) && defined(__ARM_ARCH)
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
// (via `uart_telemetry_init()` in step 8 of board_init).
//
// At this stage of the boot we don't have UART up yet, so we just
// stash the dump's PC into a static for the post-boot stage to read.
// This is a deliberate design: the beacon emission has to be
// allocation-free + UART-free at recovery time, since check_on_boot()
// runs BEFORE step 7's sensor_buses_init.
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

// ─────────────────────────────────────────────────────────────────────
// Brown-out subsystem singletons (v1.22 — late-binding scaffold)
// ─────────────────────────────────────────────────────────────────────
//
// The brown-out adapter (J-R2.4.7) is constructed EAGERLY at boot with
// a null IPower source. It returns `cfg.boot_default_mv` (5000 mV
// Nominal) from `read_supply_mv()` until `sensor_buses_init()` (R2.3.x)
// brings up the INA226 driver and calls `attach_brownout_power_source()`
// below. Without late binding, the brown-out subsystem couldn't exist
// at boot, leaving a code-architectural gap.
//
// The BrownoutMonitor is initialized with very-loose thresholds at boot
// so the boot-default 5000 mV always classifies as Nominal. The mission
// stage (after sensor_buses_init) can construct a new monitor with the
// real rail thresholds and replace ours via the singleton.

drivers::power::Ina226BrownoutDriver& brownout_driver_singleton() noexcept {
    static drivers::power::Ina226BrownoutConfig cfg{};
    // boot_default_mv stays at the struct default (5000 mV Nominal) —
    // safe for any 5V or 12V battery rail at idle.
    static drivers::power::Ina226BrownoutDriver drv(
        /*ina226=*/nullptr,   // late-attached by sensor_buses_init
        cfg);
    return drv;
}

runtime::BrownoutMonitor& brownout_monitor_singleton() noexcept {
    static runtime::BrownoutMonitor mon;
    return mon;
}

// Conservative boot-time thresholds. Any rail with >= 1 V reading
// classifies as Nominal — the boot default (5000 mV) trivially passes.
// `sensor_buses_init()` can replace the monitor with tighter thresholds
// once the actual rail voltage is known (3.3 V chip / 5 V servo /
// 11-25 V battery — board-configurable per `board.yaml` `power_rail`).
constexpr runtime::BrownoutThresholds kBootBrownoutThresholds = {
    /*warning_mv*/    1000u,   // 1.0V — far below any real rail
    /*critical_mv*/   900u,    // 0.9V — within validate_thresholds range
    /*hysteresis_mv*/ 50u,
};

// ─────────────────────────────────────────────────────────────────────
// Triple-IMU voter scaffold (J-R2.3.9 / @req SR-HW-IMU-VOTE-001)
// ─────────────────────────────────────────────────────────────────────
//
// Pixhawk 6X carries revision-specific IMU populations. The authoritative
// tuple is detected from the FMU hardware revision and matched to the exact
// authored `variant_id`; V6X_8 uses three independently-instantiated
// ICM-45686 drivers while V6X_16 uses ICM-42688P plus BMI088.
//
// Mirror of the brown-out scaffold: at boot we instantiate the three
// `HalImuSource` adapters with `nullptr` drivers, plus the
// `TripleImuVoter` with default config.  The factory side
// `sensor_buses_init()` opens the production buses and calls
// `attach_imu_a/b/c(IIMU*)`
// once each driver's `init()` has succeeded, swapping in the live
// silicon read path.
//
// Any bring-up failure stays visible in `SensorBusInitReport`; the voter
// never receives an invented sensor sample.
//
// Lifetime contract:
//   * The `HalImuSource` adapters and the voter are function-local
//     statics so their constructors run only after `clock_init()`.
//   * They are NEVER destroyed — they live for the entire firmware
//     lifetime (matching `iwdg_singleton`, `mpu_singleton`, etc.).
//   * The `latest()` hot path is allocation-free + non-blocking, so
//     it is safe to call from the 1 kHz nav task.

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
    static gnc::TripleImuVoter voter{};   // default VoterConfig
    return voter;
}

// ─────────────────────────────────────────────────────────────────────
// IMU calibration slot (J-CRT Phase 2 / @req SR-CAL-001 SR-HW-IMU-VOTE-001)
//
// Late-binding scaffold — mirrors `attach_brownout_power_source()`. The
// future verified calibration boot binding parses the on-flash
// `CalibrationRecord` and, when a valid record is
// present, calls `set_imu_calibration(record)` BEFORE `sensor_buses_init()`
// late-binds the raw drivers. `attach_imu_a/b/c()` then consult this slot:
//   * slot loaded  → wrap the raw `IIMU*` in a `CalibratedImuAdapter`
//                    (stored in the per-channel singleton below so it
//                    outlives every `read()`) and attach THAT.
//   * slot empty   → attach the raw `IIMU*` verbatim. This is the
//                    Rule #20 bit-identical default-off path: with no
//                    calibration loaded the read chain is byte-for-byte
//                    identical to the pre-Phase-2 firmware.
//
// The record + flag are function-local statics so they share the
// firmware-lifetime storage class of the IMU source singletons. The
// adapter wraps a `hal::IIMU&` (non-owning) so the per-channel
// `std::optional<CalibratedImuAdapter>` is re-`emplace`d on every
// attach to re-seat the reference at the freshly-bound raw driver.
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

// Resolve the pointer that should be handed to a `HalImuSource` for a
// freshly bound raw driver. Single decision point (Rule #23 SSOT) shared
// by all three `attach_imu_*` hooks:
//   * raw == nullptr            → clear the channel's adapter + detach.
//   * calibration NOT loaded    → return the raw pointer verbatim
//                                 (Rule #20 bit-identical passthrough).
//   * calibration loaded        → (re)build the channel's adapter around
//                                 the raw driver and return the adapter.
// `slot` is the per-channel adapter storage; re-`emplace` re-seats the
// adapter's non-owning `hal::IIMU&` at the new raw driver.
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

// Per board.yaml `watchdogs.iwdg_timeout_ms` (200 ms).
constexpr uint32_t kIwdgTimeoutMs = 200;

// MPU layout — Pixhawk 6X memory map (board.yaml §memory_map).
// flash:    2 MB at 0x08000000  (STM32H753II)
// ram:    512 KB at 0x24000000  (AXI SRAM)
// stack_top:           0x24080000  (top of AXI SRAM, MSP grows down)
// peripheral block:    0x40000000 + 512 MB
// stack_guard_size:    256 B (matches Sprint v1.11 stack_guard.cpp)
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
// R2.2 baseline: stub bring-up steps that document the contract.  Real
// implementations land in:
//   * status_led_init()       — R2.2.6 HIL (LED blink as boot heartbeat)
//   * pyro_disarm_init()      — R2.5.2 (DAL-A pyro shield, two-person
//                                       arming + continuity check)
//   * px4io_link_init()       — R2.4.1 (PX4IO IOPacket protocol)
//   * sensor_buses_init()     — R2.3.1..R2.3.7 (driver factories)
//   * uart_telemetry_init()   — R2.6.3 (downlink telemetry protocol)
//
// Each stub returns 0 so the host build links and the boot smoke-test
// can verify ordering without real silicon.  HIL bench (R2.2.6) flips
// each one to a real implementation behind the same signature.
// ─────────────────────────────────────────────────────────────────────

// ─────────────────────────────────────────────────────────────────────
// Phase 0d (J-FLIGHT-WIRE.0d) — board-init stubs with structured
// telemetry hooks.
//
// Closes `MOCK_DEBT::board-init-stubs-{leds,pyro-disarm,px4io-link}-pending`
// (Cat 0, Phase 0d) for the "visibility" half. The "drives real
// silicon" half (LED toggling, pyro shield disarm, PX4IO IOPacket
// handshake) is HIL-gated (R2.2.6 bench) and ships in a follow-up
// session.
//
// Per BOARD_PAYLOAD_DELIVERY_PLAN.md §5 Phase 0d acceptance:
//   "may ship with `_PENDING_HIL_VALIDATION` build flag that still
//    returns 0 but at least logs the call to the structured logger
//    (J-R7.33.x)".
//
// The structured logger landing zone (Rule #33) is `shared/observability/
// structured_logger.cpp` — not yet built. As an interim, each stub
// publishes a flag via `g_board_init_stub_called[]` so the structured
// logger (when it lands) can pick the values up + emit a single audit
// event at boot.
// ─────────────────────────────────────────────────────────────────────
enum BoardInitStubId : int {
    kStubStatusLed   = 0,
    kStubPyroDisarm  = 1,
    kStubPx4ioLink   = 2,
    kStubCount       = 3,
};

// One bit per stub. Set by the stub on entry, read by the
// post-boot telemetry stage (uart_telemetry_init can pick up the
// pattern when J-R7.33.x ships).
volatile uint32_t g_board_init_stub_called[kStubCount] = {0, 0, 0};

int status_led_init() noexcept {
    g_board_init_stub_called[kStubStatusLed] = 1u;
    // HIL-deferred: real GPIO toggle on PE3/4/5 (LED_RED/GREEN/BLUE
    // per pin_map.hpp) — needs R2.2.6 HIL bench to validate LED
    // visibility. Until then, return 0 so the boot sequence
    // continues (LEDs not lit is not a flight blocker).
    return 0;
}

int pyro_disarm_init() noexcept {
    g_board_init_stub_called[kStubPyroDisarm] = 1u;
    // HIL-deferred: drive the DAL-A pyro shield's DISARM line LOW
    // (per board.yaml::actuators.pyro shield wiring) + assert the
    // arm-interlock GPIO (nARMED on PE6, ACTIVE LOW). Until R2.5.2
    // wires the DAL-A shield, this is "safe by default" because the
    // shield ships disarmed from the factory + arming requires an
    // explicit two-person key.
    return 0;
}

int px4io_link_init() noexcept {
    g_board_init_stub_called[kStubPx4ioLink] = 1u;
    // HIL-deferred: USART6 @ 1.5 Mbps handshake with the PX4IO
    // coprocessor (vendor-shipped on Pixhawk 6X). Until the IOPacket
    // protocol driver lands (R2.4.1), the FMU runs without failsafe
    // PWM backup — the main flight loop's IServo driver (Phase 0b/0c)
    // handles all actuator output directly.
    return 0;
}

// Public accessor for the post-boot telemetry stage. Returns a bitmask:
//   bit 0 — status_led_init  was called
//   bit 1 — pyro_disarm_init was called
//   bit 2 — px4io_link_init  was called
// All bits set on a clean boot.
[[maybe_unused]] uint32_t board_init_stub_call_mask() noexcept {
    uint32_t mask = 0;
    for (int i = 0; i < kStubCount; ++i) {
        if (g_board_init_stub_called[i] != 0u) {
            mask |= (1u << i);
        }
    }
    return mask;
}

// SR-HW-IMU-WIRE-001 — `sensor_buses_init()` storage at namespace
// scope so tests can call it; the `g_sensor_bus_factory` slot defaults
// to nullptr (= host-stub factory, every slot "spi-unavailable").
// Made non-static so the test TU can link directly; ARM build is
// unaffected since the factory pointer just stays null until a board-
// specific TU calls `set_sensor_bus_factory()`.
SensorBusFactory*  g_sensor_bus_factory      = nullptr;
BoardRevisionIo*   g_board_revision_io       = nullptr;
SensorBusInitReport g_last_sensor_bus_report = {};

// J-R2.6.3 — UART downlink bring-up + recovered-crash telemetry.
//
// The authored RFD900x sensor-bus installation installs its bounded UART
// writer into `g_uart_telemetry_writer` before this stage. If that optional
// installation is absent or failed, the slot remains null and the call below
// is a visible no-op; it is never reported as a successful hardware stream.
//
// Note: this stage is best-effort. A formatter or transport failure
// MUST NOT fail boot — the function returns 0 unless the lookup of the
// crash info itself fails (which it can't on a clean program).
runtime::telemetry::TelemetryWriter g_uart_telemetry_writer = nullptr;
void*                               g_uart_telemetry_user   = nullptr;
jihad::hal::IBaro*                  g_primary_baro          = nullptr;
jihad::hal::IMag*                   g_primary_mag           = nullptr;
jihad::hal::IGPS*                   g_primary_gps           = nullptr;
jihad::hal::IServo*                 g_primary_servo         = nullptr;
jihad::hal::ISerial*                g_seeker_serial         = nullptr;

}  // namespace

void attach_primary_baro(jihad::hal::IBaro* driver) noexcept {
    g_primary_baro = driver;
}

void attach_primary_mag(jihad::hal::IMag* driver) noexcept {
    g_primary_mag = driver;
}

void attach_primary_gps(jihad::hal::IGPS* driver) noexcept {
    g_primary_gps = driver;
}

void attach_primary_servo(jihad::hal::IServo* driver) noexcept {
    g_primary_servo = driver;
}

void attach_seeker_serial(jihad::hal::ISerial* serial) noexcept {
    g_seeker_serial = serial;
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

jihad::hal::IBaro* primary_baro() noexcept { return g_primary_baro; }
jihad::hal::IMag* primary_mag() noexcept { return g_primary_mag; }
jihad::hal::IGPS* primary_gps() noexcept { return g_primary_gps; }
jihad::hal::IServo* primary_servo() noexcept { return g_primary_servo; }
jihad::hal::ISerial* seeker_serial() noexcept { return g_seeker_serial; }

// Forward decl of the public accessor; defined further below.
const RecoveredCrashInfo& recovered_crash_info() noexcept;

namespace {

int uart_telemetry_init() noexcept
{
    // Wall-clock origin: we don't have RTC yet at boot stage 8, so
    // stamp the recovered timestamp from the dump (or 0 on clean boot).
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

// ─────────────────────────────────────────────────────────────────────
// Brown-out subsystem accessors (v1.22)
//
// `sensor_buses_init()` now:
//   1. Open the I²C bus that talks to the INA226
//   2. Construct an `Ina226Driver` on that bus
//   3. Call `init()` on the INA226 driver
//   4. Call `attach_brownout_power_source(&ina226_driver)` below
//      — at this point the brown-out monitor starts seeing real rail
//      voltage instead of the 5000 mV boot default.
//
// The mission stage scheduler then calls `brownout_tick(now_us)` at
// the brown-out monitor's nominal rate (typically 10 Hz health task).
// ─────────────────────────────────────────────────────────────────────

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
// Triple-IMU voter accessors (J-R2.3.9 / @req SR-HW-IMU-VOTE-001)
//
// `sensor_buses_init()` now:
//   1. Detect the board variant and open its authored SPI buses
//   2. Construct the exact driver tuple for that physical variant
//   3. Call `init()` on each driver (probe + reset + configure)
//   4. Call `attach_imu_a/b/c(&driver)` below
//      — at this point the voter starts seeing real silicon samples
//      instead of the inert `valid = false` boot state.
//
// The flight tasks registrar (`register_flight_tasks()`) consumes the
// pointers returned by `imu_voter()` + `imu_source_a/b/c()` to wire
// the triple-IMU bindings on the nav task.  See
// `test_flight_tasks_triple_imu.cpp` for the exact contract the
// runtime side enforces.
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
// set_imu_calibration (J-CRT Phase 2 / @req SR-CAL-001)
//
// Install the on-flash `CalibrationRecord` into the board's calibration
// slot. Called by the boot orchestrator after the loader parses CAL and
// BEFORE `sensor_buses_init()` late-binds the raw drivers, so the first
// `attach_imu_*()` already wraps the live silicon in a
// `CalibratedImuAdapter`. Copies the record by value (POD, allocation-
// free) into firmware-lifetime storage.
//
// The raw-driver slots make installation order-independent: channels already
// attached by board_init() are rebound immediately through the calibrated
// adapter. This prevents a valid record from becoming accepted dead data.
//
// Not calling this (or never having a valid CAL record on flash) leaves
// the slot empty → raw passthrough → Rule #20 bit-identical default-off.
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

// Clear the calibration slot back to the empty (raw-passthrough) state.
// Production never un-calibrates a live flight, but the boot orchestrator
// uses this to keep the Rule #20 default-off path reachable when CAL is
// absent/unverified, and tests use it to restore the inert baseline.
// Existing channels are rebound to their raw drivers immediately.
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

// ─────────────────────────────────────────────────────────────────────
// SR-HW-IMU-WIRE-001 — sensor-bus factory test seam.
//
// Host integration tests inject a deterministic fake factory. The ARM board
// TU installs the production STM32 factory before board_init(), so the flight
// image opens actual MMIO-backed SPI/I2C/UART/CAN/PWM transports.
// ─────────────────────────────────────────────────────────────────────
void set_sensor_bus_factory(SensorBusFactory* f) noexcept {
    g_sensor_bus_factory = f;
}

void set_board_revision_io(BoardRevisionIo* io) noexcept {
    g_board_revision_io = io;
}

const SensorBusInitReport& last_sensor_bus_report() noexcept {
    return g_last_sensor_bus_report;
}

// SR-HW-IMU-WIRE-001 — `sensor_buses_init()` public entry. The
// board_init() body in this TU + the test TU both call this; it
// dispatches to `sensor_buses_init_impl(factory)` from the
// sensor_buses_init.cpp TU.
//
// Per the SR-HW-IMU-VOTE-001 contract, the voter tolerates 2-of-3.
// `is_critical()` (< 2 alive) returns 106 so flight_boot can refuse
// to proceed past sensor_buses_init — but only when a real factory
// was installed. No factory installed (g_sensor_bus_factory == nullptr)
// is the host-build default: every slot reports "spi-unavailable",
// the voter stays `AllFaulted`, and `flight_tasks_triple_imu` already
// handles that via `nav_starved`. Returning 0 preserves the legacy
// smoke-test contract.
int sensor_buses_init() noexcept {
    if (g_board_revision_io == nullptr) {
        g_board_revision_io = production_board_revision_io();
    }
    g_last_sensor_bus_report =
        sensor_buses_init_impl(
            g_sensor_bus_factory, nullptr, g_board_revision_io);
#if !defined(__ARM_ARCH) && !defined(__ARM_ARCH_7EM__)
    // Host-only smoke tests intentionally have no materialized hardware
    // configuration.  Keep that inert legacy fixture reachable without
    // weakening the ARM image: a real flight build must pass every authored
    // assignment check below.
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
// @req SR-BRD-005, SR-BRD-007, SR-BOOT-001, SR-DRV-015, SR-DRV-FAULT-DUMP-001
// @req SR-HW-IMU-VOTE-001 SR-HW-IMU-WIRE-001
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
    //    via the shared orchestrator.  MUST complete BEFORE any
    //    subsequent peripheral init that could hang or trigger a fault.
    //
    //    Wiring:
    //      * IWDG: 200 ms timeout (board.yaml § watchdogs.iwdg_timeout_ms)
    //      * MPU:  4-region layout per the Pixhawk 6X memory map
    //      * Fault persist: Stm32H7FaultDumpDriver::persist_callback,
    //                      bound to the singleton above.  The callback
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
    //     unattached singletons that return the 5000 mV boot default
    //     from `read_supply_mv()`. `sensor_buses_init()` (step 6, R2.3.x)
    //     will call `attach_brownout_power_source(&real_ina226)` to
    //     swap in the live source. Failing initialize would be a
    //     programming error (boot thresholds are statically valid).
    if (!brownout_monitor_singleton().initialize(
            kBootBrownoutThresholds,
            &brownout_driver_singleton(),
            /*sink=*/nullptr)) {
        return 105;   // SR-PWR-BROWNOUT-001 init failure
    }

    // 4c. Triple-IMU voter scaffold (J-R2.3.9 / @req SR-HW-IMU-VOTE-001).
    //     Materialise the three `HalImuSource` adapters and the
    //     `TripleImuVoter` singleton so their function-local statics
    //     are constructed deterministically before any subsequent
    //     stage (e.g. `sensor_buses_init` step 7, or the flight-tasks
    //     registrar) reads them.  The adapters start with null
    //     drivers — `sensor_buses_init` will call `attach_imu_a/b/c()`
    //     once the SPI bus + IIMU drivers are up.  No failure path
    //     here: construction is allocation-free + cannot throw.
    (void)imu_source_a_singleton();
    (void)imu_source_b_singleton();
    (void)imu_source_c_singleton();
    (void)imu_voter_singleton();

    // 5. Pyro brought up DISARMED (DAL-A interlock chain stays open).
    if (int rc = pyro_disarm_init(); rc != 0) {
        return rc;
    }

    // 6. PX4IO coprocessor link.  PX4IO firmware is vendor-shipped on
    //    the on-board STM32F100; we only speak IOPacket to it.
    if (int rc = px4io_link_init(); rc != 0) {
        return rc;
    }

    // 7. Sensor buses.  After this step, brown-out monitoring can be
    //    started in a follow-up session (Ina226BrownoutDriver depends
    //    on the I²C bus being open).
    if (int rc = sensor_buses_init(); rc != 0) {
        return rc;
    }

    // 8. Ground-station downlink telemetry.  This stage reads
    //    `recovered_crash_info()` and, if `valid`, prepends a
    //    STATUSTEXT packet describing the prior crash.
    if (int rc = uart_telemetry_init(); rc != 0) {
        return rc;
    }

    return 0;
}

}  // namespace jihad::boards::pixhawk_6x
