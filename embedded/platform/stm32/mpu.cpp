// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/mpu.cpp
// @req SR-MPU-001
//
// ARMv7-M MPU driver implementation. See mpu.hpp for the contract.

#include "jihad/platform/stm32/mpu.hpp"

namespace jihad::platform::stm32::mpu {

// ──────────────────────────────────────────────────────────────────────
// Internal helpers
// ──────────────────────────────────────────────────────────────────────
namespace {

constexpr bool is_power_of_two(uint32_t x) noexcept {
    return x != 0 && (x & (x - 1)) == 0;
}

constexpr uint32_t encode_attributes(MemAttrPreset attr) noexcept {
    // Returns the TEX/C/B/S bits ORed into the 16-bit attribute field
    // (RASR bits 16..21 — TEX[2:0]@19, S@18, C@17, B@16). Shareable is
    // forced ON for Strongly-Ordered + Device (per ARMv7-M ARM B3-13).
    switch (attr) {
        case MemAttrPreset::StronglyOrdered:
            // TEX=0 C=0 B=0 S=1
            return kRasrS;
        case MemAttrPreset::Device:
            // TEX=0 C=0 B=1 S=1
            return kRasrB | kRasrS;
        case MemAttrPreset::NormalNonCacheable:
            // TEX=1 C=0 B=0 S=1
            return (1u << kRasrTexShift) | kRasrS;
        case MemAttrPreset::NormalWriteBack:
            // TEX=1 C=1 B=1 S=1
            return (1u << kRasrTexShift) | kRasrC | kRasrB | kRasrS;
        case MemAttrPreset::NormalWriteThrough:
            // TEX=0 C=1 B=0 S=1
            return kRasrC | kRasrS;
    }
    return 0;
}

constexpr uint32_t encode_size_field(uint32_t size_bytes) noexcept {
    // size_log2 must fit in 5 bits (the SIZE field is 5 bits wide).
    // RASR.SIZE = log2(size) − 1.
    const uint8_t l2 = log2_region_ceil(size_bytes);
    if (l2 < kMinSizeLog2 || l2 > kMaxSizeLog2) {
        return 0;
    }
    // Verify the size is an exact power of two — `log2_region_ceil`
    // rounds up so we must catch the round-up case here.
    if ((1u << l2) != size_bytes) {
        return 0;
    }
    return static_cast<uint32_t>(l2 - 1u) << kRasrSizeShift;
}

#if defined(JIHAD_HAL_STM32) && defined(__ARM_ARCH)
void default_writer(uint32_t addr, uint32_t value, void* /*user*/) noexcept {
    *reinterpret_cast<volatile uint32_t*>(addr) = value;
}
uint32_t default_reader(uint32_t addr, void* /*user*/) noexcept {
    return *reinterpret_cast<volatile uint32_t*>(addr);
}
#else
void default_writer(uint32_t /*addr*/, uint32_t /*value*/, void* /*user*/) noexcept {
    /* host: no-op */
}
uint32_t default_reader(uint32_t /*addr*/, void* /*user*/) noexcept {
    return 0u;
}
#endif

}  // namespace

// ──────────────────────────────────────────────────────────────────────
// LOGIC: encode_region / decode_region / make_default_layout
// ──────────────────────────────────────────────────────────────────────

bool encode_region(const RegionConfig& cfg, RegionRegs* out) noexcept
{
    if (out == nullptr)                                 return false;
    if (cfg.region_number > 7)                          return false;
    if (cfg.size_bytes == 0)                            return false;
    if (!is_power_of_two(cfg.size_bytes))               return false;
    if (cfg.size_bytes < (1u << kMinSizeLog2))          return false;
    // Base must be aligned to size.
    if ((cfg.base_address % cfg.size_bytes) != 0u)      return false;
    // Reject reserved AP encoding (value 4 — UNPREDICTABLE on M7).
    if (static_cast<uint8_t>(cfg.access) == 4)          return false;

    const uint32_t size_field = encode_size_field(cfg.size_bytes);
    if (size_field == 0)                                return false;

    // RBAR encoding (we use the VALID + REGION fields so RNR doesn't
    // need a separate write — the region index is published with the
    // base address atomically). Real driver below still writes RNR for
    // explicit ordering, but the RBAR field is left consistent.
    out->rbar = (cfg.base_address & kRbarAddrMask)
              | kRbarValid
              | (static_cast<uint32_t>(cfg.region_number) & kRbarRegionMask);

    // RASR encoding.
    uint32_t rasr = size_field
                  | (static_cast<uint32_t>(cfg.subregion_disable) << kRasrSrdShift)
                  | encode_attributes(cfg.attributes)
                  | (static_cast<uint32_t>(cfg.access) << kRasrApShift);
    if (cfg.execute_never) rasr |= kRasrXn;
    if (cfg.enabled)       rasr |= kRasrEnable;

    out->rasr = rasr;
    return true;
}

bool decode_region(const RegionRegs& regs, RegionConfig* out) noexcept
{
    if (out == nullptr) return false;
    // The encoded region must have at least the enable bit + a valid
    // size field (size_log2 ≥ 5).
    const uint32_t size_log2_minus1 = (regs.rasr & kRasrSizeMask) >> kRasrSizeShift;
    if (size_log2_minus1 + 1u < kMinSizeLog2) return false;

    out->region_number = static_cast<uint8_t>(regs.rbar & kRbarRegionMask);
    out->base_address  = regs.rbar & kRbarAddrMask;
    out->size_bytes    = (1u << (size_log2_minus1 + 1u));
    out->access        = static_cast<AccessPerm>(
                            (regs.rasr & kRasrApMask) >> kRasrApShift);
    out->execute_never = (regs.rasr & kRasrXn) != 0;
    out->subregion_disable = static_cast<uint8_t>(
                            (regs.rasr & kRasrSrdMask) >> kRasrSrdShift);
    out->enabled       = (regs.rasr & kRasrEnable) != 0;

    // Reconstruct the attribute preset.  Test the bit pattern instead
    // of remembering which preset we encoded.
    const bool b   = (regs.rasr & kRasrB)        != 0;
    const bool c   = (regs.rasr & kRasrC)        != 0;
    const uint32_t tex = (regs.rasr & kRasrTexMask) >> kRasrTexShift;
    if (tex == 0 && c == false && b == false) {
        out->attributes = MemAttrPreset::StronglyOrdered;
    } else if (tex == 0 && c == false && b == true) {
        out->attributes = MemAttrPreset::Device;
    } else if (tex == 1 && c == false && b == false) {
        out->attributes = MemAttrPreset::NormalNonCacheable;
    } else if (tex == 1 && c == true && b == true) {
        out->attributes = MemAttrPreset::NormalWriteBack;
    } else if (tex == 0 && c == true && b == false) {
        out->attributes = MemAttrPreset::NormalWriteThrough;
    } else {
        // Unrecognised attribute combo — keep a safe default.
        out->attributes = MemAttrPreset::NormalNonCacheable;
    }
    return true;
}

bool make_default_layout(const StandardLayout& layout,
                         RegionRegs out_regs[4]) noexcept
{
    if (out_regs == nullptr) return false;

    // Region 0 — Flight code (flash) : Read-only, executable, cacheable.
    RegionConfig r0;
    r0.region_number   = 0;
    r0.base_address    = layout.flash_base;
    r0.size_bytes      = layout.flash_size;
    r0.access          = AccessPerm::FullRO;
    r0.execute_never   = false;
    r0.attributes      = MemAttrPreset::NormalWriteBack;
    if (!encode_region(r0, &out_regs[0])) return false;

    // Region 1 — Heap + globals (AXI SRAM) : Read-write, non-exec, cached.
    RegionConfig r1;
    r1.region_number   = 1;
    r1.base_address    = layout.sram_base;
    r1.size_bytes      = layout.sram_size;
    r1.access          = AccessPerm::FullRW;
    r1.execute_never   = true;
    r1.attributes      = MemAttrPreset::NormalWriteBack;
    if (!encode_region(r1, &out_regs[1])) return false;

    // Region 2 — Stack-overflow guard band (256 B at stack base).
    // NoAccess + XN catches both reads, writes, and execution.
    RegionConfig r2;
    r2.region_number   = 2;
    // The stack grows DOWN on Cortex-M.  The guard sits immediately
    // BELOW the lowest stack pointer so any overflow trips it.
    r2.base_address    = layout.stack_top - layout.stack_guard_size;
    r2.size_bytes      = layout.stack_guard_size;
    r2.access          = AccessPerm::NoAccess;
    r2.execute_never   = true;
    r2.attributes      = MemAttrPreset::NormalNonCacheable;
    if (!encode_region(r2, &out_regs[2])) return false;

    // Region 3 — Peripherals window : Read-write, non-exec, device-typed
    // (no cache, strong ordering).
    RegionConfig r3;
    r3.region_number   = 3;
    r3.base_address    = layout.peripheral_base;
    r3.size_bytes      = layout.peripheral_size;
    r3.access          = AccessPerm::FullRW;
    r3.execute_never   = true;
    r3.attributes      = MemAttrPreset::Device;
    if (!encode_region(r3, &out_regs[3])) return false;

    return true;
}

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER
// ──────────────────────────────────────────────────────────────────────

Mpu::Mpu(RegWriter writer, RegReader reader, void* user) noexcept
    : writer_(writer != nullptr ? writer : &default_writer),
      reader_(reader != nullptr ? reader : &default_reader),
      user_(user)
{}

void Mpu::write_reg(uint32_t addr, uint32_t value) noexcept {
    writer_(addr, value, user_);
}

uint32_t Mpu::read_reg(uint32_t addr) noexcept {
    return reader_(addr, user_);
}

uint8_t Mpu::supported_regions() noexcept {
    const uint32_t type = read_reg(kMpuTypeAddr);
    return static_cast<uint8_t>((type & kTypeDRegionMask) >> kTypeDRegionShift);
}

void Mpu::disable() noexcept {
    write_reg(kMpuCtrlAddr, 0u);
}

void Mpu::enable_with_default_map() noexcept {
    write_reg(kMpuCtrlAddr, kCtrlEnable | kCtrlPrivDefEna);
}

void Mpu::enable_strict() noexcept {
    write_reg(kMpuCtrlAddr, kCtrlEnable);
}

bool Mpu::is_enabled() noexcept {
    return (read_reg(kMpuCtrlAddr) & kCtrlEnable) != 0u;
}

bool Mpu::configure_region(const RegionConfig& cfg) noexcept {
    RegionRegs regs;
    if (!encode_region(cfg, &regs)) {
        return false;
    }
    // Explicit RNR write — even though VALID bit in RBAR also publishes
    // the region index, writing RNR first is the canonical ARM-recommended
    // sequence (`mpu_configure_region` in NuttX arm_mpu.c).
    write_reg(kMpuRnrAddr,  static_cast<uint32_t>(cfg.region_number));
    write_reg(kMpuRbarAddr, regs.rbar);
    write_reg(kMpuRasrAddr, regs.rasr);
    return true;
}

bool Mpu::configure_default_layout(const StandardLayout& layout) noexcept {
    RegionRegs regs[4];
    if (!make_default_layout(layout, regs)) return false;
    for (uint8_t r = 0; r < 4; ++r) {
        write_reg(kMpuRnrAddr,  r);
        write_reg(kMpuRbarAddr, regs[r].rbar);
        write_reg(kMpuRasrAddr, regs[r].rasr);
    }
    return true;
}

RegionRegs Mpu::read_region(uint8_t region) noexcept {
    write_reg(kMpuRnrAddr, static_cast<uint32_t>(region));
    RegionRegs out;
    out.rbar = read_reg(kMpuRbarAddr);
    out.rasr = read_reg(kMpuRasrAddr);
    return out;
}

}  // namespace jihad::platform::stm32::mpu
