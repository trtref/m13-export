// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_servo.hpp — 4-channel fin / control surface servo bank.
// @req SR-HAL-001

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

class IServo {
public:
    virtual ~IServo() = default;

    virtual HalStatus init() = 0;

    // Send 4-channel angle command. Implementations may apply rate limiting,
    // saturation and protocol packing (for example CANopen SDO).
    [[nodiscard]] virtual HalStatus write(const ServoCommand& cmd) = 0;

    // Latest feedback (angle / current / temperature / reachability per channel).
    // Returns last cached values when no fresh feedback is available.
    virtual ServoFeedback read_feedback() = 0;

    // Describes the evidence behind read_feedback(). The safe default is
    // None so a new driver cannot accidentally claim closed-loop actuation.
    virtual ServoFeedbackKind feedback_kind() const noexcept {
        return ServoFeedbackKind::None;
    }

    // Mechanical limits (radians).  Used for command saturation and pre-flight checks.
    virtual double min_angle_rad() const = 0;
    virtual double max_angle_rad() const = 0;

    // Number of channels (typically 4 for tactical fin sets, but driver-specific).
    virtual unsigned num_channels() const = 0;

    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
