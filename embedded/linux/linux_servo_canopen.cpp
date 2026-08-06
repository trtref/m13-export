// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_servo_canopen.cpp
// @req SR-HAL-001

#include "linux_servo_canopen.hpp"

#include <cmath>
#include <cstring>

namespace jihad::hal::linux_impl {

LinuxServoCanopen::LinuxServoCanopen(const char* iface)
    : iface_(iface ? iface : "can0"), can_(iface)
{
}

LinuxServoCanopen::~LinuxServoCanopen()
{
    run_.store(false);
    if (rx_th_.joinable()) rx_th_.join();
}

HalStatus LinuxServoCanopen::init()
{
    HalStatus s = can_.init(500000);   // 500 kbps default for tactical bus
    if (s != HalStatus::OK) return s;
    timer_.init();
    run_.store(true);
    rx_th_ = std::thread(&LinuxServoCanopen::rx_loop, this);
    return HalStatus::OK;
}

HalStatus LinuxServoCanopen::write(const ServoCommand& cmd)
{
    for (uint8_t i = 0; i < 4; ++i) {
        const double a = std::fmin(std::fmax(cmd.angle_rad[i], min_angle_rad()), max_angle_rad());
        const int32_t counts = static_cast<int32_t>(a * counts_per_rad_);
        const uint8_t node_id = static_cast<uint8_t>(i + 1);   // NodeID 1..4
        CanFrame f = protocols::canopen::target_position_cmd(node_id, counts);
        f.timestamp_us = timer_.now_us();
        HalStatus s = can_.send_frame(f);
        if (s != HalStatus::OK) return s;
    }
    return HalStatus::OK;
}

void LinuxServoCanopen::rx_loop()
{
    while (run_.load()) {
        CanFrame f {};
        HalStatus s = can_.recv_frame(&f);
        if (s == HalStatus::OK) {
            process_frame_(f);
        } else {
            timer_.sleep_us(1000);
        }
    }
}

void LinuxServoCanopen::process_frame_(const CanFrame& f)
{
    // SDO upload responses (servo → master): 0x580 + NodeID, payload reveals object index.
    if (f.id < 0x581 || f.id > 0x584) return;
    const uint8_t node_id = static_cast<uint8_t>(f.id - 0x580);
    if (node_id < 1 || node_id > 4) return;
    const std::size_t ch = node_id - 1;

    auto resp = protocols::canopen::parse_sdo_response_int32(f);
    if (!resp.ok) return;

    std::lock_guard<std::mutex> lk(mtx_);
    if (resp.index == protocols::canopen::obj::POSITION_ACTUAL ||
        resp.index == protocols::canopen::obj::POSITION_REAL) {
        feedback_.angle_rad[ch] = static_cast<double>(resp.value) / counts_per_rad_;
    } else if (resp.index == protocols::canopen::obj::CURRENT_ACTUAL) {
        feedback_.current_a[ch] = static_cast<double>(resp.value) * 0.001;
    } else if (resp.index == protocols::canopen::obj::TEMPERATURE) {
        feedback_.temperature_c[ch] = static_cast<double>(resp.value) * 0.1;
    }
    feedback_.reachable[ch] = true;
    feedback_.timestamp_us  = timer_.now_us();
    feedback_.status        = HalStatus::OK;
}

ServoFeedback LinuxServoCanopen::read_feedback()
{
    std::lock_guard<std::mutex> lk(mtx_);
    return feedback_;
}

}  // namespace jihad::hal::linux_impl
