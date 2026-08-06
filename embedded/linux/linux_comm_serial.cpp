// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_comm_serial.cpp
// @req SR-HAL-001

#include "linux_comm_serial.hpp"

namespace jihad::hal::linux_impl {

LinuxCommSerial::LinuxCommSerial(const char* port, uint32_t baud, LinkRole role)
    : port_(port ? port : ""), baud_(baud), role_(role) {}

HalStatus LinuxCommSerial::init()
{
    SerialConfig cfg;
    cfg.baud_rate = baud_;
    HalStatus s = serial_.open(port_.c_str(), cfg);
    link_.connected = (s == HalStatus::OK);
    link_.status    = s;
    return s;
}

HalStatus LinuxCommSerial::send(const uint8_t* data, std::size_t len)
{
    std::size_t written = 0;
    HalStatus s = serial_.write(data, len, &written);
    if (s == HalStatus::OK) link_.packets_tx += (written > 0 ? 1 : 0);
    return s;
}

HalStatus LinuxCommSerial::recv(uint8_t* buf, std::size_t cap, std::size_t* bytes_read)
{
    std::size_t got = 0;
    HalStatus s = serial_.read(buf, cap, &got);
    if (bytes_read) *bytes_read = got;
    if (got > 0) link_.packets_rx += 1;
    return s;
}

}  // namespace jihad::hal::linux_impl
