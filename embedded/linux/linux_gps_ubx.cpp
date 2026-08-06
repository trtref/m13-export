// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_gps_ubx.cpp
// @req SR-HAL-001

#include "linux_gps_ubx.hpp"

namespace jihad::hal::linux_impl {

LinuxGpsUbx::LinuxGpsUbx(const char* device, uint32_t baud)
    : device_(device ? device : ""), baud_(baud)
{
    parser_.set_pvt_callback(&LinuxGpsUbx::on_pvt, this);
    parser_.set_dop_callback(&LinuxGpsUbx::on_dop, this);
}

LinuxGpsUbx::~LinuxGpsUbx()
{
    run_.store(false);
    if (th_.joinable()) th_.join();
}

HalStatus LinuxGpsUbx::init()
{
    SerialConfig cfg;
    cfg.baud_rate = baud_;
    HalStatus s = serial_.open(device_.c_str(), cfg);
    if (s != HalStatus::OK) return s;
    timer_.init();
    run_.store(true);
    th_ = std::thread(&LinuxGpsUbx::reader_loop, this);
    return HalStatus::OK;
}

void LinuxGpsUbx::reader_loop()
{
    uint8_t buf[256];
    while (run_.load()) {
        std::size_t got = 0;
        if (serial_.read(buf, sizeof(buf), &got) == HalStatus::OK && got > 0) {
            parser_.feed(buf, got);
        } else {
            timer_.sleep_us(2000);
        }
    }
}

void LinuxGpsUbx::on_pvt(const protocols::ubx::Pvt& v, void* ud)
{
    auto* self = static_cast<LinuxGpsUbx*>(ud);
    std::lock_guard<std::mutex> lk(self->mtx_);
    self->last_.lat_deg     = v.lat_deg;
    self->last_.lon_deg     = v.lon_deg;
    self->last_.alt_msl_m   = v.height_msl_m;
    self->last_.vel_ned_m_s = {v.vel_n_m_s, v.vel_e_m_s, v.vel_d_m_s};
    self->last_.sats_used   = v.num_sv;
    self->last_.fix_type    = static_cast<GpsFixType>(v.fix_type);
    self->last_.timestamp_us= self->timer_.now_us();
    self->last_.hdop        = self->hdop_;
    self->last_.vdop        = self->vdop_;
    self->last_.status      = HalStatus::OK;
}

void LinuxGpsUbx::on_dop(const protocols::ubx::Dop& d, void* ud)
{
    auto* self = static_cast<LinuxGpsUbx*>(ud);
    std::lock_guard<std::mutex> lk(self->mtx_);
    self->hdop_ = d.hdop;
    self->vdop_ = d.vdop;
}

GpsFix LinuxGpsUbx::read()
{
    std::lock_guard<std::mutex> lk(mtx_);
    return last_;
}

}  // namespace jihad::hal::linux_impl
