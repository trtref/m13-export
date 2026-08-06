// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_imu_serial.cpp
// @req SR-HAL-001

#include "linux_imu_serial.hpp"

namespace jihad::hal::linux_impl {

LinuxImuSerial::LinuxImuSerial(const char* device, uint32_t baud)
    : device_(device ? device : ""), baud_(baud)
{
    parser_.set_callback(&LinuxImuSerial::on_frame, this);
}

LinuxImuSerial::~LinuxImuSerial()
{
    run_.store(false);
    if (th_.joinable()) th_.join();
}

HalStatus LinuxImuSerial::init()
{
    SerialConfig cfg;
    cfg.baud_rate = baud_;
    HalStatus s = serial_.open(device_.c_str(), cfg);
    if (s != HalStatus::OK) return s;
    timer_.init();

    run_.store(true);
    th_ = std::thread(&LinuxImuSerial::reader_loop, this);
    return HalStatus::OK;
}

void LinuxImuSerial::reader_loop()
{
    uint8_t buf[64];
    while (run_.load()) {
        std::size_t got = 0;
        if (serial_.read(buf, sizeof(buf), &got) == HalStatus::OK && got > 0) {
            parser_.feed(buf, got);
        } else {
            timer_.sleep_us(1000);   // 1 ms idle backoff
        }
    }
}

void LinuxImuSerial::on_frame(const protocols::imu17::ParsedSample& s, void* ud)
{
    auto* self = static_cast<LinuxImuSerial*>(ud);
    double gyro[3], accel[3], temp_or_id;
    protocols::imu17::to_engineering(s.raw, gyro, accel, &temp_or_id);

    std::lock_guard<std::mutex> lk(self->mtx_);
    self->last_.gyro_rad_s  = {gyro[0], gyro[1], gyro[2]};
    self->last_.accel_m_s2  = {accel[0], accel[1], accel[2]};
    self->last_.temperature_c = temp_or_id * 0.1;   // raw is 0.1 °C / LSB when temp
    self->last_.timestamp_us = self->timer_.now_us();
    self->last_.sample_count = ++self->counter_;
    self->last_.status       = HalStatus::OK;
}

ImuSample LinuxImuSerial::read()
{
    std::lock_guard<std::mutex> lk(mtx_);
    return last_;
}

}  // namespace jihad::hal::linux_impl
