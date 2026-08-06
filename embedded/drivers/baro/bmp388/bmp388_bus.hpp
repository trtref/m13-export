// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/baro/bmp388/bmp388_bus.hpp
// @req SR-DRV-004, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.5 — Dual-bus pattern: `IBmp388Bus` abstracts the transport
// (I²C OR SPI) so the rest of the driver is bus-agnostic.
//
// PX4 reflects the same split via `IBMP388` + `BMP388_I2C` /
// `BMP388_SPI`. JIHAD's version composes with the HAL surface
// (`hal::II2c`, `hal::ISpi`) instead of inheriting from PX4's
// `device::I2C` / `device::SPI` bases.
//
// Concrete implementations live in `bmp388_buses.cpp`. The BSP picks
// one at HalFactory time based on the board manifest.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "registers.hpp"
#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_i2c.hpp"
#include "../../../hal/i_spi.hpp"

#include <cstdint>
#include <cstddef>

namespace jihad::drivers::bmp388 {

enum class BusType : uint8_t {
    I2c = 0,
    Spi = 1,
};

inline const char* bus_type_name(BusType t) noexcept {
    switch (t) {
        case BusType::I2c: return "i2c";
        case BusType::Spi: return "spi";
    }
    return "?";
}

// ─── Abstract bus surface ───────────────────────────────────────────
class IBmp388Bus {
public:
    virtual ~IBmp388Bus() = default;

    virtual jihad::hal::HalStatus read_register(uint8_t reg,
                                                uint8_t* buf,
                                                std::size_t len) noexcept = 0;
    virtual jihad::hal::HalStatus write_register(uint8_t reg,
                                                 uint8_t value) noexcept = 0;

    virtual BusType type() const noexcept = 0;
    virtual const char* name() const noexcept = 0;
};

// ─── I²C concrete bus ───────────────────────────────────────────────
class Bmp388I2cBus final : public IBmp388Bus {
public:
    Bmp388I2cBus(jihad::hal::II2c* i2c, uint8_t slave_addr = kI2cAddressLow) noexcept;

    jihad::hal::HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) noexcept override;
    jihad::hal::HalStatus write_register(uint8_t reg, uint8_t value) noexcept override;

    BusType     type() const noexcept override { return BusType::I2c; }
    const char* name() const noexcept override { return "bmp388-i2c"; }

    uint8_t slave_address() const noexcept { return slave_addr_; }

private:
    jihad::hal::II2c* i2c_        {nullptr};
    uint8_t           slave_addr_ {kI2cAddressLow};
};

// ─── SPI concrete bus ───────────────────────────────────────────────
//
// Datasheet §5.4.1: every BMP388 SPI read returns a 1-byte dummy
// before the actual register data. The PX4 reference SPI interface
// (`bmp388_spi.cpp`) is documented as "NOTE: untested!" and does NOT
// skip the dummy byte. JIHAD's implementation handles the dummy
// correctly per the Bosch BMP3 SensorAPI reference; HIL validation
// on a Pixhawk 6X bench with the SPI-routed BMP388 is deferred to
// J-R2.3.11.
class Bmp388SpiBus final : public IBmp388Bus {
public:
    explicit Bmp388SpiBus(jihad::hal::ISpi* spi) noexcept;

    jihad::hal::HalStatus read_register(uint8_t reg, uint8_t* buf, std::size_t len) noexcept override;
    jihad::hal::HalStatus write_register(uint8_t reg, uint8_t value) noexcept override;

    BusType     type() const noexcept override { return BusType::Spi; }
    const char* name() const noexcept override { return "bmp388-spi"; }

private:
    jihad::hal::ISpi* spi_ {nullptr};
};

}  // namespace jihad::drivers::bmp388
