// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

#include "board_revision_detector.hpp"

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>

namespace jihad::boards::pixhawk_6x {
namespace {

constexpr uint8_t kVersionChannel = 14U;  // ADC3 / PH3
constexpr uint8_t kRevisionChannel = 15U; // ADC3 / PH4
constexpr uint8_t kSamplesPerLevel = 16U;
constexpr uint32_t kSettleUs = 100U;
constexpr uint16_t kReferenceFullCount = 4095U;
constexpr int8_t kEepromOrdinal = 7;

struct OrdinalRange {
    uint16_t low;
    uint16_t high;
};

// Exact FMUv6X range table from the pinned PX4 board_hw_rev_ver.c source.
constexpr std::array<OrdinalRange, 11U> kOrdinalRanges {{
    {0U, 0U},
    {1U, 579U},
    {580U, 967U},
    {968U, 1356U},
    {1357U, 1756U},
    {1757U, 2137U},
    {2138U, 2519U},
    {2520U, 2919U},
    {2920U, 3308U},
    {3309U, 3699U},
    {3700U, 4095U},
}};

bool average_channel(
    BoardRevisionIo& io,
    uint8_t channel,
    uint32_t& mean) noexcept
{
    uint64_t sum = 0U;
    const uint32_t full_count = io.adc_full_count();
    for (uint8_t i = 0U; i < kSamplesPerLevel; ++i) {
        uint32_t sample = 0U;
        if (!io.sample_adc(channel, sample) || sample > full_count) {
            return false;
        }
        sum += sample;
    }
    mean = static_cast<uint32_t>(sum / kSamplesPerLevel);
    return true;
}

bool measure_ladder(
    BoardRevisionIo& io,
    uint8_t channel,
    LadderMeasurement& out) noexcept
{
    const uint32_t full_count = io.adc_full_count();
    if (full_count < kReferenceFullCount) {
        return false;
    }

    if (!io.set_common_drive(true)) {
        return false;
    }
    io.delay_us(kSettleUs);
    if (!average_channel(io, channel, out.high_mean_dn)) {
        return false;
    }

    if (!io.set_common_drive(false)) {
        return false;
    }
    io.delay_us(kSettleUs);
    if (!average_channel(io, channel, out.low_mean_dn)) {
        return false;
    }

    // Restore the source-defined safe default before interpreting results.
    if (!io.set_common_drive(true)) {
        return false;
    }

    out.resistor_ladder_present =
        out.high_mean_dn > out.low_mean_dn
        && out.high_mean_dn > ((full_count * 975U) / 1000U);
    const uint32_t selected =
        out.resistor_ladder_present ? out.low_mean_dn : 0U;
    out.normalized_12bit_dn = normalize_adc_to_12bit(selected, full_count);
    out.ordinal = adc_ordinal_from_12bit_dn(out.normalized_12bit_dn);
    return true;
}

FmuModuleId module_from_u16(uint16_t id) noexcept {
    switch (id) {
        case 0U: return FmuModuleId::V6X_0;
        case 1U: return FmuModuleId::V6X_1;
        case 3U: return FmuModuleId::V6X_3;
        case 4U: return FmuModuleId::V6X_4;
        case 6U: return FmuModuleId::V6X_6;
        case 8U: return FmuModuleId::V6X_8;
        case 16U: return FmuModuleId::V6X_16;
        default: return FmuModuleId::Unknown;
    }
}

}  // namespace

int8_t adc_ordinal_from_12bit_dn(uint16_t dn) noexcept {
    for (std::size_t i = 0U; i < kOrdinalRanges.size(); ++i) {
        if (dn >= kOrdinalRanges[i].low && dn <= kOrdinalRanges[i].high) {
            return static_cast<int8_t>(i);
        }
    }
    return -1;
}

uint16_t normalize_adc_to_12bit(uint32_t dn, uint32_t full_count) noexcept {
    if (full_count < kReferenceFullCount || dn > full_count) {
        return 0U;
    }
    // Rounded integer scaling handles 12- and 16-bit ADC modes without
    // relying on the source implementation's integral divider assumption.
    const uint64_t numerator =
        static_cast<uint64_t>(dn) * kReferenceFullCount + (full_count / 2U);
    return static_cast<uint16_t>(numerator / full_count);
}

bool is_supported_fmu_module(uint16_t id) noexcept {
    return module_from_u16(id) != FmuModuleId::Unknown;
}

BoardDetectionResult detect_board_revision(BoardRevisionIo& io) noexcept {
    BoardDetectionResult result{};
    if (io.adc_full_count() < kReferenceFullCount) {
        result.code = BoardDetectionCode::InvalidAdcResolution;
        return result;
    }

    if (!measure_ladder(io, kRevisionChannel, result.revision)) {
        result.code = BoardDetectionCode::IoFailure;
        return result;
    }
    if (result.revision.ordinal < 0) {
        result.code = BoardDetectionCode::InvalidRevisionOrdinal;
        return result;
    }

    if (!measure_ladder(io, kVersionChannel, result.version)) {
        result.code = BoardDetectionCode::IoFailure;
        return result;
    }
    if (result.version.ordinal < 0) {
        result.code = BoardDetectionCode::InvalidVersionOrdinal;
        return result;
    }

    result.base_revision = static_cast<uint8_t>(result.revision.ordinal);
    result.base_version = static_cast<uint8_t>(result.version.ordinal);

    uint16_t module_id = result.base_revision;
    if (result.revision.ordinal == kEepromOrdinal) {
        if (!io.read_extended_revision_id(module_id)) {
            result.code = BoardDetectionCode::ExtendedIdUnavailable;
            return result;
        }
    }

    result.fmu_module = module_from_u16(module_id);
    if (result.fmu_module == FmuModuleId::Unknown) {
        result.code = BoardDetectionCode::UnsupportedFmuModule;
        return result;
    }
    result.code = BoardDetectionCode::Ok;
    return result;
}

const char* fmu_module_name(FmuModuleId id) noexcept {
    switch (id) {
        case FmuModuleId::V6X_0: return "V6X_0";
        case FmuModuleId::V6X_1: return "V6X_1";
        case FmuModuleId::V6X_3: return "V6X_3";
        case FmuModuleId::V6X_4: return "V6X_4";
        case FmuModuleId::V6X_6: return "V6X_6";
        case FmuModuleId::V6X_8: return "V6X_8";
        case FmuModuleId::V6X_16: return "V6X_16";
        case FmuModuleId::Unknown: return "unknown";
    }
    return "unknown";
}

const char* board_detection_code_name(BoardDetectionCode code) noexcept {
    switch (code) {
        case BoardDetectionCode::Ok: return "ok";
        case BoardDetectionCode::IoFailure: return "io-failure";
        case BoardDetectionCode::InvalidAdcResolution: return "invalid-adc-resolution";
        case BoardDetectionCode::InvalidVersionOrdinal: return "invalid-version-ordinal";
        case BoardDetectionCode::InvalidRevisionOrdinal: return "invalid-revision-ordinal";
        case BoardDetectionCode::ExtendedIdUnavailable: return "extended-id-unavailable";
        case BoardDetectionCode::UnsupportedFmuModule: return "unsupported-fmu-module";
    }
    return "unknown";
}

}  // namespace jihad::boards::pixhawk_6x
