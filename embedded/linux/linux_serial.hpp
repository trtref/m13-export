// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_serial.hpp — POSIX termios serial port.
// @req SR-HAL-001

#pragma once

#include <string>

#include "../hal/i_serial.hpp"

namespace jihad::hal::linux_impl {

class LinuxSerial : public ISerial {
public:
    LinuxSerial() = default;
    ~LinuxSerial() override { close(); }

    HalStatus open(const char* port, const SerialConfig& cfg) override;
    HalStatus close() override;

    HalStatus write(const uint8_t* data, std::size_t len, std::size_t* written) override;
    HalStatus read(uint8_t* buf, std::size_t cap, std::size_t* bytes_read) override;
    std::size_t bytes_available() override;
    bool is_open() const override { return fd_ >= 0; }
    const char* name() const override { return "linux-serial"; }

private:
    int fd_ {-1};
    std::string port_;
    SerialConfig cfg_ {};
};

}  // namespace jihad::hal::linux_impl
