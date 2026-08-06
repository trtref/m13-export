// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/adapter/gnc_pipeline_adapter.cpp
// @req SR-HAL-005
// @req SR-PER-005

#include "gnc_pipeline_adapter.hpp"

#include <algorithm>
#include <cmath>

#include "jihad/gnc/scheduler_air_data.hpp"

namespace jihad::adapter {

GncPipelineAdapter::GncPipelineAdapter(
    std::shared_ptr<gnc::NavigationBackend> nav,
    std::shared_ptr<gnc::GuidanceLaw>       guidance,
    std::shared_ptr<gnc::AutopilotBackend>  control,
    std::shared_ptr<gnc::ActuatorAllocator> allocation)
    : nav_(std::move(nav)),
      guid_(std::move(guidance)),
      ctrl_(std::move(control)),
      alloc_(std::move(allocation))
{
}

bus::PipelineHooks GncPipelineAdapter::hooks()
{
    bus::PipelineHooks h;
    h.update_nav       = &GncPipelineAdapter::update_nav_thunk;
    h.compute_guidance = &GncPipelineAdapter::compute_guidance_thunk;
    h.compute_control  = &GncPipelineAdapter::compute_control_thunk;
    h.allocate         = &GncPipelineAdapter::allocate_thunk;
    h.user_data        = this;
    return h;
}

// ---------------------------------------------------------------------------
// Static thunks → forward to member methods.
// ---------------------------------------------------------------------------

void GncPipelineAdapter::update_nav_thunk(const hal::ImuSample& imu,
                                           const hal::GpsFix&    gps,
                                           const hal::BaroSample& baro,
                                           void* ud)
{
    static_cast<GncPipelineAdapter*>(ud)->on_sensors_(imu, gps, baro);
}

void GncPipelineAdapter::compute_guidance_thunk(void* ud)
{
    static_cast<GncPipelineAdapter*>(ud)->on_guidance_();
}

void GncPipelineAdapter::compute_control_thunk(void* ud)
{
    static_cast<GncPipelineAdapter*>(ud)->on_control_();
}

void GncPipelineAdapter::allocate_thunk(hal::ServoCommand* out, void* ud)
{
    static_cast<GncPipelineAdapter*>(ud)->on_allocate_(out);
}

// ---------------------------------------------------------------------------
// Hook implementations
// ---------------------------------------------------------------------------

void GncPipelineAdapter::on_sensors_(const hal::ImuSample& imu,
                                      const hal::GpsFix&    /*gps*/,
                                      const hal::BaroSample& baro)
{
    if (!nav_) return;

    // Translate sample timestamp (µs) into the simulation time (s).
    if (imu.timestamp_us > 0) {
        sim_time_s_ = static_cast<double>(imu.timestamp_us) * 1e-6;
    }

    // Best-effort SimSnapshot from the sensor structs.  Phase 8 will replace
    // this passthrough with a real EKF that fuses GPS + Baro + IMU.  The
    // structure here merely keeps the pipeline running on `TruthNavigation`
    // and `NoisyTruthNavigation` style stacks.
    snap_.angular_velocity = gnc::StoredVec3(imu.gyro_rad_s[0],
                                              imu.gyro_rad_s[1],
                                              imu.gyro_rad_s[2]);
    snap_.accel_body       = gnc::StoredVec3(imu.accel_m_s2[0],
                                              imu.accel_m_s2[1],
                                              imu.accel_m_s2[2]);
    snap_.has_accel_body   = (imu.status == hal::HalStatus::OK);

    // Altitude from baro, if available — used only for altitude_km hint.
    if (baro.status == hal::HalStatus::OK) {
        snap_.altitude_km     = baro.altitude_m * 1e-3;
        snap_.has_altitude_km = true;
    }

    nav_state_ = nav_->update(sim_time_s_, snap_);
    nav_state_.flight_phase = phase_;
    nav_state_.previous_q_dynamic_pa =
        has_previous_scheduler_q_dynamic_pa_
            ? previous_scheduler_q_dynamic_pa_
            : 0.0;
    nav_state_.has_previous_q_dynamic_pa =
        has_previous_scheduler_q_dynamic_pa_;
    const double current_q_dynamic_pa =
        gnc::derive_scheduler_air_data(nav_state_).q_dynamic_pa;
    if (std::isfinite(current_q_dynamic_pa) &&
        current_q_dynamic_pa >= 0.0) {
        previous_scheduler_q_dynamic_pa_ = current_q_dynamic_pa;
        has_previous_scheduler_q_dynamic_pa_ = true;
    } else {
        previous_scheduler_q_dynamic_pa_ = 0.0;
        has_previous_scheduler_q_dynamic_pa_ = false;
    }
}

void GncPipelineAdapter::on_guidance_()
{
    if (!guid_) return;
    guidance_ = guid_->compute(nav_state_, target_, phase_);
}

void GncPipelineAdapter::on_control_()
{
    if (!ctrl_) return;
    control_ = ctrl_->compute(nav_state_, guidance_, phase_);
}

void GncPipelineAdapter::on_allocate_(hal::ServoCommand* out)
{
    if (!alloc_ || !out) return;
    actuator_ = alloc_->allocate(control_, nav_state_);

    // Convert 4-fin deflections (rad) into the HAL ServoCommand
    // (4 channels of fixed-rate angular position).
    out->timestamp_us = static_cast<hal::Timestamp>(sim_time_s_ * 1e6);
    out->angle_rad[0] = static_cast<double>(actuator_.fin_deflections[0]);
    out->angle_rad[1] = static_cast<double>(actuator_.fin_deflections[1]);
    out->angle_rad[2] = static_cast<double>(actuator_.fin_deflections[2]);
    out->angle_rad[3] = static_cast<double>(actuator_.fin_deflections[3]);
    servo_cmd_ = *out;

    ++cycle_;
}

}  // namespace jihad::adapter
