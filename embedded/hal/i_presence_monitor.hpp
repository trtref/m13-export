// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// Generic, non-actuating external-device presence monitor.
// @req SR-HAL-001 SR-HW-MPILOT-L431-PRESENCE-001

#pragma once

#include "hal_types.hpp"

#include <cstdint>

namespace jihad::hal {

enum class PresenceState : std::uint8_t {
  Unknown = 0U,
  AwaitingReply = 1U,
  Present = 2U,
  Absent = 3U,
  ProtocolError = 4U,
  TransportError = 5U,
};

struct PresenceMonitorStatus {
  PresenceState state{PresenceState::Unknown};
  HalStatus transport_status{HalStatus::NOT_INITIALIZED};
  std::uint8_t device_status{0xFFU};
  std::uint32_t last_request_ms{0U};
  std::uint32_t last_reply_ms{0U};
};

class IPresenceMonitor {
public:
  virtual ~IPresenceMonitor() = default;

  virtual HalStatus init() noexcept = 0;
  virtual HalStatus request_check(std::uint32_t now_ms) noexcept = 0;
  virtual HalStatus poll(std::uint32_t now_ms) noexcept = 0;
  virtual PresenceMonitorStatus status() const noexcept = 0;
  virtual const char *name() const noexcept = 0;
};

} // namespace jihad::hal
