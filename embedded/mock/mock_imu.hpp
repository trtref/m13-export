// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/mock/mock_imu.hpp — Configurable mock IMU for tests + offline parity.
// @req SR-HAL-002

#pragma once

#include <atomic>
#include <cmath>
#include <cstdint>
#include <limits>

#include "../hal/i_imu.hpp"
#include "mock_fault.hpp"

namespace jihad::hal::mock {

class MockIMU : public IIMU {
public:
    MockIMU() = default;
    ~MockIMU() override = default;

    HalStatus init() override
    {
        if (has_fault(faults_, FaultMode::NEVER_INIT)) {
            return HalStatus::NOT_INITIALIZED;
        }
        initialized_ = true;
        return HalStatus::OK;
    }

    ImuSample read() override
    {
        if (!initialized_ && !has_fault(faults_, FaultMode::CONNECT_LOSS)) {
            ImuSample s; s.status = HalStatus::NOT_INITIALIZED; return s;
        }
        if (has_fault(faults_, FaultMode::CONNECT_LOSS)) {
            ImuSample s; s.status = HalStatus::DEVICE_ABSENT; return s;
        }
        if (has_fault(faults_, FaultMode::TIMEOUT)) {
            ImuSample s; s.status = HalStatus::TIMEOUT; return s;
        }
        if (has_fault(faults_, FaultMode::CRC_ERROR)) {
            ImuSample s; s.status = HalStatus::CRC_ERROR; return s;
        }

        ImuSample s = current_;

        if (has_fault(faults_, FaultMode::STUCK)) {
            s = stuck_sample_;   // do not update counter
            s.status = HalStatus::OK;
            return s;
        }

        if (has_fault(faults_, FaultMode::NAN_OUT)) {
            // Use numeric_limits (constexpr in libc++/libstdc++) — Emscripten's
            // libc ``std::nan("")`` is not constexpr.
            constexpr double nan = std::numeric_limits<double>::quiet_NaN();
            s.gyro_rad_s = {nan, nan, nan};
            s.accel_m_s2 = {nan, nan, nan};
        }

        if (has_fault(faults_, FaultMode::OFFSET_BIAS)) {
            for (int i = 0; i < 3; ++i) {
                s.gyro_rad_s[i] += bias_gyro_[i];
                s.accel_m_s2[i] += bias_accel_[i];
            }
        }

        s.timestamp_us = current_time_us_;
        s.sample_count = ++counter_;
        s.status       = HalStatus::OK;

        // Latch first OK reading for STUCK mode.
        stuck_sample_ = s;
        return s;
    }

    double      nominal_rate_hz() const override { return rate_hz_; }
    const char* name()             const override { return "mock-imu"; }

    // -----------------------------------------------------------------------
    // Test controls
    // -----------------------------------------------------------------------
    void set_sample(const ImuSample& s)             { current_ = s; }
    void set_time_us(Timestamp ts)                  { current_time_us_ = ts; }
    void set_rate(double hz)                        { rate_hz_ = hz; }
    void set_fault(FaultMode m)                     { faults_ = add_fault_bits(faults_, m); }
    void clear_fault(FaultMode m)                   { faults_ = clear_fault_bits(faults_, m); }
    void clear_all_faults()                         { faults_ = 0u; }
    uint32_t faults() const                         { return faults_; }

    void set_bias(const std::array<double, 3>& g, const std::array<double, 3>& a)
    {
        bias_gyro_  = g;
        bias_accel_ = a;
    }

private:
    ImuSample current_ {};
    ImuSample stuck_sample_ {};
    Timestamp current_time_us_ {0};
    double    rate_hz_ {1000.0};
    uint32_t  counter_ {0};
    uint32_t  faults_ {0};
    bool      initialized_ {false};
    std::array<double, 3> bias_gyro_  {0, 0, 0};
    std::array<double, 3> bias_accel_ {0, 0, 0};
};

}  // namespace jihad::hal::mock
