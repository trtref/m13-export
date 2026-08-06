// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/actuator_sink.hpp
// @req SR-RT-FLIGHT-TASKS-001
//
// `IActuatorSink` — abstract terminator for actuator commands emitted by
// the control task.  Real flight implementations dispatch to the actuator
// drivers (`embedded/drivers/actuator/xqpower_can/`, PWM/DShot, TVC
// servos, etc.); host tests inject a `RecordingActuatorSink` that keeps
// the last command for assertions.

#pragma once

#include <cstddef>
#include <cstdint>

#include "hal/hal_types.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::runtime {

enum class ActuatorFdirState : std::uint8_t {
  Healthy = 0,
  CommandWriteFailed = 1,
  NeutralWriteFailed = 2,
  FeedbackUnavailable = 3,
  FeedbackInvalid = 4,
  ChannelUnreachable = 5,
  FeedbackStale = 6,
};

struct ActuatorApplyResult {
  hal::HalStatus status{hal::HalStatus::NOT_INITIALIZED};
  bool write_attempted{false};

  bool accepted() const noexcept {
    return write_attempted && status == hal::HalStatus::OK;
  }
};

struct ActuatorHealthSnapshot {
  bool ready{false};
  hal::ServoFeedbackKind feedback_kind{hal::ServoFeedbackKind::None};
  hal::ServoFeedback feedback{};
  hal::HalStatus last_write_status{hal::HalStatus::NOT_INITIALIZED};
};

class IActuatorSink {
public:
  virtual ~IActuatorSink() = default;

  // Non-blocking — dispatches the command.  Hot-path callable: O(1),
  // allocation-free, no exceptions.  Sink implementations that need
  // to queue or transmit asynchronously must do so on their own
  // thread / DMA path; the call site here is in the control task on
  // the HARD_RT thread.
  [[nodiscard]] virtual ActuatorApplyResult
  apply(const gnc::ActuatorCmd &cmd,
        hal::Timestamp command_timestamp_us) noexcept = 0;

  // Registration uses these two methods to reject a fabricated sink around
  // a missing driver and, on the physical path, feedback that proves only
  // command echo rather than surface motion.
  virtual bool ready() const noexcept = 0;
  virtual hal::ServoFeedbackKind feedback_kind() const noexcept = 0;

  // Must be called from the same serialized execution context as apply().
  // Flight tasks satisfy that constraint by having health_step request a
  // poll that control_step services on its next bounded tick.
  [[nodiscard]] virtual ActuatorHealthSnapshot poll_health() noexcept = 0;
};

} // namespace jihad::runtime
