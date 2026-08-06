// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_imu_serial.hpp — IIMU implementation reading the 17-byte
// frame (STM32 → host) from a Linux serial port (e.g. CH9102X / FTDI bridge).
// @req SR-HAL-001

#pragma once

#include <memory>
#include <mutex>
#include <thread>
#include <atomic>

#include "../hal/i_imu.hpp"
#include "../protocols/imu_17byte.hpp"
#include "linux_serial.hpp"
#include "linux_timer.hpp"

namespace jihad::hal::linux_impl {

class LinuxImuSerial : public IIMU {
public:
    LinuxImuSerial(const char* device, uint32_t baud = 38400);
    ~LinuxImuSerial() override;

    HalStatus init() override;
    ImuSample read() override;
    double      nominal_rate_hz() const override { return 100.0; }
    const char* name()             const override { return "linux-imu-stm32-bridge"; }

private:
    static void on_frame(const protocols::imu17::ParsedSample& s, void* ud);
    void reader_loop();

    std::string device_;
    uint32_t baud_;
    LinuxSerial serial_;
    LinuxTimer  timer_;
    protocols::imu17::FrameParser parser_;

    std::thread       th_;
    std::atomic<bool> run_ {false};
    std::mutex        mtx_;
    ImuSample         last_ {};
    uint32_t          counter_ {0};
};

}  // namespace jihad::hal::linux_impl
