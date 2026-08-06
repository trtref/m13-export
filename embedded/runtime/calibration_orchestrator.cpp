// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/calibration_orchestrator.cpp
// @req SR-CAL-001
// J-R2.3.10 — see header for design notes.

#include "jihad/runtime/calibration_orchestrator.hpp"

#include "hal/i_mag.hpp"      // for jihad::hal::IMag (full def)
#include "hal/hal_types.hpp"  // for HalStatus / MagSample

#include <algorithm>
#include <cmath>
#include <vector>

namespace jihad::runtime {

const char* phase_label(CalPhase phase) noexcept {
    switch (phase) {
        case CalPhase::IDLE:   return "idle";
        case CalPhase::GYRO:   return "gyro";
        case CalPhase::ACCEL:  return "accel";
        case CalPhase::MAG:    return "mag";
        case CalPhase::DONE:   return "done";
        case CalPhase::FAILED: return "failed";
    }
    return "?";
}

CalibrationOrchestrator::CalibrationOrchestrator(CalibrationOrchestratorConfig cfg)
    : cfg_(cfg),
      still_(cfg.still),
      orient_(cfg.orient) {
    reset_phase_buffers_();
}

// ─────────────────────────────────────────────────────────────────────
// Phase transitions
// ─────────────────────────────────────────────────────────────────────
bool CalibrationOrchestrator::start_gyro(Scalar now_s) noexcept {
    if (imu_source_ == nullptr) return false;
    reset_phase_buffers_();
    phase_           = CalPhase::GYRO;
    phase_started_s_ = now_s;
    last_sample_s_   = now_s;
    still_           = StillDetector(cfg_.still);
    return true;
}

bool CalibrationOrchestrator::start_accel(Scalar now_s) noexcept {
    if (imu_source_ == nullptr) return false;
    // Carry gyro samples count forward as a liveness check — if the
    // gyro phase yielded zero valid IMU reads, there's no point
    // letting the operator dance around with the rocket.
    if (counters_.imu_reads_total == 0) return false;
    reset_phase_buffers_();
    phase_           = CalPhase::ACCEL;
    phase_started_s_ = now_s;
    last_sample_s_   = now_s;
    still_           = StillDetector(cfg_.still);
    return true;
}

bool CalibrationOrchestrator::start_mag(Scalar now_s) noexcept {
    if (mag_driver_ == nullptr) return false;
    reset_phase_buffers_();
    phase_           = CalPhase::MAG;
    phase_started_s_ = now_s;
    last_sample_s_   = now_s;
    return true;
}

void CalibrationOrchestrator::abort() noexcept {
    phase_ = CalPhase::IDLE;
    reset_phase_buffers_();
}

void CalibrationOrchestrator::reset_phase_buffers_() noexcept {
    gyro_n_                = 0;
    accel_n_done_          = 0;
    accel_pose_sample_n_   = 0;
    accel_pose_accumulator_ = Vector3::Zero();
    accel_pose_done_.fill(false);
    mag_n_ = 0;
    // counters & cumulative results are intentionally preserved.
    still_ = StillDetector(cfg_.still);
}

// ─────────────────────────────────────────────────────────────────────
// Periodic driver
// ─────────────────────────────────────────────────────────────────────
CalPhase CalibrationOrchestrator::update(Scalar now_s) noexcept {
    switch (phase_) {
        case CalPhase::IDLE:
        case CalPhase::DONE:
        case CalPhase::FAILED:
            return phase_;
        case CalPhase::GYRO:   run_gyro_phase_(now_s);  break;
        case CalPhase::ACCEL:  run_accel_phase_(now_s); break;
        case CalPhase::MAG:    run_mag_phase_(now_s);   break;
    }
    return phase_;
}

// ─────────────────────────────────────────────────────────────────────
// GYRO phase
// ─────────────────────────────────────────────────────────────────────
void CalibrationOrchestrator::run_gyro_phase_(Scalar now_s) noexcept {
    // Collect raw IMU samples until either the target sample count is
    // hit or the phase times out.
    if (imu_source_ == nullptr) {
        phase_ = CalPhase::FAILED;
        return;
    }

    const ImuSample s = imu_source_->latest();
    counters_.imu_reads_total += 1;
    if (!s.valid) {
        counters_.imu_reads_invalid += 1;
    } else {
        // Feed the still detector so the operator can see "is_still"
        // status during gyro collection (UX hint that they're not
        // bumping the rocket).
        if (s.has_accel) {
            const Scalar dt = std::max<Scalar>(now_s - last_sample_s_, 0.0);
            still_.update(s.accel_body, dt);
        }

        // Push gyro sample into the bounded buffer.
        if (gyro_n_ < Limits::kMaxGyroSamples) {
            gyro_samples_[gyro_n_++] = s.angular_velocity;
        }
    }

    last_sample_s_ = now_s;

    // Termination: enough samples or timed out.
    if (gyro_n_ >= cfg_.gyro_samples_target) {
        resolve_gyro_();
        // GYRO is the first phase; on success we drop back to IDLE so
        // the caller decides when to start the next phase. Operators
        // typically inspect the bias before continuing.
        phase_ = CalPhase::IDLE;
        return;
    }

    if (now_s - phase_started_s_ > cfg_.gyro_phase_timeout_s) {
        counters_.timeouts += 1;
        if (gyro_n_ > 0) {
            // Resolve with whatever we have — short window is still
            // better than nothing for ground tests.
            resolve_gyro_();
            phase_ = CalPhase::IDLE;
        } else {
            phase_ = CalPhase::FAILED;
        }
    }
}

void CalibrationOrchestrator::resolve_gyro_() {
    if (gyro_n_ <= 0) return;
    std::vector<Vector3> samples(gyro_samples_.begin(),
                                 gyro_samples_.begin() + gyro_n_);
    const Vector3 bias = calibration::fit_static_bias(samples);
    gyro_result_           = calibration::GyroBiasModel{};
    gyro_result_.x.c0      = bias(0);
    gyro_result_.y.c0      = bias(1);
    gyro_result_.z.c0      = bias(2);
    gyro_result_.samples_used = gyro_n_;
    // No T-comp in this session — single-temperature constant bias only.
    gyro_result_.residual_rms = 0.0;
}

// ─────────────────────────────────────────────────────────────────────
// ACCEL phase
// ─────────────────────────────────────────────────────────────────────
void CalibrationOrchestrator::run_accel_phase_(Scalar now_s) noexcept {
    if (imu_source_ == nullptr) {
        phase_ = CalPhase::FAILED;
        return;
    }

    const ImuSample s = imu_source_->latest();
    counters_.imu_reads_total += 1;
    if (!s.valid || !s.has_accel) {
        counters_.imu_reads_invalid += 1;
        last_sample_s_ = now_s;
        // Still timed-out check below.
    } else {
        const Scalar dt = std::max<Scalar>(now_s - last_sample_s_, 0.0);
        still_.update(s.accel_body, dt);
        last_sample_s_ = now_s;

        if (still_.is_still()) {
            // Classify the EMA into one of the 6 poses.
            const Pose pose = orient_.classify(still_.accel_ema());
            if (pose == Pose::UNKNOWN) {
                counters_.pose_unknown_rejected += 1;
            } else {
                const int idx = static_cast<int>(pose) - 1;  // 1-based enum → 0-based slot
                if (idx >= 0 && idx < Limits::kMaxPoses && !accel_pose_done_[idx]) {
                    // Accumulate samples for this pose.
                    accel_pose_accumulator_ += s.accel_body;
                    accel_pose_sample_n_   += 1;

                    if (accel_pose_sample_n_ >= cfg_.accel_samples_per_pose) {
                        // Pose captured.
                        const Scalar inv_n = 1.0 / static_cast<Scalar>(accel_pose_sample_n_);
                        accel_poses_[idx].accel_meas              = accel_pose_accumulator_ * inv_n;
                        accel_poses_[idx].orientation_body_to_ned = orient_.expected_body_to_ned(pose);
                        accel_pose_done_[idx]                     = true;
                        accel_n_done_                            += 1;
                        counters_.pose_captures_done             += 1;

                        // Reset per-pose accumulator and the still
                        // detector — operator now needs to move the
                        // rocket to the next pose.
                        accel_pose_sample_n_     = 0;
                        accel_pose_accumulator_  = Vector3::Zero();
                        still_                   = StillDetector(cfg_.still);
                    }
                }
            }
        }
    }

    // Termination: all 6 poses captured.
    if (accel_n_done_ >= Limits::kMaxPoses) {
        resolve_accel_();
        phase_ = CalPhase::IDLE;
        return;
    }

    if (now_s - phase_started_s_ > cfg_.pose_capture_timeout_s) {
        counters_.timeouts += 1;
        if (accel_n_done_ >= Limits::kMaxPoses) {
            resolve_accel_();
            phase_ = CalPhase::IDLE;
        } else {
            phase_ = CalPhase::FAILED;
        }
    }
}

void CalibrationOrchestrator::resolve_accel_() {
    if (accel_n_done_ < Limits::kMaxPoses) return;
    std::vector<calibration::AccelPose> poses(accel_poses_.begin(),
                                              accel_poses_.end());
    accel_result_ = calibration::fit_six_position(poses);
}

Pose CalibrationOrchestrator::next_pose_needed() const noexcept {
    if (phase_ != CalPhase::ACCEL) return Pose::UNKNOWN;
    for (int i = 0; i < Limits::kMaxPoses; ++i) {
        if (!accel_pose_done_[i]) {
            return static_cast<Pose>(i + 1);
        }
    }
    return Pose::UNKNOWN;
}

// ─────────────────────────────────────────────────────────────────────
// MAG phase
// ─────────────────────────────────────────────────────────────────────
void CalibrationOrchestrator::run_mag_phase_(Scalar now_s) noexcept {
    if (mag_driver_ == nullptr) {
        phase_ = CalPhase::FAILED;
        return;
    }

    const jihad::hal::MagSample ms = mag_driver_->read();
    counters_.mag_reads_total += 1;
    last_sample_s_ = now_s;

    if (ms.status != jihad::hal::HalStatus::OK) {
        counters_.mag_reads_invalid += 1;
    } else {
        // Convert HAL std::array<double,3> mGauss → Eigen Vector3 in
        // mGauss (units carried through to fit_ellipsoid; caller
        // chooses physical units).
        if (mag_n_ < Limits::kMaxMagSamples) {
            mag_samples_[mag_n_++] = Vector3(ms.field_mgauss[0],
                                             ms.field_mgauss[1],
                                             ms.field_mgauss[2]);
        }
    }

    if (mag_n_ >= cfg_.mag_samples_target) {
        resolve_mag_();
        phase_ = CalPhase::DONE;
        return;
    }

    if (now_s - phase_started_s_ > cfg_.mag_phase_timeout_s) {
        counters_.timeouts += 1;
        if (mag_n_ >= 10) {           // fit_ellipsoid floor
            resolve_mag_();
            phase_ = CalPhase::DONE;
        } else {
            phase_ = CalPhase::FAILED;
        }
    }
}

void CalibrationOrchestrator::resolve_mag_() {
    if (mag_n_ <= 0) return;
    std::vector<Vector3> samples(mag_samples_.begin(),
                                  mag_samples_.begin() + mag_n_);
    auto fit = calibration::fit_ellipsoid(samples);
    if (!fit.well_conditioned) {
        // Fall back to sphere — orchestration policy is to never bail
        // mid-run; better to ship a hard-iron-only correction than
        // lose the calibration entirely.
        fit = calibration::fit_sphere(samples);
    }
    mag_result_ = fit;
}

// ─────────────────────────────────────────────────────────────────────
// Inspection
// ─────────────────────────────────────────────────────────────────────
Scalar CalibrationOrchestrator::phase_progress() const noexcept {
    switch (phase_) {
        case CalPhase::GYRO:
            if (cfg_.gyro_samples_target <= 0) return 0.0;
            return std::min<Scalar>(
                1.0,
                static_cast<Scalar>(gyro_n_) /
                    static_cast<Scalar>(cfg_.gyro_samples_target));
        case CalPhase::ACCEL:
            return static_cast<Scalar>(accel_n_done_) /
                   static_cast<Scalar>(Limits::kMaxPoses);
        case CalPhase::MAG:
            if (cfg_.mag_samples_target <= 0) return 0.0;
            return std::min<Scalar>(
                1.0,
                static_cast<Scalar>(mag_n_) /
                    static_cast<Scalar>(cfg_.mag_samples_target));
        default:
            return 0.0;
    }
}

}  // namespace jihad::runtime
