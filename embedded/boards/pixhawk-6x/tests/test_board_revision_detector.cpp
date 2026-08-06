// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

#include <array>
#include <cstdint>
#include <unordered_map>

#include <gtest/gtest.h>

#include "boards/pixhawk-6x/board_revision_detector.hpp"
#include "boards/pixhawk-6x/peripheral_bringup.hpp"
#include "boards/pixhawk-6x/stm32_board_revision_io.hpp"

namespace {
using namespace jihad::boards::pixhawk_6x;

class FakeIo final : public BoardRevisionIo {
public:
    uint32_t full_count {4095U};
    uint32_t version_low {0U};
    uint32_t revision_low {0U};
    uint32_t high {4095U};
    bool drive_high {true};
    bool fail_sample {false};
    bool extended_available {false};
    uint16_t extended_id {0U};
    uint32_t samples {0U};
    uint32_t delays {0U};

    bool set_common_drive(bool value) noexcept override {
        drive_high = value;
        return true;
    }
    void delay_us(uint32_t us) noexcept override { delays += us; }
    uint32_t adc_full_count() const noexcept override { return full_count; }
    bool sample_adc(uint8_t channel, uint32_t& sample_dn) noexcept override {
        ++samples;
        if (fail_sample) return false;
        sample_dn = drive_high ? high : (channel == 14U ? version_low : revision_low);
        return true;
    }
    bool read_extended_revision_id(uint16_t& value) noexcept override {
        if (!extended_available) return false;
        value = extended_id;
        return true;
    }
};

struct FakeMmio {
    std::unordered_map<std::uint32_t, std::uint32_t> registers;

    static void write(
        std::uint32_t address, std::uint32_t value, void* user) noexcept {
        static_cast<FakeMmio*>(user)->registers[address] = value;
    }

    static std::uint32_t read(
        std::uint32_t address, void* user) noexcept {
        const auto* self = static_cast<const FakeMmio*>(user);
        const auto found = self->registers.find(address);
        return found == self->registers.end() ? 0U : found->second;
    }
};

TEST(PixhawkRevisionDetector, CoversEveryOrdinalBoundary) {
    constexpr std::array<uint16_t, 11U> lows {
        0U, 1U, 580U, 968U, 1357U, 1757U, 2138U, 2520U, 2920U, 3309U, 3700U,
    };
    constexpr std::array<uint16_t, 11U> highs {
        0U, 579U, 967U, 1356U, 1756U, 2137U, 2519U, 2919U, 3308U, 3699U, 4095U,
    };
    for (std::size_t i = 0U; i < lows.size(); ++i) {
        EXPECT_EQ(adc_ordinal_from_12bit_dn(lows[i]), static_cast<int8_t>(i));
        EXPECT_EQ(adc_ordinal_from_12bit_dn(highs[i]), static_cast<int8_t>(i));
    }
}

TEST(PixhawkRevisionDetector, DetectsPublishedV6x8AndRestoresDriveHigh) {
    FakeIo io;
    io.version_low = 1000U;  // ordinal 3, base-board version only
    io.revision_low = 3000U; // ordinal 8 = FMU sensor set V6X_8
    const auto result = detect_board_revision(io);
    ASSERT_TRUE(result.ok());
    EXPECT_EQ(result.fmu_module, FmuModuleId::V6X_8);
    EXPECT_EQ(result.base_version, 3U);
    EXPECT_EQ(result.base_revision, 8U);
    EXPECT_EQ(io.samples, 64U);
    EXPECT_EQ(io.delays, 400U);
    EXPECT_TRUE(io.drive_high);
}

TEST(PixhawkRevisionDetector, TreatsAbsentLadderAsOrdinalZero) {
    FakeIo io;
    io.high = 1000U; // below the 97.5% presence threshold
    io.version_low = 700U;
    io.revision_low = 700U;
    const auto result = detect_board_revision(io);
    ASSERT_TRUE(result.ok());
    EXPECT_EQ(result.fmu_module, FmuModuleId::V6X_0);
    EXPECT_FALSE(result.version.resistor_ladder_present);
    EXPECT_FALSE(result.revision.resistor_ladder_present);
}

TEST(PixhawkRevisionDetector, ReadsV6x16OnlyThroughEepromOrdinalSeven) {
    FakeIo io;
    io.version_low = 1000U;
    io.revision_low = 2600U; // ordinal 7 means manufacturing EEPROM
    io.extended_available = true;
    io.extended_id = 16U;
    const auto result = detect_board_revision(io);
    ASSERT_TRUE(result.ok());
    EXPECT_EQ(result.fmu_module, FmuModuleId::V6X_16);
}

TEST(PixhawkRevisionDetector, FailsLoudWhenExtendedIdentityIsUnavailable) {
    FakeIo io;
    io.revision_low = 2600U;
    const auto result = detect_board_revision(io);
    EXPECT_EQ(result.code, BoardDetectionCode::ExtendedIdUnavailable);
    EXPECT_EQ(result.fmu_module, FmuModuleId::Unknown);
}

TEST(PixhawkRevisionDetector, RejectsUnpublishedExtendedIdentity) {
    FakeIo io;
    io.revision_low = 2600U;
    io.extended_available = true;
    io.extended_id = 42U;
    const auto result = detect_board_revision(io);
    EXPECT_EQ(result.code, BoardDetectionCode::UnsupportedFmuModule);
}

TEST(PixhawkRevisionDetector, ScalesSixteenBitAdcWithoutChangingOrdinal) {
    const auto normalized = normalize_adc_to_12bit(3000U * 16U, 65535U);
    // 65535 is not exactly 16 * 4095, so the correctly rounded code is
    // 2999 rather than 3000.  The physical discriminator is the ordinal.
    EXPECT_EQ(normalized, 2999U);
    EXPECT_EQ(adc_ordinal_from_12bit_dn(normalized), 8);
}

TEST(PixhawkRevisionDetector, ReportsAdcReadFailure) {
    FakeIo io;
    io.fail_sample = true;
    const auto result = detect_board_revision(io);
    EXPECT_EQ(result.code, BoardDetectionCode::IoFailure);
}

TEST(PixhawkRevisionDetector, DecodesPx4MftV0LittleEndianRecordWithCrc) {
    std::array<std::uint8_t, 6U> record {0U, 0U, 16U, 0U, 0U, 0U};
    const std::uint16_t crc = px4_mft_crc16(record.data(), 4U);
    record[4] = static_cast<std::uint8_t>(crc & 0xffU);
    record[5] = static_cast<std::uint8_t>(crc >> 8U);
    std::uint16_t extended = 0U;
    EXPECT_TRUE(decode_px4_revision_record(
        record.data(), record.size(), extended));
    EXPECT_EQ(extended, 16U);
}

TEST(PixhawkRevisionDetector, RejectsCorruptOrPreExtendedEepromRecord) {
    std::array<std::uint8_t, 6U> record {0U, 0U, 8U, 0U, 0U, 0U};
    const std::uint16_t crc = px4_mft_crc16(record.data(), 4U);
    record[4] = static_cast<std::uint8_t>(crc & 0xffU);
    record[5] = static_cast<std::uint8_t>(crc >> 8U);
    std::uint16_t extended = 0U;
    EXPECT_FALSE(decode_px4_revision_record(
        record.data(), record.size(), extended));
    record[2] = 16U;
    record[4] ^= 0x01U;
    EXPECT_FALSE(decode_px4_revision_record(
        record.data(), record.size(), extended));
}

TEST(PixhawkPeripheralBringup, ConfiguresExternalPortsFromPublishedPinMap) {
    constexpr std::uint32_t kRccBase = 0x58024400U;
    constexpr std::uint32_t kRccAhb4Enr = kRccBase + 0xE0U;
    constexpr std::uint32_t kRccApb1lEnr = kRccBase + 0xE8U;
    constexpr std::uint32_t kRccApb1hEnr = kRccBase + 0xECU;
    constexpr std::uint32_t kRccApb2Enr = kRccBase + 0xF0U;
    constexpr std::uint32_t kRccD2Ccip1r = kRccBase + 0x4CU;
    constexpr std::uint32_t kGpioBBase = 0x58020400U;
    constexpr std::uint32_t kGpioDBase = 0x58020C00U;
    constexpr std::uint32_t kGpioHBase = 0x58021C00U;
    constexpr std::uint32_t kGpioIBase = 0x58022000U;
    constexpr std::uint32_t kAfrLow = 0x20U;
    constexpr std::uint32_t kAfrHigh = 0x24U;

    FakeMmio mmio;
    const PeripheralMmioAccess access{
        &FakeMmio::write, &FakeMmio::read, &mmio};
    ASSERT_EQ(configure_external_peripherals(access),
              PeripheralBringupStatus::Ok);

    EXPECT_NE(mmio.registers[kRccAhb4Enr] & (1U << 8U), 0U);  // GPIOI
    EXPECT_NE(mmio.registers[kRccApb1lEnr] & (1U << 3U), 0U); // TIM5
    EXPECT_NE(mmio.registers[kRccApb1hEnr] & (1U << 8U), 0U); // FDCAN1
    EXPECT_NE(mmio.registers[kRccApb2Enr] & (1U << 4U), 0U);  // USART1
    EXPECT_EQ(mmio.registers[kRccD2Ccip1r] & (3U << 28U),
              2U << 28U);                                    // HSE
    EXPECT_EQ(mmio.registers[kGpioBBase + kAfrLow]
                  & ((0xFU << 24U) | (0xFU << 28U)),
              (7U << 24U) | (7U << 28U));                    // USART1
    EXPECT_EQ(mmio.registers[kGpioDBase + kAfrLow] & 0xFFU,
              (9U << 0U) | (9U << 4U));                      // FDCAN1
    EXPECT_EQ(mmio.registers[kGpioIBase + kAfrLow] & 0xFU,
              2U);                                           // TIM5 CH4
    EXPECT_EQ(mmio.registers[kGpioHBase + kAfrHigh]
                  & ((0xFU << 8U) | (0xFU << 12U) | (0xFU << 16U)),
              (2U << 8U) | (2U << 12U) | (2U << 16U));      // TIM5 CH1..3
}

TEST(PixhawkPeripheralBringup, RejectsMissingMmioAccessors) {
    EXPECT_EQ(configure_external_peripherals({}),
              PeripheralBringupStatus::InvalidAccessors);
}

}  // namespace
