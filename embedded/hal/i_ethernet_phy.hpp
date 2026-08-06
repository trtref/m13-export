// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-ETH-PHY-001

#pragma once

#include <cstdint>

#include "hal_types.hpp"

namespace jihad::hal {

enum class EthernetPhySpeed : std::uint8_t {
  Unknown = 0U,
  Mbps10 = 10U,
  Mbps100 = 100U,
};

enum class EthernetPhyDuplex : std::uint8_t {
  Unknown = 0U,
  Half = 1U,
  Full = 2U,
};

struct EthernetPhyLink {
  bool link_up{false};
  bool autonegotiation_complete{false};
  EthernetPhySpeed speed{EthernetPhySpeed::Unknown};
  EthernetPhyDuplex duplex{EthernetPhyDuplex::Unknown};
  std::uint16_t phy_id1{0U};
  std::uint16_t phy_id2{0U};
  HalStatus status{HalStatus::NOT_INITIALIZED};
};

class IEthernetPhy {
public:
  virtual ~IEthernetPhy() = default;
  virtual HalStatus init() noexcept = 0;
  virtual EthernetPhyLink read_link() noexcept = 0;
  virtual const char *name() const noexcept = 0;
};

} // namespace jihad::hal
