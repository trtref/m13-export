// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/storage/fm25v05/registers.hpp
//
// ─────────────────────────────────────────────────────────────────────
// Cypress / Infineon FM25V05 — 512 Kbit (64 KB) serial F-RAM, SPI.
// Opcode + status-register + timing constants, transcribed as silicon
// FACTS from the FM25V05 datasheet (Infineon 001-91888) and the in-house
// flight firmware that drives the same part on badr3-h753 (SPI5, CS=PG7).
//
// Reference: Infineon FM25V05 datasheet, "SPI Command Codes" (Table) +
//            "Status Register" + "Device ID". 16-bit address space
//            (0x0000..0x1FFF... wait: 64 KB → 0x0000..0xFFFF).
// Provenance: silicon facts only (no source copied) — see board.yaml.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstdint>

namespace jihad::drivers::fm25v05 {

// ─── Device geometry ────────────────────────────────────────────────
// FM25V05 = 512 Kbit = 65536 bytes, 16-bit address (2 address bytes).
inline constexpr uint32_t kCapacityBytes = 65536;
inline constexpr uint32_t kAddressBytes  = 2;        // 16-bit address frame

// ─── Bus speed limit (datasheet) ────────────────────────────────────
inline constexpr uint32_t kSpiSpeedHzMax = 40'000'000;   // 40 MHz SPI max

// ─── SPI command opcodes (datasheet "SPI Command Codes") ────────────
enum class Opcode : uint8_t {
    WREN  = 0x06,   // Set write-enable latch (WEL)
    WRDI  = 0x04,   // Reset write-enable latch (WEL)
    RDSR  = 0x05,   // Read status register
    WRSR  = 0x01,   // Write status register
    READ  = 0x03,   // Read memory
    FSTRD = 0x0B,   // Fast read memory
    WRITE = 0x02,   // Write memory
    SLEEP = 0xB9,   // Enter sleep mode
    RDID  = 0x9F,   // Read device ID (9 bytes)
};

// ─── Status register bits (datasheet "Status Register") ─────────────
inline constexpr uint8_t kStatusWEL = 0x02;   // bit 1 — Write-Enable Latch

// ─── Device ID (datasheet "Device ID", opcode 0x9F → 9 bytes) ───────
// The leading bytes are JEDEC continuation codes (0x7F); the first
// non-0x7F byte is the manufacturer ID. Cypress/Ramtron = 0xC2. The
// trailing two bytes are the product/density family — read for
// diagnostics but NOT gated on (avoid fabricating unverified silicon
// facts, Rule #36); presence is proven functionally by the WEL toggle.
inline constexpr uint32_t kDeviceIdBytes        = 9;
inline constexpr uint8_t  kJedecContinuation    = 0x7F;
inline constexpr uint8_t  kManufacturerCypress  = 0xC2;

// ─── Timing (datasheet "AC switching") ──────────────────────────────
// tREC — sleep → standby recovery, 450 us max. Round up to 1 ms.
inline constexpr uint32_t kSleepRecoveryUs = 1'000;

}  // namespace jihad::drivers::fm25v05
