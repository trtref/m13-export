// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// @req SR-HW-MICOAIR-SENSOR-BUS-001 SR-DEP-001

#include "shared_spi_bus.hpp"

namespace jihad::boards::micoair_h743 {

using jihad::hal::HalStatus;

SharedSpiBus::SharedSpiBus(jihad::hal::ISpi* transport) noexcept
    : transport_{transport} {}

HalStatus SharedSpiBus::begin(SharedSpiEndpoint& endpoint) noexcept {
    if (transport_ == nullptr || !endpoint.configured_
        || endpoint.chip_select_ == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    std::uint32_t attempt = 0U;
    while (owned_.test_and_set(std::memory_order_acquire)) {
        ++attempt;
        if (attempt >= kAcquireAttempts) return HalStatus::TIMEOUT;
    }
    active_ = &endpoint;
    const auto opened = transport_->open(
        endpoint.device_, endpoint.mode_, endpoint.hz_, endpoint.bits_per_word_);
    if (opened != HalStatus::OK) {
        active_ = nullptr;
        owned_.clear(std::memory_order_release);
        return opened;
    }
    const auto selected = endpoint.chip_select_(true, endpoint.chip_select_user_);
    if (selected != HalStatus::OK) {
        static_cast<void>(
            endpoint.chip_select_(false, endpoint.chip_select_user_));
        active_ = nullptr;
        owned_.clear(std::memory_order_release);
    }
    return selected;
}

HalStatus SharedSpiBus::transfer(
    SharedSpiEndpoint& endpoint, const std::uint8_t* tx,
    std::uint8_t* rx, std::size_t size) noexcept {
    if (transport_ == nullptr || active_ != &endpoint) {
        return HalStatus::BUS_ERROR;
    }
    return transport_->transfer(tx, rx, size);
}

HalStatus SharedSpiBus::end(SharedSpiEndpoint& endpoint) noexcept {
    if (active_ != &endpoint || endpoint.chip_select_ == nullptr) {
        return HalStatus::BUS_ERROR;
    }
    const auto released = endpoint.chip_select_(false, endpoint.chip_select_user_);
    active_ = nullptr;
    owned_.clear(std::memory_order_release);
    return released;
}

SharedSpiEndpoint::SharedSpiEndpoint(
    SharedSpiBus* bus, const char* endpoint_name,
    SharedSpiChipSelect chip_select, void* chip_select_user) noexcept
    : bus_{bus}, endpoint_name_{endpoint_name}, chip_select_{chip_select},
      chip_select_user_{chip_select_user} {}

HalStatus SharedSpiEndpoint::open(
    const char* device, jihad::hal::SpiMode mode,
    std::uint32_t hz, std::uint8_t bits_per_word) {
    if (bus_ == nullptr || device == nullptr || hz == 0U
        || (bits_per_word != 8U && bits_per_word != 16U)) {
        return HalStatus::INVALID_PARAM;
    }
    device_ = device;
    mode_ = mode;
    hz_ = hz;
    bits_per_word_ = bits_per_word;
    configured_ = true;
    return HalStatus::OK;
}

HalStatus SharedSpiEndpoint::close() {
    configured_ = false;
    return HalStatus::OK;
}

HalStatus SharedSpiEndpoint::transfer(
    const std::uint8_t* tx, std::uint8_t* rx, std::size_t size) {
    return bus_ == nullptr ? HalStatus::NOT_INITIALIZED
                           : bus_->transfer(*this, tx, rx, size);
}

HalStatus SharedSpiEndpoint::assert_cs() {
    return bus_ == nullptr ? HalStatus::NOT_INITIALIZED : bus_->begin(*this);
}

HalStatus SharedSpiEndpoint::release_cs() {
    return bus_ == nullptr ? HalStatus::NOT_INITIALIZED : bus_->end(*this);
}

}  // namespace jihad::boards::micoair_h743
