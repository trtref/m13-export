// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_lowlevel.hpp — Mocks for ISpi, IGpio, IAdc, ITimer.
// @req SR-HAL-002

#pragma once

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstring>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

#include "../hal/i_adc.hpp"
#include "../hal/i_gpio.hpp"
#include "../hal/i_spi.hpp"
#include "../hal/i_timer.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockSpi : public ISpi {
public:
    HalStatus open(const char* device, SpiMode mode, uint32_t hz, uint8_t bits_per_word) override
    {
        device_ = device ? device : ""; mode_ = mode; hz_ = hz; bits_ = bits_per_word;
        open_ = true;
        return HalStatus::OK;
    }
    HalStatus close() override { open_ = false; return HalStatus::OK; }

    HalStatus transfer(const uint8_t* tx, uint8_t* rx, std::size_t len) override
    {
        if (!open_) return HalStatus::NOT_INITIALIZED;
        if (tx) tx_log_.insert(tx_log_.end(), tx, tx + len);
        if (rx) {
            std::size_t n = std::min(len, rx_queue_.size());
            for (std::size_t i = 0; i < n; ++i) rx[i] = rx_queue_.front(), rx_queue_.erase(rx_queue_.begin());
            for (std::size_t i = n; i < len; ++i) rx[i] = 0;
        }
        return HalStatus::OK;
    }

    HalStatus assert_cs() override { cs_asserted_ = true; return HalStatus::OK; }
    HalStatus release_cs() override { cs_asserted_ = false; return HalStatus::OK; }

    bool is_open() const override     { return open_; }
    const char* name() const override { return "mock-spi"; }

    // Test helpers
    void queue_rx(const uint8_t* data, std::size_t len) { rx_queue_.insert(rx_queue_.end(), data, data + len); }
    const std::vector<uint8_t>& tx_log() const { return tx_log_; }
    void clear_tx_log() { tx_log_.clear(); }
    bool cs_asserted() const { return cs_asserted_; }

private:
    std::string device_;
    SpiMode mode_ {SpiMode::MODE_0};
    uint32_t hz_ {1000000};
    uint8_t bits_ {8};
    std::vector<uint8_t> tx_log_;
    std::vector<uint8_t> rx_queue_;
    bool open_ {false};
    bool cs_asserted_ {false};
};

class MockGpio : public IGpio {
public:
    HalStatus configure(uint32_t pin, GpioDirection dir, GpioPull pull) override
    {
        pin_dir_[pin]  = dir;
        pin_pull_[pin] = pull;
        return HalStatus::OK;
    }
    HalStatus set(uint32_t pin, bool level) override
    {
        if (pin_dir_[pin] != GpioDirection::OUTPUT) return HalStatus::INVALID_PARAM;
        pin_state_[pin] = level;
        return HalStatus::OK;
    }
    HalStatus get(uint32_t pin, bool* out) override
    {
        if (out) *out = pin_state_[pin];
        return HalStatus::OK;
    }
    HalStatus toggle(uint32_t pin) override
    {
        if (pin_dir_[pin] != GpioDirection::OUTPUT) return HalStatus::INVALID_PARAM;
        pin_state_[pin] = !pin_state_[pin];
        return HalStatus::OK;
    }
    HalStatus register_interrupt(uint32_t pin, GpioEdge edge,
                                 GpioCallback cb, void* user_data) override
    {
        irq_[pin] = {edge, cb, user_data};
        return HalStatus::OK;
    }
    HalStatus unregister_interrupt(uint32_t pin) override
    {
        irq_.erase(pin);
        return HalStatus::OK;
    }
    const char* name() const override { return "mock-gpio"; }

    // Test helpers — drive a pin transition through the registered ISR.
    void simulate_edge(uint32_t pin, GpioEdge edge)
    {
        auto it = irq_.find(pin);
        if (it != irq_.end() && it->second.cb &&
            (it->second.edge == edge || it->second.edge == GpioEdge::BOTH)) {
            it->second.cb(pin, it->second.user_data);
        }
    }

private:
    struct IrqEntry { GpioEdge edge; GpioCallback cb; void* user_data; };
    std::unordered_map<uint32_t, GpioDirection> pin_dir_;
    std::unordered_map<uint32_t, GpioPull>      pin_pull_;
    std::unordered_map<uint32_t, bool>          pin_state_;
    std::unordered_map<uint32_t, IrqEntry>      irq_;
};

class MockAdc : public IAdc {
public:
    HalStatus init() override { return HalStatus::OK; }

    HalStatus read_voltage(uint8_t channel, double* out) override
    {
        if (channel >= num_channels()) return HalStatus::INVALID_PARAM;
        if (out) *out = volts_[channel];
        return HalStatus::OK;
    }
    HalStatus read_raw(uint8_t channel, uint32_t* out) override
    {
        if (channel >= num_channels()) return HalStatus::INVALID_PARAM;
        if (out) *out = static_cast<uint32_t>(volts_[channel] / v_ref() * ((1u << res_) - 1));
        return HalStatus::OK;
    }
    unsigned    num_channels() const override { return 8; }
    double      v_ref() const override { return 3.3; }
    unsigned    resolution_bits() const override { return res_; }
    const char* name() const override { return "mock-adc"; }

    void set_voltage(uint8_t ch, double v) { volts_[ch] = v; }

private:
    double volts_[8] {0, 0, 0, 0, 0, 0, 0, 0};
    unsigned res_ {12};
};

class MockTimer : public ITimer {
public:
    HalStatus init() override { return HalStatus::OK; }

    Timestamp now_us() override
    {
        if (forced_time_us_ != 0) return forced_time_us_;
        using namespace std::chrono;
        return static_cast<Timestamp>(
            duration_cast<microseconds>(steady_clock::now().time_since_epoch()).count());
    }

    HalStatus sleep_us(uint64_t duration_us) override
    {
        std::this_thread::sleep_for(std::chrono::microseconds(duration_us));
        return HalStatus::OK;
    }

    HalStatus set_periodic(uint64_t, PeriodicCallback, void*) override
    {
        return HalStatus::NOT_SUPPORTED;
    }
    HalStatus cancel_periodic() override { return HalStatus::NOT_SUPPORTED; }

    const char* name() const override { return "mock-timer"; }

    // Test override — pin time at a value (0 = use steady_clock).
    void force_time_us(Timestamp t) { forced_time_us_ = t; }
    void advance_time_us(uint64_t d) { forced_time_us_ += d; }

private:
    Timestamp forced_time_us_ {0};
};

}  // namespace jihad::hal::mock
