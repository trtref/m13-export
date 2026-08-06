// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-ETH-PHY-001

#include "lan8742_driver.hpp"

namespace jihad::drivers::ethernet::lan8742 {
namespace {

constexpr std::uint8_t kBasicControl = 0x00U;
constexpr std::uint8_t kBasicStatus = 0x01U;
constexpr std::uint8_t kPhyId1 = 0x02U;
constexpr std::uint8_t kPhyId2 = 0x03U;
constexpr std::uint8_t kAutonegAdvertisement = 0x04U;
constexpr std::uint8_t kSpecialControlStatus = 0x1FU;

constexpr std::uint16_t kControlReset = 0x8000U;
constexpr std::uint16_t kControlAutonegEnable = 0x1000U;
constexpr std::uint16_t kControlRestartAutoneg = 0x0200U;
constexpr std::uint16_t kStatusAutonegComplete = 0x0020U;
constexpr std::uint16_t kStatusLinkUp = 0x0004U;
constexpr std::uint16_t kAdvertiseAll10And100 = 0x01E1U;
constexpr std::uint16_t kExpectedId1 = 0x0007U;
constexpr std::uint16_t kExpectedId2Masked = 0xC130U;
constexpr std::uint16_t kId2Mask = 0xFFF0U;
constexpr std::uint16_t kSpeedMask = 0x001CU;
constexpr std::uint16_t kSpeed10Half = 0x0004U;
constexpr std::uint16_t kSpeed100Half = 0x0008U;
constexpr std::uint16_t kSpeed10Full = 0x0014U;
constexpr std::uint16_t kSpeed100Full = 0x0018U;

} // namespace

Driver::Driver(hal::IMdio *mdio, const Config &config) noexcept
    : mdio_{mdio}, config_{config} {}

void Driver::delay(std::uint32_t duration_us) const noexcept {
  if (config_.delay_us != nullptr && duration_us != 0U) {
    config_.delay_us(duration_us, config_.delay_user);
  }
}

hal::HalStatus Driver::read_register(std::uint8_t address,
                                     std::uint16_t *value) noexcept {
  return mdio_ == nullptr ? hal::HalStatus::NOT_INITIALIZED
                          : mdio_->read(config_.phy_address, address, value);
}

hal::HalStatus Driver::init() noexcept {
  initialized_ = false;
  phy_id1_ = 0U;
  phy_id2_ = 0U;
  if (mdio_ == nullptr || config_.phy_address > 31U ||
      config_.reset_poll_limit == 0U) {
    return hal::HalStatus::INVALID_PARAM;
  }
  const auto mdio_status = mdio_->init();
  if (mdio_status != hal::HalStatus::OK) {
    return mdio_status;
  }
  delay(config_.power_settle_us);

  auto status = read_register(kPhyId1, &phy_id1_);
  if (status != hal::HalStatus::OK) {
    return status;
  }
  status = read_register(kPhyId2, &phy_id2_);
  if (status != hal::HalStatus::OK) {
    return status;
  }
  if (phy_id1_ != kExpectedId1 || (phy_id2_ & kId2Mask) != kExpectedId2Masked) {
    return hal::HalStatus::DEVICE_ABSENT;
  }

  status = mdio_->write(config_.phy_address, kBasicControl, kControlReset);
  if (status != hal::HalStatus::OK) {
    return status;
  }
  bool reset_complete = false;
  for (std::uint32_t iteration = 0U; iteration < config_.reset_poll_limit;
       ++iteration) {
    std::uint16_t control = 0U;
    status = read_register(kBasicControl, &control);
    if (status != hal::HalStatus::OK) {
      return status;
    }
    if ((control & kControlReset) == 0U) {
      reset_complete = true;
      break;
    }
    delay(config_.reset_poll_delay_us);
  }
  if (!reset_complete) {
    return hal::HalStatus::TIMEOUT;
  }

  status = mdio_->write(config_.phy_address, kAutonegAdvertisement,
                        kAdvertiseAll10And100);
  if (status != hal::HalStatus::OK) {
    return status;
  }
  status = mdio_->write(config_.phy_address, kBasicControl,
                        kControlAutonegEnable | kControlRestartAutoneg);
  if (status != hal::HalStatus::OK) {
    return status;
  }

  // A cable/peer is an external installation condition. Starting
  // autonegotiation is sufficient for PHY initialization; link-down is
  // reported by read_link() and never misclassified as missing onboard silicon.
  initialized_ = true;
  return hal::HalStatus::OK;
}

hal::EthernetPhyLink Driver::read_link() noexcept {
  hal::EthernetPhyLink link{};
  link.phy_id1 = phy_id1_;
  link.phy_id2 = phy_id2_;
  if (!initialized_) {
    return link;
  }

  std::uint16_t ignored_latched_status = 0U;
  std::uint16_t basic_status = 0U;
  std::uint16_t special_status = 0U;
  auto status = read_register(kBasicStatus, &ignored_latched_status);
  if (status == hal::HalStatus::OK) {
    status = read_register(kBasicStatus, &basic_status);
  }
  if (status == hal::HalStatus::OK) {
    status = read_register(kSpecialControlStatus, &special_status);
  }
  if (status != hal::HalStatus::OK) {
    link.status = status;
    return link;
  }

  link.link_up = (basic_status & kStatusLinkUp) != 0U;
  link.autonegotiation_complete = (basic_status & kStatusAutonegComplete) != 0U;
  switch (special_status & kSpeedMask) {
  case kSpeed10Half:
    link.speed = hal::EthernetPhySpeed::Mbps10;
    link.duplex = hal::EthernetPhyDuplex::Half;
    break;
  case kSpeed100Half:
    link.speed = hal::EthernetPhySpeed::Mbps100;
    link.duplex = hal::EthernetPhyDuplex::Half;
    break;
  case kSpeed10Full:
    link.speed = hal::EthernetPhySpeed::Mbps10;
    link.duplex = hal::EthernetPhyDuplex::Full;
    break;
  case kSpeed100Full:
    link.speed = hal::EthernetPhySpeed::Mbps100;
    link.duplex = hal::EthernetPhyDuplex::Full;
    break;
  default:
    break;
  }
  link.status = hal::HalStatus::OK;
  return link;
}

} // namespace jihad::drivers::ethernet::lan8742
