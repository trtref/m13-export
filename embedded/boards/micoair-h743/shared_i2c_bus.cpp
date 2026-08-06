// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001

#include "shared_i2c_bus.hpp"

namespace jihad::boards::micoair_h743 {

using jihad::hal::HalStatus;

SharedI2cBus::SharedI2cBus(jihad::hal::II2c *transport) noexcept
    : transport_{transport} {}

HalStatus SharedI2cBus::acquire() noexcept {
  std::uint32_t attempt = 0U;
  while (owned_.test_and_set(std::memory_order_acquire)) {
    ++attempt;
    if (attempt >= kAcquireAttempts)
      return HalStatus::TIMEOUT;
  }
  return HalStatus::OK;
}

void SharedI2cBus::release() noexcept {
  owned_.clear(std::memory_order_release);
}

HalStatus SharedI2cBus::prepare(SharedI2cEndpoint &endpoint) noexcept {
  if (transport_ == nullptr || !endpoint.configured_ ||
      endpoint.device_ == nullptr || endpoint.hz_ == 0U ||
      endpoint.address_ == 0U) {
    return HalStatus::NOT_INITIALIZED;
  }
  auto status = transport_->open(endpoint.device_, endpoint.hz_);
  if (status == HalStatus::OK) {
    status = transport_->set_slave(endpoint.address_);
  }
  return status;
}

HalStatus SharedI2cBus::open(SharedI2cEndpoint &endpoint, const char *device,
                             std::uint32_t hz) noexcept {
  if (transport_ == nullptr || device == nullptr || hz == 0U) {
    return HalStatus::INVALID_PARAM;
  }
  const auto acquired = acquire();
  if (acquired != HalStatus::OK)
    return acquired;
  const auto status = transport_->open(device, hz);
  if (status == HalStatus::OK) {
    endpoint.device_ = device;
    endpoint.hz_ = hz;
    endpoint.configured_ = true;
  }
  release();
  return status;
}

HalStatus SharedI2cBus::read_register(SharedI2cEndpoint &endpoint,
                                      std::uint8_t reg, std::uint8_t *data,
                                      std::size_t size) noexcept {
  const auto acquired = acquire();
  if (acquired != HalStatus::OK)
    return acquired;
  auto status = prepare(endpoint);
  if (status == HalStatus::OK) {
    status = transport_->read_register(reg, data, size);
  }
  release();
  return status;
}

HalStatus SharedI2cBus::write_register(SharedI2cEndpoint &endpoint,
                                       std::uint8_t reg,
                                       const std::uint8_t *data,
                                       std::size_t size) noexcept {
  const auto acquired = acquire();
  if (acquired != HalStatus::OK)
    return acquired;
  auto status = prepare(endpoint);
  if (status == HalStatus::OK) {
    status = transport_->write_register(reg, data, size);
  }
  release();
  return status;
}

HalStatus SharedI2cBus::write_raw(SharedI2cEndpoint &endpoint,
                                  const std::uint8_t *data,
                                  std::size_t size) noexcept {
  const auto acquired = acquire();
  if (acquired != HalStatus::OK)
    return acquired;
  auto status = prepare(endpoint);
  if (status == HalStatus::OK)
    status = transport_->write_raw(data, size);
  release();
  return status;
}

HalStatus SharedI2cBus::read_raw(SharedI2cEndpoint &endpoint,
                                 std::uint8_t *data,
                                 std::size_t size) noexcept {
  const auto acquired = acquire();
  if (acquired != HalStatus::OK)
    return acquired;
  auto status = prepare(endpoint);
  if (status == HalStatus::OK)
    status = transport_->read_raw(data, size);
  release();
  return status;
}

SharedI2cEndpoint::SharedI2cEndpoint(SharedI2cBus *bus,
                                     const char *endpoint_name) noexcept
    : bus_{bus}, endpoint_name_{endpoint_name} {}

HalStatus SharedI2cEndpoint::open(const char *device, std::uint32_t hz) {
  return bus_ == nullptr ? HalStatus::NOT_INITIALIZED
                         : bus_->open(*this, device, hz);
}

HalStatus SharedI2cEndpoint::close() {
  configured_ = false;
  address_ = 0U;
  return HalStatus::OK;
}

HalStatus SharedI2cEndpoint::set_slave(std::uint8_t address) {
  if (!configured_)
    return HalStatus::NOT_INITIALIZED;
  if (address == 0U || address > 0x7FU)
    return HalStatus::INVALID_PARAM;
  address_ = address;
  return HalStatus::OK;
}

HalStatus SharedI2cEndpoint::read_register(std::uint8_t reg, std::uint8_t *data,
                                           std::size_t size) {
  return bus_ == nullptr ? HalStatus::NOT_INITIALIZED
                         : bus_->read_register(*this, reg, data, size);
}

HalStatus SharedI2cEndpoint::write_register(std::uint8_t reg,
                                            const std::uint8_t *data,
                                            std::size_t size) {
  return bus_ == nullptr ? HalStatus::NOT_INITIALIZED
                         : bus_->write_register(*this, reg, data, size);
}

HalStatus SharedI2cEndpoint::write_raw(const std::uint8_t *data,
                                       std::size_t size) {
  return bus_ == nullptr ? HalStatus::NOT_INITIALIZED
                         : bus_->write_raw(*this, data, size);
}

HalStatus SharedI2cEndpoint::read_raw(std::uint8_t *data, std::size_t size) {
  return bus_ == nullptr ? HalStatus::NOT_INITIALIZED
                         : bus_->read_raw(*this, data, size);
}

} // namespace jihad::boards::micoair_h743
