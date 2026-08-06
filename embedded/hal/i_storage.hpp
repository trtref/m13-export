// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_storage.hpp — Non-volatile byte-addressable storage interface.
// @req SR-HAL-001
//
// First member of the `storage` driver family (FRAM / EEPROM / flash / SD).
// Models a flat, byte-addressable non-volatile memory: the caller addresses
// an absolute byte offset and reads/writes a contiguous span. Higher-level
// record semantics (CRC-checked key/value config blobs) are layered on top
// by `embedded/drivers/storage/record_store.hpp`, which is device-agnostic
// and composes any `IStorage` (Rule #23 — write the key/value layer once).
//
// Contract:
//   * `init()`   — probe the device (presence + bus) and ready it for I/O.
//   * `read()`   — copy `length` bytes from `address` into `dst`.
//   * `write()`  — persist `length` bytes from `src` at `address`.
//   * Out-of-range `address + length` (> capacity) is rejected with
//     INVALID_PARAM, never silently truncated (Rule #13 fail-loud).
//   * All methods return HalStatus; the caller checks it (no silent failure).

#pragma once

#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class IStorage {
public:
    virtual ~IStorage() = default;

    // Probe + ready the device. DEVICE_ABSENT if the presence check fails.
    virtual HalStatus init() = 0;

    // Raw byte access. `dst`/`src` must hold at least `length` bytes.
    // Returns INVALID_PARAM on null buffer or out-of-range span,
    // BUS_ERROR on a transport fault, OK otherwise.
    virtual HalStatus read(uint32_t address, uint8_t* dst, uint32_t length) = 0;
    virtual HalStatus write(uint32_t address, const uint8_t* src, uint32_t length) = 0;

    // Total addressable capacity in bytes (e.g. 65536 for FM25V05 / 512 Kbit).
    virtual uint32_t capacity_bytes() const = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
