// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
#pragma once

#include <cstddef>
#include <cstdint>

#include "board_revision_detector.hpp"

namespace jihad::boards::pixhawk_6x {

// PX4 MTD_MFT_v0 integrity primitive: CRC-16/CCITT-FALSE, init 0xffff.
std::uint16_t px4_mft_crc16(const std::uint8_t* bytes,
                            std::size_t size) noexcept;
bool decode_px4_revision_record(const std::uint8_t* bytes, std::size_t size,
                                std::uint16_t& extended_id) noexcept;

// Returns the allocation-free production adapter. On non-ARM host builds its
// hardware methods fail loudly; tests inject BoardRevisionIo directly.
BoardRevisionIo* production_board_revision_io() noexcept;

}  // namespace jihad::boards::pixhawk_6x
