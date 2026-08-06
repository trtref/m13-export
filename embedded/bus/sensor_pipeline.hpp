// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/bus/sensor_pipeline.hpp — Direct-call hot path for the GNC loop.
// @req SR-HAL-005
// @req SR-TIM-001
//
// This is the *real-time* path:
//
//   IMU.read()  →  EKF.update()  →  Guidance.compute()  →  Control.compute()
//   →  Allocation.allocate()  →  Servo.write()
//
// Single thread, zero allocation, zero locking, zero virtual indirection
// beyond the HAL boundary itself.  The pipeline is a concrete class
// (not a template) holding raw pointers to the HAL implementations + the
// GNC modules; callers run `step()` once per scheduler tick.
//
// Phase 6 only wires up the *plumbing*; the GNC module hooks (EKF /
// guidance / control / allocation) come from `core_cpp/` in Phase 4 and
// are referenced via lightweight callbacks so this file does not pull in
// Eigen during HAL-only builds.

#pragma once

#include <cstdint>

#include "../hal/hal_factory.hpp"

namespace jihad::bus {

// Hooks invoked inside step().  Each one receives a pointer to the latest
// HAL outputs/inputs so the pipeline owns no buffers other than the
// transient command structs.
//
// All callbacks must be **non-blocking** and **bounded**.  They run in
// the hot path; any allocation, mutex wait, or unbounded loop violates
// the real-time contract.
struct PipelineHooks {
    // EKF / Nav update — gets the latest IMU + GPS + Baro samples.
    void (*update_nav)(const jihad::hal::ImuSample&,
                       const jihad::hal::GpsFix&,
                       const jihad::hal::BaroSample&,
                       void* user_data) {nullptr};

    // Guidance — produces target attitude / accelerations.  May read
    // user-state via `user_data`.
    void (*compute_guidance)(void* user_data) {nullptr};

    // Inner-loop control.
    void (*compute_control)(void* user_data) {nullptr};

    // Actuator allocator → ServoCommand.
    void (*allocate)(jihad::hal::ServoCommand* out_cmd, void* user_data) {nullptr};

    void* user_data {nullptr};
};

class SensorPipeline {
public:
    explicit SensorPipeline(jihad::hal::HalBundle& hal) : hal_(hal) {}

    void set_hooks(const PipelineHooks& h) { hooks_ = h; }

    // Single tick.  Returns the cycle count and last status; never throws.
    struct StepResult {
        uint64_t cycle;
        jihad::hal::HalStatus status;
        jihad::hal::Timestamp t_us;
    };

    StepResult step()
    {
        StepResult r {++cycle_, jihad::hal::HalStatus::OK, 0};

        if (hal_.timer) r.t_us = hal_.timer->now_us();

        // 1. Sensor reads (direct, no copy across thread boundaries).
        jihad::hal::ImuSample  imu  = hal_.imu  ? hal_.imu->read()  : jihad::hal::ImuSample{};
        jihad::hal::GpsFix     gps  = hal_.gps  ? hal_.gps->read()  : jihad::hal::GpsFix{};
        jihad::hal::BaroSample baro = hal_.baro ? hal_.baro->read() : jihad::hal::BaroSample{};

        // 2. Nav / Guidance / Control via user-supplied hooks.
        if (hooks_.update_nav)       hooks_.update_nav(imu, gps, baro, hooks_.user_data);
        if (hooks_.compute_guidance) hooks_.compute_guidance(hooks_.user_data);
        if (hooks_.compute_control)  hooks_.compute_control(hooks_.user_data);

        // 3. Allocator → servo command.
        jihad::hal::ServoCommand cmd {};
        cmd.timestamp_us = r.t_us;
        if (hooks_.allocate)         hooks_.allocate(&cmd, hooks_.user_data);

        // 4. Servo write (back into the HAL).
        if (hal_.servo) {
            r.status = hal_.servo->write(cmd);
        }
        return r;
    }

    uint64_t cycle() const { return cycle_; }

private:
    jihad::hal::HalBundle& hal_;
    PipelineHooks          hooks_;
    uint64_t               cycle_ {0};
};

}  // namespace jihad::bus
