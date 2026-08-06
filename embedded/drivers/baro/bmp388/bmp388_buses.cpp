// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/bmp388/bmp388_buses.cpp
// @req SR-DRV-004
//
// Concrete bus implementations for the BMP388 dual-bus driver.

#include "bmp388_bus.hpp"

#include <cstring>

namespace jihad::drivers::bmp388 {

using jihad::hal::HalStatus;

// ─── Shared SPI bit constants ───────────────────────────────────────
namespace {
inline constexpr uint8_t kSpiDirReadMask = 0x80;
}  // namespace

// ─── I²C bus implementation ─────────────────────────────────────────
Bmp388I2cBus::Bmp388I2cBus(jihad::hal::II2c* i2c, uint8_t slave_addr) noexcept
    : i2c_(i2c), slave_addr_(slave_addr) {}

HalStatus Bmp388I2cBus::read_register(uint8_t reg, uint8_t* buf, std::size_t len) noexcept {
    if (i2c_ == nullptr || buf == nullptr || len == 0) {
        return HalStatus::INVALID_PARAM;
    }
    auto rc = i2c_->set_slave(slave_addr_);
    if (rc != HalStatus::OK) return rc;
    return i2c_->read_register(reg, buf, len);
}

HalStatus Bmp388I2cBus::write_register(uint8_t reg, uint8_t value) noexcept {
    if (i2c_ == nullptr) return HalStatus::INVALID_PARAM;
    auto rc = i2c_->set_slave(slave_addr_);
    if (rc != HalStatus::OK) return rc;
    return i2c_->write_register(reg, &value, 1);
}

// ─── SPI bus implementation ─────────────────────────────────────────
//
// Wire protocol (datasheet §5.4.1):
//   READ  : tx[0] = reg | 0x80, tx[1..n] = 0
//           rx[0] = junk, rx[1] = DUMMY BYTE, rx[2..n] = data
//   WRITE : tx[0] = reg & 0x7F, tx[1] = value
//           no rx required
Bmp388SpiBus::Bmp388SpiBus(jihad::hal::ISpi* spi) noexcept
    : spi_(spi) {}

HalStatus Bmp388SpiBus::read_register(uint8_t reg, uint8_t* buf, std::size_t len) noexcept {
    if (spi_ == nullptr || buf == nullptr || len == 0) {
        return HalStatus::INVALID_PARAM;
    }
    // total = 1 (cmd) + 1 (dummy) + len (data)
    constexpr std::size_t kMaxTotal = 32;
    const std::size_t total = 1 + 1 + len;
    if (total > kMaxTotal) return HalStatus::INVALID_PARAM;

    uint8_t tx[kMaxTotal] = {};
    uint8_t rx[kMaxTotal] = {};
    tx[0] = static_cast<uint8_t>(reg | kSpiDirReadMask);

    auto rc = spi_->assert_cs();
    if (rc == HalStatus::OK) {
        rc = spi_->transfer(tx, rx, total);
    }
    auto rc2 = spi_->release_cs();
    if (rc != HalStatus::OK) return rc;
    if (rc2 != HalStatus::OK) return rc2;
    // rx[0] = cmd echo (junk), rx[1] = dummy byte, rx[2..] = data
    std::memcpy(buf, rx + 2, len);
    return HalStatus::OK;
}

HalStatus Bmp388SpiBus::write_register(uint8_t reg, uint8_t value) noexcept {
    if (spi_ == nullptr) return HalStatus::INVALID_PARAM;
    uint8_t tx[2] {
        static_cast<uint8_t>(reg & 0x7F),
        value,
    };
    auto rc = spi_->assert_cs();
    if (rc == HalStatus::OK) {
        rc = spi_->transfer(tx, nullptr, sizeof(tx));
    }
    auto rc2 = spi_->release_cs();
    if (rc != HalStatus::OK) return rc;
    return rc2;
}

}  // namespace jihad::drivers::bmp388
