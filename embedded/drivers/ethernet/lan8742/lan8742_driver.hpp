// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-ETH-PHY-001

#pragma once

#include <cstdint>

#include "hal/i_ethernet_phy.hpp"
#include "hal/i_mdio.hpp"

namespace jihad::drivers::ethernet::lan8742 {

using DelayUs = void (*)(std::uint32_t duration_us, void *user);

struct Config {
  std::uint8_t phy_address{0U};
  std::uint32_t power_settle_us{10'000U};
  std::uint32_t reset_poll_limit{1'000U};
  std::uint32_t reset_poll_delay_us{1'000U};
  DelayUs delay_us{nullptr};
  void *delay_user{nullptr};
};

class Driver final : public hal::IEthernetPhy {
public:
  explicit Driver(hal::IMdio *mdio, const Config &config = {}) noexcept;

  hal::HalStatus init() noexcept override;
  hal::EthernetPhyLink read_link() noexcept override;
  const char *name() const noexcept override { return "LAN8742"; }

private:
  void delay(std::uint32_t duration_us) const noexcept;
  hal::HalStatus read_register(std::uint8_t address,
                               std::uint16_t *value) noexcept;

  hal::IMdio *mdio_{nullptr};
  Config config_{};
  bool initialized_{false};
  std::uint16_t phy_id1_{0U};
  std::uint16_t phy_id2_{0U};
};

} // namespace jihad::drivers::ethernet::lan8742
