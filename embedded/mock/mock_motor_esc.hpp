// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_motor_esc.hpp
// @req SR-HAL-002

#pragma once

#include "../hal/i_motor_esc.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockMotorESC : public IMotorESC {
public:
    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true; return HalStatus::OK;
    }
    HalStatus set_throttle(const MotorCommand& cmd) override
    {
        if (!initialized_)                            return HalStatus::NOT_INITIALIZED;
        if (has_fault(faults_, FaultMode::BUS_ERROR)) return HalStatus::BUS_ERROR;
        last_cmd_ = cmd;
        // Cheap throttle→RPM model for tests.
        feedback_.rpm = cmd.throttle_pct * 100.0;   // 0..10000 RPM
        feedback_.timestamp_us = cmd.timestamp_us;
        return HalStatus::OK;
    }
    MotorFeedback read_feedback() override
    {
        MotorFeedback fb = feedback_;
        fb.status = initialized_ ? HalStatus::OK : HalStatus::NOT_INITIALIZED;
        return fb;
    }
    const char* name() const override { return "mock-motor-esc"; }

    void set_feedback(const MotorFeedback& fb) { feedback_ = fb; }
    void set_fault(FaultMode m)                { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)              { faults_ = clear_fault_bits(faults_, m); }
    MotorCommand last_command() const          { return last_cmd_; }

private:
    MotorCommand last_cmd_ {};
    MotorFeedback feedback_ {};
    uint32_t faults_ {0};
    bool initialized_ {false};
};

}  // namespace jihad::hal::mock
