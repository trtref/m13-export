// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_servo_canopen.hpp — IServo via SocketCAN + CANopen SDO.
// @req SR-HAL-001
//
// Targets the XQPOWER 4-channel rudder bank addressed as NodeIDs 1..4.

#pragma once

#include <array>
#include <atomic>
#include <mutex>
#include <thread>

#include "../hal/i_servo.hpp"
#include "../protocols/canopen_servo.hpp"
#include "linux_can.hpp"
#include "linux_timer.hpp"

namespace jihad::hal::linux_impl {

class LinuxServoCanopen : public IServo {
public:
    explicit LinuxServoCanopen(const char* iface = "can0");
    ~LinuxServoCanopen() override;

    HalStatus init() override;
    HalStatus write(const ServoCommand& cmd) override;
    ServoFeedback read_feedback() override;
    ServoFeedbackKind feedback_kind() const noexcept override {
        return ServoFeedbackKind::Measured;
    }

    double      min_angle_rad() const override { return -0.6; }
    double      max_angle_rad() const override { return +0.6; }
    unsigned    num_channels() const override { return 4; }
    const char* name() const override { return "linux-servo-canopen"; }

    // Conversion factor from radians → encoder counts. Default 1 count per
    // 0.001 rad (~0.057°).  Override per servo if needed.
    void set_angle_to_counts(double counts_per_rad) { counts_per_rad_ = counts_per_rad; }

private:
    void rx_loop();
    void process_frame_(const CanFrame& f);

    std::string  iface_;
    LinuxCanBus  can_;
    LinuxTimer   timer_;

    std::thread       rx_th_;
    std::atomic<bool> run_ {false};
    std::mutex        mtx_;
    ServoFeedback     feedback_ {};
    std::array<bool, 4> reachable_ {false, false, false, false};
    double            counts_per_rad_ {1000.0};
};

}  // namespace jihad::hal::linux_impl
