// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_pyro.hpp — 8-channel mock pyrotechnic controller.
// @req SR-HAL-002

#pragma once

#include <array>

#include "../hal/i_pyro.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockPyro : public IPyro {
public:
    static constexpr unsigned kChannels = 8;

    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true;
        for (unsigned i = 0; i < kChannels; ++i) {
            channels_[i].channel_id = static_cast<uint8_t>(i);
            channels_[i].continuity_ok = true;
            channels_[i].status = HalStatus::OK;
        }
        return HalStatus::OK;
    }

    unsigned num_channels() const override { return kChannels; }

    HalStatus arm(uint8_t ch) override
    {
        if (!initialized_)        return HalStatus::NOT_INITIALIZED;
        if (ch >= kChannels)      return HalStatus::INVALID_PARAM;
        channels_[ch].armed = true;
        return HalStatus::OK;
    }

    HalStatus disarm(uint8_t ch) override
    {
        if (!initialized_)        return HalStatus::NOT_INITIALIZED;
        if (ch >= kChannels)      return HalStatus::INVALID_PARAM;
        channels_[ch].armed = false;
        return HalStatus::OK;
    }

    HalStatus fire(uint8_t ch) override
    {
        if (!initialized_)               return HalStatus::NOT_INITIALIZED;
        if (ch >= kChannels)             return HalStatus::INVALID_PARAM;
        if (!channels_[ch].armed)        return HalStatus::INVALID_PARAM;
        channels_[ch].fired = true;
        return HalStatus::OK;
    }

    PyroChannelStatus status(uint8_t ch) override
    {
        if (ch >= kChannels) {
            PyroChannelStatus s; s.status = HalStatus::INVALID_PARAM; return s;
        }
        return channels_[ch];
    }

    const char* name() const override { return "mock-pyro"; }

    void set_fault(FaultMode m)        { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)      { faults_ = clear_fault_bits(faults_, m); }

private:
    std::array<PyroChannelStatus, kChannels> channels_ {};
    uint32_t faults_ {0};
    bool initialized_ {false};
};

}  // namespace jihad::hal::mock
