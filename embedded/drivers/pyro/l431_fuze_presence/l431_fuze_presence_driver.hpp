// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// Safe, non-actuating L431 presence check over the mPilot FDCAN2 fabric.
// @req SR-HW-MPILOT-L431-PRESENCE-001 SR-HAL-001

#pragma once

#include "hal/i_can_bus.hpp"
#include "hal/i_presence_monitor.hpp"

#include <cstdint>

namespace jihad::drivers::l431_fuze_presence {

inline constexpr std::uint32_t kBitrateBps = 250'000U;
inline constexpr std::uint32_t kRequestCanId = 0x100U;
inline constexpr std::uint32_t kResponseCanId = 0x101U;
inline constexpr std::uint8_t kConnectQuery = 0x07U;
inline constexpr std::uint8_t kPresentLatch = 0x03U;
inline constexpr std::uint32_t kReplyTimeoutMs = 200U;

struct Counters {
  std::uint32_t checks_requested{0U};
  std::uint32_t present_replies{0U};
  std::uint32_t timeouts{0U};
  std::uint32_t protocol_errors{0U};
  std::uint32_t transport_errors{0U};
  std::uint32_t ignored_frames{0U};
};

class L431FuzePresenceDriver final : public jihad::hal::IPresenceMonitor {
public:
  explicit L431FuzePresenceDriver(jihad::hal::ICanBus *bus) noexcept;

  jihad::hal::HalStatus init() noexcept override;
  jihad::hal::HalStatus request_check(std::uint32_t now_ms) noexcept override;
  jihad::hal::HalStatus poll(std::uint32_t now_ms) noexcept override;
  jihad::hal::PresenceMonitorStatus status() const noexcept override {
    return status_;
  }
  const char *name() const noexcept override { return "l431-fuze-presence"; }

  const Counters &counters() const noexcept { return counters_; }

private:
  void mark_transport_error_(jihad::hal::HalStatus status) noexcept;

  jihad::hal::ICanBus *bus_{nullptr};
  jihad::hal::PresenceMonitorStatus status_{};
  Counters counters_{};
  bool initialized_{false};
};

} // namespace jihad::drivers::l431_fuze_presence
