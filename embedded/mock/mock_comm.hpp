// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_comm.hpp
// @req SR-HAL-002

#pragma once

#include <algorithm>
#include <cstring>
#include <deque>
#include <string>
#include <vector>

#include "../hal/i_comm.hpp"
#include "../hal/i_can_bus.hpp"
#include "../hal/i_serial.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockComm : public IComm {
public:
    explicit MockComm(LinkRole role = LinkRole::TELEMETRY_DOWNLINK) : role_(role) {}

    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        link_.connected = true;
        link_.status    = HalStatus::OK;
        return HalStatus::OK;
    }

    HalStatus send(const uint8_t* data, std::size_t len) override
    {
        if (has_fault(faults_, FaultMode::CONNECT_LOSS)) return HalStatus::DEVICE_ABSENT;
        if (has_fault(faults_, FaultMode::OVERFLOW))     return HalStatus::OVERFLOW_ERR;
        tx_.insert(tx_.end(), data, data + len);
        link_.packets_tx++;
        return HalStatus::OK;
    }

    HalStatus recv(uint8_t* buf, std::size_t cap, std::size_t* bytes_read) override
    {
        if (has_fault(faults_, FaultMode::CONNECT_LOSS)) {
            if (bytes_read) *bytes_read = 0;
            return HalStatus::DEVICE_ABSENT;
        }
        std::size_t n = std::min(cap, rx_.size());
        for (std::size_t i = 0; i < n; ++i) buf[i] = rx_.front(), rx_.pop_front();
        if (bytes_read) *bytes_read = n;
        if (n > 0) link_.packets_rx++;
        return HalStatus::OK;
    }

    LinkStatus link_status() override     { return link_; }
    LinkRole   role() const override      { return role_; }
    const char* name() const override     { return "mock-comm"; }

    // Test helpers
    void inject_rx(const uint8_t* data, std::size_t len) { rx_.insert(rx_.end(), data, data + len); }
    const std::vector<uint8_t>& tx_buffer() const        { return tx_; }
    void clear_tx()                                       { tx_.clear(); }
    void set_fault(FaultMode m)                           { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)                         { faults_ = clear_fault_bits(faults_, m); }

private:
    LinkRole role_;
    LinkStatus link_ {};
    std::deque<uint8_t> rx_;
    std::vector<uint8_t> tx_;
    uint32_t faults_ {0};
};

class MockCanBus : public ICanBus {
public:
    HalStatus init(uint32_t bitrate_bps) override
    {
        bitrate_ = bitrate_bps;
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true;
        return HalStatus::OK;
    }

    HalStatus send_frame(const CanFrame& f) override
    {
        if (!initialized_)                              return HalStatus::NOT_INITIALIZED;
        if (has_fault(faults_, FaultMode::CONNECT_LOSS))return HalStatus::DEVICE_ABSENT;
        if (has_fault(faults_, FaultMode::OVERFLOW))    return HalStatus::OVERFLOW_ERR;
        tx_.push_back(f);
        tx_count_++;
        return HalStatus::OK;
    }

    HalStatus recv_frame(CanFrame* out) override
    {
        if (!initialized_) return HalStatus::NOT_INITIALIZED;
        if (rx_.empty())   return HalStatus::TIMEOUT;
        if (out) *out = rx_.front();
        rx_.pop_front();
        rx_count_++;
        return HalStatus::OK;
    }

    HalStatus set_filter(uint32_t, uint32_t, bool) override { return HalStatus::OK; }

    uint32_t rx_count()    const override { return rx_count_; }
    uint32_t tx_count()    const override { return tx_count_; }
    uint32_t error_count() const override { return error_count_; }
    const char* name() const override { return "mock-can"; }

    void inject_rx(const CanFrame& f)            { rx_.push_back(f); }
    const std::vector<CanFrame>& tx_log() const  { return tx_; }
    void clear_tx_log()                          { tx_.clear(); }
    uint32_t bitrate() const                     { return bitrate_; }
    void set_fault(FaultMode m)                  { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)                { faults_ = clear_fault_bits(faults_, m); }

private:
    std::deque<CanFrame> rx_;
    std::vector<CanFrame> tx_;
    uint32_t bitrate_ {500000};
    uint32_t rx_count_ {0};
    uint32_t tx_count_ {0};
    uint32_t error_count_ {0};
    uint32_t faults_ {0};
    bool initialized_ {false};
};

class MockSerial : public ISerial {
public:
    HalStatus open(const char* port, const SerialConfig& cfg) override
    {
        port_ = port ? port : "";
        cfg_ = cfg;
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        open_ = true;
        return HalStatus::OK;
    }
    HalStatus close() override { open_ = false; return HalStatus::OK; }

    HalStatus write(const uint8_t* data, std::size_t len, std::size_t* written) override
    {
        if (!open_) { if (written) *written = 0; return HalStatus::NOT_INITIALIZED; }
        tx_.insert(tx_.end(), data, data + len);
        if (written) *written = len;
        return HalStatus::OK;
    }
    HalStatus read(uint8_t* buf, std::size_t cap, std::size_t* bytes_read) override
    {
        if (!open_) { if (bytes_read) *bytes_read = 0; return HalStatus::NOT_INITIALIZED; }
        std::size_t n = std::min(cap, rx_.size());
        for (std::size_t i = 0; i < n; ++i) buf[i] = rx_.front(), rx_.pop_front();
        if (bytes_read) *bytes_read = n;
        return HalStatus::OK;
    }
    std::size_t bytes_available() override { return rx_.size(); }
    bool is_open() const override          { return open_; }
    const char* name() const override      { return "mock-serial"; }

    void inject_rx(const uint8_t* data, std::size_t len) { rx_.insert(rx_.end(), data, data + len); }
    const std::vector<uint8_t>& tx_log() const           { return tx_; }
    void clear_tx_log()                                  { tx_.clear(); }
    void set_fault(FaultMode m)                          { faults_ = add_fault_bits(faults_, m); }

private:
    std::string port_;
    SerialConfig cfg_ {};
    std::deque<uint8_t> rx_;
    std::vector<uint8_t> tx_;
    uint32_t faults_ {0};
    bool open_ {false};
};

}  // namespace jihad::hal::mock
