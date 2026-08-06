// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_baro.hpp
// @req SR-HAL-002

#pragma once

#include <cmath>

#include "../hal/i_baro.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockBaro : public IBaro {
public:
    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true; return HalStatus::OK;
    }
    BaroSample read() override
    {
        BaroSample s = current_;
        if (!initialized_)                                  { s.status = HalStatus::NOT_INITIALIZED; return s; }
        if (has_fault(faults_, FaultMode::CONNECT_LOSS))    { s.status = HalStatus::DEVICE_ABSENT;   return s; }
        if (has_fault(faults_, FaultMode::TIMEOUT))         { s.status = HalStatus::TIMEOUT;         return s; }
        if (has_fault(faults_, FaultMode::CRC_ERROR))       { s.status = HalStatus::CRC_ERROR;       return s; }
        if (has_fault(faults_, FaultMode::STUCK))           { s = stuck_; s.status = HalStatus::OK;  return s; }
        if (has_fault(faults_, FaultMode::NAN_OUT))         { s.pressure_pa = s.temperature_c = std::nan(""); }
        s.sample_count = next_sample_count(sample_count_);
        s.status = HalStatus::OK; stuck_ = s; return s;
    }
    double      nominal_rate_hz() const override { return rate_hz_; }
    const char* name()             const override { return "mock-baro"; }

    void set_sample(const BaroSample& s) { current_ = s; }
    void set_rate(double hz)             { rate_hz_ = hz; }
    void set_fault(FaultMode m)          { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)        { faults_ = clear_fault_bits(faults_, m); }
    void clear_all_faults()              { faults_ = 0u; }

private:
    BaroSample current_ {};
    BaroSample stuck_ {};
    double rate_hz_ {50.0};
    uint32_t faults_ {0};
    uint32_t sample_count_ {0};
    bool initialized_ {false};
};

}  // namespace jihad::hal::mock
