// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_i2c.hpp — I²C master abstraction (7-bit slave addressing).
// @req SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// Used by every JIHAD I²C-side driver vendored from PX4:
//   * ICP-201xx baro                (J-R2.3.6, 100 / 400 kHz)
//   * MS4525DO pitot                (J-R2.3.8, 100 kHz)
//   * IST8310 / BMM150 mag          (J-R2.3.7, 400 kHz)
//   * BMP388 baro (when on I²C)     (J-R2.3.5)
// The interface is deliberately minimal: every PX4 driver expresses
// its bus traffic as a pair of `register read` and `register write`
// transactions (start → addr|W → reg → restart → addr|R → data → stop
// for read, start → addr|W → reg → data → stop for write). This is the
// 95-percentile pattern; rare devices that need raw multi-byte writes
// use `transfer()` with `tx_buf[0] = reg`.
//
// Implementations:
//   * embedded/linux/linux_i2c_adapter.cpp   — wraps LinuxI2c helper
//   * embedded/stm32/stm32_i2c.cpp           — bare-metal STM32 H7 (R2.X)
//   * embedded/bench/i2c_mock.cpp            — host tests (R2.3.6+)
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

class II2c {
public:
    virtual ~II2c() = default;

    // Open the controller (e.g., "/dev/i2c-1" on Linux, "I2C2" on STM32)
    // at the requested SCL frequency in Hz (typical: 100'000 or 400'000).
    virtual HalStatus open(const char* device, uint32_t hz) = 0;
    virtual HalStatus close() = 0;

    // Set the active 7-bit slave address. Subsequent register read/write
    // calls target this slave until set_slave() is called again. Drivers
    // that talk to multiple addresses on the same bus call set_slave()
    // before each transaction.
    virtual HalStatus set_slave(uint8_t addr) = 0;

    // Register read: write `reg` then read `len` bytes into `buf` with a
    // restart between phases. `buf` must be non-null and `len > 0`.
    virtual HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) = 0;

    // Register write: write `[reg, buf[0], ..., buf[len-1]]`. `len == 0`
    // is allowed and writes only the register byte (used for "command"
    // registers). `buf` may be null when `len == 0`.
    virtual HalStatus write_register(uint8_t reg, const uint8_t* buf, std::size_t len) = 0;

    // Raw write: pure write of `len` bytes to the current slave (no implicit
    // register byte). Used by sensors with multi-byte register pointers
    // (rare) and by sensors that have no register interface at all (e.g.,
    // MS4525DO: 1-byte "command" + raw 4-byte data fetch).
    virtual HalStatus write_raw(const uint8_t* tx, std::size_t len) {
        (void)tx; (void)len;
        return HalStatus::NOT_SUPPORTED;
    }

    // Raw read: pure read of `len` bytes from the current slave with no
    // preceding write. Used by sensors that follow the "command then
    // data fetch" pattern (MS4525DO: send `Read_MR=0x00`, then later
    // issue a 4-byte read with no preceding register address).
    virtual HalStatus read_raw(uint8_t* rx, std::size_t len) {
        (void)rx; (void)len;
        return HalStatus::NOT_SUPPORTED;
    }

    virtual bool        is_open() const = 0;
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
