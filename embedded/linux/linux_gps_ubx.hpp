// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_gps_ubx.hpp — IGPS implementation reading u-blox UBX
// over a Linux serial port.
// @req SR-HAL-001

#pragma once

#include <atomic>
#include <mutex>
#include <thread>

#include "../hal/i_gps.hpp"
#include "../protocols/ubx_parser.hpp"
#include "linux_serial.hpp"
#include "linux_timer.hpp"

namespace jihad::hal::linux_impl {

class LinuxGpsUbx : public IGPS {
public:
    LinuxGpsUbx(const char* device, uint32_t baud = 115200);
    ~LinuxGpsUbx() override;

    HalStatus init() override;
    GpsFix    read() override;
    double      nominal_rate_hz() const override { return 10.0; }
    const char* name()             const override { return "linux-gps-ubx"; }

private:
    static void on_pvt(const protocols::ubx::Pvt& v, void* ud);
    static void on_dop(const protocols::ubx::Dop& d, void* ud);
    void reader_loop();

    std::string device_;
    uint32_t    baud_;
    LinuxSerial serial_;
    LinuxTimer  timer_;
    protocols::ubx::FrameParser parser_;

    std::thread       th_;
    std::atomic<bool> run_ {false};
    std::mutex        mtx_;
    GpsFix            last_ {};
    double            hdop_ {99.0};
    double            vdop_ {99.0};
};

}  // namespace jihad::hal::linux_impl
