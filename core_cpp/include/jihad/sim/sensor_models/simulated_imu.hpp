// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// jihad/sim/sensor_models/simulated_imu.hpp — IIMU adapter for simulation.
//
//
// J-R7.9.6 — Wraps ImuModel (sim-only noise corruption) inside the
// production IIMU interface so that EKF / NavigationBackend consumers
// see the SAME read() API whether running on real hardware (Bmi088Driver)
// or in simulation (SimulatedImu). The adapter is NOT a driver — it
// never touches SPI/I2C. It reads truth state injected by the
// ClosedLoopRunner each tick and returns a corrupted hal::ImuSample.
//
// RNG contract (Rule #20): the caller-owned std::mt19937_64 is passed
// at construction and stored by reference. The adapter advances it by
// exactly 6 calls per read() (gyro x/y/z then accel x/y/z) — same
// parity as ImuModel::corrupt().
//
// @req SR-SIM-SENSOR-IMU-002 (J-R7.9.6 — unified IIMU interface)

#pragma once

#include "jihad/sim/sensor_models/imu_model.hpp"
#include "hal/i_imu.hpp"

#include <limits>
#include <random>

namespace jihad::sim::sensor_models {

// SimulatedImu — IIMU adapter that wraps ImuModel.
//
// Usage (in ClosedLoopRunner::step):
//   1. sim_imu.set_truth(accel_body, omega_body, sim_time_us);
//   2. hal::ImuSample s = sim_imu.read();  // corrupts + maps to HAL type
//
// The EKF sees hal::ImuSample — identical to what Bmi088Driver returns.
class SimulatedImu : public hal::IIMU {
public:
    SimulatedImu(ImuConfig cfg, std::mt19937_64& rng, double rate_hz = 1000.0);
    ~SimulatedImu() override = default;

    // J-FAULT.2.1 (collateral fix) — SimulatedImu wraps an ImuModel which
    // holds unique_ptr<I*FaultInjector> members since J-FAULT.1.5. The
    // implicit copy/move semantics became deleted by chain when ImuModel
    // adopted unique_ptr. Declare move-only explicitly to fix the pre-
    // existing `error: use of deleted function SimulatedImu(const &)`
    // surfaced by test_simulated_imu.cpp::make_clean_imu (returns by
    // value → needs at minimum a move ctor).
    SimulatedImu(const SimulatedImu&) = delete;
    SimulatedImu& operator=(const SimulatedImu&) = delete;
    SimulatedImu(SimulatedImu&&) noexcept = default;
    SimulatedImu& operator=(SimulatedImu&&) noexcept = default;

    hal::HalStatus init() override;
    hal::ImuSample read() override;
    double nominal_rate_hz() const override;
    const char* name() const override;

    // Inject truth state for the current tick. Must be called BEFORE
    // read() each tick. accel and gyro are body-frame truth values.
    // Temperature defaults to 25 °C to keep J-R7.9.6 callers bit-
    // identical; pass a real T to exercise drift behaviour.
    void set_truth(const Vector3& accel_truth,
                   const Vector3& gyro_truth,
                   hal::Timestamp sim_time_us,
                   Scalar          temperature_c = 25.0);

    // J-R7.9.4 — opt-in sensor fault injection (Stage 3.1 wizard). The
    // ClosedLoopRunner toggles these per tick from the active fault windows;
    // both default to inert so a fault-free run is BIT-IDENTICAL (Rule #20):
    // ``corrupt()`` still draws exactly 6 gauss per read regardless of the
    // fault state, faults only post-process the corrupted output.
    //
    // ``set_gyro_stuck`` freezes the gyro OUTPUT on one axis at the value it
    // held the first read after the stick engaged (a frozen output register —
    // the textbook "stuck" fault). ``axis`` is 0/1/2; an out-of-range axis or
    // ``active=false`` clears the latch so a later re-engage recaptures.
    void set_gyro_stuck(int axis, bool active) noexcept;

    // ``set_saturation`` clips the corrupted accel + gyro components to
    // ±limit during the fault window (the sensor railed at its dynamic range).
    // Limits are non-negative magnitudes; +inf (the default) is a no-op clip.
    void set_saturation(bool active,
                        Scalar accel_limit_mps2,
                        Scalar gyro_limit_rps) noexcept;

    const ImuModel& model() const noexcept { return model_; }
    std::uint64_t imu_saturate_window_samples() const noexcept {
        return model_.imu_saturate_window_samples();
    }
    std::uint64_t imu_saturate_clipped_samples() const noexcept {
        return model_.imu_saturate_clipped_samples();
    }
    std::uint64_t imu_saturate_clipped_components() const noexcept {
        return model_.imu_saturate_clipped_components();
    }
    Scalar imu_saturate_max_clip_delta() const noexcept {
        return model_.imu_saturate_max_clip_delta();
    }
    std::uint64_t imu_bias_walk_window_samples() const noexcept {
        return model_.imu_bias_walk_window_samples();
    }
    std::uint64_t imu_bias_walk_changed_samples() const noexcept {
        return model_.imu_bias_walk_changed_samples();
    }
    Scalar imu_bias_walk_max_abs_offset() const noexcept {
        return model_.imu_bias_walk_max_abs_offset();
    }

private:
    ImuModel model_;
    std::mt19937_64& rng_;
    double rate_hz_;
    bool initialized_ = false;

    Vector3 accel_truth_ = Vector3::Zero();
    Vector3 gyro_truth_  = Vector3::Zero();
    hal::Timestamp sim_time_us_ = 0;
    Scalar         temperature_c_ = 25.0;
    hal::Timestamp last_read_time_us_ = 0;
    bool have_last_read_time_ = false;
    uint32_t counter_ = 0;

    // Fault state (J-R7.9.4) — all inert by default (Rule #20 bit-exactness).
    bool   gyro_stuck_active_   = false;
    int    gyro_stuck_axis_     = -1;
    bool   gyro_stuck_captured_ = false;
    Scalar gyro_stuck_value_    = 0.0;
    bool   sat_active_          = false;
    Scalar sat_accel_limit_     = std::numeric_limits<Scalar>::infinity();
    Scalar sat_gyro_limit_      = std::numeric_limits<Scalar>::infinity();
};

}  // namespace jihad::sim::sensor_models
