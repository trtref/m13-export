// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/servo_actuator_sink.cpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-DEP-001
//
// Phase 0b (J-FLIGHT-WIRE.0b) — production IActuatorSink for fin servos.
//
// Closes `MOCK_DEBT::actuator-sink-production-missing` (Cat 0).
//
// See servo_actuator_sink.hpp for the contract.
//
// Implementation notes:
//   * ActuatorCmd.fin_deflections is a 4-element Vector4 in radians and
//     ServoCommand.angle_rad is a 4-element std::array<double, 4> in radians.
//     The sink preserves that channel contract while applying the signed
//     flight-runtime hard stops and slew-rate limit before touching HAL.
//   * The HAL `IServo::write` result is the delivery truth returned to the
//     control task. No driver failure is converted into command success.
//   * The control task supplies the monotonic acquisition timestamp; the
//     exact value reaches the HAL command for feedback correlation.

#include "jihad/runtime/servo_actuator_sink.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::runtime {
namespace {

double clamp_to_hard_stops(double value,
                           const ServoActuatorLimits &limits) noexcept {
  double constrained = value;
  if (std::isfinite(limits.delta_min_rad)) {
    constrained = std::max(constrained, limits.delta_min_rad);
  }
  if (std::isfinite(limits.delta_max_rad)) {
    constrained = std::min(constrained, limits.delta_max_rad);
  }
  return constrained;
}

double apply_rate_limit(double requested,
                        double previous,
                        jihad::hal::Timestamp previous_timestamp_us,
                        jihad::hal::Timestamp command_timestamp_us,
                        const ServoActuatorLimits &limits) noexcept {
  if (!std::isfinite(limits.rate_max_rad_s) ||
      limits.rate_max_rad_s <= 0.0 ||
      command_timestamp_us <= previous_timestamp_us) {
    return requested;
  }
  const double dt_s =
      static_cast<double>(command_timestamp_us - previous_timestamp_us) *
      1.0e-6;
  const double max_step = limits.rate_max_rad_s * dt_s;
  const double delta = requested - previous;
  if (delta > max_step) {
    return previous + max_step;
  }
  if (delta < -max_step) {
    return previous - max_step;
  }
  return requested;
}

}  // namespace

ActuatorApplyResult
ServoActuatorSink::apply(const gnc::ActuatorCmd &cmd,
                         jihad::hal::Timestamp command_timestamp_us) noexcept {
  ++apply_count_;

  // Translate the GNC command into a HAL servo command. The fin
  // deflections are already in radians per the GNC type contract
  // (`gnc/types.hpp::ActuatorCmd::fin_deflections` is Vector4 of
  // radian deflections at each of the 4 fin actuators).
  jihad::hal::ServoCommand servo_cmd;
  for (std::size_t i = 0; i < servo_cmd.angle_rad.size(); ++i) {
    // ActuatorCmd uses a 4-element Eigen StoredVec4. Accessing
    // element i requires the index be in range, which the static
    // size of ServoCommand guarantees (4 == 4).
    const double requested =
        clamp_to_hard_stops(cmd.fin_deflections[static_cast<int>(i)],
                            limits_);
    const double rate_limited =
        has_last_command_
            ? apply_rate_limit(requested, last_attempted_cmd_.angle_rad[i],
                               last_command_timestamp_us_,
                               command_timestamp_us, limits_)
            : requested;
    servo_cmd.angle_rad[i] = clamp_to_hard_stops(rate_limited, limits_);
  }
  servo_cmd.timestamp_us = command_timestamp_us;
  last_attempted_cmd_ = servo_cmd;
  last_command_timestamp_us_ = command_timestamp_us;
  has_last_command_ = true;

  ++write_count_;
  last_write_status_ = servo_.write(servo_cmd);
  if (last_write_status_ == jihad::hal::HalStatus::OK) {
    ++successful_write_count_;
    last_accepted_cmd_ = servo_cmd;
  } else {
    ++failed_write_count_;
  }
  return {last_write_status_, true};
}

bool ServoActuatorSink::ready() const noexcept {
  return servo_.num_channels() == 4U;
}

jihad::hal::ServoFeedbackKind
ServoActuatorSink::feedback_kind() const noexcept {
  return servo_.feedback_kind();
}

ActuatorHealthSnapshot ServoActuatorSink::poll_health() noexcept {
  ActuatorHealthSnapshot snapshot;
  snapshot.ready = ready();
  snapshot.feedback_kind = feedback_kind();
  snapshot.last_write_status = last_write_status_;
  snapshot.feedback = servo_.read_feedback();
  return snapshot;
}

} // namespace jihad::runtime
