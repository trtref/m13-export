// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/linux/linux_can.hpp — Linux SocketCAN driver.
// @req SR-HAL-001
//
// Uses PF_CAN / SOCK_RAW sockets with the standard `struct can_frame` layout.
// Configure the kernel interface beforehand (e.g.):
//   sudo ip link set can0 up type can bitrate 500000

#pragma once

#include <string>

#include "../hal/i_can_bus.hpp"

namespace jihad::hal::linux_impl {

class LinuxCanBus : public ICanBus {
public:
    LinuxCanBus() = default;
    explicit LinuxCanBus(const char* iface) : iface_(iface ? iface : "") {}
    ~LinuxCanBus() override;

    HalStatus init(uint32_t bitrate_bps) override;
    HalStatus send_frame(const CanFrame& frame) override;
    HalStatus recv_frame(CanFrame* out_frame) override;
    HalStatus set_filter(uint32_t filter, uint32_t mask, bool extended) override;

    uint32_t rx_count() const override { return rx_count_; }
    uint32_t tx_count() const override { return tx_count_; }
    uint32_t error_count() const override { return error_count_; }
    const char* name() const override { return "linux-socketcan"; }

    void set_interface(const char* iface) { iface_ = iface ? iface : ""; }

private:
    int fd_ {-1};
    std::string iface_;
    uint32_t bitrate_ {500000};
    uint32_t rx_count_ {0};
    uint32_t tx_count_ {0};
    uint32_t error_count_ {0};
};

}  // namespace jihad::hal::linux_impl
