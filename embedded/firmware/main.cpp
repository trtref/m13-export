// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/firmware/main.cpp — J-15.4 mission/preflight ARM entry.
//
// With JIHAD_HAS_FLIGHT_CORE, the boot sequence (called from board startup.S
// after .data/.bss init) is:
//
//   main()
//     1. FPU enable (CPACR — Cortex-M7 double-precision)
//     2. board_init() — clock tree, IWDG, MPU, fault persist,
//        driver scaffold, sensor buses
//     3. run the authority-separated BIT/calibration preflight seam
//     4. verify + decode FlightGnc
//     5. verify + decode BoardEventBinding authority
//     6. halt before scheduler/HAL activation until endpoint HAL/HIL closes
//
// There is deliberately no event binding or scheduler startup in this image:
// Phase 0B has no active board-event authority.  A future FlightEventPlan must
// introduce its own qualified runtime path instead of reviving v2 semantics.
//
// Without a locked mission source slate, CMake defines
// JIHAD_HARDWARE_PREFLIGHT_ONLY and this TU runs the board's bounded physical
// sensor preflight, publishes its CRC-protected report to the fixed SWD
// mailbox, then remains in the heartbeat loop. The explicit preflight build
// tag prevents this image from being represented as flight firmware.
//
// @req SR-DEP-001  Firmware Build Reproducibility
// @req SR-DEP-002  Signed Firmware Manifest

#include <cstdint>

#ifdef JIHAD_HAS_FLIGHT_CORE
#include "flight_authority_keys.generated.hpp"
#include "jihad/runtime/flight_package_boot_gate.hpp"
#include "jihad/runtime/flight_preflight_init.hpp"
#include "jihad/runtime/payload_signature.hpp"
#endif

#ifdef JIHAD_HAS_FLIGHT_CORE
extern "C" {
extern const std::uint8_t _flight_gnc_section_start[];
extern const std::uint8_t _flight_gnc_section_size[];
extern const std::uint8_t _board_event_binding_section_start[];
extern const std::uint8_t _board_event_binding_section_size[];
}
#endif

// Board-specific init — resolved at link time based on JIHAD_BOARD.
#if defined(JIHAD_BOARD_PIXHAWK_6X)
namespace jihad::boards::pixhawk_6x { int board_init() noexcept; }
static int do_board_init() { return jihad::boards::pixhawk_6x::board_init(); }
#ifdef JIHAD_HAS_FLIGHT_CORE
namespace jihad::boards::pixhawk_6x {
void set_imu_calibration(const jihad::runtime::CalibrationRecord&) noexcept;
}
static bool do_install_calibration(
    const jihad::runtime::CalibrationRecord& record) noexcept {
    jihad::boards::pixhawk_6x::set_imu_calibration(record);
    return true;
}
static constexpr bool kBoardConsumesCalibration = true;
#endif
#elif defined(JIHAD_BOARD_MICOAIR_H743)
namespace jihad::boards::micoair_h743 { int board_init() noexcept; }
static int do_board_init() { return jihad::boards::micoair_h743::board_init(); }
#ifdef JIHAD_HAS_FLIGHT_CORE
namespace jihad::boards::micoair_h743 {
void set_imu_calibration(const jihad::runtime::CalibrationRecord&) noexcept;
}
static bool do_install_calibration(
    const jihad::runtime::CalibrationRecord& record) noexcept {
    jihad::boards::micoair_h743::set_imu_calibration(record);
    return true;
}
static constexpr bool kBoardConsumesCalibration = true;
#endif
#elif defined(JIHAD_BOARD_BADR3_H753)
namespace jihad::boards::badr3_h753 { int board_init() noexcept; }
static int do_board_init() { return jihad::boards::badr3_h753::board_init(); }
#elif defined(JIHAD_BOARD_MPILOT_H753)
#if defined(JIHAD_HARDWARE_PREFLIGHT_ONLY)
namespace jihad::boards::mpilot_h753 {
int hardware_configuration_preflight() noexcept;
int hardware_configuration_preflight_refresh() noexcept;
}
static int do_hardware_preflight() {
    return jihad::boards::mpilot_h753::hardware_configuration_preflight();
}
static int do_hardware_preflight_refresh() {
    return jihad::boards::mpilot_h753::hardware_configuration_preflight_refresh();
}
#else
namespace jihad::boards::mpilot_h753 { int board_init() noexcept; }
static int do_board_init() { return jihad::boards::mpilot_h753::board_init(); }
#endif
#else
static int do_board_init() { return 0; }
#endif

#if defined(JIHAD_HAS_FLIGHT_CORE) && \
    !defined(JIHAD_BOARD_PIXHAWK_6X) && \
    !defined(JIHAD_BOARD_MICOAIR_H743)
static bool do_install_calibration(
    const jihad::runtime::CalibrationRecord&) noexcept {
    return false;
}
static constexpr bool kBoardConsumesCalibration = false;
#endif

#if !defined(JIHAD_BOARD_MPILOT_H753) || !defined(JIHAD_HARDWARE_PREFLIGHT_ONLY)
static int do_hardware_preflight() { return 0; }
static int do_hardware_preflight_refresh() { return 0; }
#endif

namespace jihad::firmware {

extern "C" {
#ifdef JIHAD_HARDWARE_PREFLIGHT_ONLY
[[gnu::used]] extern const char kFirmwareBuildTag[] =
    "JIHAD-HW-PREFLIGHT-NO-FLIGHT-CORE";
#else
[[gnu::used]] extern const char kFirmwareBuildTag[] =
    "JIHAD-PHASE0B-GNC-CONTAINMENT-NO-EVENT-AUTHORITY";
#endif
[[gnu::used]] const char kFirmwareToolchain[] = "arm-none-eabi";
[[gnu::used]] const std::uint32_t kFirmwareSchemaVersion = 0x000F'0B00U;
}

volatile std::uint32_t g_heartbeat = 0;
// SWD-visible deterministic boot state. This image never claims flight-ready;
// the value records the last gate reached before the containment halt.
volatile std::uint32_t g_boot_diagnostic = 0;

}  // namespace jihad::firmware

// Stubs required by the bare-metal link (newlib nano + libstdc++).
extern "C" {
void _init(void) {}
void _fini(void) {}
void *__dso_handle = nullptr;
}

static void enable_fpu() noexcept
{
    volatile auto* cpacr = reinterpret_cast<volatile std::uint32_t*>(0xE000ED88U);
    *cpacr |= (0xFU << 20);
    __asm__ volatile("dsb");
    __asm__ volatile("isb");
}

extern "C" [[noreturn]] int main(void)
{
    enable_fpu();

#ifdef JIHAD_HARDWARE_PREFLIGHT_ONLY
    const int preflight_rc = do_hardware_preflight();
    if (preflight_rc != 0) {
        for (;;) { __asm__ volatile("bkpt 0x03"); }
    }
    std::uint32_t live_refresh_divider = 0U;
    for (;;) {
        ++jihad::firmware::g_heartbeat;
        ++live_refresh_divider;
        if (live_refresh_divider >= 1000000U) {
            live_refresh_divider = 0U;
            (void)do_hardware_preflight_refresh();
        }
        __asm__ volatile("nop");
    }
#endif

#ifdef JIHAD_HAS_FLIGHT_CORE
    const int board_rc = do_board_init();
    if (board_rc != 0) {
        jihad::firmware::g_boot_diagnostic =
            0x0100U | static_cast<std::uint32_t>(board_rc & 0xFF);
        for (;;) { __asm__ volatile("bkpt 0x01"); }
    }

    // Preserve the active preflight capabilities without reviving the retired
    // Mission/Params/Catalog/Chain aggregate. BIT remains an optional injected
    // board seam exactly as before; signed calibration is attempted on boards
    // with a real runtime consumer, and successful load must be installed.
    jihad::runtime::FlightPreflightInputs preflight_inputs{};
    if (kBoardConsumesCalibration) {
        preflight_inputs.calibration_policy =
            jihad::runtime::CalibrationBootPolicy::Advisory;
        preflight_inputs.calibration_loader =
            &jihad::runtime::load_calibration_from_flash;
        preflight_inputs.calibration_installer = &do_install_calibration;
    }
    jihad::runtime::FlightPreflightOutputs preflight_outputs{};
    const auto preflight_status = jihad::runtime::flight_preflight_init(
        preflight_inputs, &preflight_outputs);
    if (preflight_status != jihad::runtime::FlightPreflightStatus::Ok) {
        jihad::firmware::g_boot_diagnostic =
            0x0200U | static_cast<std::uint32_t>(preflight_status);
        for (;;) { __asm__ volatile("bkpt 0x02"); }
    }
    if (preflight_outputs.degraded) {
        jihad::firmware::g_boot_diagnostic =
            0x0280U |
            static_cast<std::uint32_t>(
                preflight_outputs.calibration_load_result);
    } else {
        jihad::firmware::g_boot_diagnostic = 0x0200U;
    }

    // FlightGnc is the active immutable GNC authority. The reusable boot gate
    // verifies and decodes it before accepting the BoardEventBinding package;
    // this ordering is host-tested and prevents event bindings from becoming
    // their own GNC authority.
    auto& package_verifier = jihad::runtime::default_payload_verifier();
    const auto section_size = [](const std::uint8_t* symbol) noexcept {
        return reinterpret_cast<std::uintptr_t>(symbol);
    };
    jihad::runtime::FlightPackageBootGateInputs package_inputs{};
    package_inputs.gnc_partition = _flight_gnc_section_start;
    package_inputs.gnc_partition_size =
        section_size(_flight_gnc_section_size);
    package_inputs.gnc_authority_key =
        jihad::runtime::kFlightGncAuthorityPublicKey.data();
    package_inputs.board_event_binding_partition =
        _board_event_binding_section_start;
    package_inputs.board_event_binding_partition_size =
        section_size(_board_event_binding_section_size);
    package_inputs.board_event_binding_authority_key =
        jihad::runtime::kBoardEventBindingAuthorityPublicKey.data();
    package_inputs.verifier = &package_verifier;

    // Static storage keeps the bounded decoded package out of the small boot
    // stack and leaves it available to the future event-authority integration.
    static jihad::runtime::FlightPackageBootGateOutputs package_outputs{};
    const auto package_status =
        jihad::runtime::evaluate_flight_package_boot_gate(
            package_inputs, &package_outputs);

    if (package_status ==
            jihad::runtime::FlightPackageBootGateStatus::BoardEventMissing) {
        jihad::firmware::g_boot_diagnostic = 0x0E00U;
        for (;;) { __asm__ volatile("bkpt 0x0E"); }
    }
    if (package_status ==
            jihad::runtime::FlightPackageBootGateStatus::Ready) {
        // Authority packages are decoded, but event HAL activation still
        // waits for the endpoint sink/HIL closure.
        jihad::firmware::g_boot_diagnostic = 0x0F00U;
        for (;;) { __asm__ volatile("bkpt 0x0F"); }
    }

    // Every rejection remains visible through SWD and halts before scheduler
    // or actuator activation. There is no retired fallback/default payload.
    jihad::firmware::g_boot_diagnostic =
        0x0400U | static_cast<std::uint32_t>(package_status);
    for (;;) { __asm__ volatile("bkpt 0x04"); }
#endif

    for (;;) {
        ++jihad::firmware::g_heartbeat;
        __asm__ volatile("nop");
    }
}
