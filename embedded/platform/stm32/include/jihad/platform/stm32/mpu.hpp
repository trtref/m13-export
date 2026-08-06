// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/platform/stm32/include/jihad/platform/stm32/mpu.hpp
//
// @req SR-MPU-001
//
// ARMv7-M Memory Protection Unit (MPU) — JIHAD-authored, Layer 2.1
// (hardware reference) per `docs/system/PX4_LEVERAGE.md` v2 §2.1 and
// `docs/system/PROVENANCE.md` §3. No source code is copied; PX4 / NuttX
// consulted only for register addresses + bit-field layouts that are
// dictated by the silicon (ARMv7-M Architecture Reference Manual §B3.5).
//
// PROVENANCE — PX4 / NuttX reference files consulted:
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/armv7-m/mpu.h`
//       — register addresses (`MPU_TYPE=0xe000ed90`, `MPU_CTRL=0xe000ed94`,
//         `MPU_RNR=0xe000ed98`, `MPU_RBAR=0xe000ed9c`, `MPU_RASR=0xe000eda0`)
//         + RBAR field masks (region 0..3, valid bit 4, addr mask 0xffffffe0)
//         + RASR fields (enable bit 0, size bits 1-5, SRD bits 8-15,
//           AP bits 24-26, XN bit 28, B/C/S bits 16-18, TEX bits 19-21).
//   * `/home/yoga/PX4-Autopilot/platforms/nuttx/NuttX/nuttx/arch/arm/
//      src/armv7-m/arm_mpu.c`
//       — `mpu_log2regionceil()` helper algorithm: smallest l2size ≥ 5
//         such that `size ≤ (1 << l2size)`. JIHAD's `log2_region_ceil()`
//         is an Apache-2.0 re-implementation of the same idea.
//   * ARMv7-M Architecture Reference Manual §B3.5 (DDI 0403E) — the
//     authoritative spec the registers above implement.
//
// ──────────────────────────────────────────────────────────────────────
// Design contract
// ──────────────────────────────────────────────────────────────────────
//
// Same two-layer split as IWDG:
//
//   1. Pure LOGIC: `encode_region()` — converts a `RegionConfig` into
//      the (RBAR, RASR) register pair without touching MMIO. Validates
//      alignment, size, region index. Host-tested exhaustively.
//
//   2. MMIO DRIVER: `class Mpu` — wraps LOGIC + the RNR → RBAR → RASR
//      sequence + global CTRL enable/disable. Host tests pass a
//      recording RegWriter; flight build uses the real volatile MMIO.
//
// Standard JIHAD layout (4 of 8 regions used by the foundation, the
// remaining 4 are available for application-specific carve-outs like
// DMA-coherent buffers or external RAM):
//
//   Region 0: Flight code         — 0x08000000+, FullRO, exec=1, cache
//   Region 1: Heap + globals      — 0x24000000+, FullRW, exec=0
//   Region 2: Stack guard band    — top-of-stack 256 B, NoAccess
//   Region 3: Peripherals window  — 0x40000000+, FullRW, exec=0, no-cache
//
// The default map is encoded by `make_default_layout()`. Each region
// is independently `configure_region()`-able.

#pragma once

#include <cstdint>

namespace jihad::platform::stm32::mpu {

// ──────────────────────────────────────────────────────────────────────
// Register-level constants (ARMv7-M ARM §B3.5 + NuttX mpu.h)
// ──────────────────────────────────────────────────────────────────────

constexpr uint32_t kMpuTypeAddr = 0xE000ED90u;   // R/O — describes MPU support
constexpr uint32_t kMpuCtrlAddr = 0xE000ED94u;   // CTRL register
constexpr uint32_t kMpuRnrAddr  = 0xE000ED98u;   // Region number
constexpr uint32_t kMpuRbarAddr = 0xE000ED9Cu;   // Region base address
constexpr uint32_t kMpuRasrAddr = 0xE000EDA0u;   // Region attr + size

// CTRL register bits.
constexpr uint32_t kCtrlEnable     = (1u << 0);  // MPU enable
constexpr uint32_t kCtrlHfNmiEna   = (1u << 1);  // MPU active during NMI/HF
constexpr uint32_t kCtrlPrivDefEna = (1u << 2);  // Default privileged map

// TYPE register fields.
constexpr uint32_t kTypeDRegionShift = 8u;
constexpr uint32_t kTypeDRegionMask  = 0xFFu << kTypeDRegionShift;

// RBAR register fields.
constexpr uint32_t kRbarRegionMask = 0x0Fu;          // bits 3:0
constexpr uint32_t kRbarValid      = (1u << 4);      // VALID bit (use region from RBAR)
constexpr uint32_t kRbarAddrMask   = 0xFFFFFFE0u;    // bits 31:5 (32-byte align)

// RASR register fields.
constexpr uint32_t kRasrEnable      = (1u << 0);
constexpr uint32_t kRasrSizeShift   = 1u;
constexpr uint32_t kRasrSizeMask    = 0x1Fu << kRasrSizeShift;
constexpr uint32_t kRasrSrdShift    = 8u;
constexpr uint32_t kRasrSrdMask     = 0xFFu << kRasrSrdShift;
constexpr uint32_t kRasrAttrShift   = 16u;
constexpr uint32_t kRasrB           = (1u << 16);    // Bufferable
constexpr uint32_t kRasrC           = (1u << 17);    // Cacheable
constexpr uint32_t kRasrS           = (1u << 18);    // Shareable
constexpr uint32_t kRasrTexShift    = 19u;
constexpr uint32_t kRasrTexMask     = 0x7u << kRasrTexShift;
constexpr uint32_t kRasrApShift     = 24u;
constexpr uint32_t kRasrApMask      = 0x7u << kRasrApShift;
constexpr uint32_t kRasrXn          = (1u << 28);    // Execute-never

// Access permission encodings (AP field).
enum class AccessPerm : uint8_t {
    NoAccess     = 0,   // P:None U:None
    PrivRW       = 1,   // P:RW   U:None
    PrivRWUserRO = 2,   // P:RW   U:RO
    FullRW       = 3,   // P:RW   U:RW
    // 4 is reserved (unpredictable on Cortex-M7).
    PrivRO       = 5,   // P:RO   U:None
    FullRO       = 6,   // P:RO   U:RO
    // 7 is alias of 6.
};

// Memory attribute presets — TEX/C/B encodings (ARMv7-M ARM Table B3-13).
//
//   Strongly-ordered    : TEX=0 C=0 B=0  S=1   (forced)
//   Device              : TEX=0 C=0 B=1  S=1   (forced)
//   Normal, non-cache   : TEX=1 C=0 B=0  S=*
//   Normal, write-back  : TEX=1 C=1 B=1  S=*
//   Normal, write-thru  : TEX=0 C=1 B=0  S=*
enum class MemAttrPreset : uint8_t {
    StronglyOrdered,   // peripheral, side-effects, no re-order
    Device,            // peripheral, no cache, ordered
    NormalNonCacheable,// SRAM that DMA also touches
    NormalWriteBack,   // typical heap / globals
    NormalWriteThrough,// safe data with read-mostly access
};

// ──────────────────────────────────────────────────────────────────────
// Pure LOGIC layer
// ──────────────────────────────────────────────────────────────────────

// Minimum log2(size) the ARMv7-M MPU accepts is 5 → 32 bytes.
constexpr uint8_t kMinSizeLog2 = 5u;
constexpr uint8_t kMaxSizeLog2 = 31u;   // 2 GB; STM32H7 address space tops out at 4 GB

// Smallest l2size ≥ kMinSizeLog2 such that `size ≤ (1 << l2size)`.
// Returns 0 if `size == 0`. Saturates at 32 if size > 2 GB.
constexpr uint8_t log2_region_ceil(uint32_t size) noexcept {
    if (size == 0) return 0;
    uint8_t l = kMinSizeLog2;
    while (l < 32u && size > (1u << l)) {
        ++l;
    }
    return l;
}

// User-facing region request.
struct RegionConfig {
    uint8_t       region_number    = 0;             // 0..7
    uint32_t      base_address     = 0;             // must be aligned to size
    uint32_t      size_bytes       = 0;             // power-of-two, ≥ 32
    AccessPerm    access           = AccessPerm::FullRW;
    bool          execute_never    = true;
    MemAttrPreset attributes       = MemAttrPreset::NormalWriteBack;
    uint8_t       subregion_disable = 0;            // 8-bit bitmask
    bool          enabled          = true;
};

// Encoded register pair, ready to write to RBAR + RASR.
struct RegionRegs {
    uint32_t rbar = 0;
    uint32_t rasr = 0;
};

// Validate + encode `cfg` into (rbar, rasr). On failure returns false and
// `*out` is left unchanged. Failure causes:
//   * `region_number > 7`
//   * `size_bytes == 0` or not a power of two
//   * `size_bytes < 32`
//   * `base_address` not aligned to `size_bytes`
//   * `access == 4`  (reserved AP encoding — rejected by enum)
bool encode_region(const RegionConfig& cfg, RegionRegs* out) noexcept;

// Round-trip helper — decode a previously encoded (rbar, rasr) pair into
// its high-level fields. Useful for round-trip assertions in tests and
// post-mortem diagnostics. Returns false on invalid encoding.
bool decode_region(const RegionRegs& regs, RegionConfig* out) noexcept;

// Standard JIHAD foundation layout.
struct StandardLayout {
    uint32_t flash_base;        // typically 0x08000000
    uint32_t flash_size;        // STM32H7 has up to 2 MB flash
    uint32_t sram_base;         // typically 0x24000000 (AXI SRAM)
    uint32_t sram_size;
    uint32_t peripheral_base;   // 0x40000000
    uint32_t peripheral_size;   // 0x20000000 (512 MB peripheral window)
    uint32_t stack_top;         // stack-base address
    uint32_t stack_guard_size;  // typically 256
};

// Build the canonical 4-region map for the foundation. Returns false if
// any region in the layout cannot be encoded.
bool make_default_layout(const StandardLayout& layout,
                         RegionRegs out_regs[4]) noexcept;

// ──────────────────────────────────────────────────────────────────────
// MMIO DRIVER layer
// ──────────────────────────────────────────────────────────────────────

using RegWriter = void (*)(uint32_t addr, uint32_t value, void* user);
using RegReader = uint32_t (*)(uint32_t addr, void* user);

class Mpu {
public:
    Mpu(RegWriter writer = nullptr,
        RegReader reader = nullptr,
        void*     user   = nullptr) noexcept;

    // Number of regions the silicon reports via MPU_TYPE.DREGION.
    uint8_t supported_regions() noexcept;

    // Enable / disable the MPU. `enable` writes
    // `kCtrlEnable | kCtrlPrivDefEna` (the JIHAD default map: privileged
    // code retains its access to the default ARMv7-M memory map for
    // anything not covered by an explicit region).
    void disable() noexcept;
    void enable_with_default_map() noexcept;
    void enable_strict() noexcept;   // CTRL = ENABLE only (no PrivDefEna)

    bool is_enabled() noexcept;

    // Program a single region. Internally:
    //   1. Write region_number to RNR.
    //   2. Encode the config into (RBAR, RASR).
    //   3. Write RBAR then RASR (in that order — RASR.ENABLE arms the
    //      region last, avoiding a window where the new base address is
    //      live with the old attributes).
    //
    // Returns false if the config fails validation.
    bool configure_region(const RegionConfig& cfg) noexcept;

    // Convenience: program the entire 4-region JIHAD foundation layout
    // in one call. Returns false if any encoding fails.
    bool configure_default_layout(const StandardLayout& layout) noexcept;

    // Read back the current (rbar, rasr) for a given region — for
    // post-mortem inspection.
    RegionRegs read_region(uint8_t region) noexcept;

private:
    void     write_reg(uint32_t addr, uint32_t value) noexcept;
    uint32_t read_reg(uint32_t addr) noexcept;

    RegWriter writer_;
    RegReader reader_;
    void*     user_;
};

}  // namespace jihad::platform::stm32::mpu
