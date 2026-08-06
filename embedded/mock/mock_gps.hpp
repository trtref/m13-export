// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_gps.hpp — Mock GPS with fault injection.
// @req SR-HAL-002

#pragma once

#include "../hal/i_gps.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockGPS : public IGPS {
public:
    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true;
        return HalStatus::OK;
    }

    GpsFix read() override
    {
        if (!initialized_)                                  return blocked_(HalStatus::NOT_INITIALIZED);
        if (has_fault(faults_, FaultMode::CONNECT_LOSS))    return blocked_(HalStatus::DEVICE_ABSENT);
        if (has_fault(faults_, FaultMode::TIMEOUT))         return blocked_(HalStatus::TIMEOUT);
        if (has_fault(faults_, FaultMode::CRC_ERROR))       return blocked_(HalStatus::CRC_ERROR);

        GpsFix f = current_;
        if (has_fault(faults_, FaultMode::STUCK)) {
            f = stuck_;
            f.status = HalStatus::OK;
            return f;
        }
        if (has_fault(faults_, FaultMode::NAN_OUT)) {
            const double nan = std::nan("");
            f.lat_deg = f.lon_deg = f.alt_msl_m = nan;
        }
        f.status = HalStatus::OK;
        stuck_ = f;
        return f;
    }

    double      nominal_rate_hz() const override { return rate_hz_; }
    const char* name()             const override { return "mock-gps"; }

    void set_fix(const GpsFix& f) { current_ = f; }
    void set_rate(double hz)      { rate_hz_ = hz; }
    void set_fault(FaultMode m)   { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m) { faults_ = clear_fault_bits(faults_, m); }
    void clear_all_faults()       { faults_ = 0u; }
    uint32_t faults() const       { return faults_; }

private:
    GpsFix blocked_(HalStatus s) { GpsFix f; f.status = s; return f; }

    GpsFix current_ {};
    GpsFix stuck_ {};
    double rate_hz_ {10.0};
    uint32_t faults_ {0};
    bool initialized_ {false};
};

}  // namespace jihad::hal::mock
