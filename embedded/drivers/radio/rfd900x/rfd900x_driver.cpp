// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
#include "rfd900x_driver.hpp"

namespace jihad::drivers::rfd900x {

Rfd900xDriver::Rfd900xDriver(const Rfd900xConfig &config) noexcept
    : config_{config} {}

jihad::hal::HalStatus Rfd900xDriver::init() {
    status_ = {};
    if (config_.serial == nullptr || config_.port_name == nullptr ||
        config_.port_name[0] == '\0' ||
        config_.baud_rate < 2400U || config_.baud_rate > 1'000'000U) {
        status_.status = jihad::hal::HalStatus::INVALID_PARAM;
        return status_.status;
    }
    jihad::hal::SerialConfig serial_config{};
    serial_config.baud_rate = config_.baud_rate;
    serial_config.data_bits = 8U;
    serial_config.parity = jihad::hal::Parity::NONE;
    serial_config.stop_bits = jihad::hal::StopBits::ONE;
    serial_config.hw_flow_control = false;
    status_.status = config_.serial->open(config_.port_name, serial_config);
    status_.connected = status_.status == jihad::hal::HalStatus::OK;
    return status_.status;
}

jihad::hal::HalStatus Rfd900xDriver::send(const std::uint8_t *data,
                                           std::size_t len) {
    if (!status_.connected) {
        return jihad::hal::HalStatus::NOT_INITIALIZED;
    }
    if (data == nullptr || len == 0U) {
        status_.status = jihad::hal::HalStatus::INVALID_PARAM;
        return status_.status;
    }
    std::size_t written = 0U;
    const auto result = config_.serial->write(data, len, &written);
    if (result == jihad::hal::HalStatus::OK && written == len) {
        ++status_.packets_tx;
        status_.status = result;
        return result;
    }
    status_.status = result == jihad::hal::HalStatus::OK
                         ? jihad::hal::HalStatus::BUSY
                         : result;
    return status_.status;
}

jihad::hal::HalStatus Rfd900xDriver::recv(std::uint8_t *buffer,
                                           std::size_t capacity,
                                           std::size_t *bytes_read) {
    if (bytes_read != nullptr) {
        *bytes_read = 0U;
    }
    if (!status_.connected) {
        return jihad::hal::HalStatus::NOT_INITIALIZED;
    }
    if (buffer == nullptr || capacity == 0U || bytes_read == nullptr) {
        status_.status = jihad::hal::HalStatus::INVALID_PARAM;
        return status_.status;
    }
    const auto result = config_.serial->read(buffer, capacity, bytes_read);
    if (*bytes_read > capacity) {
        *bytes_read = 0U;
        status_.status = jihad::hal::HalStatus::OVERFLOW_ERR;
        return status_.status;
    }
    if (result == jihad::hal::HalStatus::OK && bytes_read != nullptr &&
        *bytes_read > 0U) {
        ++status_.packets_rx;
        status_.last_rx_us = config_.timestamp != nullptr
                                 ? config_.timestamp(config_.timestamp_user)
                                 : 0U;
    }
    status_.status = result;
    return result;
}

jihad::hal::LinkStatus Rfd900xDriver::link_status() { return status_; }

jihad::hal::LinkRole Rfd900xDriver::role() const {
    return jihad::hal::LinkRole::TELEMETRY_DOWNLINK;
}

const char *Rfd900xDriver::name() const { return "rfd900x-uart"; }

} // namespace jihad::drivers::rfd900x
