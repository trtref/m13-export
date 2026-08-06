// SPDX-License-Identifier: BSD-3-Clause
// CATEGORY: flight_optional
// embedded/drivers/gps/ubx/ubx_messages.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Vendored from PX4-Autopilot/src/drivers/gps/devices/src/ubx.h
// Upstream license  : BSD-3-Clause (PX4 Development Team, 2012-2024)
// JIHAD adaptation  : flat #defines folded into a typed namespace,
//                     NAV-PVT struct preserved verbatim (packed),
//                     UBX-CFG-VALSET key constants kept as inline
//                     constexpr.  Coverage limited to messages the
//                     R2.3.4 scope actually parses (NAV-PVT).
// Provenance        : docs/system/PROVENANCE.md §4 (Layer 2.2 fork).
//
// Reference: u-blox UBX-13003221-R26 (ZED-F9P Interface Description).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::ubx {

// ─── Frame envelope ─────────────────────────────────────────────────
inline constexpr uint8_t kSync1 = 0xB5;
inline constexpr uint8_t kSync2 = 0x62;

// Maximum payload we accept. PX4's parser tops out at ~512 bytes for
// NAV-SAT and similar wide messages; the R2.3.4 scope only consumes
// NAV-PVT (92 bytes), so a 128-byte ceiling keeps the static buffer
// small while leaving room for ACK-ACK / NAK and future messages.
inline constexpr uint16_t kMaxPayloadBytes = 128;

// ─── Message classes (high byte) ────────────────────────────────────
inline constexpr uint8_t kClassNav = 0x01;
inline constexpr uint8_t kClassRxm = 0x02;
inline constexpr uint8_t kClassInf = 0x04;
inline constexpr uint8_t kClassAck = 0x05;
inline constexpr uint8_t kClassCfg = 0x06;
inline constexpr uint8_t kClassMon = 0x0A;
inline constexpr uint8_t kClassTim = 0x0D;

// ─── Message IDs we care about (NAV class) ──────────────────────────
inline constexpr uint8_t kIdNavPvt    = 0x07;   // 92-byte position-velocity-time
inline constexpr uint8_t kIdNavSat    = 0x35;   // satellite info (optional)
inline constexpr uint8_t kIdNavStatus = 0x03;

// ─── ACK class ──────────────────────────────────────────────────────
inline constexpr uint8_t kIdAckAck = 0x01;
inline constexpr uint8_t kIdAckNak = 0x00;

// ─── CFG class ──────────────────────────────────────────────────────
inline constexpr uint8_t kIdCfgValset = 0x8A;

// ─── NAV-PVT validity / flags bits ──────────────────────────────────
inline constexpr uint8_t kPvtValidDate        = 0x01;
inline constexpr uint8_t kPvtValidTime        = 0x02;
inline constexpr uint8_t kPvtValidFullyResolv = 0x04;
inline constexpr uint8_t kPvtValidMag         = 0x08;

inline constexpr uint8_t kPvtFlagsGnssFixOk  = 0x01;
inline constexpr uint8_t kPvtFlagsDiffSoln   = 0x02;
inline constexpr uint8_t kPvtFlagsCarrSolnRtkFloat = 0x40;
inline constexpr uint8_t kPvtFlagsCarrSolnRtkFix   = 0x80;

// ─── NAV-PVT fix types ──────────────────────────────────────────────
inline constexpr uint8_t kPvtFixNone        = 0;
inline constexpr uint8_t kPvtFixDeadReck    = 1;
inline constexpr uint8_t kPvtFix2D          = 2;
inline constexpr uint8_t kPvtFix3D          = 3;
inline constexpr uint8_t kPvtFixGnssAndDR   = 4;
inline constexpr uint8_t kPvtFixTimeOnly    = 5;

// ─── NAV-PVT payload (vendored verbatim from PX4 ubx.h §line 504) ───
//
// 92-byte little-endian struct.  Field comments preserved verbatim
// for cross-referencing against the u-blox interface description.
#pragma pack(push, 1)  // allow-portability: UBX wire message map; byte layout is the protocol contract, sizeof static_assert'd below — MOCK_DEBT::portability-pragma-pack-register-maps
struct NavPvt {
    uint32_t iTOW;        // GPS Time of Week [ms]
    uint16_t year;        // Year (UTC)
    uint8_t  month;       // 1..12 (UTC)
    uint8_t  day;         // 1..31 (UTC)
    uint8_t  hour;        // 0..23 (UTC)
    uint8_t  min;         // 0..59 (UTC)
    uint8_t  sec;         // 0..60 (UTC)
    uint8_t  valid;       // see kPvtValid* bits
    uint32_t tAcc;        // time accuracy estimate (UTC) [ns]
    int32_t  nano;        // fraction of second (UTC) [-1e9..1e9 ns]
    uint8_t  fixType;     // see kPvtFix*
    uint8_t  flags;       // see kPvtFlags*
    uint8_t  reserved1;
    uint8_t  numSV;
    int32_t  lon;         // [1e-7 deg]
    int32_t  lat;         // [1e-7 deg]
    int32_t  height;      // height above ellipsoid [mm]
    int32_t  hMSL;        // height above mean sea level [mm]
    uint32_t hAcc;        // horizontal accuracy [mm]
    uint32_t vAcc;        // vertical accuracy   [mm]
    int32_t  velN;        // NED north velocity  [mm/s]
    int32_t  velE;        // NED east velocity   [mm/s]
    int32_t  velD;        // NED down velocity   [mm/s]
    int32_t  gSpeed;      // ground speed (2D)   [mm/s]
    int32_t  headMot;     // heading of motion (2D) [1e-5 deg]
    uint32_t sAcc;        // speed accuracy estimate [mm/s]
    uint32_t headAcc;     // heading accuracy estimate [1e-5 deg]
    uint16_t pDOP;        // position DOP [0.01]
    uint16_t reserved2;
    uint32_t reserved3;
    int32_t  headVeh;     // (ubx8+ only) heading of vehicle [1e-5 deg]
    uint32_t reserved4;
};
#pragma pack(pop)

inline constexpr std::size_t kNavPvtBytes = 92;
static_assert(sizeof(NavPvt) == kNavPvtBytes,
              "NavPvt must be 92 bytes packed (datasheet contract)");

// ─── ACK-ACK / ACK-NAK payload (2 bytes) ────────────────────────────
#pragma pack(push, 1)  // allow-portability: UBX wire message map; byte layout is the protocol contract, sizeof static_assert'd below — MOCK_DEBT::portability-pragma-pack-register-maps
struct AckMsg {
    uint8_t  cls_id;      // class of the message being acknowledged
    uint8_t  msg_id;      // ID of the message being acknowledged
};
#pragma pack(pop)
static_assert(sizeof(AckMsg) == 2, "AckMsg must be 2 bytes packed");

}  // namespace jihad::drivers::ubx
