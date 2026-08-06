// SPDX-License-Identifier: Apache-2.0
// jihad/sim/sensor_models/simulated_imu.cpp — SimulatedImu implementation.
//
// CATEGORY: design_only
// @req SR-SIM-SENSOR-IMU-002

#include "jihad/sim/sensor_models/simulated_imu.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::sim::sensor_models {

namespace {
// Clip x to [-limit, +limit]. A non-finite or infinite limit is a no-op
// (the saturation fault is inert unless a finite rail was supplied). NaN-safe:
// std::clamp on a NaN x would be UB, so guard finiteness first (Rule #12).
Scalar clip_symmetric(Scalar x, Scalar limit) noexcept {
    if (!(std::isfinite(limit)) || limit <= Scalar{0}) return x;
    if (!std::isfinite(x)) return x;
    return std::clamp(x, -limit, limit);
}
}  // namespace

SimulatedImu::SimulatedImu(ImuConfig cfg, std::mt19937_64& rng, double rate_hz)
    : model_(cfg, rng), rng_(rng), rate_hz_(rate_hz) {}

hal::HalStatus SimulatedImu::init() {
    initialized_ = true;
    return hal::HalStatus::OK;
}

hal::ImuSample SimulatedImu::read() {
    hal::ImuSample out;
    if (!initialized_) {
        out.status = hal::HalStatus::NOT_INITIALIZED;
        return out;
    }

    // PARITY (J-R7.20.1): pass temperature_c_ into the corrupt overload.
    // When callers leave temperature_c_ = 25 °C (default) AND the
    // ImuConfig drift coefficients are zero (also default), the output
    // is bit-identical to the J-R7.9.6 path. Verified via the
    // ImuModelParity baseline anchor test (test_sim_sensor_models.cpp).
    Scalar sample_dt_s = Scalar{0.0};
    if (have_last_read_time_ && sim_time_us_ >= last_read_time_us_) {
        sample_dt_s = static_cast<Scalar>(sim_time_us_ - last_read_time_us_) *
                      Scalar{1e-6};
    }
    if (sample_dt_s > Scalar{0.0}) {
        model_.step_bias_random_walk(sample_dt_s, rng_);
    }
    const Scalar t_now_s = static_cast<Scalar>(sim_time_us_) * Scalar{1e-6};
    const auto corrupted = model_.corrupt(
        accel_truth_, gyro_truth_, temperature_c_, sample_dt_s, t_now_s, rng_);
    last_read_time_us_ = sim_time_us_;
    have_last_read_time_ = true;

    // Fault post-processing (J-R7.9.4). corrupt() ALWAYS ran above (6 gauss
    // draws) so the RNG sequence — and therefore a fault-free run — is bit-
    // identical regardless of the fault state (Rule #20). Faults only rewrite
    // the output below.
    Scalar gyro[3]  = {corrupted.gyro(0),  corrupted.gyro(1),  corrupted.gyro(2)};
    Scalar accel[3] = {corrupted.accel(0), corrupted.accel(1), corrupted.accel(2)};

    // Saturation: rail the sensor at ±limit (the chip's dynamic range).
    if (sat_active_) {
        for (int i = 0; i < 3; ++i) {
            accel[i] = clip_symmetric(accel[i], sat_accel_limit_);
            gyro[i]  = clip_symmetric(gyro[i],  sat_gyro_limit_);
        }
    }

    // Gyro stuck: freeze ONE axis' output register at the value it held the
    // first read after the stick engaged. Capture is post-saturation so the
    // frozen value is a physically realisable reading.
    if (gyro_stuck_active_ && gyro_stuck_axis_ >= 0 && gyro_stuck_axis_ < 3) {
        if (!gyro_stuck_captured_) {
            gyro_stuck_value_ = gyro[gyro_stuck_axis_];
            gyro_stuck_captured_ = true;
        }
        gyro[gyro_stuck_axis_] = gyro_stuck_value_;
    }

    out.gyro_rad_s  = {gyro[0],  gyro[1],  gyro[2]};
    out.accel_m_s2  = {accel[0], accel[1], accel[2]};
    out.temperature_c = temperature_c_;
    out.timestamp_us  = sim_time_us_;
    out.sample_count  = ++counter_;
    out.status        = hal::HalStatus::OK;

    return out;
}

double SimulatedImu::nominal_rate_hz() const { return rate_hz_; }

const char* SimulatedImu::name() const { return "sim-imu"; }

void SimulatedImu::set_truth(const Vector3& accel_truth,
                             const Vector3& gyro_truth,
                             hal::Timestamp sim_time_us,
                             Scalar         temperature_c) {
    accel_truth_   = accel_truth;
    gyro_truth_    = gyro_truth;
    sim_time_us_   = sim_time_us;
    temperature_c_ = temperature_c;
}

void SimulatedImu::set_gyro_stuck(int axis, bool active) noexcept {
    const bool valid = active && axis >= 0 && axis < 3;
    if (!valid) {
        // Disengaged (or invalid axis) ⇒ clear the latch so a later re-engage
        // recaptures a fresh frozen value rather than re-using a stale one.
        gyro_stuck_active_ = false;
        gyro_stuck_captured_ = false;
        gyro_stuck_axis_ = -1;
        return;
    }
    if (gyro_stuck_axis_ != axis) {
        // Switched axis ⇒ recapture on the next read.
        gyro_stuck_captured_ = false;
    }
    gyro_stuck_active_ = true;
    gyro_stuck_axis_ = axis;
}

void SimulatedImu::set_saturation(bool active,
                                  Scalar accel_limit_mps2,
                                  Scalar gyro_limit_rps) noexcept {
    sat_active_ = active;
    sat_accel_limit_ = accel_limit_mps2;
    sat_gyro_limit_ = gyro_limit_rps;
}

}  // namespace jihad::sim::sensor_models
