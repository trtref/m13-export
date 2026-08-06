// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001
#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>

#include "hal/i_i2c.hpp"

namespace jihad::boards::micoair_h743 {

class SharedI2cEndpoint;

// Serializes one STM32 I2C controller and reapplies the endpoint's timing and
// slave address inside every transfer. This prevents one device from inheriting
// the address most recently selected by another device on the same bus.
class SharedI2cBus final {
public:
  explicit SharedI2cBus(jihad::hal::II2c *transport) noexcept;

  jihad::hal::HalStatus open(SharedI2cEndpoint &endpoint, const char *device,
                             std::uint32_t hz) noexcept;
  jihad::hal::HalStatus read_register(SharedI2cEndpoint &endpoint,
                                      std::uint8_t reg, std::uint8_t *data,
                                      std::size_t size) noexcept;
  jihad::hal::HalStatus write_register(SharedI2cEndpoint &endpoint,
                                       std::uint8_t reg,
                                       const std::uint8_t *data,
                                       std::size_t size) noexcept;
  jihad::hal::HalStatus write_raw(SharedI2cEndpoint &endpoint,
                                  const std::uint8_t *data,
                                  std::size_t size) noexcept;
  jihad::hal::HalStatus read_raw(SharedI2cEndpoint &endpoint,
                                 std::uint8_t *data, std::size_t size) noexcept;

private:
  static constexpr std::uint32_t kAcquireAttempts = 1024U;

  jihad::hal::HalStatus acquire() noexcept;
  jihad::hal::HalStatus prepare(SharedI2cEndpoint &endpoint) noexcept;
  void release() noexcept;

  jihad::hal::II2c *transport_{nullptr};
  std::atomic_flag owned_ = ATOMIC_FLAG_INIT;
};

class SharedI2cEndpoint final : public jihad::hal::II2c {
public:
  SharedI2cEndpoint(SharedI2cBus *bus, const char *endpoint_name) noexcept;

  jihad::hal::HalStatus open(const char *device, std::uint32_t hz) override;
  jihad::hal::HalStatus close() override;
  jihad::hal::HalStatus set_slave(std::uint8_t address) override;
  jihad::hal::HalStatus read_register(std::uint8_t reg, std::uint8_t *data,
                                      std::size_t size) override;
  jihad::hal::HalStatus write_register(std::uint8_t reg,
                                       const std::uint8_t *data,
                                       std::size_t size) override;
  jihad::hal::HalStatus write_raw(const std::uint8_t *data,
                                  std::size_t size) override;
  jihad::hal::HalStatus read_raw(std::uint8_t *data, std::size_t size) override;
  bool is_open() const override { return configured_; }
  const char *name() const override { return endpoint_name_; }

private:
  friend class SharedI2cBus;

  SharedI2cBus *bus_{nullptr};
  const char *endpoint_name_{nullptr};
  const char *device_{nullptr};
  std::uint32_t hz_{0U};
  std::uint8_t address_{0U};
  bool configured_{false};
};

} // namespace jihad::boards::micoair_h743
