// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MPILOT-L431-PRESENCE-001 SR-HAL-001

#include "l431_fuze_presence_driver.hpp"

namespace jihad::drivers::l431_fuze_presence {

using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::PresenceState;

L431FuzePresenceDriver::L431FuzePresenceDriver(
    jihad::hal::ICanBus *bus) noexcept
    : bus_{bus} {}

void L431FuzePresenceDriver::mark_transport_error_(HalStatus status) noexcept {
  status_.state = PresenceState::TransportError;
  status_.transport_status = status;
  counters_.transport_errors += 1U;
}

HalStatus L431FuzePresenceDriver::init() noexcept {
  initialized_ = false;
  status_ = jihad::hal::PresenceMonitorStatus{};
  counters_ = Counters{};
  if (bus_ == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }

  auto result = bus_->init(kBitrateBps);
  if (result != HalStatus::OK) {
    mark_transport_error_(result);
    return result;
  }
  result = bus_->set_filter(kResponseCanId, 0x7FFU, false);
  if (result != HalStatus::OK) {
    mark_transport_error_(result);
    return result;
  }

  initialized_ = true;
  status_.state = PresenceState::Unknown;
  status_.transport_status = HalStatus::OK;
  return HalStatus::OK;
}

HalStatus
L431FuzePresenceDriver::request_check(std::uint32_t now_ms) noexcept {
  if (!initialized_ || bus_ == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }

  CanFrame request{};
  request.id = kRequestCanId;
  request.dlc = 1U;
  request.data[0] = kConnectQuery;
  const auto result = bus_->send_frame(request);
  if (result != HalStatus::OK) {
    mark_transport_error_(result);
    return result;
  }

  counters_.checks_requested += 1U;
  status_.state = PresenceState::AwaitingReply;
  status_.transport_status = HalStatus::OK;
  status_.device_status = 0xFFU;
  status_.last_request_ms = now_ms;
  return HalStatus::OK;
}

HalStatus L431FuzePresenceDriver::poll(std::uint32_t now_ms) noexcept {
  if (!initialized_ || bus_ == nullptr) {
    return HalStatus::NOT_INITIALIZED;
  }

  CanFrame reply{};
  const auto result = bus_->recv_frame(&reply);
  if (result == HalStatus::TIMEOUT) {
    if (status_.state == PresenceState::AwaitingReply &&
        static_cast<std::uint32_t>(now_ms - status_.last_request_ms) >=
            kReplyTimeoutMs) {
      status_.state = PresenceState::Absent;
      status_.transport_status = HalStatus::TIMEOUT;
      counters_.timeouts += 1U;
    }
    return HalStatus::TIMEOUT;
  }
  if (result != HalStatus::OK) {
    mark_transport_error_(result);
    return result;
  }

  if (reply.extended || reply.remote || reply.id != kResponseCanId) {
    counters_.ignored_frames += 1U;
    return HalStatus::OK;
  }
  // A matching frame is evidence only when it answers this driver's current
  // bounded request. A stale FIFO frame from before boot/re-init must never
  // promote the device to Present.
  if (status_.state != PresenceState::AwaitingReply) {
    counters_.ignored_frames += 1U;
    return HalStatus::OK;
  }
  if (reply.dlc < 1U) {
    status_.state = PresenceState::ProtocolError;
    status_.transport_status = HalStatus::BUS_ERROR;
    counters_.protocol_errors += 1U;
    return HalStatus::BUS_ERROR;
  }

  status_.device_status = reply.data[0];
  status_.last_reply_ms = now_ms;
  status_.transport_status = HalStatus::OK;
  if (reply.data[0] == kPresentLatch) {
    status_.state = PresenceState::Present;
    counters_.present_replies += 1U;
    return HalStatus::OK;
  }

  status_.state = PresenceState::ProtocolError;
  counters_.protocol_errors += 1U;
  return HalStatus::BUS_ERROR;
}

} // namespace jihad::drivers::l431_fuze_presence
