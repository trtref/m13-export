// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-ETH-PHY-001

#pragma once

#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

// Clause-22 MDIO transport. The Ethernet MAC owns this bus; a PHY driver
// must never treat it as an application byte stream.
class IMdio {
public:
  virtual ~IMdio() = default;
  virtual HalStatus init() noexcept = 0;
  virtual HalStatus read(std::uint8_t phy_address,
                         std::uint8_t register_address,
                         std::uint16_t *value) noexcept = 0;
  virtual HalStatus write(std::uint8_t phy_address,
                          std::uint8_t register_address,
                          std::uint16_t value) noexcept = 0;
  virtual const char *name() const noexcept = 0;
};

} // namespace jihad::hal
