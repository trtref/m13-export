// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/storage/record_store.hpp
// @req SR-DRV-FRAM-001
//
// ─────────────────────────────────────────────────────────────────────
// Device-agnostic CRC-checked key/value record store over any IStorage.
//
// Written once for the whole `storage` driver family (Rule #23): FRAM,
// EEPROM, battery-backed SRAM, or flash all compose the same layer by
// passing their `jihad::hal::IStorage`. The on-wire layout is preserved
// byte-for-byte from the in-house badr3-h753 flight firmware so a JIHAD
// build can read config records written by the native firmware and vice
// versa:
//
//   record = [ magic:2 ][ id:2 ][ length:2 ][ crc16:2 ][ payload:length ]
//            └────────────── 8-byte header (big-endian) ──────────────┘
//
//   magic  = 0x5AA5         marks a live record; first slot whose magic
//                           differs is the end-of-store sentinel.
//   crc16  = CRC-16/CCITT-FALSE (init 0xFFFF, poly 0x1021, MSB-first)
//            over the payload only — same polynomial the firmware uses.
//
// Differences from the native firmware (all rule-driven, not cosmetic):
//   * Every transport call is checked; failures propagate as HalStatus
//     (Rule #13 fail-loud) instead of being ignored.
//   * Both scan loops carry an explicit upper bound (record count AND
//     region end) so the walk provably terminates (Rule #26 / Holzmann
//     loop-bound) even if the backing memory is garbage.
//   * `read()` reports CRC validity via an out-param rather than folding
//     "not found" and "corrupt" into one boolean.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstddef>
#include <cstdint>

#include "../../hal/hal_types.hpp"
#include "../../hal/i_storage.hpp"

namespace jihad::drivers::storage {

// On-wire record header (big-endian, byte-packed — serialised explicitly,
// never via struct layout, so it is identical on every compiler/ABI;
// Rule #21 portability).
inline constexpr uint16_t kRecordMagic   = 0x5AA5;
inline constexpr uint32_t kHeaderSize    = 8;       // magic(2)+id(2)+len(2)+crc(2)
inline constexpr uint16_t kMaxPayloadLen = 0x7FFF;  // sane single-record cap

// CRC-16/CCITT-FALSE over `length` bytes. Matches the native firmware
// (init 0xFFFF, polynomial 0x1021, MSB-first, no reflection/xor-out).
inline uint16_t crc16_ccitt(const uint8_t* data, uint32_t length) noexcept {
    uint16_t crc = 0xFFFF;
    for (uint32_t i = 0; i < length; ++i) {
        crc = static_cast<uint16_t>(crc ^ (static_cast<uint16_t>(data[i]) << 8));
        for (uint8_t bit = 0; bit < 8; ++bit) {
            if ((crc & 0x8000u) != 0) {
                crc = static_cast<uint16_t>((crc << 1) ^ 0x1021u);
            } else {
                crc = static_cast<uint16_t>(crc << 1);
            }
        }
    }
    return crc;
}

// ─────────────────────────────────────────────────────────────────────
// RecordStore — bounded linear key/value store over a byte region of an
// IStorage. Records are append-only with in-place overwrite when the id
// already exists AND the payload length is unchanged (resizing an
// existing id requires compaction — out of scope, rejected loudly).
//
// `read()` / `find_address()` return DEVICE_ABSENT when the id is not
// present (the *record* is absent — the device itself is fine).
// ─────────────────────────────────────────────────────────────────────
class RecordStore {
public:
    RecordStore(jihad::hal::IStorage& store,
                uint32_t region_begin,
                uint32_t region_end,
                uint16_t max_records) noexcept
        : store_(store),
          region_begin_(region_begin),
          region_end_(region_end),
          max_records_(max_records) {}

    // Persist `length` bytes under `id`. Overwrites in place if `id`
    // already exists with the same length; allocates a fresh slot
    // otherwise. Returns:
    //   OK            — written + verified header
    //   INVALID_PARAM — null data, length 0/oversized, or length differs
    //                   from an existing record of the same id
    //   OVERFLOW_ERR  — region full
    //   BUS_ERROR     — transport fault (propagated from IStorage)
    jihad::hal::HalStatus write(uint16_t id, const uint8_t* data, uint16_t length) noexcept {
        using jihad::hal::HalStatus;
        if (data == nullptr || length == 0 || length > kMaxPayloadLen) {
            return HalStatus::INVALID_PARAM;
        }

        uint32_t target = 0;
        const HalStatus found = find_address(id, &target);
        if (found == HalStatus::OK) {
            uint16_t existing_len = 0;
            const HalStatus rc = stored_length(target, &existing_len);
            if (rc != HalStatus::OK) return rc;
            if (existing_len != length) {
                return HalStatus::INVALID_PARAM;   // resize needs compaction
            }
        } else if (found == HalStatus::DEVICE_ABSENT) {
            const HalStatus rc = next_free_address(&target);
            if (rc != HalStatus::OK) return rc;    // OVERFLOW_ERR / BUS_ERROR
        } else {
            return found;                          // BUS_ERROR
        }

        // Bounds: header + payload must fit inside the region.
        if (target < region_begin_ ||
            target + kHeaderSize + length > region_end_) {
            return HalStatus::OVERFLOW_ERR;
        }

        const uint16_t crc = crc16_ccitt(data, length);
        uint8_t header[kHeaderSize];
        pack_be16(header + 0, kRecordMagic);
        pack_be16(header + 2, id);
        pack_be16(header + 4, length);
        pack_be16(header + 6, crc);

        HalStatus rc = store_.write(target, header, kHeaderSize);
        if (rc != HalStatus::OK) return rc;
        rc = store_.write(target + kHeaderSize, data, length);
        return rc;
    }

    // Load the payload for `id` into `dst` (must hold `length` bytes).
    // Sets *crc_ok to whether the stored CRC matches the payload.
    // Returns OK on a found record of matching length, DEVICE_ABSENT if
    // the id is not present, INVALID_PARAM on null/length mismatch.
    jihad::hal::HalStatus read(uint16_t id, uint8_t* dst, uint16_t length,
                               bool* crc_ok) noexcept {
        using jihad::hal::HalStatus;
        if (dst == nullptr || crc_ok == nullptr || length == 0) {
            return HalStatus::INVALID_PARAM;
        }
        *crc_ok = false;

        uint32_t addr = 0;
        const HalStatus found = find_address(id, &addr);
        if (found != HalStatus::OK) return found;   // DEVICE_ABSENT / BUS_ERROR

        uint8_t header[kHeaderSize];
        HalStatus rc = store_.read(addr, header, kHeaderSize);
        if (rc != HalStatus::OK) return rc;

        const uint16_t stored_len = unpack_be16(header + 4);
        if (stored_len != length) return HalStatus::INVALID_PARAM;
        const uint16_t stored_crc = unpack_be16(header + 6);

        rc = store_.read(addr + kHeaderSize, dst, length);
        if (rc != HalStatus::OK) return rc;

        *crc_ok = (crc16_ccitt(dst, length) == stored_crc);
        return HalStatus::OK;
    }

    // Locate the start address of the record carrying `id`.
    //   OK            — *out_addr set
    //   DEVICE_ABSENT — id not present
    //   BUS_ERROR     — transport fault
    jihad::hal::HalStatus find_address(uint16_t id, uint32_t* out_addr) noexcept {
        using jihad::hal::HalStatus;
        if (out_addr == nullptr) return HalStatus::INVALID_PARAM;

        uint32_t addr = region_begin_;
        for (uint16_t scanned = 0; scanned < max_records_; ++scanned) {
            if (addr + kHeaderSize > region_end_) break;

            uint8_t header[kHeaderSize];
            const HalStatus rc = store_.read(addr, header, kHeaderSize);
            if (rc != HalStatus::OK) return rc;

            if (unpack_be16(header + 0) != kRecordMagic) {
                return HalStatus::DEVICE_ABSENT;    // hit unused memory
            }
            const uint16_t rec_id  = unpack_be16(header + 2);
            const uint16_t rec_len = unpack_be16(header + 4);
            if (rec_id == id) {
                *out_addr = addr;
                return HalStatus::OK;
            }
            addr += kHeaderSize + rec_len;
        }
        return HalStatus::DEVICE_ABSENT;
    }

    // First address past the last live record (allocation cursor).
    //   OK           — *out_addr set
    //   OVERFLOW_ERR — region full (no sentinel found within bounds)
    //   BUS_ERROR    — transport fault
    jihad::hal::HalStatus next_free_address(uint32_t* out_addr) noexcept {
        using jihad::hal::HalStatus;
        if (out_addr == nullptr) return HalStatus::INVALID_PARAM;

        uint32_t addr = region_begin_;
        for (uint16_t scanned = 0; scanned < max_records_; ++scanned) {
            if (addr + kHeaderSize > region_end_) break;

            uint8_t header[kHeaderSize];
            const HalStatus rc = store_.read(addr, header, kHeaderSize);
            if (rc != HalStatus::OK) return rc;

            if (unpack_be16(header + 0) != kRecordMagic) {
                *out_addr = addr;                   // free slot
                return HalStatus::OK;
            }
            addr += kHeaderSize + unpack_be16(header + 4);
        }
        return HalStatus::OVERFLOW_ERR;
    }

private:
    jihad::hal::HalStatus stored_length(uint32_t address, uint16_t* out_len) noexcept {
        using jihad::hal::HalStatus;
        uint8_t header[kHeaderSize];
        const HalStatus rc = store_.read(address, header, kHeaderSize);
        if (rc != HalStatus::OK) return rc;
        if (unpack_be16(header + 0) != kRecordMagic) return HalStatus::CRC_ERROR;
        *out_len = unpack_be16(header + 4);
        return HalStatus::OK;
    }

    static void pack_be16(uint8_t* dst, uint16_t value) noexcept {
        dst[0] = static_cast<uint8_t>((value >> 8) & 0xFF);
        dst[1] = static_cast<uint8_t>(value & 0xFF);
    }
    static uint16_t unpack_be16(const uint8_t* src) noexcept {
        return static_cast<uint16_t>((static_cast<uint16_t>(src[0]) << 8) |
                                     static_cast<uint16_t>(src[1]));
    }

    jihad::hal::IStorage& store_;
    uint32_t              region_begin_;
    uint32_t              region_end_;
    uint16_t              max_records_;
};

}  // namespace jihad::drivers::storage
