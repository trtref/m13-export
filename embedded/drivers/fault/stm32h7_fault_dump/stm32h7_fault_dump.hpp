// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/fault/stm32h7_fault_dump/stm32h7_fault_dump.hpp
//
// @req SR-FAULT-001          — Cortex-M fault capture (Sprint v1.12, shipped)
// @req SR-DRV-FAULT-DUMP-001 — production persistence + boot recovery (this file)
//
// ──────────────────────────────────────────────────────────────────────
// What this driver is
// ──────────────────────────────────────────────────────────────────────
//
// Production glue that ties:
//
//   fault::capture() / is_dump_valid() / format_dump()
//          (Sprint v1.12, SR-FAULT-001 — pure logic, host-tested)
//                  │
//                  ▼ CrashDump struct (88 B, magic + ver + CRC)
//   IFaultPersist abstraction (this session)
//          write / read / clear / is_valid
//                  │
//                  ▼ implemented by  Stm32H7FaultDumpDriver
//   STM32H7 Backup SRAM
//          4 KB @ 0x38800000 (D3 domain, VBAT-preserved across warm
//          reset; preserved across cold reset iff VBAT remains powered).
//          Datasheet: RM0433 §2.3.1 + §39 (backup SRAM access).
//
// PX4 alignment:
//
//   * PX4 uses NuttX as the layering:
//     `platforms/nuttx/src/px4/common/board_crashdump.c` initialises
//     BBSRAM via `stm32_bbsraminitialize(BBSRAM_PATH, filesizes)`
//     which exposes the 4 KB as a file system `/fs/bbr/0..4`. The
//     hardfault handler ends in `stm32_bbsram_savepanic()` which is
//     just an aligned `memcpy_to_volatile` to a slot in that region.
//   * JIHAD does NOT use NuttX → we skip the file-system layer and
//     write the `CrashDump` struct directly at offset 0 of the Backup
//     SRAM region. Same persistence semantics, far simpler stack.
//
// ──────────────────────────────────────────────────────────────────────
// Lifecycle
// ──────────────────────────────────────────────────────────────────────
//
//   ┌────────────────── boot ──────────────────────────────────┐
//   │ 1.  Construct Stm32H7FaultDumpDriver with the BBSRAM base │
//   │     pointer (flight: 0x38800000 cast to volatile uint8_t*; │
//   │     host: heap allocation).                                │
//   │                                                            │
//   │ 2.  `bind_singleton(&driver)` installs the driver as the   │
//   │     global persist instance — this lets the static          │
//   │     `persist_callback()` dispatch to it without ceremony.   │
//   │                                                            │
//   │ 3.  `jihad::runtime::register_fault_persist(                │
//   │             &Stm32H7FaultDumpDriver::persist_callback)`     │
//   │     wires the global C-linkage callback that                │
//   │     `jihad_fault_dispatch` invokes from the asm thunk.      │
//   │                                                            │
//   │ 4.  `check_on_boot()` reads the BBSRAM, validates the CRC,  │
//   │     and either:                                             │
//   │       - emits a telemetry beacon with the recovered dump,   │
//   │       - clears the storage (if `auto_clear_on_recovery`),   │
//   │       - or reports `NoPriorCrash`.                          │
//   └────────────────────────────────────────────────────────────┘
//
//   ┌────────────── flight (fault handler fires) ──────────────┐
//   │ asm thunk → `jihad_fault_dispatch(frame, status, ...)`    │
//   │     → fault::capture(dump, ...)                            │
//   │     → registered PersistFn = persist_callback              │
//   │         → singleton_->write(dump)                          │
//   │             → byte-wise volatile memcpy to BBSRAM          │
//   │     → (flow continues to NVIC_SystemReset in production)   │
//   └────────────────────────────────────────────────────────────┘
//
//   ┌────────────── reboot ────────────────────────────────────┐
//   │ Power-on / warm reset preserves BBSRAM. Boot calls         │
//   │ check_on_boot() → dump survived → beacon → clear.          │
//   └────────────────────────────────────────────────────────────┘
//
// ──────────────────────────────────────────────────────────────────────
// ISR-safety details
// ──────────────────────────────────────────────────────────────────────
//
// `write()` is invoked from an exception handler. It MUST:
//   * Not allocate.
//   * Not lock.
//   * Use byte-wise `volatile` access so the compiler can't elide,
//     reorder, or coalesce stores (the underlying SRAM may be in a
//     different clock domain — the BBSRAM in D3 is clocked separately
//     from the CPU core).
//   * Tolerate a corrupt or unaligned input pointer by simply storing
//     what it was given. The CRC inside the CrashDump validates
//     consistency end-to-end.
//
// `bind_singleton` / `persist_callback` use `std::atomic` with
// `memory_order_acquire`/`release` ordering — NOT mutexes. This keeps
// the path bare-metal-safe (no NuttX, no FreeRTOS APIs).

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

#include "jihad/platform/stm32/fault_dump.hpp"
#include "jihad/runtime/i_fault_persist.hpp"

namespace jihad::drivers::fault {

// ─────────────────────────────────────────────────────────────────────
// Hooks for the boot-recovery beacon emission
// ─────────────────────────────────────────────────────────────────────
//
// Called by `check_on_boot()` after a valid `CrashDump` is recovered
// from BBSRAM. The integrator wires this to whatever telemetry path is
// available at boot (typically a UART log line + a queued MAVLink
// `STATUSTEXT` for the ground station).
//
// The hook is passed the recovered dump BY REFERENCE — copying is the
// hook's responsibility if it needs to outlive the call. The dump is
// formatted via `fault::format_dump()` if a human-readable string is
// wanted.
//
// The hook may be `nullptr` — tests use this to verify subsets of the
// recovery path. In flight firmware it is always non-null.
using FaultBeaconHook = void (*)(
    const platform::stm32::fault::CrashDump& dump,
    void*                                    user) noexcept;

struct Stm32H7FaultDumpHooks {
    FaultBeaconHook beacon_emit = nullptr;
    void*           user        = nullptr;
};

// ─────────────────────────────────────────────────────────────────────
// Driver configuration
// ─────────────────────────────────────────────────────────────────────
struct Stm32H7FaultDumpConfig {
    Stm32H7FaultDumpHooks hooks{};

    // If true (default), `check_on_boot()` clears the BBSRAM after a
    // successful recovery — so the next reboot starts clean. If false,
    // the dump persists indefinitely (useful for repeated debugging
    // sessions where the ground station polls).
    bool auto_clear_on_recovery = true;

    // If true, an INVALID dump (bad magic / CRC / version) found in
    // BBSRAM is cleared. Defaults to true — a corrupted dump is more
    // dangerous than no dump (it could mislead post-flight analysis).
    bool auto_clear_invalid = true;
};

// ─────────────────────────────────────────────────────────────────────
// Recovery result codes
// ─────────────────────────────────────────────────────────────────────
enum class FaultRecoveryResult : uint8_t {
    NoPriorCrash       = 0,   // BBSRAM was empty / never populated.
    ValidDumpRecovered = 1,   // Beacon hook fired with the recovered dump.
    InvalidDumpCleared = 2,   // Dump was present but CRC/magic invalid → cleared.
    ReadFailed         = 3,   // BBSRAM read itself failed (clock gated, etc.).
};

// ─────────────────────────────────────────────────────────────────────
// Driver class
// ─────────────────────────────────────────────────────────────────────
class Stm32H7FaultDumpDriver final : public jihad::runtime::IFaultPersist {
public:
    // Construct with the backing-store base pointer and size.
    //
    //   * Flight:  base = reinterpret_cast<volatile uint8_t*>(0x38800000)
    //              size = 4096  (full STM32H7 Backup SRAM)
    //   * Host:    base = heap-allocated buffer (any size ≥ sizeof(CrashDump))
    //
    // The driver does NOT take ownership of the buffer — the caller
    // manages lifetime. The buffer MUST outlive the driver.
    Stm32H7FaultDumpDriver(volatile uint8_t*             base,
                           std::size_t                   size,
                           const Stm32H7FaultDumpConfig& cfg = {}) noexcept;

    Stm32H7FaultDumpDriver(const Stm32H7FaultDumpDriver&)            = delete;
    Stm32H7FaultDumpDriver& operator=(const Stm32H7FaultDumpDriver&) = delete;

    // ─── IFaultPersist contract ────────────────────────────────────
    bool write(const platform::stm32::fault::CrashDump& d) noexcept override;
    bool read(platform::stm32::fault::CrashDump& out) noexcept override;
    bool clear() noexcept override;
    bool is_valid() noexcept override;

    // ─── Boot recovery ─────────────────────────────────────────────
    //
    // One-shot. Reads BBSRAM, validates, optionally emits beacon,
    // optionally clears. Idempotent — calling twice in a row returns
    // `NoPriorCrash` on the second call iff `auto_clear_on_recovery`
    // was true on the first call.
    //
    // Updates `last_recovery_result_` + `recovery_count_` atomically.
    FaultRecoveryResult check_on_boot() noexcept;

    // ─── Singleton wiring for jihad_fault_dispatch ─────────────────
    //
    // The fault handler (`extern "C" jihad_fault_dispatch`) in
    // `flight_boot.cpp` calls a registered `PersistFn` function
    // pointer. Production firmware wires that pointer to
    // `&Stm32H7FaultDumpDriver::persist_callback` via
    // `jihad::runtime::register_fault_persist(...)`.
    //
    // `bind_singleton()` MUST be called before `persist_callback()`
    // is invoked. The bound driver is the one that will receive all
    // `persist_callback()` writes. Returns the previously bound
    // pointer (nullptr if none) so tests can save/restore state.
    static Stm32H7FaultDumpDriver*
    bind_singleton(Stm32H7FaultDumpDriver* drv) noexcept;

    // C-linkage adapter matching `FlightBootInputs::PersistFn`. Looks
    // up the bound singleton via `bound_` and calls its `write()`.
    // If no singleton is bound, this is a silent no-op (we'd rather
    // lose a dump than panic-loop the recovery path).
    static void
    persist_callback(const platform::stm32::fault::CrashDump& d) noexcept;

    // ─── Telemetry / audit accessors ───────────────────────────────
    uint32_t write_count() const noexcept {
        return write_count_.load(std::memory_order_relaxed);
    }
    uint32_t recovery_count() const noexcept {
        return recovery_count_.load(std::memory_order_relaxed);
    }
    FaultRecoveryResult last_recovery_result() const noexcept {
        return static_cast<FaultRecoveryResult>(
            last_recovery_result_.load(std::memory_order_relaxed));
    }
    std::size_t backing_size_bytes() const noexcept { return size_; }

private:
    volatile uint8_t*       base_;
    std::size_t             size_;
    Stm32H7FaultDumpConfig  cfg_;

    std::atomic<uint32_t>   write_count_          {0};
    std::atomic<uint32_t>   recovery_count_       {0};
    std::atomic<uint8_t>    last_recovery_result_ {
        static_cast<uint8_t>(FaultRecoveryResult::NoPriorCrash)};

    // Singleton storage (declared in stm32h7_fault_dump.cpp).
    static std::atomic<Stm32H7FaultDumpDriver*> bound_;
};

}  // namespace jihad::drivers::fault
