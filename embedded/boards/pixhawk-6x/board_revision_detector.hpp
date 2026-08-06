// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// Pixhawk 6X FMU-module identity detection.
//
// This is a clean JIHAD implementation of the electrical algorithm published
// by PX4 for FMUv6X.  The source facts are pinned in variants.yaml.  Keeping
// the sampler behind this tiny interface lets the same decision code run in
// host tests and on the STM32 target without inventing a board revision.
#pragma once

#include <cstdint>

namespace jihad::boards::pixhawk_6x {

enum class FmuModuleId : uint8_t {
    V6X_0 = 0,
    V6X_1 = 1,
    V6X_3 = 3,
    V6X_4 = 4,
    V6X_6 = 6,
    V6X_8 = 8,
    V6X_16 = 16,
    Unknown = 0xff,
};

enum class BoardDetectionCode : uint8_t {
    Ok = 0,
    IoFailure,
    InvalidAdcResolution,
    InvalidVersionOrdinal,
    InvalidRevisionOrdinal,
    ExtendedIdUnavailable,
    UnsupportedFmuModule,
};

struct LadderMeasurement {
    uint32_t high_mean_dn {0U};
    uint32_t low_mean_dn {0U};
    uint16_t normalized_12bit_dn {0U};
    int8_t ordinal {-1};
    bool resistor_ladder_present {false};
};

struct BoardDetectionResult {
    BoardDetectionCode code {BoardDetectionCode::IoFailure};
    FmuModuleId fmu_module {FmuModuleId::Unknown};
    uint8_t base_version {0U};
    uint8_t base_revision {0U};
    LadderMeasurement version {};
    LadderMeasurement revision {};

    bool ok() const noexcept { return code == BoardDetectionCode::Ok; }
};

class BoardRevisionIo {
public:
    virtual ~BoardRevisionIo() = default;

    // Configure PG0 as a push-pull output at the requested level.
    virtual bool set_common_drive(bool high) noexcept = 0;
    virtual void delay_us(uint32_t microseconds) noexcept = 0;
    virtual uint32_t adc_full_count() const noexcept = 0;
    virtual bool sample_adc(uint8_t channel, uint32_t& sample_dn) noexcept = 0;

    // PX4 uses MTD_MFT_REV in the I2C4 24LC64T EEPROM at address 0x50 when
    // the revision ladder reports ordinal 7. Return false when that record
    // is absent or fails its integrity check; never guess an extended id.
    virtual bool read_extended_revision_id(uint16_t& extended_id) noexcept = 0;
};

// Public pure helpers are intentionally small so the table boundary and ADC
// scaling are regression-tested separately from MMIO.
int8_t adc_ordinal_from_12bit_dn(uint16_t dn) noexcept;
uint16_t normalize_adc_to_12bit(uint32_t dn, uint32_t full_count) noexcept;
bool is_supported_fmu_module(uint16_t id) noexcept;

BoardDetectionResult detect_board_revision(BoardRevisionIo& io) noexcept;

const char* fmu_module_name(FmuModuleId id) noexcept;
const char* board_detection_code_name(BoardDetectionCode code) noexcept;

}  // namespace jihad::boards::pixhawk_6x
