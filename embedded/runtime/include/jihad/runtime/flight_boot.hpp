// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/flight_boot.hpp
// @req SR-BOOT-001 SR-STACK-GUARD-001
//
// Flight-boot orchestrator — composes the Sprint B foundation primitives
// (IWDG + MPU + Fault Dump + Stack Guard) into the single canonical
// bring-up sequence that every board (Nucleo-H743, Pixhawk 6X,
// MicoAir-H743, JIHAD-FC-v1) shares.
//
// Boards delegate to this orchestrator instead of duplicating the
// peripheral-initialization order.  The orchestrator is **board-agnostic**:
// it takes the board's IWDG/MPU/Fault config + register accessors as
// inputs and returns a status code.  This keeps it host-testable via
// recording mocks and avoids any direct MMIO from this layer.
//
// Sequence (per HARDWARE_MASTER_PLAN.md §6.3 Tier-1 Critical):
//
//   1. IWDG arm (Sprint B.4 / R2.4.5) — must happen FIRST so any hang in
//      subsequent init steps still leads to deterministic reset.
//
//   2. MPU configure default layout (Sprint B.5) — must happen BEFORE
//      stack-guard install so the MPU-protected guard band (typically
//      256 B at the bottom of every task stack) is enforced before the
//      software canary paints overlap or get tripped by a misaligned
//      region.
//
//   3. Stack guard install (Sprint D / R2.6) — must happen AFTER MPU is
//      enabled (step 2) so the MPU-protected guard band exists, and
//      BEFORE the scheduler runs any task so the canary patterns are
//      laid down before the first context switch could push the SP into
//      virgin words.
//
//   4. Fault handler registration (Sprint B.6) — must happen BEFORE the
//      first task runs so any crash from this point onward is captured.
//      In hardware this is wired in `startup.S` by pointing the vector
//      table at the asm thunks (see embedded/platform/stm32/fault_asm/
//      for the assembly file).  This orchestrator only records that the
//      registration was REQUESTED — the actual vector-table install is
//      done in the .S file linked into the board image.
//
// What this header is NOT:
//   * It does NOT call clock_init / led_init / uart_init — those remain
//     in the board-specific `board_init.cpp` because they are pin-bound.
//   * It does NOT start the scheduler — that is the caller's
//     responsibility (typically firmware main()).

#pragma once

#include <cstdint>

#include "jihad/platform/stm32/fault_dump.hpp"
#include "jihad/platform/stm32/iwdg.hpp"
#include "jihad/platform/stm32/mpu.hpp"
#include "jihad/runtime/stack_guard.hpp"

namespace jihad::runtime {

// Status codes returned by `flight_boot()`.  Always non-negative; 0 ==
// success.  These map 1:1 to the order in which steps execute so the
// caller can pinpoint exactly which step failed.
enum class BootStatus : int {
    OK                            = 0,
    IwdgInitFailed                = 1,   // IWDG `init()` returned false
    MpuLayoutEncodeFailed         = 2,   // `make_default_layout()` rejected the config
    MpuConfigureFailed            = 3,   // `configure_default_layout()` returned false
    FaultRegistrationFailed       = 4,   // unused on host (asm thunk is a build-time wire)
    StackGuardRegisterFailed      = 5,   // `register_task()` rejected one of the regions
    StackGuardPaintFailed         = 6,   // `paint_all_canaries()` painted fewer than registered
    UnknownPhase                  = 99,
};

// Convert BootStatus → C int for the legacy `board_init` return type.
constexpr int to_int(BootStatus s) noexcept {
    return static_cast<int>(s);
}

// All inputs the orchestrator needs.  All fields are mandatory unless
// noted.  Pass `nullptr` for the register writers/readers in `iwdg_drv`
// / `mpu_drv` constructors and the default real-MMIO accessors take over
// on cross-compile (and no-op on host).
struct FlightBootInputs {
    // ──────────────────────────────────────────────────────────────────
    // IWDG
    // ──────────────────────────────────────────────────────────────────
    platform::stm32::iwdg::Iwdg*   iwdg = nullptr;   // pre-constructed driver
    platform::stm32::iwdg::Config  iwdg_config{};    // timeout_ms + lsi_hz

    // ──────────────────────────────────────────────────────────────────
    // MPU
    // ──────────────────────────────────────────────────────────────────
    platform::stm32::mpu::Mpu*             mpu = nullptr;
    platform::stm32::mpu::StandardLayout   mpu_layout{};
    // If `mpu_enable_after_configure` is true, the orchestrator calls
    // `enable_with_default_map()` after writing the regions.  Default ON
    // — Sprint B intent is to enforce the layout from boot onwards.
    bool mpu_enable_after_configure = true;

    // ──────────────────────────────────────────────────────────────────
    // Stack Guard (Sprint D / @req SR-STACK-GUARD-001)
    // ──────────────────────────────────────────────────────────────────
    // Caller-owned manager (typically the board's static singleton or
    // `default_stack_guard_manager()`). When non-null, the orchestrator:
    //   1. Installs it as the global active manager so the C-linkage
    //      shim `jihad_stack_overflow_trip()` forwards to it.
    //   2. Registers every entry in `[stack_regions, stack_regions +
    //      stack_region_count)`. Any rejection short-circuits boot
    //      with `BootStatus::StackGuardRegisterFailed`.
    //   3. Calls `paint_all_canaries()`. If fewer regions were painted
    //      than registered, boot short-circuits with
    //      `BootStatus::StackGuardPaintFailed`.
    //   4. Installs `overflow_hook` (when non-null) via
    //      `install_overflow_hook()`.
    //
    // Passing `nullptr` for `stack_guard` skips the entire step — the
    // orchestrator behaves exactly as it did before Sprint D landed.
    // Useful for unit tests of unrelated subsystems and for boards that
    // intentionally defer stack-guard wiring to a later session.
    StackGuardManager*        stack_guard         = nullptr;
    const TaskStackRegion*    stack_regions       = nullptr;
    uint8_t                   stack_region_count  = 0;
    StackOverflowHook         overflow_hook       = nullptr;

    // ──────────────────────────────────────────────────────────────────
    // Fault handler
    // ──────────────────────────────────────────────────────────────────
    // Persist callback — board provides a function that writes a
    // CrashDump to its persistence backend (BBSRAM on STM32H7,
    // raw flash on F4 boards without battery-backed SRAM).  May be
    // nullptr on host tests; the orchestrator merely records that the
    // callback was REQUESTED in `outputs.fault_persist_registered`.
    using PersistFn = void (*)(const platform::stm32::fault::CrashDump&) noexcept;
    PersistFn fault_persist = nullptr;
};

// Outputs the orchestrator reports back so callers can verify each
// sub-step independently (test hooks).  Populated regardless of success
// or failure.
struct FlightBootOutputs {
    BootStatus status                    = BootStatus::OK;
    bool       iwdg_initialised          = false;
    bool       mpu_configured            = false;
    bool       mpu_enabled               = false;
    bool       stack_guard_installed     = false;
    uint8_t    stack_regions_registered  = 0;
    uint8_t    stack_regions_painted     = 0;
    bool       fault_persist_registered  = false;
};

// Execute the foundation bring-up sequence.  Returns the same status
// that is placed in `out->status`.  Never throws.  Single-threaded —
// must be called before any other thread touches the foundation
// peripherals.
BootStatus flight_boot(const FlightBootInputs& in,
                       FlightBootOutputs*      out) noexcept;

// ──────────────────────────────────────────────────────────────────────
// Fault-handler dispatch surface (Sprint B.6)
// ──────────────────────────────────────────────────────────────────────
//
// In flight firmware, `startup.S` points the Cortex-M HardFault /
// BusFault / UsageFault / MemManage vectors at small assembly thunks
// that:
//   1. Save MSP / PSP into the auto-stacked frame.
//   2. Read CFSR, HFSR, MMFAR, BFAR.
//   3. Call `fault_dispatch()` below with the snapshot.
//
// `jihad_fault_dispatch` (declared at global scope below with `extern "C"`)
// is the **only** symbol the asm thunk needs to know about.  Tests call
// it directly from C++ with synthetic input to verify the
// capture-and-persist flow without requiring an actual fault.

// Register the persist function that `jihad_fault_dispatch` should use
// to save the CrashDump.  Must be called from `flight_boot()` BEFORE
// any task runs.  Returns the previously-registered callback (nullptr
// if none) so tests can save/restore state.
FlightBootInputs::PersistFn
register_fault_persist(FlightBootInputs::PersistFn fn) noexcept;

}  // namespace jihad::runtime

// ──────────────────────────────────────────────────────────────────────
// Fault-handler entry point (global C linkage)
// ──────────────────────────────────────────────────────────────────────
// Declared OUTSIDE `jihad::runtime` so the asm thunk can reference the
// unmangled symbol `jihad_fault_dispatch` directly.  The asm thunk in
// `embedded/platform/stm32/fault_asm/cortex_m7.S` (added in flight build)
// calls `bl jihad_fault_dispatch` after preparing the argument registers.

extern "C" void jihad_fault_dispatch(
    const ::jihad::platform::stm32::fault::StackedFrame*    frame,
    const ::jihad::platform::stm32::fault::FaultStatusRegs* status,
    uint32_t                                                msp,
    uint32_t                                                psp,
    uint64_t                                                timestamp_us,
    uint32_t                                                build_sha,
    uint8_t                                                 exception_irq) noexcept;
