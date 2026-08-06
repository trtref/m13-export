// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/protocols/canopen_servo.hpp — XQPOWER CANopen SDO/PDO helpers.
// @req SR-HAL-003
//
// References:
//   - H/CAN BUS Servo Communication Protocol1.pdf
//   - H/Hardware_and_Protocols.html (CANopen servo section)
//   - H/oc_p/app/src/main/cpp/oc/can_host.cpp (XQPOWER usage)
//
// CANopen identifiers (CiA 301):
//   SDO Rx (master → node) = 0x600 + NodeID
//   SDO Tx (node → master) = 0x580 + NodeID
//   PDO Tx 1               = 0x180 + NodeID  (status word, position)
//   PDO Tx 2               = 0x280 + NodeID  (current, temperature)
//
// XQPOWER object dictionary (subset used by oc_p):
//   0x6003:00 — Target position (int32)
//   0x6004:00 — Position actual (int32)
//   0x6041:00 — Status word (uint16)
//   0x6040:00 — Control word (uint16)
//   0x6060:00 — Modes of operation (int8)   1 = profile position
//   0x6063:00 — Position actual value (int32)
//   0x6078:00 — Current actual (int16)
//   0x6080:00 — Temperature (int16)

#pragma once

#include <cstdint>
#include <cstring>

#include "../hal/hal_types.hpp"

namespace jihad::protocols::canopen {

// SDO command-specifier nibbles for expedited transfers.
constexpr uint8_t SDO_DOWNLOAD_INIT_4 = 0x23;   // 4-byte expedited download
constexpr uint8_t SDO_DOWNLOAD_INIT_2 = 0x2B;   // 2-byte expedited download
constexpr uint8_t SDO_DOWNLOAD_INIT_1 = 0x2F;   // 1-byte expedited download
constexpr uint8_t SDO_UPLOAD_REQUEST  = 0x40;
constexpr uint8_t SDO_UPLOAD_RESP_4   = 0x43;
constexpr uint8_t SDO_UPLOAD_RESP_2   = 0x4B;
constexpr uint8_t SDO_UPLOAD_RESP_1   = 0x4F;
constexpr uint8_t SDO_ABORT           = 0x80;

namespace obj {
constexpr uint16_t TARGET_POSITION   = 0x6003;
constexpr uint16_t POSITION_ACTUAL   = 0x6004;
constexpr uint16_t POSITION_REAL     = 0x6063;
constexpr uint16_t STATUSWORD        = 0x6041;
constexpr uint16_t CONTROLWORD       = 0x6040;
constexpr uint16_t MODES_OPERATION   = 0x6060;
constexpr uint16_t CURRENT_ACTUAL    = 0x6078;
constexpr uint16_t TEMPERATURE       = 0x6080;
}  // namespace obj

inline constexpr uint32_t sdo_rx_id(uint8_t node_id) { return 0x600U + node_id; }
inline constexpr uint32_t sdo_tx_id(uint8_t node_id) { return 0x580U + node_id; }
inline constexpr uint32_t tpdo1_id(uint8_t node_id)  { return 0x180U + node_id; }
inline constexpr uint32_t tpdo2_id(uint8_t node_id)  { return 0x280U + node_id; }

// Build an expedited SDO write (download) frame for an int32 value.
inline jihad::hal::CanFrame build_sdo_write_int32(uint8_t node_id, uint16_t index,
                                                  uint8_t subindex, int32_t value)
{
    jihad::hal::CanFrame f;
    f.id  = sdo_rx_id(node_id);
    f.dlc = 8;
    f.data = {SDO_DOWNLOAD_INIT_4,
              static_cast<uint8_t>(index & 0xFF),
              static_cast<uint8_t>((index >> 8) & 0xFF),
              subindex, 0, 0, 0, 0};
    std::memcpy(f.data.data() + 4, &value, sizeof(int32_t));
    return f;
}

// Build an expedited SDO write for a uint16 value.
inline jihad::hal::CanFrame build_sdo_write_uint16(uint8_t node_id, uint16_t index,
                                                    uint8_t subindex, uint16_t value)
{
    jihad::hal::CanFrame f;
    f.id  = sdo_rx_id(node_id);
    f.dlc = 8;
    f.data = {SDO_DOWNLOAD_INIT_2,
              static_cast<uint8_t>(index & 0xFF),
              static_cast<uint8_t>((index >> 8) & 0xFF),
              subindex,
              static_cast<uint8_t>(value & 0xFF),
              static_cast<uint8_t>((value >> 8) & 0xFF),
              0, 0};
    return f;
}

// Build an SDO read request.
inline jihad::hal::CanFrame build_sdo_read(uint8_t node_id, uint16_t index, uint8_t subindex)
{
    jihad::hal::CanFrame f;
    f.id  = sdo_rx_id(node_id);
    f.dlc = 8;
    f.data = {SDO_UPLOAD_REQUEST,
              static_cast<uint8_t>(index & 0xFF),
              static_cast<uint8_t>((index >> 8) & 0xFF),
              subindex, 0, 0, 0, 0};
    return f;
}

// Decode an SDO upload response carrying an int32 value.
struct SdoIntResponse {
    bool     ok {false};
    uint16_t index {0};
    uint8_t  subindex {0};
    int32_t  value {0};
};

inline SdoIntResponse parse_sdo_response_int32(const jihad::hal::CanFrame& f)
{
    SdoIntResponse r;
    if (f.dlc < 8) return r;
    if (f.data[0] != SDO_UPLOAD_RESP_4) return r;
    r.index    = static_cast<uint16_t>(f.data[1] | (f.data[2] << 8));
    r.subindex = f.data[3];
    std::memcpy(&r.value, f.data.data() + 4, sizeof(int32_t));
    r.ok = true;
    return r;
}

// Common helpers for the 4-channel servo bank (NodeIDs 1..4).
inline jihad::hal::CanFrame target_position_cmd(uint8_t node_id, int32_t counts)
{
    return build_sdo_write_int32(node_id, obj::TARGET_POSITION, 0, counts);
}

inline jihad::hal::CanFrame read_position(uint8_t node_id)
{
    return build_sdo_read(node_id, obj::POSITION_ACTUAL, 0);
}

inline jihad::hal::CanFrame read_current(uint8_t node_id)
{
    return build_sdo_read(node_id, obj::CURRENT_ACTUAL, 0);
}

inline jihad::hal::CanFrame read_temperature(uint8_t node_id)
{
    return build_sdo_read(node_id, obj::TEMPERATURE, 0);
}

}  // namespace jihad::protocols::canopen
