// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// Transparent UART transport for the RFDesign RFD900x.
#pragma once

#include <cstddef>
#include <cstdint>

#include "hal/i_comm.hpp"
#include "hal/i_serial.hpp"

namespace jihad::drivers::rfd900x {

using TimestampCallback = jihad::hal::Timestamp (*)(void *user) noexcept;

struct Rfd900xConfig {
    jihad::hal::ISerial *serial {nullptr};
    const char *port_name {"TELEM1"};
    std::uint32_t baud_rate {115200U};
    TimestampCallback timestamp {nullptr};
    void *timestamp_user {nullptr};
};

class Rfd900xDriver final : public jihad::hal::IComm {
public:
    explicit Rfd900xDriver(const Rfd900xConfig &config) noexcept;

    jihad::hal::HalStatus init() override;
    jihad::hal::HalStatus send(const std::uint8_t *data,
                               std::size_t len) override;
    jihad::hal::HalStatus recv(std::uint8_t *buffer, std::size_t capacity,
                               std::size_t *bytes_read) override;
    jihad::hal::LinkStatus link_status() override;
    jihad::hal::LinkRole role() const override;
    const char *name() const override;

private:
    Rfd900xConfig config_{};
    jihad::hal::LinkStatus status_{};
};

} // namespace jihad::drivers::rfd900x
