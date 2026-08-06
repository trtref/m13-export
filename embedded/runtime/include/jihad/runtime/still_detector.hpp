// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/still_detector.hpp
// @req SR-CAL-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.10 — Still detector for on-board calibration.
//
// Detects whether a vehicle is stationary by tracking the dispersion
// of its accelerometer signal over a configurable window. Adapted
// from the PX4 `detect_orientation()` algorithm in
// `commander/calibration_routines.cpp` (BSD-3-Clause):
//
//   * Maintain an exponential moving average (EMA) of accel.
//   * Maintain a max-hold dispersion (decays slowly via the same EMA).
//   * Emit `is_still()` once the per-axis dispersion squared has been
//     below `still_threshold_g²` for `still_time_s` seconds with
//     hysteresis (transition out at 4× the threshold to avoid flapping).
//
// Adaptations from PX4:
//   * No `hrt_abstime` — caller supplies dt in seconds.
//   * No `vehicle_acceleration_s` subscription — caller pushes Vector3.
//   * No `mavlink_log` callbacks — orchestrator queries `is_still()`.
//   * Allocation-free, ISR-safe (inlined arithmetic only).
//
// Author of original PX4 code: PX4 Development Team (Lorenz Meier
// et al., commander/calibration_routines.cpp).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::runtime {

// Configuration knobs — defaults follow PX4 commander defaults.
struct StillDetectorConfig {
    // EMA time constant (seconds). PX4 default: 0.5 s.
    Scalar ema_tau_s          = 0.5;
    // Dispersion threshold (m/s² per axis). PX4 default: 0.25 m/s².
    Scalar still_threshold_g  = 0.25;
    // Required quiescent time (seconds). PX4 default: 1.3 s
    // (or 0.5 s in lenient mode).
    Scalar still_time_s       = 1.3;
    // Hysteresis multiplier — exit "still" only above this × threshold.
    // PX4 default: 4× the threshold (squared).
    Scalar exit_hysteresis    = 4.0;
};

// ─────────────────────────────────────────────────────────────────────
// StillDetector — incremental motion gate.
// ─────────────────────────────────────────────────────────────────────
//
// Usage:
//   StillDetector det(config);
//   for each accel sample:
//       det.update(accel_meas, dt_s);
//       if (det.is_still()) { ... begin gyro bias collection ... }
//   det.reset();
//
// All operations are O(1) and allocation-free.
class StillDetector {
public:
    explicit StillDetector(StillDetectorConfig cfg = {}) noexcept;

    // Push one accel sample (m/s², body frame) plus the time since the
    // previous push (seconds, > 0). Negative or zero `dt_s` is treated
    // as "no time passed" — the call is silently skipped (defensive
    // path for an out-of-order sample).
    void update(const Vector3& accel_m_s2, Scalar dt_s) noexcept;

    // Reset all accumulators. Call when the vehicle is known to have
    // moved, e.g. on pose change.
    void reset() noexcept;

    // True if the vehicle has been still for `still_time_s` continuous
    // seconds. Becomes false the moment any axis dispersion exceeds
    // `exit_hysteresis × still_threshold_g²`.
    bool is_still() const noexcept { return is_still_; }

    // Diagnostic accessors (zero overhead — used by orchestrator UI
    // and tests).
    Vector3 accel_ema()        const noexcept { return ema_; }
    Vector3 dispersion_axes()  const noexcept { return disp_; }
    Scalar  still_seconds()    const noexcept { return still_seconds_; }

    const StillDetectorConfig& config() const noexcept { return cfg_; }

private:
    StillDetectorConfig cfg_;
    Vector3             ema_              = Vector3::Zero();
    Vector3             disp_             = Vector3::Zero();
    Scalar              still_seconds_    = 0.0;   // continuous "still" time
    bool                is_still_         = false;
    bool                has_first_sample_ = false;
};

}  // namespace jihad::runtime
