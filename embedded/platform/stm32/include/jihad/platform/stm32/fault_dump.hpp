// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/fault_dump.hpp
//
// @req SR-FAULT-001
//
// Cortex-M / STM32H7 fault dump capture + classification — JIHAD-authored,
// Layer 2.1 (hardware reference) per `docs/system/PX4_LEVERAGE.md` v2 §2.1
// and `docs/system/PROVENANCE.md` §3.
//
// PROVENANCE — PX4 / NuttX reference files consulted:
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/src/
//      armv7-m/arm_hardfault.c`
//       — escalation-handling pattern (HFSR.FORCED → de-multiplex into
//         memfault / busfault / usagefault). JIHAD's `classify_fault()`
//         encodes the same hierarchy as an enum so it can be tested
//         on host without a real fault.
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/src/
//      armv7-m/nvic.h`
//       — fault-status register addresses (CFSR=0xE000ED28,
//         HFSR=0xE000ED2C, MMFAR=0xE000ED34, BFAR=0xE000ED38) and the
//         bit-field layout of CFSR (MMFSR low byte, BFSR mid byte,
//         UFSR high half-word).
//   * `/home/yoga/PX4-Autopilot/src/lib/systemlib/hardfault_log.h`
//       — `fault_regs_s` + `info_s` structure shape (CFSR/HFSR/DFSR/
//         MMFSR/BFSR/AFSR + ABFSR for M7). JIHAD's `CrashDump` carries
//         a similar but slimmer payload tuned for a single 256 B BBSRAM
//         file rather than the 4-kB multi-file PX4 layout.
//   * `/home/yoga/PX4-Autopilot/src/systemcmds/hardfault_log/hardfault_log.c`
//       — formatter patterns (which registers + which CFSR bits to
//         pretty-print). Used only as a checklist; no source copied.
//   * ARMv7-M Architecture Reference Manual §B3.2.15..18 (DDI 0403E) —
//     authoritative bit definitions for CFSR / HFSR.
//
// ──────────────────────────────────────────────────────────────────────
// What this header gives you
// ──────────────────────────────────────────────────────────────────────
//
//   1. POD structures for the on-exception stacked frame + fault-status
//      register snapshot.
//
//   2. `classify_fault()` — pure function mapping (HFSR, CFSR) → enum
//      cause. Encodes the ARMv7-M escalation rules.
//
//   3. `CrashDump` — fixed-size, 32-bit-aligned record suitable for
//      direct memcpy into BBSRAM (STM32H7 D3 SRAM4 — 64 kB battery-backed)
//      or external flash. Survives warm/cold reset depending on which
//      backing store the application chooses.
//
//   4. `capture()` — populate a CrashDump given a frame snapshot + fault
//      registers + timestamp + build SHA. Computes CRC32.
//
//   5. `is_dump_valid()` — verify a dump pulled out of persistent storage
//      (magic word + version + CRC).
//
//   6. `format_dump()` — human-readable serialisation (newline-separated
//      ASCII) for ground-test debug + post-flight analysis. No printf;
//      uses fixed-width hex.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>

namespace jihad::platform::stm32::fault {

// ──────────────────────────────────────────────────────────────────────
// Cortex-M fault-status register addresses (ARMv7-M ARM §B3.2)
// ──────────────────────────────────────────────────────────────────────

constexpr uint32_t kAddrCfsr  = 0xE000ED28u;   // Configurable Fault Status Reg
constexpr uint32_t kAddrHfsr  = 0xE000ED2Cu;   // Hard Fault Status Reg
constexpr uint32_t kAddrMmfar = 0xE000ED34u;   // MemManage Fault Address Reg
constexpr uint32_t kAddrBfar  = 0xE000ED38u;   // Bus Fault Address Reg

// CFSR sub-byte masks (low byte = MMFSR, mid byte = BFSR, high word = UFSR).
constexpr uint32_t kCfsrMmfsrMask = 0x000000FFu;
constexpr uint32_t kCfsrBfsrMask  = 0x0000FF00u;
constexpr uint32_t kCfsrUfsrMask  = 0xFFFF0000u;

// MMFSR bits.
constexpr uint32_t kMmfsrIaccviol  = (1u << 0);
constexpr uint32_t kMmfsrDaccviol  = (1u << 1);
constexpr uint32_t kMmfsrMunstkerr = (1u << 3);
constexpr uint32_t kMmfsrMstkerr   = (1u << 4);
constexpr uint32_t kMmfsrMlsperr   = (1u << 5);
constexpr uint32_t kMmfsrMmarvalid = (1u << 7);

// BFSR bits (shifted by 8 from CFSR LSB).
constexpr uint32_t kBfsrIbuserr     = (1u << 8);
constexpr uint32_t kBfsrPreciserr   = (1u << 9);
constexpr uint32_t kBfsrImpreciserr = (1u << 10);
constexpr uint32_t kBfsrUnstkerr    = (1u << 11);
constexpr uint32_t kBfsrStkerr      = (1u << 12);
constexpr uint32_t kBfsrLsperr      = (1u << 13);
constexpr uint32_t kBfsrBfarvalid   = (1u << 15);

// UFSR bits (shifted by 16 from CFSR LSB).
constexpr uint32_t kUfsrUndefinstr = (1u << 16);
constexpr uint32_t kUfsrInvstate   = (1u << 17);
constexpr uint32_t kUfsrInvpc      = (1u << 18);
constexpr uint32_t kUfsrNocp       = (1u << 19);
constexpr uint32_t kUfsrUnaligned  = (1u << 24);
constexpr uint32_t kUfsrDivbyzero  = (1u << 25);

// HFSR bits.
constexpr uint32_t kHfsrVecttbl  = (1u << 1);
constexpr uint32_t kHfsrForced   = (1u << 30);
constexpr uint32_t kHfsrDebugevt = (1u << 31);

// ──────────────────────────────────────────────────────────────────────
// Fault classification
// ──────────────────────────────────────────────────────────────────────

enum class FaultType : uint8_t {
    Unknown    = 0,
    HardFault  = 1,   // raw hard-fault (no forced escalation)
    BusFault   = 2,   // escalated from BusFault
    UsageFault = 3,   // escalated from UsageFault
    MemManage  = 4,   // escalated from MemManage
    DebugEvent = 5,   // hardfault triggered by a debug event
};

// Classify the fault from the HFSR + CFSR snapshot. Pure function —
// deterministic, no MMIO, exhaustively host-testable.
//
//   HFSR.DEBUGEVT  → DebugEvent
//   HFSR.FORCED + CFSR.MMFSR != 0 → MemManage
//   HFSR.FORCED + CFSR.BFSR  != 0 → BusFault
//   HFSR.FORCED + CFSR.UFSR  != 0 → UsageFault
//   HFSR.* nonzero            → HardFault
//   else                      → Unknown
FaultType classify_fault(uint32_t hfsr, uint32_t cfsr) noexcept;

// ──────────────────────────────────────────────────────────────────────
// On-exception register snapshot (Cortex-M auto-stacked frame +
// hand-captured fault-status registers)
// ──────────────────────────────────────────────────────────────────────

// Auto-stacked by the Cortex-M on exception entry (8 words at MSP/PSP).
struct StackedFrame {
    uint32_t r0;
    uint32_t r1;
    uint32_t r2;
    uint32_t r3;
    uint32_t r12;
    uint32_t lr;
    uint32_t pc;
    uint32_t xpsr;
};
static_assert(sizeof(StackedFrame) == 32, "StackedFrame must be 8 × 4 bytes");

// Fault-status registers captured by the handler.
struct FaultStatusRegs {
    uint32_t hfsr;
    uint32_t cfsr;
    uint32_t mmfar;   // valid iff MMFSR.MMARVALID
    uint32_t bfar;    // valid iff BFSR.BFARVALID
};
static_assert(sizeof(FaultStatusRegs) == 16, "FaultStatusRegs must be 4 × 4 bytes");

// ──────────────────────────────────────────────────────────────────────
// CrashDump — the persistable record
// ──────────────────────────────────────────────────────────────────────

constexpr uint32_t kCrashDumpMagic   = 0x4A485244u;   // 'JHRD' (JIHAD Reset Dump)
constexpr uint32_t kCrashDumpVersion = 1u;

struct CrashDump {
    uint32_t        magic;                  // kCrashDumpMagic
    uint32_t        version;                // kCrashDumpVersion
    uint32_t        build_sha;              // truncated git SHA
    uint32_t        reserved0;              // pad to 64-bit alignment for timestamp
    uint64_t        timestamp_us;           // wall-clock at fault
    FaultType       fault_type;             // classification result
    uint8_t         exception_irq;          // raw IRQ number that fired
    uint8_t         reserved1[2];
    uint32_t        msp;                    // Main Stack Pointer at fault
    uint32_t        psp;                    // Process Stack Pointer at fault
    StackedFrame    frame;                  // auto-stacked R0..xPSR
    FaultStatusRegs status;                 // HFSR/CFSR/MMFAR/BFAR
    uint32_t        crc32;                  // over all bytes BEFORE this field
};
static_assert(sizeof(CrashDump) == 88,
              "CrashDump layout drift will break persistence compatibility");
static_assert(alignof(CrashDump) == 8, "CrashDump must be 8-byte aligned");

// ──────────────────────────────────────────────────────────────────────
// Operations (all pure functions — no MMIO)
// ──────────────────────────────────────────────────────────────────────

// CRC32 over an arbitrary byte range. Used internally by `capture()` and
// `is_dump_valid()`; exposed so tests can corrupt a saved dump and assert
// detection.
uint32_t crc32(const void* data, std::size_t length) noexcept;

// Compute the CRC over the dump body (everything except the trailing
// `crc32` field).
uint32_t compute_dump_crc(const CrashDump& d) noexcept;

// Populate `out` from caller-provided register values. Sets magic/version,
// classifies the fault, captures the frame + status, and computes CRC32.
void capture(CrashDump&             out,
             const StackedFrame&    frame,
             const FaultStatusRegs& status,
             uint32_t               msp,
             uint32_t               psp,
             uint64_t               timestamp_us,
             uint32_t               build_sha,
             uint8_t                exception_irq) noexcept;

// Validate magic + version + CRC. Returns true if the dump is intact.
bool is_dump_valid(const CrashDump& d) noexcept;

// Human-readable serialisation. Writes at most `buf_size - 1` bytes
// (null-terminates). Returns the number of bytes that would have been
// written if the buffer were unbounded (snprintf-like contract).
// Format is line-based, fixed-width hex, NO newline at end-of-buffer
// (the consumer can add one if it wants trailing whitespace).
std::size_t format_dump(const CrashDump& d, char* buf, std::size_t buf_size) noexcept;

}  // namespace jihad::platform::stm32::fault
