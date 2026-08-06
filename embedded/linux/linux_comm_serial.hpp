// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_comm_serial.hpp — IComm wrapping a Linux serial port.
// @req SR-HAL-001

#pragma once

#include <string>

#include "../hal/i_comm.hpp"
#include "linux_serial.hpp"

namespace jihad::hal::linux_impl {

class LinuxCommSerial : public IComm {
public:
    LinuxCommSerial(const char* port, uint32_t baud,
                    LinkRole role = LinkRole::TELEMETRY_DOWNLINK);
    ~LinuxCommSerial() override = default;

    HalStatus init() override;
    HalStatus send(const uint8_t* data, std::size_t len) override;
    HalStatus recv(uint8_t* buf, std::size_t cap, std::size_t* bytes_read) override;
    LinkStatus link_status() override { return link_; }
    LinkRole   role() const override { return role_; }
    const char* name() const override { return "linux-comm-serial"; }

private:
    std::string port_;
    uint32_t    baud_;
    LinkRole    role_;
    LinuxSerial serial_;
    LinkStatus  link_ {};
};

}  // namespace jihad::hal::linux_impl
