// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/ideal_imu.hpp — IIMU that passes truth through.
//
//
// J-R7.9.6 — Zero-noise IIMU for TruthNavigation and debug scenarios.
// Returns exactly the injected truth with no bias or noise. Useful for:
//   - TruthNavigation backend (needs IIMU but no corruption)
//   - Isolating GNC bugs (remove sensor noise from the equation)
//   - Parity tests against known ground truth
//
// @req SR-SIM-SENSOR-IMU-002 (J-R7.9.6 — unified IIMU interface)

#pragma once

#include "jihad/common/types.hpp"
#include "hal/i_imu.hpp"

namespace jihad::sim::sensor_models {

class IdealImu : public hal::IIMU {
public:
    explicit IdealImu(double rate_hz = 1000.0) : rate_hz_(rate_hz) {}
    ~IdealImu() override = default;

    hal::HalStatus init() override {
        initialized_ = true;
        return hal::HalStatus::OK;
    }

    hal::ImuSample read() override {
        hal::ImuSample out;
        if (!initialized_) {
            out.status = hal::HalStatus::NOT_INITIALIZED;
            return out;
        }
        out.gyro_rad_s    = {gyro_truth_(0), gyro_truth_(1), gyro_truth_(2)};
        out.accel_m_s2    = {accel_truth_(0), accel_truth_(1), accel_truth_(2)};
        out.temperature_c = 25.0;
        out.timestamp_us  = sim_time_us_;
        out.sample_count  = ++counter_;
        out.status        = hal::HalStatus::OK;
        return out;
    }

    double nominal_rate_hz() const override { return rate_hz_; }
    const char* name() const override { return "ideal-imu"; }

    void set_truth(const Vector3& accel_truth,
                   const Vector3& gyro_truth,
                   hal::Timestamp sim_time_us) {
        accel_truth_ = accel_truth;
        gyro_truth_  = gyro_truth;
        sim_time_us_ = sim_time_us;
    }

private:
    double rate_hz_;
    bool initialized_ = false;
    Vector3 accel_truth_ = Vector3::Zero();
    Vector3 gyro_truth_  = Vector3::Zero();
    hal::Timestamp sim_time_us_ = 0;
    uint32_t counter_ = 0;
};

}  // namespace jihad::sim::sensor_models
