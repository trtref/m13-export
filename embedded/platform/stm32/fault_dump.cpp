// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/fault_dump.cpp
// @req SR-FAULT-001
//
// Cortex-M / STM32H7 fault dump implementation. See fault_dump.hpp for
// the contract.

#include "jihad/platform/stm32/fault_dump.hpp"

#include <cstring>

namespace jihad::platform::stm32::fault {

// ──────────────────────────────────────────────────────────────────────
// CRC-32/ISO-HDLC (poly 0xEDB88320, init 0xFFFFFFFF, reflected, xor-out
// 0xFFFFFFFF).  Matches the Boost / zlib / Ethernet CRC-32 used elsewhere
// in JIHAD (XQPOWER PDO encoding + Bridge v1 payload validation).
// ──────────────────────────────────────────────────────────────────────

namespace {

constexpr uint32_t crc32_step(uint32_t crc, uint8_t b) noexcept {
    crc ^= static_cast<uint32_t>(b);
    for (int i = 0; i < 8; ++i) {
        crc = (crc >> 1) ^ (0xEDB88320u & -static_cast<int32_t>(crc & 1u));
    }
    return crc;
}

}  // namespace

uint32_t crc32(const void* data, std::size_t length) noexcept {
    const auto* p = static_cast<const uint8_t*>(data);
    uint32_t c = 0xFFFFFFFFu;
    for (std::size_t i = 0; i < length; ++i) {
        c = crc32_step(c, p[i]);
    }
    return c ^ 0xFFFFFFFFu;
}

uint32_t compute_dump_crc(const CrashDump& d) noexcept {
    // CRC covers everything except the trailing `crc32` field.
    constexpr std::size_t kBodyBytes = offsetof(CrashDump, crc32);
    return crc32(&d, kBodyBytes);
}

// ──────────────────────────────────────────────────────────────────────
// Fault classification — escalation rules per ARMv7-M ARM §B3.2.15
// ──────────────────────────────────────────────────────────────────────

FaultType classify_fault(uint32_t hfsr, uint32_t cfsr) noexcept {
    if (hfsr & kHfsrDebugevt) {
        return FaultType::DebugEvent;
    }
    if (hfsr & kHfsrForced) {
        // FORCED → escalated from a configurable fault. Inspect CFSR
        // to determine which sub-fault was escalated. Per ARMv7-M ARM
        // §B3.2.15 the priority is MMFSR > BFSR > UFSR (lowest exception
        // number wins when multiple bits are set simultaneously).
        if (cfsr & kCfsrMmfsrMask) return FaultType::MemManage;
        if (cfsr & kCfsrBfsrMask)  return FaultType::BusFault;
        if (cfsr & kCfsrUfsrMask)  return FaultType::UsageFault;
        // FORCED set but no sub-fault bits — degenerate, treat as raw.
        return FaultType::HardFault;
    }
    if (hfsr != 0) {
        return FaultType::HardFault;
    }
    return FaultType::Unknown;
}

// ──────────────────────────────────────────────────────────────────────
// capture / validate
// ──────────────────────────────────────────────────────────────────────

void capture(CrashDump&             out,
             const StackedFrame&    frame,
             const FaultStatusRegs& status,
             uint32_t               msp,
             uint32_t               psp,
             uint64_t               timestamp_us,
             uint32_t               build_sha,
             uint8_t                exception_irq) noexcept
{
    // Zero-initialize to scrub any padding bytes for a deterministic CRC.
    std::memset(&out, 0, sizeof(out));

    out.magic         = kCrashDumpMagic;
    out.version       = kCrashDumpVersion;
    out.build_sha     = build_sha;
    out.timestamp_us  = timestamp_us;
    out.fault_type    = classify_fault(status.hfsr, status.cfsr);
    out.exception_irq = exception_irq;
    out.msp           = msp;
    out.psp           = psp;
    out.frame         = frame;
    out.status        = status;
    out.crc32         = compute_dump_crc(out);
}

bool is_dump_valid(const CrashDump& d) noexcept {
    if (d.magic   != kCrashDumpMagic)   return false;
    if (d.version != kCrashDumpVersion) return false;
    return d.crc32 == compute_dump_crc(d);
}

// ──────────────────────────────────────────────────────────────────────
// format_dump — fixed-width hex, no printf dependency
// ──────────────────────────────────────────────────────────────────────

namespace {

constexpr char hex_nybble(uint8_t n) noexcept {
    return static_cast<char>(n < 10 ? '0' + n : 'a' + (n - 10));
}

// Write `value` as 8-char hex (zero-padded, no 0x prefix) into `dst`.
// Returns 8 (length emitted) regardless of `remaining`; caller is
// responsible for truncation accounting.
std::size_t hex32_into(char* dst, uint32_t value) noexcept {
    for (int i = 7; i >= 0; --i) {
        dst[i] = hex_nybble(value & 0xFu);
        value >>= 4;
    }
    return 8u;
}

// `out_size_so_far` is incremented for every byte that would be written
// to an unbounded buffer.  Bytes are emitted to `buf` only if there is
// space remaining (`buf_size - 1` cap so we always leave room for the
// null terminator).
class Writer {
public:
    Writer(char* buf, std::size_t buf_size) noexcept
        : buf_(buf), buf_size_(buf_size), pos_(0), total_(0) {}

    void emit(char c) noexcept {
        if (buf_size_ > 0 && pos_ + 1u < buf_size_) {
            buf_[pos_++] = c;
        }
        ++total_;
    }
    void emit(const char* s) noexcept {
        while (*s) emit(*s++);
    }
    void emit_hex32(uint32_t v) noexcept {
        char tmp[8];
        hex32_into(tmp, v);
        for (int i = 0; i < 8; ++i) emit(tmp[i]);
    }
    void emit_hex64(uint64_t v) noexcept {
        emit_hex32(static_cast<uint32_t>(v >> 32));
        emit_hex32(static_cast<uint32_t>(v));
    }
    void finalize() noexcept {
        if (buf_size_ > 0) buf_[pos_] = '\0';
    }
    std::size_t total() const noexcept { return total_; }

private:
    char*       buf_;
    std::size_t buf_size_;
    std::size_t pos_;
    std::size_t total_;
};

const char* fault_name(FaultType t) noexcept {
    switch (t) {
        case FaultType::Unknown:    return "Unknown";
        case FaultType::HardFault:  return "HardFault";
        case FaultType::BusFault:   return "BusFault";
        case FaultType::UsageFault: return "UsageFault";
        case FaultType::MemManage:  return "MemManage";
        case FaultType::DebugEvent: return "DebugEvent";
    }
    return "?";
}

}  // namespace

std::size_t format_dump(const CrashDump& d, char* buf, std::size_t buf_size) noexcept
{
    Writer w(buf, buf_size);

    // Header.
    w.emit("=== JIHAD CrashDump v");
    w.emit_hex32(d.version);
    w.emit(" ===\n");

    w.emit("magic ");     w.emit_hex32(d.magic);     w.emit("  build_sha "); w.emit_hex32(d.build_sha); w.emit('\n');
    w.emit("ts_us ");     w.emit_hex64(d.timestamp_us); w.emit("  irq "); w.emit_hex32(d.exception_irq); w.emit('\n');
    w.emit("fault ");     w.emit(fault_name(d.fault_type)); w.emit('\n');
    w.emit("HFSR ");      w.emit_hex32(d.status.hfsr);  w.emit("  CFSR ");  w.emit_hex32(d.status.cfsr); w.emit('\n');
    w.emit("MMFAR ");     w.emit_hex32(d.status.mmfar); w.emit("  BFAR ");  w.emit_hex32(d.status.bfar); w.emit('\n');
    w.emit("MSP ");       w.emit_hex32(d.msp); w.emit("  PSP "); w.emit_hex32(d.psp); w.emit('\n');
    w.emit("R0..R3 ");    w.emit_hex32(d.frame.r0);  w.emit(' '); w.emit_hex32(d.frame.r1);
                          w.emit(' ');               w.emit_hex32(d.frame.r2);  w.emit(' '); w.emit_hex32(d.frame.r3); w.emit('\n');
    w.emit("R12 ");       w.emit_hex32(d.frame.r12); w.emit("  LR ");  w.emit_hex32(d.frame.lr);
                          w.emit("  PC ");           w.emit_hex32(d.frame.pc);  w.emit("  xPSR "); w.emit_hex32(d.frame.xpsr); w.emit('\n');
    w.emit("crc32 ");     w.emit_hex32(d.crc32);     w.emit('\n');

    w.finalize();
    return w.total();
}

}  // namespace jihad::platform::stm32::fault
