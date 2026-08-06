// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_can.cpp
// @req SR-HAL-001

#include "linux_can.hpp"

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <linux/can.h>
#include <linux/can/raw.h>
#include <net/if.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

namespace jihad::hal::linux_impl {

LinuxCanBus::~LinuxCanBus()
{
    if (fd_ >= 0) ::close(fd_);
}

HalStatus LinuxCanBus::init(uint32_t bitrate_bps)
{
    if (iface_.empty()) iface_ = "can0";
    bitrate_ = bitrate_bps;

    if (fd_ >= 0) ::close(fd_);
    fd_ = ::socket(PF_CAN, SOCK_RAW | SOCK_NONBLOCK, CAN_RAW);
    if (fd_ < 0) return HalStatus::DEVICE_ABSENT;

    struct ifreq ifr {};
    std::strncpy(ifr.ifr_name, iface_.c_str(), IFNAMSIZ - 1);
    if (ioctl(fd_, SIOCGIFINDEX, &ifr) < 0) {
        ::close(fd_); fd_ = -1; return HalStatus::DEVICE_ABSENT;
    }

    struct sockaddr_can addr {};
    addr.can_family  = AF_CAN;
    addr.can_ifindex = ifr.ifr_ifindex;
    if (::bind(fd_, reinterpret_cast<struct sockaddr*>(&addr), sizeof(addr)) < 0) {
        ::close(fd_); fd_ = -1; return HalStatus::BUS_ERROR;
    }
    return HalStatus::OK;
}

HalStatus LinuxCanBus::send_frame(const CanFrame& frame)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;
    if (frame.dlc > 8) return HalStatus::INVALID_PARAM;

    struct can_frame f {};
    f.can_id = frame.id;
    if (frame.extended) f.can_id |= CAN_EFF_FLAG;
    if (frame.remote)   f.can_id |= CAN_RTR_FLAG;
    f.can_dlc = frame.dlc;
    std::memcpy(f.data, frame.data.data(), frame.dlc);

    ssize_t n = ::write(fd_, &f, sizeof(f));
    if (n < 0) {
        if (errno == EAGAIN || errno == ENOBUFS) { ++error_count_; return HalStatus::OVERFLOW_ERR; }
        ++error_count_; return HalStatus::BUS_ERROR;
    }
    ++tx_count_;
    return HalStatus::OK;
}

HalStatus LinuxCanBus::recv_frame(CanFrame* out)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;

    struct can_frame f {};
    ssize_t n = ::read(fd_, &f, sizeof(f));
    if (n < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK) return HalStatus::TIMEOUT;
        ++error_count_; return HalStatus::BUS_ERROR;
    }
    if (n != sizeof(f)) return HalStatus::CRC_ERROR;

    if (out) {
        out->id       = f.can_id & CAN_EFF_MASK;
        out->extended = (f.can_id & CAN_EFF_FLAG) != 0;
        out->remote   = (f.can_id & CAN_RTR_FLAG) != 0;
        out->dlc      = f.can_dlc;
        std::memset(out->data.data(), 0, 8);
        std::memcpy(out->data.data(), f.data, std::min<uint8_t>(f.can_dlc, 8));
    }
    ++rx_count_;
    return HalStatus::OK;
}

HalStatus LinuxCanBus::set_filter(uint32_t filter, uint32_t mask, bool extended)
{
    if (fd_ < 0) return HalStatus::NOT_INITIALIZED;
    struct can_filter cf {};
    cf.can_id   = filter | (extended ? CAN_EFF_FLAG : 0);
    cf.can_mask = mask   | (extended ? CAN_EFF_FLAG : 0);
    if (setsockopt(fd_, SOL_CAN_RAW, CAN_RAW_FILTER, &cf, sizeof(cf)) < 0) {
        return HalStatus::BUS_ERROR;
    }
    return HalStatus::OK;
}

}  // namespace jihad::hal::linux_impl
