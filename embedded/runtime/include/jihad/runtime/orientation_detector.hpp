// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/orientation_detector.hpp
// @req SR-CAL-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.10 — Orientation classifier for 6-position accelerometer
// calibration.
//
// Adapted from PX4 `commander/calibration_routines.cpp`
// `detect_orientation()` (BSD-3-Clause). Once the still-detector
// reports the vehicle is at rest, this classifier inspects the EMA
// accel vector and returns the matching face from the canonical 6
// orthogonal poses (Tait-Bryan tumble cube):
//
//   * TAIL_DOWN     accel ≈ [+g, 0, 0]   (nose up)
//   * NOSE_DOWN     accel ≈ [-g, 0, 0]
//   * LEFT          accel ≈ [0, +g, 0]   (right wing up)
//   * RIGHT         accel ≈ [0, -g, 0]
//   * UPSIDE_DOWN   accel ≈ [0, 0, +g]   (belly up)
//   * RIGHTSIDE_UP  accel ≈ [0, 0, -g]   (belly down)
//
// Body-axis convention follows the PX4 / RDF body frame:
//   +X forward (nose), +Y right, +Z down.
// In RIGHTSIDE_UP, gravity acts along +Z_body, so accelerometer
// (specific force = -gravity_body) reads ≈ [0, 0, -g].
//
// Adaptations from PX4:
//   * No mavlink_log_pub — caller inspects the returned enum.
//   * No subscription on `vehicle_acceleration` — caller pushes EMA.
//   * Configurable accept threshold (PX4 default: 5 m/s²).
//   * Returns a rotation matrix (`expected_body_to_ned()`) that the
//     downstream `core_cpp::calibration::fit_six_position()` expects.
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::runtime {

// Pose enumeration. UNKNOWN = none of the 6 canonical orientations
// match within the accept threshold (vehicle held at an oblique angle).
enum class Pose {
    UNKNOWN       = 0,
    TAIL_DOWN     = 1,   // accel ≈ [+g, 0, 0]    — nose pointing up
    NOSE_DOWN     = 2,   // accel ≈ [-g, 0, 0]    — nose pointing down
    LEFT          = 3,   // accel ≈ [0, +g, 0]    — vehicle on its right side, +Y_body down
    RIGHT         = 4,   // accel ≈ [0, -g, 0]    — vehicle on its left side
    UPSIDE_DOWN   = 5,   // accel ≈ [0, 0, +g]    — belly up
    RIGHTSIDE_UP  = 6,   // accel ≈ [0, 0, -g]    — belly down (level)
};

// Configuration knobs.
struct OrientationDetectorConfig {
    // Local |g| (m/s²). Default 9.80665 (ISA standard); call-site can
    // pass a Somigliana-corrected value for high-precision builds.
    Scalar gravity_m_s2     = 9.80665;
    // Per-axis accept threshold (m/s²). PX4 default: 5 m/s² — generous
    // because still-EMA has converged but tilt may still be present.
    Scalar accept_threshold = 5.0;
};

// ─────────────────────────────────────────────────────────────────────
// OrientationDetector — pure stateless classifier.
//
// All methods are O(1) and allocation-free.
// ─────────────────────────────────────────────────────────────────────
class OrientationDetector {
public:
    explicit OrientationDetector(OrientationDetectorConfig cfg = {}) noexcept;

    // Classify an EMA-filtered accel vector into one of the 6 canonical
    // poses. Returns `Pose::UNKNOWN` if no axis is within
    // `accept_threshold` of ±g and the other two are within
    // `accept_threshold` of zero.
    Pose classify(const Vector3& accel_ema_m_s2) const noexcept;

    // Body-to-NED rotation expected for the given pose. Used as input
    // to `core_cpp::calibration::fit_six_position()` whose `AccelPose`
    // struct stores `orientation_body_to_ned`.
    //
    // Convention:
    //   * NED = north / east / down (gravity along +Z_NED).
    //   * Body = +X forward (nose), +Y right, +Z down (level).
    //   * R · v_body = v_NED, i.e. R is body→NED.
    //   * Gravity in body frame:  g_body = R^T · [0, 0, +g]_NED.
    //   * Specific force read by accelerometer = -g_body.
    //
    // Verified against `jihad::calibration::canonical_six_orientations()`:
    //   RIGHTSIDE_UP → identity            (R^T·g = +Z_body, accel = -Z_body)
    //   UPSIDE_DOWN  → diag(1, -1, -1)     (180° roll about X)
    //   TAIL_DOWN    → 90°  pitch about Y  (nose up)
    //   NOSE_DOWN    → -90° pitch about Y  (nose down)
    //   LEFT         → 90°  roll  about X  (right side down)
    //   RIGHT        → -90° roll  about X  (left side down)
    //
    // Throws nothing — Pose::UNKNOWN returns identity.
    Matrix3 expected_body_to_ned(Pose pose) const noexcept;

    // Human-readable label (stable, snake_case, suitable for logs).
    static const char* label(Pose pose) noexcept;

    const OrientationDetectorConfig& config() const noexcept { return cfg_; }

private:
    OrientationDetectorConfig cfg_;
};

}  // namespace jihad::runtime
