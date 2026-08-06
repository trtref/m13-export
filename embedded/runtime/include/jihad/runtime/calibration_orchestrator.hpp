// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/calibration_orchestrator.hpp
// @req SR-CAL-001 @req SR-DRV-001 @req SR-DRV-002
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.10 — On-board calibration orchestrator.
//
// Wires the live HAL drivers (voted IMU + magnetometer) into the
// `core_cpp::calibration::*` math routines that landed in R1, driving
// a 4-phase calibration sequence:
//
//   IDLE    →  caller has not started anything yet
//   GYRO    →  collect N stationary samples, call fit_static_bias()
//   ACCEL   →  for each of 6 orthogonal poses:
//                   (a) wait until still
//                   (b) classify orientation
//                   (c) collect mean accel reading
//                   call fit_six_position() once 6 distinct poses captured
//   MAG     →  free tumble; collect M samples, call fit_ellipsoid()
//   DONE    →  all three results valid; caller persists / applies
//   FAILED  →  unrecoverable error (e.g. no IMU samples)
//
// Architectural notes:
//   * The orchestrator is **driven by the caller** — it never spawns
//     threads. The caller invokes `update(now_s)` on a periodic
//     cadence (CLI, scheduler, RTOS task — whichever is wired) and
//     queries `phase()` to decide what UI/log message to display.
//   * Sample collection is **bounded** — fixed-size buffers, no heap
//     growth in steady state. Buffer sizes follow PX4 commander
//     defaults (gyro=1000, accel=200/pose, mag=480) and live in
//     compile-time `kMax*` constants.
//   * The math layer (`jihad::calibration::*`) lives in `core_cpp/`
//     and is already DAL-B verified — this layer adds the embedded
//     glue (HAL → math) needed for closed-loop on-target calibration.
//   * Persistence is OUT OF SCOPE for this session — caller reads
//     `gyro_result()` / `accel_result()` / `mag_result()` and writes
//     to whatever non-volatile store is appropriate. R2.3.10-ext will
//     add a calibration parameter file format.
//   * Earth-rate compensation (~7e-5 rad/s) is OUT OF SCOPE — already
//     handled at the EKF init layer (R1.4.x).
//
// Adaptations leveraged from PX4 (BSD-3-Clause attribution):
//   * Still-detector EMA pattern (`StillDetector`) — verbatim algorithm
//     from `commander/calibration_routines.cpp`.
//   * 6-pose classifier (`OrientationDetector`) — verbatim algorithm
//     from `commander/calibration_routines.cpp`.
//   * Pose-collection FSM (this file) — pattern from
//     `commander/accelerometer_calibration.cpp`.
//
// Mag math (`fit_ellipsoid()` Li-Griffiths SVD) is **JIHAD-original**;
// PX4 uses an inferior Levenberg-Marquardt 9-param fit
// (`commander/lm_fit.cpp`).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "jihad/calibration/accel_sixpos.hpp"
#include "jihad/calibration/gyro_bias.hpp"
#include "jihad/calibration/mag_ellipsoid.hpp"
#include "jihad/runtime/imu_source.hpp"
#include "jihad/runtime/orientation_detector.hpp"
#include "jihad/runtime/still_detector.hpp"

#include <array>
#include <cstdint>

namespace jihad::hal {
class IMag;     // forward — defined in embedded/hal/i_mag.hpp
}  // namespace jihad::hal

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Phases of the calibration sequence.
// ─────────────────────────────────────────────────────────────────────
enum class CalPhase : uint8_t {
    IDLE   = 0,
    GYRO   = 1,
    ACCEL  = 2,
    MAG    = 3,
    DONE   = 4,
    FAILED = 5,
};

const char* phase_label(CalPhase phase) noexcept;

// ─────────────────────────────────────────────────────────────────────
// Configuration — bounded buffer sizes & timing knobs.
// ─────────────────────────────────────────────────────────────────────
struct CalibrationOrchestratorConfig {
    // Gyro phase: how many stationary samples to collect.
    int gyro_samples_target  = 1000;
    // Accel phase: how many samples per pose to average over.
    int accel_samples_per_pose = 200;
    // Mag phase: how many tumble samples to capture.
    int mag_samples_target   = 480;

    // Time-out knobs (seconds).
    Scalar gyro_phase_timeout_s = 30.0;
    Scalar pose_capture_timeout_s = 60.0;   // per pose
    Scalar mag_phase_timeout_s  = 90.0;

    // Inner detectors.
    StillDetectorConfig       still;
    OrientationDetectorConfig orient;
};

// Compile-time buffer caps (must be ≥ targets above).
struct CalibrationOrchestratorLimits {
    static constexpr int kMaxGyroSamples       = 4096;
    static constexpr int kMaxAccelPerPose      = 512;
    static constexpr int kMaxMagSamples        = 1024;
    static constexpr int kMaxPoses             = 6;
};

// Counters — exposed for tests + telemetry.
struct CalibrationCounters {
    uint32_t imu_reads_total       = 0;
    uint32_t imu_reads_invalid     = 0;
    uint32_t mag_reads_total       = 0;
    uint32_t mag_reads_invalid     = 0;
    uint32_t pose_captures_done    = 0;
    uint32_t pose_unknown_rejected = 0;
    uint32_t timeouts              = 0;
};

// ─────────────────────────────────────────────────────────────────────
// CalibrationOrchestrator
//
// Owns: still + orient detectors, per-phase ring buffers, the result
// PODs from `core_cpp::calibration::*`.
// Does NOT own: the IMU source / mag driver / clock — those are
// non-owning pointers passed by the embedding application.
// ─────────────────────────────────────────────────────────────────────
class CalibrationOrchestrator {
public:
    using Limits = CalibrationOrchestratorLimits;

    explicit CalibrationOrchestrator(CalibrationOrchestratorConfig cfg = {});

    // Wire HAL sources. Both must be non-null before `start_*()`.
    // Lifetime: caller owns; orchestrator does not.
    void set_imu_source(IImuSource* src) noexcept { imu_source_ = src; }
    void set_mag_driver(jihad::hal::IMag* drv) noexcept { mag_driver_ = drv; }

    // ── Phase transitions ──────────────────────────────────────────
    // Begin gyro bias collection. Resets all internal state. Phase
    // becomes GYRO. Returns false if the IMU source has not been wired.
    bool start_gyro(Scalar now_s) noexcept;

    // Begin 6-position accel sweep. Phase becomes ACCEL. Returns false
    // if the gyro phase didn't yield ≥1 sample (we want to confirm
    // the IMU is alive before starting the slow pose dance).
    bool start_accel(Scalar now_s) noexcept;

    // Begin mag tumble. Phase becomes MAG. Returns false if the mag
    // driver has not been wired.
    bool start_mag(Scalar now_s) noexcept;

    // Abort everything. Phase becomes IDLE.
    void abort() noexcept;

    // ── Periodic driver ────────────────────────────────────────────
    // Pump samples from the wired sources and advance the FSM. Caller
    // invokes this from a CLI loop or scheduler tick; once the
    // returned phase is `DONE` (or `FAILED`) no more progress will be
    // made until the caller calls one of the `start_*()` methods.
    //
    // `now_s` must be a strictly increasing monotonic clock (seconds).
    CalPhase update(Scalar now_s) noexcept;

    // ── Inspection ─────────────────────────────────────────────────
    CalPhase phase() const noexcept { return phase_; }

    // Latest result PODs; only valid when the matching phase has
    // completed at least once. Otherwise contain identity / zero.
    const calibration::GyroBiasModel&    gyro_result()  const noexcept { return gyro_result_; }
    const calibration::AccelCalibration& accel_result() const noexcept { return accel_result_; }
    const calibration::MagCalibration&   mag_result()   const noexcept { return mag_result_; }

    // Live progress (0.0 .. 1.0) for the CURRENT phase.
    Scalar phase_progress() const noexcept;

    // Currently-pending pose during ACCEL — UI shows "place rocket
    // in <label>" prompt. UNKNOWN when not in ACCEL.
    Pose next_pose_needed() const noexcept;

    // Phase-level diagnostics.
    const StillDetector&        still_detector()  const noexcept { return still_; }
    const OrientationDetector&  orient_detector() const noexcept { return orient_; }
    const CalibrationCounters&  counters()        const noexcept { return counters_; }

    const CalibrationOrchestratorConfig& config() const noexcept { return cfg_; }

private:
    // ── Per-phase helpers ──────────────────────────────────────────
    void run_gyro_phase_(Scalar now_s) noexcept;
    void run_accel_phase_(Scalar now_s) noexcept;
    void run_mag_phase_(Scalar now_s) noexcept;

    void resolve_gyro_();
    void resolve_accel_();
    void resolve_mag_();

    // Reset the per-phase capture buffers (does NOT reset cumulative
    // counters or the previous phase's results).
    void reset_phase_buffers_() noexcept;

    // ── Wired sources ──────────────────────────────────────────────
    IImuSource*             imu_source_ {nullptr};
    jihad::hal::IMag*       mag_driver_ {nullptr};

    // ── Configuration ──────────────────────────────────────────────
    CalibrationOrchestratorConfig cfg_;

    // ── Inner detectors ────────────────────────────────────────────
    StillDetector       still_;
    OrientationDetector orient_;

    // ── Phase state ────────────────────────────────────────────────
    CalPhase phase_         {CalPhase::IDLE};
    Scalar   phase_started_s_ {0.0};
    Scalar   last_sample_s_   {0.0};

    // ── Gyro buffers ───────────────────────────────────────────────
    std::array<Vector3, Limits::kMaxGyroSamples> gyro_samples_;
    int gyro_n_ {0};

    // ── Accel buffers ──────────────────────────────────────────────
    std::array<calibration::AccelPose, Limits::kMaxPoses> accel_poses_;
    std::array<bool, Limits::kMaxPoses>                   accel_pose_done_ {};
    int accel_n_done_ {0};
    int accel_pose_sample_n_ {0};
    Vector3 accel_pose_accumulator_ {Vector3::Zero()};

    // ── Mag buffers ────────────────────────────────────────────────
    std::array<Vector3, Limits::kMaxMagSamples> mag_samples_;
    int mag_n_ {0};

    // ── Results ────────────────────────────────────────────────────
    calibration::GyroBiasModel    gyro_result_  {};
    calibration::AccelCalibration accel_result_ {};
    calibration::MagCalibration   mag_result_   {};

    // ── Counters ───────────────────────────────────────────────────
    CalibrationCounters counters_;
};

}  // namespace jihad::runtime
