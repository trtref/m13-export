// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_seeker.hpp — Mock seeker (IR / RF / camera / laser, fixed or gimballed).
// @req SR-HAL-002

#pragma once

#include <cmath>

#include "../hal/i_seeker.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockSeeker : public ISeeker {
public:
    explicit MockSeeker(SeekerType t = SeekerType::IR, bool gimbal = true)
        : type_(t), gimballed_(gimbal) {}

    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) return HalStatus::NOT_INITIALIZED;
        initialized_ = true;
        return HalStatus::OK;
    }

    SeekerFrame read() override
    {
        SeekerFrame f = current_;
        f.type      = type_;
        f.gimballed = gimballed_;
        f.mode      = mode_;

        if (!initialized_)                                  { f.status = HalStatus::NOT_INITIALIZED; return f; }
        if (has_fault(faults_, FaultMode::CONNECT_LOSS))    { f.status = HalStatus::DEVICE_ABSENT;   return f; }
        if (has_fault(faults_, FaultMode::TIMEOUT))         { f.status = HalStatus::TIMEOUT;         return f; }
        if (has_fault(faults_, FaultMode::CRC_ERROR))       { f.status = HalStatus::CRC_ERROR;       return f; }
        if (has_fault(faults_, FaultMode::STUCK))           { f = stuck_; f.status = HalStatus::OK;  return f; }
        if (has_fault(faults_, FaultMode::NAN_OUT)) {
            const double nan = std::nan("");
            f.los_az_rad = f.los_el_rad = nan;
            f.los_az_rate_rad_s = f.los_el_rate_rad_s = nan;
        }
        f.status = HalStatus::OK; stuck_ = f; return f;
    }

    HalStatus set_gimbal_command(const GimbalCommand& cmd) override
    {
        if (!gimballed_) return HalStatus::NOT_SUPPORTED;
        last_cmd_ = cmd;
        return HalStatus::OK;
    }

    HalStatus set_mode(SeekerMode mode) override { mode_ = mode; return HalStatus::OK; }

    SeekerType  type()         const override { return type_; }
    bool        is_gimballed() const override { return gimballed_; }
    double      nominal_rate_hz() const override { return rate_hz_; }
    const char* name()             const override { return "mock-seeker"; }

    void set_frame(const SeekerFrame& f) { current_ = f; }
    void set_rate(double hz)             { rate_hz_ = hz; }
    void set_fault(FaultMode m)          { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)        { faults_ = clear_fault_bits(faults_, m); }
    void clear_all_faults()              { faults_ = 0u; }
    GimbalCommand last_command() const   { return last_cmd_; }

private:
    SeekerFrame current_ {};
    SeekerFrame stuck_ {};
    GimbalCommand last_cmd_ {};
    SeekerType type_ {SeekerType::IR};
    SeekerMode mode_ {SeekerMode::OFF};
    bool gimballed_ {true};
    double rate_hz_ {50.0};
    uint32_t faults_ {0};
    bool initialized_ {false};
};

}  // namespace jihad::hal::mock
