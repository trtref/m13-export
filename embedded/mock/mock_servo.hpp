// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_servo.hpp — 4-channel mock servo with feedback echo.
// @req SR-HAL-002

#pragma once

#include <cmath>

#include "../hal/i_servo.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockServo : public IServo {
public:
    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true; return HalStatus::OK;
    }

    HalStatus write(const ServoCommand& cmd) override
    {
        if (!initialized_)                              return HalStatus::NOT_INITIALIZED;
        if (has_fault(faults_, FaultMode::CONNECT_LOSS))return HalStatus::DEVICE_ABSENT;
        if (has_fault(faults_, FaultMode::BUS_ERROR))   return HalStatus::BUS_ERROR;
        last_cmd_ = cmd;
        // Feedback echoes command unless STUCK is asserted.
        if (!has_fault(faults_, FaultMode::STUCK)) {
            for (int i = 0; i < 4; ++i) feedback_.angle_rad[i] = cmd.angle_rad[i];
        }
        feedback_.timestamp_us = cmd.timestamp_us;
        return HalStatus::OK;
    }

    ServoFeedback read_feedback() override
    {
        ServoFeedback fb = feedback_;
        if (!initialized_)                              { fb.status = HalStatus::NOT_INITIALIZED; return fb; }
        if (has_fault(faults_, FaultMode::TIMEOUT))     { fb.status = HalStatus::TIMEOUT;         return fb; }
        if (has_fault(faults_, FaultMode::CRC_ERROR))   { fb.status = HalStatus::CRC_ERROR;       return fb; }
        if (has_fault(faults_, FaultMode::NAN_OUT)) {
            const double nan = std::nan("");
            for (int i = 0; i < 4; ++i) {
                fb.angle_rad[i]    = nan;
                fb.current_a[i]    = nan;
                fb.temperature_c[i]= nan;
            }
        }
        for (int i = 0; i < 4; ++i) fb.reachable[i] = !has_fault(faults_, FaultMode::CONNECT_LOSS);
        fb.status = has_fault(faults_, FaultMode::CONNECT_LOSS) ? HalStatus::DEVICE_ABSENT
                                                                : HalStatus::OK;
        return fb;
    }

    ServoFeedbackKind feedback_kind() const noexcept override {
        return ServoFeedbackKind::Measured;
    }

    double      min_angle_rad() const override { return min_angle_; }
    double      max_angle_rad() const override { return max_angle_; }
    unsigned    num_channels() const override { return 4; }
    const char* name() const override { return "mock-servo"; }

    void set_limits(double lo, double hi) { min_angle_ = lo; max_angle_ = hi; }
    void set_feedback(const ServoFeedback& fb) { feedback_ = fb; }
    void set_fault(FaultMode m)                { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)              { faults_ = clear_fault_bits(faults_, m); }
    void clear_all_faults()                    { faults_ = 0u; }
    ServoCommand last_command() const          { return last_cmd_; }

private:
    ServoCommand last_cmd_ {};
    ServoFeedback feedback_ {};
    double min_angle_ {-0.6};
    double max_angle_ {+0.6};
    uint32_t faults_ {0};
    bool initialized_ {false};
};

}  // namespace jihad::hal::mock
