// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/i_fault_persist.hpp
//
// @req SR-FAULT-001   — Cortex-M fault capture (Sprint v1.12 — already shipped)
// @req SR-DRV-FAULT-DUMP-001 — production persistence binding (J-R2.4.8-fault)
//
// ──────────────────────────────────────────────────────────────────────
// What this header is
// ──────────────────────────────────────────────────────────────────────
//
// `IFaultPersist` is the HAL abstraction that brokers between the
// fault-capture primitive (`jihad::platform::stm32::fault::CrashDump`,
// shipped in Sprint v1.12 / SR-FAULT-001) and the underlying
// non-volatile backing store that survives a warm reset.
//
// In production on STM32H7 the backing store is the **Backup SRAM**
// (4 KB, mapped at 0x38800000, in the D3 power domain — preserved
// across warm reset and across cold reset iff VBAT remains powered).
//
// On host tests the backing store is a heap allocation that lives for
// the duration of the test fixture.  The same `IFaultPersist` contract
// covers both — tests verify the driver against the abstract surface,
// flight firmware injects the concrete `Stm32H7FaultDumpDriver`.
//
// ──────────────────────────────────────────────────────────────────────
// PX4 reference
// ──────────────────────────────────────────────────────────────────────
//
// PX4 uses the same separation through NuttX:
//
//   * `platforms/nuttx/src/px4/common/board_crashdump.c` — board glue
//     that calls `stm32_bbsraminitialize(BBSRAM_PATH, filesizes)` on
//     boot then `hardfault_check_status()` to detect a stored dump.
//   * `src/lib/systemlib/hardfault_log.{h,c}` — high-level recovery
//     API (`hardfault_rearm`, `hardfault_write`, `hardfault_dowrite`)
//     that uses the NuttX file-system view over BBSRAM.
//   * `platforms/nuttx/NuttX/nuttx/arch/arm/src/stm32h7/stm32_bbsram.c`
//     — NuttX driver that exposes the 4 KB Backup SRAM as a file system
//     (`/fs/bbr/0..4`), each "file" sized at boot via `BSRAM_FILE_SIZES`.
//
// JIHAD does NOT use NuttX, so the file-system layering is gone. The
// `IFaultPersist` contract collapses to four pure-storage primitives:
// write, read, clear, is_valid. The recovery state machine lives in
// `Stm32H7FaultDumpDriver` (this driver's main class).
//
// ──────────────────────────────────────────────────────────────────────
// ISR-safety contract
// ──────────────────────────────────────────────────────────────────────
//
// `write()` is called from the fault handler (HardFault / BusFault /
// UsageFault / MemManage). It runs at the highest exception priority,
// with the MCU in unknown state (registers may be corrupt, stack may
// be unaligned, FPU context may be unsaved). Implementations MUST:
//
//   * Be single-threaded — no locking primitives, no atomic CAS loops
//     that could spin against another priority-1 handler.
//   * Allocation-free — no malloc, no std::vector, no exceptions.
//   * Idempotent — repeated write() calls with the same CrashDump must
//     leave the backing store in the same state.
//   * Volatile-safe — the backing store may be in a different power
//     domain than the CPU; reads/writes must use `volatile uint8_t*`
//     byte-wise access so the compiler can't reorder or elide them.
//
// `read()` / `clear()` / `is_valid()` are called from boot-recovery
// context (after reset, before the scheduler starts). They have more
// relaxed constraints but still must not allocate.

#pragma once

#include "jihad/platform/stm32/fault_dump.hpp"

namespace jihad::runtime {

// IFaultPersist — the persistence backplane for `CrashDump` records.
//
// Concrete implementations:
//   * `jihad::drivers::fault::Stm32H7FaultDumpDriver` — production
//     STM32H7 Backup SRAM backing (4 KB at 0x38800000).
//   * (host tests) inline MockFaultPersist in
//     `embedded/drivers/fault/stm32h7_fault_dump/tests/`.
//
// All methods are `noexcept` and must not allocate.
class IFaultPersist {
public:
    virtual ~IFaultPersist() = default;

    // Write the dump to persistent storage. Returns true on success,
    // false if the backing store is unavailable (e.g. clock to the
    // VBAT domain hasn't been enabled). MUST be safe to call from
    // exception context — see ISR-safety contract above.
    virtual bool write(const platform::stm32::fault::CrashDump& d) noexcept = 0;

    // Read the dump from persistent storage into `out`. Returns true
    // on success even if the dump is invalid (caller validates via
    // `is_valid()` or `fault::is_dump_valid()`). Returns false only
    // if the read itself failed (clock gated, unmapped region).
    virtual bool read(platform::stm32::fault::CrashDump& out) noexcept = 0;

    // Erase the persistent dump. The implementation may zero-fill
    // (preferred) or otherwise invalidate the magic word — what
    // matters is that the next `is_valid()` returns false. Idempotent:
    // calling `clear()` on already-empty storage is a no-op.
    virtual bool clear() noexcept = 0;

    // Inspect the persistent storage without copying out. Implements
    // by reading the magic+version+CRC and validating per
    // `fault::is_dump_valid`. Cheaper than `read()` when the caller
    // only needs the validity answer.
    virtual bool is_valid() noexcept = 0;
};

}  // namespace jihad::runtime
