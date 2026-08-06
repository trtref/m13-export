// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_serial.cpp
// @req SR-HAL-001

#include "linux_serial.hpp"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <termios.h>
#include <unistd.h>

namespace jihad::hal::linux_impl {

namespace {

speed_t baud_to_termios(uint32_t b)
{
    switch (b) {
        case 9600:    return B9600;
        case 19200:   return B19200;
        case 38400:   return B38400;
        case 57600:   return B57600;
        case 115200:  return B115200;
        case 230400:  return B230400;
        case 460800:  return B460800;
        case 921600:  return B921600;
        case 1000000: return B1000000;
        case 2000000: return B2000000;
        case 3000000: return B3000000;
        default:      return B0;   // 0 = "use existing speed", caller handles error
    }
}

}  // namespace

HalStatus LinuxSerial::open(const char* port, const SerialConfig& cfg)
{
    close();
    if (!port || !*port) return HalStatus::INVALID_PARAM;

    fd_ = ::open(port, O_RDWR | O_NOCTTY | O_NONBLOCK);
    if (fd_ < 0) return HalStatus::DEVICE_ABSENT;

    struct termios tio;
    if (tcgetattr(fd_, &tio) != 0) { close(); return HalStatus::BUS_ERROR; }

    cfmakeraw(&tio);

    speed_t spd = baud_to_termios(cfg.baud_rate);
    if (spd == B0) { close(); return HalStatus::INVALID_PARAM; }
    cfsetispeed(&tio, spd);
    cfsetospeed(&tio, spd);

    tio.c_cflag &= ~CSIZE;
    switch (cfg.data_bits) {
        case 5: tio.c_cflag |= CS5; break;
        case 6: tio.c_cflag |= CS6; break;
        case 7: tio.c_cflag |= CS7; break;
        case 8: default: tio.c_cflag |= CS8; break;
    }

    tio.c_cflag &= ~(PARENB | PARODD);
    if (cfg.parity == Parity::EVEN) tio.c_cflag |= PARENB;
    else if (cfg.parity == Parity::ODD) tio.c_cflag |= (PARENB | PARODD);

    if (cfg.stop_bits == StopBits::TWO) tio.c_cflag |= CSTOPB;
    else                                tio.c_cflag &= ~CSTOPB;

    if (cfg.hw_flow_control) tio.c_cflag |= CRTSCTS;
    else                     tio.c_cflag &= ~CRTSCTS;

    tio.c_cflag |= (CLOCAL | CREAD);
    tio.c_cc[VMIN]  = 0;
    tio.c_cc[VTIME] = 0;

    if (tcsetattr(fd_, TCSANOW, &tio) != 0) { close(); return HalStatus::BUS_ERROR; }
    tcflush(fd_, TCIOFLUSH);

    port_ = port;
    cfg_  = cfg;
    return HalStatus::OK;
}

HalStatus LinuxSerial::close()
{
    if (fd_ >= 0) ::close(fd_);
    fd_ = -1;
    return HalStatus::OK;
}

HalStatus LinuxSerial::write(const uint8_t* data, std::size_t len, std::size_t* written)
{
    if (fd_ < 0) { if (written) *written = 0; return HalStatus::NOT_INITIALIZED; }
    ssize_t n = ::write(fd_, data, len);
    if (n < 0) { if (written) *written = 0; return HalStatus::BUS_ERROR; }
    if (written) *written = static_cast<std::size_t>(n);
    return HalStatus::OK;
}

HalStatus LinuxSerial::read(uint8_t* buf, std::size_t cap, std::size_t* bytes_read)
{
    if (fd_ < 0) { if (bytes_read) *bytes_read = 0; return HalStatus::NOT_INITIALIZED; }
    ssize_t n = ::read(fd_, buf, cap);
    if (n < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            if (bytes_read) *bytes_read = 0;
            return HalStatus::OK;
        }
        if (bytes_read) *bytes_read = 0;
        return HalStatus::BUS_ERROR;
    }
    if (bytes_read) *bytes_read = static_cast<std::size_t>(n);
    return HalStatus::OK;
}

std::size_t LinuxSerial::bytes_available()
{
    if (fd_ < 0) return 0;
    int n = 0;
    if (ioctl(fd_, FIONREAD, &n) != 0 || n < 0) return 0;
    return static_cast<std::size_t>(n);
}

}  // namespace jihad::hal::linux_impl
