// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/servo_actuator_sink.hpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-DEP-001
//
// Phase 0b (J-FLIGHT-WIRE.0b) — production IActuatorSink for fin servos.
//
// The founding deficit (BOARD_PAYLOAD_DELIVERY_PLAN.md §2.5, C2):
//   Before this TU, the only IActuatorSink implementations in the
//   codebase were `RecordingActuatorSink` (test-local in
//   embedded/runtime/tests/*.cpp) and the Phase 0a NullActuatorSink
//   placeholder. The control task fired an actuator command 250 Hz without
//   an acceptance result, so a rejected HAL write could still look delivered.
//
// `ServoActuatorSink` closes the gap. It is an `IActuatorSink`
// adapter that:
//   1. Receives `gnc::ActuatorCmd` (with `fin_deflections` as a
//      4-element Eigen vector in radians).
//   2. Translates each `fin_deflections[i]` into the corresponding
//      slot of a `hal::ServoCommand{angle_rad[4]}`.
//   3. Calls `servo.write(cmd)` on the injected `IServo&` (typically
//      the board's primary PWM/DShot driver via PwmDshotDriver, or
//      the XQPower CAN actuator driver, or a host MockServo).
//
// Lifetime: the sink stores a non-owning `IServo&`. The owner (board
// bring-up) MUST keep the servo driver alive for at least as long as
// the sink. The sink itself is held by FlightBindingsOwnership and
// outlives the scheduler.
//
// Hot-path discipline (per `actuator_sink.hpp`):
//   * `apply` is `noexcept` + allocation-free.
//   * No std::map / std::vector lookups; the channel indexing is a
//     fixed-size compile-time loop.
//   * A missing servo cannot construct this adapter, and every HAL write
//     failure is returned explicitly; callers cannot count a rejected command
//     as delivered.
//
// Axiom alignment (BOARD_PAYLOAD_DELIVERY_PLAN §1.4):
//   * Axiom 1 (single code): the same `IServo` interface is used by
//     the sim (`MockServo` in host tests) and the board (`PwmDshotDriver`
//     in flight). The sink doesn't care which.
//   * Axiom 2 (direct calls): `apply` calls `servo.write` directly
//     in-line — no queue, no async dispatch.

#pragma once

#include <cstddef>
#include <limits>

#include "hal/i_servo.hpp"
#include "jihad/gnc/types.hpp"
#include "jihad/runtime/actuator_sink.hpp"

namespace jihad::runtime {

struct ServoActuatorLimits {
  double delta_min_rad = std::numeric_limits<double>::quiet_NaN();
  double delta_max_rad = std::numeric_limits<double>::quiet_NaN();
  double rate_max_rad_s = std::numeric_limits<double>::quiet_NaN();
};

// ---------------------------------------------------------------------------
// ServoActuatorSink — IActuatorSink adapter to one IServo (4 channels).
//
// Constructor takes a non-owning IServo&. The caller (board BSP or
// firmware build wiring) is responsible for ensuring the driver is
// initialized + alive for the sink's lifetime.
// ---------------------------------------------------------------------------
class ServoActuatorSink final : public IActuatorSink {
public:
  explicit ServoActuatorSink(jihad::hal::IServo &servo,
                             ServoActuatorLimits limits = {}) noexcept
      : servo_(servo), limits_(limits) {}

  // IActuatorSink contract: translate the GNC command into a HAL
  // servo command + dispatch.
  [[nodiscard]] ActuatorApplyResult
  apply(const gnc::ActuatorCmd &cmd,
        jihad::hal::Timestamp command_timestamp_us) noexcept override;
  bool ready() const noexcept override;
  jihad::hal::ServoFeedbackKind feedback_kind() const noexcept override;
  [[nodiscard]] ActuatorHealthSnapshot poll_health() noexcept override;

  // Diagnostic accessor: how many times `apply` has been called
  // since construction. Useful for HIL/host tests to confirm the
  // sink received commands.
  std::size_t apply_count() const noexcept { return apply_count_; }

  // Diagnostic accessor: how many HAL writes were attempted. With the
  // non-null constructor contract this equals apply_count().
  std::size_t write_count() const noexcept { return write_count_; }
  std::size_t successful_write_count() const noexcept {
    return successful_write_count_;
  }
  std::size_t failed_write_count() const noexcept {
    return failed_write_count_;
  }

  // Diagnostic accessor: most recent fin_deflections[i] in radians
  // for inspection by tests / structured logger. Default 0.0 if
  // apply has never fired.
  double last_angle_rad(std::size_t channel) const noexcept {
    if (channel >= jihad::hal::ServoCommand{}.angle_rad.size()) {
      return 0.0;
    }
    return last_attempted_cmd_.angle_rad[channel];
  }

  double last_accepted_angle_rad(std::size_t channel) const noexcept {
    if (channel >= jihad::hal::ServoCommand{}.angle_rad.size()) {
      return 0.0;
    }
    return last_accepted_cmd_.angle_rad[channel];
  }

private:
  jihad::hal::IServo &servo_;
  ServoActuatorLimits limits_{};
  std::size_t apply_count_{0};
  std::size_t write_count_{0};
  std::size_t successful_write_count_{0};
  std::size_t failed_write_count_{0};
  jihad::hal::HalStatus last_write_status_{
      jihad::hal::HalStatus::NOT_INITIALIZED};
  jihad::hal::Timestamp last_command_timestamp_us_{0};
  bool has_last_command_{false};
  jihad::hal::ServoCommand last_attempted_cmd_{};
  jihad::hal::ServoCommand last_accepted_cmd_{};
};

} // namespace jihad::runtime
