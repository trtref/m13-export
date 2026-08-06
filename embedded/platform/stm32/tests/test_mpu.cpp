// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/platform/stm32/tests/test_mpu.cpp
// @req SR-MPU-001

#include <gtest/gtest.h>

#include <cstdint>
#include <unordered_map>
#include <utility>
#include <vector>

#include "jihad/platform/stm32/mpu.hpp"

namespace mp = jihad::platform::stm32::mpu;

namespace {

struct RecordingMmio {
    std::vector<std::pair<uint32_t, uint32_t>> writes;
    std::unordered_map<uint32_t, uint32_t>     bank;   // simulated regs

    static void write(uint32_t addr, uint32_t value, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        self->writes.emplace_back(addr, value);
        self->bank[addr] = value;
    }
    static uint32_t read(uint32_t addr, void* user) noexcept {
        auto* self = static_cast<RecordingMmio*>(user);
        auto it = self->bank.find(addr);
        return it != self->bank.end() ? it->second : 0u;
    }
};

}  // namespace

// =====================================================================
// LOGIC tests — log2_region_ceil + encode_region + decode_region
// =====================================================================

TEST(MpuLogic, Log2RegionCeilFloorsAt5) {
    EXPECT_EQ(mp::log2_region_ceil(1),     5u);
    EXPECT_EQ(mp::log2_region_ceil(31),    5u);
    EXPECT_EQ(mp::log2_region_ceil(32),    5u);
    EXPECT_EQ(mp::log2_region_ceil(33),    6u);
    EXPECT_EQ(mp::log2_region_ceil(64),    6u);
    EXPECT_EQ(mp::log2_region_ceil(1024),  10u);
    EXPECT_EQ(mp::log2_region_ceil(4096),  12u);
    EXPECT_EQ(mp::log2_region_ceil(0x10000000u), 28u);  // 256 MB
}

TEST(MpuLogic, EncodeRejectsInvalidInputs) {
    mp::RegionConfig cfg;
    cfg.region_number = 0;
    cfg.base_address  = 0x20000000;
    cfg.size_bytes    = 1024;
    mp::RegionRegs regs;
    ASSERT_TRUE(mp::encode_region(cfg, &regs));   // baseline ok

    // Region > 7.
    auto bad = cfg; bad.region_number = 8;
    EXPECT_FALSE(mp::encode_region(bad, &regs));

    // Size 0.
    bad = cfg; bad.size_bytes = 0;
    EXPECT_FALSE(mp::encode_region(bad, &regs));

    // Size not power of two.
    bad = cfg; bad.size_bytes = 1500;
    EXPECT_FALSE(mp::encode_region(bad, &regs));

    // Size below 32 B.
    bad = cfg; bad.size_bytes = 16;
    EXPECT_FALSE(mp::encode_region(bad, &regs));

    // Mis-aligned base.
    bad = cfg; bad.base_address = 0x20000001;
    EXPECT_FALSE(mp::encode_region(bad, &regs));

    // Nullptr out.
    EXPECT_FALSE(mp::encode_region(cfg, nullptr));
}

TEST(MpuLogic, RbarHasValidBitAndRegionNumber) {
    mp::RegionConfig cfg;
    cfg.region_number = 3;
    cfg.base_address  = 0x40000000;   // peripheral window
    cfg.size_bytes    = 0x20000000;   // 512 MB
    cfg.access        = mp::AccessPerm::FullRW;
    cfg.execute_never = true;
    cfg.attributes    = mp::MemAttrPreset::Device;
    mp::RegionRegs regs;
    ASSERT_TRUE(mp::encode_region(cfg, &regs));

    EXPECT_EQ(regs.rbar & mp::kRbarRegionMask, 3u);
    EXPECT_NE(regs.rbar & mp::kRbarValid,      0u);
    EXPECT_EQ(regs.rbar & mp::kRbarAddrMask,   0x40000000u);
}

TEST(MpuLogic, RasrEncodesSizePerLog2Minus1) {
    // 1 KB region → log2(1024) = 10 → SIZE field = 9 (10 − 1).
    mp::RegionConfig cfg;
    cfg.region_number = 0;
    cfg.base_address  = 0x24000000;
    cfg.size_bytes    = 1024;
    mp::RegionRegs regs;
    ASSERT_TRUE(mp::encode_region(cfg, &regs));
    const uint32_t size_field = (regs.rasr & mp::kRasrSizeMask)
                              >> mp::kRasrSizeShift;
    EXPECT_EQ(size_field, 9u);
}

TEST(MpuLogic, RasrSetsAccessPermXnEnable) {
    mp::RegionConfig cfg;
    cfg.region_number = 1;
    cfg.base_address  = 0x24000000;
    cfg.size_bytes    = 0x80000;        // 512 KB AXI SRAM
    cfg.access        = mp::AccessPerm::FullRW;
    cfg.execute_never = true;
    cfg.attributes    = mp::MemAttrPreset::NormalWriteBack;
    cfg.enabled       = true;
    mp::RegionRegs regs;
    ASSERT_TRUE(mp::encode_region(cfg, &regs));

    EXPECT_NE(regs.rasr & mp::kRasrEnable, 0u);
    EXPECT_NE(regs.rasr & mp::kRasrXn,     0u);
    const uint32_t ap = (regs.rasr & mp::kRasrApMask) >> mp::kRasrApShift;
    EXPECT_EQ(ap, static_cast<uint32_t>(mp::AccessPerm::FullRW));
}

TEST(MpuLogic, EncodeDecodeRoundTrip) {
    const mp::RegionConfig original = []{
        mp::RegionConfig c;
        c.region_number   = 5;
        c.base_address    = 0x60000000;   // 256 MB-aligned hypothetical
        c.size_bytes      = 0x10000000;
        c.access          = mp::AccessPerm::PrivRW;
        c.execute_never   = true;
        c.attributes      = mp::MemAttrPreset::NormalNonCacheable;
        c.subregion_disable = 0xA5;
        c.enabled         = true;
        return c;
    }();

    mp::RegionRegs regs;
    ASSERT_TRUE(mp::encode_region(original, &regs));

    mp::RegionConfig decoded;
    ASSERT_TRUE(mp::decode_region(regs, &decoded));

    EXPECT_EQ(decoded.region_number,    original.region_number);
    EXPECT_EQ(decoded.base_address,     original.base_address);
    EXPECT_EQ(decoded.size_bytes,       original.size_bytes);
    EXPECT_EQ(decoded.access,           original.access);
    EXPECT_EQ(decoded.execute_never,    original.execute_never);
    EXPECT_EQ(decoded.attributes,       original.attributes);
    EXPECT_EQ(decoded.subregion_disable,original.subregion_disable);
    EXPECT_EQ(decoded.enabled,          original.enabled);
}

TEST(MpuLogic, AllAttributePresetsRoundTrip) {
    const mp::MemAttrPreset presets[] = {
        mp::MemAttrPreset::StronglyOrdered,
        mp::MemAttrPreset::Device,
        mp::MemAttrPreset::NormalNonCacheable,
        mp::MemAttrPreset::NormalWriteBack,
        mp::MemAttrPreset::NormalWriteThrough,
    };
    for (auto preset : presets) {
        mp::RegionConfig cfg;
        cfg.region_number = 0;
        cfg.base_address  = 0x40000000;
        cfg.size_bytes    = 0x10000000;
        cfg.attributes    = preset;
        mp::RegionRegs regs;
        ASSERT_TRUE(mp::encode_region(cfg, &regs));
        mp::RegionConfig decoded;
        ASSERT_TRUE(mp::decode_region(regs, &decoded));
        EXPECT_EQ(decoded.attributes, preset);
    }
}

TEST(MpuLogic, DefaultLayoutForPixhawk6XLike) {
    mp::StandardLayout layout;
    layout.flash_base       = 0x08000000;
    layout.flash_size       = 0x00200000;   // 2 MB flash
    layout.sram_base        = 0x24000000;
    layout.sram_size        = 0x00080000;   // 512 KB AXI SRAM
    layout.peripheral_base  = 0x40000000;
    layout.peripheral_size  = 0x20000000;   // 512 MB peripheral window
    layout.stack_top        = 0x24080000;   // top-of-SRAM
    layout.stack_guard_size = 256;

    mp::RegionRegs regs[4];
    ASSERT_TRUE(mp::make_default_layout(layout, regs));

    // Region 0 — Flash, FullRO, executable.
    mp::RegionConfig dec0;
    ASSERT_TRUE(mp::decode_region(regs[0], &dec0));
    EXPECT_EQ(dec0.region_number, 0);
    EXPECT_EQ(dec0.base_address,  0x08000000u);
    EXPECT_EQ(dec0.size_bytes,    0x00200000u);
    EXPECT_EQ(dec0.access,        mp::AccessPerm::FullRO);
    EXPECT_FALSE(dec0.execute_never);

    // Region 1 — AXI SRAM, FullRW, non-exec.
    mp::RegionConfig dec1;
    ASSERT_TRUE(mp::decode_region(regs[1], &dec1));
    EXPECT_EQ(dec1.region_number, 1);
    EXPECT_EQ(dec1.access,        mp::AccessPerm::FullRW);
    EXPECT_TRUE(dec1.execute_never);

    // Region 2 — Stack guard, NoAccess, immediately below stack top.
    mp::RegionConfig dec2;
    ASSERT_TRUE(mp::decode_region(regs[2], &dec2));
    EXPECT_EQ(dec2.region_number, 2);
    EXPECT_EQ(dec2.access,        mp::AccessPerm::NoAccess);
    EXPECT_EQ(dec2.size_bytes,    256u);
    EXPECT_EQ(dec2.base_address,  0x24080000u - 256u);

    // Region 3 — Peripheral window, Device attributes, FullRW, non-exec.
    mp::RegionConfig dec3;
    ASSERT_TRUE(mp::decode_region(regs[3], &dec3));
    EXPECT_EQ(dec3.region_number, 3);
    EXPECT_EQ(dec3.access,        mp::AccessPerm::FullRW);
    EXPECT_EQ(dec3.attributes,    mp::MemAttrPreset::Device);
    EXPECT_TRUE(dec3.execute_never);
}

TEST(MpuLogic, ReservedAccessEncodingRejected) {
    mp::RegionConfig cfg;
    cfg.region_number = 0;
    cfg.base_address  = 0x20000000;
    cfg.size_bytes    = 64;
    cfg.access        = static_cast<mp::AccessPerm>(4);   // reserved
    mp::RegionRegs regs;
    EXPECT_FALSE(mp::encode_region(cfg, &regs));
}

// =====================================================================
// DRIVER tests — Mpu class
// =====================================================================

TEST(MpuDriver, EnableDisableWriteCorrectCtrl) {
    RecordingMmio mmio;
    mp::Mpu drv(&RecordingMmio::write, &RecordingMmio::read, &mmio);

    drv.disable();
    drv.enable_with_default_map();
    drv.enable_strict();

    ASSERT_GE(mmio.writes.size(), 3u);
    EXPECT_EQ(mmio.writes[0].first,  mp::kMpuCtrlAddr);
    EXPECT_EQ(mmio.writes[0].second, 0u);
    EXPECT_EQ(mmio.writes[1].first,  mp::kMpuCtrlAddr);
    EXPECT_EQ(mmio.writes[1].second, mp::kCtrlEnable | mp::kCtrlPrivDefEna);
    EXPECT_EQ(mmio.writes[2].first,  mp::kMpuCtrlAddr);
    EXPECT_EQ(mmio.writes[2].second, mp::kCtrlEnable);
}

TEST(MpuDriver, ConfigureRegionWritesRnrThenRbarThenRasr) {
    RecordingMmio mmio;
    mp::Mpu drv(&RecordingMmio::write, &RecordingMmio::read, &mmio);

    mp::RegionConfig cfg;
    cfg.region_number = 1;
    cfg.base_address  = 0x24000000;
    cfg.size_bytes    = 0x80000;
    cfg.access        = mp::AccessPerm::FullRW;
    cfg.execute_never = true;
    cfg.attributes    = mp::MemAttrPreset::NormalWriteBack;
    ASSERT_TRUE(drv.configure_region(cfg));

    ASSERT_EQ(mmio.writes.size(), 3u);
    EXPECT_EQ(mmio.writes[0].first,  mp::kMpuRnrAddr);
    EXPECT_EQ(mmio.writes[0].second, 1u);
    EXPECT_EQ(mmio.writes[1].first,  mp::kMpuRbarAddr);
    EXPECT_EQ(mmio.writes[2].first,  mp::kMpuRasrAddr);
    EXPECT_NE(mmio.writes[2].second & mp::kRasrEnable, 0u);
}

TEST(MpuDriver, ConfigureRegionRejectsBadInput) {
    RecordingMmio mmio;
    mp::Mpu drv(&RecordingMmio::write, &RecordingMmio::read, &mmio);

    mp::RegionConfig bad;
    bad.region_number = 0;
    bad.base_address  = 0x20000001;   // misaligned
    bad.size_bytes    = 256;
    EXPECT_FALSE(drv.configure_region(bad));
    EXPECT_TRUE(mmio.writes.empty()) << "no register writes on invalid config";
}

TEST(MpuDriver, ConfigureDefaultLayoutWritesAllFourRegions) {
    RecordingMmio mmio;
    mp::Mpu drv(&RecordingMmio::write, &RecordingMmio::read, &mmio);

    mp::StandardLayout layout;
    layout.flash_base       = 0x08000000;
    layout.flash_size       = 0x00200000;
    layout.sram_base        = 0x24000000;
    layout.sram_size        = 0x00080000;
    layout.peripheral_base  = 0x40000000;
    layout.peripheral_size  = 0x20000000;
    layout.stack_top        = 0x24080000;
    layout.stack_guard_size = 256;
    ASSERT_TRUE(drv.configure_default_layout(layout));

    // 4 regions × 3 writes (RNR + RBAR + RASR) = 12 writes.
    ASSERT_EQ(mmio.writes.size(), 12u);
    EXPECT_EQ(mmio.writes[0].first,  mp::kMpuRnrAddr);
    EXPECT_EQ(mmio.writes[0].second, 0u);
    EXPECT_EQ(mmio.writes[3].first,  mp::kMpuRnrAddr);
    EXPECT_EQ(mmio.writes[3].second, 1u);
    EXPECT_EQ(mmio.writes[6].first,  mp::kMpuRnrAddr);
    EXPECT_EQ(mmio.writes[6].second, 2u);
    EXPECT_EQ(mmio.writes[9].first,  mp::kMpuRnrAddr);
    EXPECT_EQ(mmio.writes[9].second, 3u);
}

TEST(MpuDriver, ReadRegionRoundTripsThroughSimulatedBank) {
    RecordingMmio mmio;
    // Pre-seed TYPE register: 8 regions = 0x00000800.
    mmio.bank[mp::kMpuTypeAddr] = (8u << mp::kTypeDRegionShift);

    mp::Mpu drv(&RecordingMmio::write, &RecordingMmio::read, &mmio);
    EXPECT_EQ(drv.supported_regions(), 8u);

    mp::RegionConfig cfg;
    cfg.region_number = 4;
    cfg.base_address  = 0x80000000;
    cfg.size_bytes    = 0x100000;
    cfg.access        = mp::AccessPerm::FullRW;
    cfg.execute_never = true;
    cfg.attributes    = mp::MemAttrPreset::NormalWriteBack;
    ASSERT_TRUE(drv.configure_region(cfg));

    const mp::RegionRegs back = drv.read_region(4);
    mp::RegionConfig decoded;
    ASSERT_TRUE(mp::decode_region(back, &decoded));
    EXPECT_EQ(decoded.region_number, 4);
    EXPECT_EQ(decoded.base_address,  0x80000000u);
    EXPECT_EQ(decoded.size_bytes,    0x100000u);
}

TEST(MpuDriver, IsEnabledReflectsCtrlState) {
    RecordingMmio mmio;
    mp::Mpu drv(&RecordingMmio::write, &RecordingMmio::read, &mmio);

    drv.disable();
    EXPECT_FALSE(drv.is_enabled());

    drv.enable_with_default_map();
    EXPECT_TRUE(drv.is_enabled());
}
