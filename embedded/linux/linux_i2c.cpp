// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_i2c.cpp
// @req SR-HAL-001

#include "linux_i2c.hpp"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <linux/i2c-dev.h>
#include <sys/ioctl.h>
#include <unistd.h>

namespace jihad::hal::linux_impl {

LinuxI2c::~LinuxI2c() { close(); }

HalStatus LinuxI2c::open(const char* device)
{
    close();
    if (!device) return HalStatus::INVALID_PARAM;
    fd_ = ::open(device, O_RDWR);
    if (fd_ < 0) return HalStatus::DEVICE_ABSENT;
    device_ = device;
    return HalStatus::OK;
}

HalStatus LinuxI2c::close()
{
    if (fd_ >= 0) ::close(fd_);
    fd_ = -1;
    return HalStatus::OK;
}

HalStatus LinuxI2c::set_slave(uint8_t addr)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;
    if (ioctl(fd_, I2C_SLAVE, addr) < 0) return HalStatus::BUS_ERROR;
    slave_ = addr;
    return HalStatus::OK;
}

HalStatus LinuxI2c::read_register(uint8_t reg, uint8_t* buf, std::size_t len)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;
    if (::write(fd_, &reg, 1) != 1)                  return HalStatus::BUS_ERROR;
    if (::read(fd_, buf, len) != static_cast<ssize_t>(len)) return HalStatus::BUS_ERROR;
    return HalStatus::OK;
}

HalStatus LinuxI2c::write_register(uint8_t reg, const uint8_t* buf, std::size_t len)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;
    uint8_t tmp[64];
    if (1 + len > sizeof(tmp)) return HalStatus::INVALID_PARAM;
    tmp[0] = reg;
    std::memcpy(tmp + 1, buf, len);
    if (::write(fd_, tmp, 1 + len) != static_cast<ssize_t>(1 + len)) return HalStatus::BUS_ERROR;
    return HalStatus::OK;
}

}  // namespace jihad::hal::linux_impl
