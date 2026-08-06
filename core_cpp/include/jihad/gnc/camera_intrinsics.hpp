/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/gnc/camera_intrinsics.hpp — Pinhole + Brown-Conrady camera
// intrinsic primitive (J-R11.0.1).
//
// Purpose
// -------
// First software-only primitive in track R11 (Advanced Seeker Physics
// + Drivers). Image-based seekers (IR like AIM-9X, optical like
// Spice, multi-mode like SM-6) need a pinhole camera model to convert
// pixel coordinates → world rays and vice-versa. The existing
// `jihad::gnc::SeekerModel` is kinematic only (FOV gate); R11 builds
// the full image-formation chain on top of `CameraIntrinsics`.
//
// Camera model
// ------------
//   * Pinhole projection with intrinsic matrix
//
//         K = [ fx   s   cx ]
//             [  0  fy   cy ]
//             [  0   0   1  ]
//
//   * Brown-Conrady radial-tangential distortion applied in the
//     normalised camera plane (z = 1) using the OpenCV parameter
//     ordering (k1, k2, k3, p1, p2).
//
// Coordinate conventions (OpenCV)
// -------------------------------
//   * Camera frame: +z forward (out of the image plane), +x right,
//     +y down.
//   * Image plane: pixel (0, 0) is top-left, +u runs right, +v runs
//     down. Pixel coordinates are sub-pixel (Scalar); image
//     dimensions are integer pixels.
//
// References
// ----------
//   * Hartley, R. & Zisserman, A., "Multiple View Geometry in
//     Computer Vision", 2nd ed., Cambridge University Press, 2004,
//     Chapter 6 (pinhole camera model + intrinsic parameters).
//   * Brown, D.C., "Close-Range Camera Calibration", Photogrammetric
//     Engineering, Vol. 37, No. 8, 1971 — original derivation of the
//     radial-tangential distortion polynomial.
//   * OpenCV "Camera Calibration and 3D Reconstruction" module —
//     industry-standard parameterisation that this header mirrors so
//     calibration tools (Zhang, Kalibr, MATLAB) feed
//     `CameraIntrinsics` directly without re-shuffling coefficients.
//
// Design notes
// ------------
//   * Pure value types; no internal state. Two calls with the same
//     `CameraIntrinsics` argument produce identical pixel coordinates
//     bit-for-bit (subject to `-ffp-contract=off`).
//   * Forward projection is a closed-form polynomial. The inverse
//     (pixel → ray) requires a fixed-point iteration because
//     Brown-Conrady has no closed-form inverse — see
//     `undistort_brown_conrady` for the algorithm choice.
//   * `design_only` per `docs/system/SOURCE_CATEGORIES.md`: this code
//     supports calibration tooling and seeker simulation; it never
//     enters the flight binary as-is. Production seekers will compile
//     hardware-specialised variants.
//
// @req SR-DSN-CAMERA-001 — Pinhole intrinsic matrix + Brown-Conrady
//                           distortion (OpenCV parameter ordering).
// @req SR-DSN-CAMERA-002 — Forward / inverse projection with
//                           in-front-of-camera and within-image-bounds
//                           verdicts.
// @req SR-DSN-CAMERA-003 — Fixed-point iterative undistortion with
//                           configurable iteration limit + tolerance.

#pragma once

#include "jihad/common/types.hpp"

#include <stdexcept>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// Local 2-vector alias.
//
// `jihad::Vector2` is not declared in `common/types.hpp` (only Vector3,
// Vector4, Vector6 are). Camera intrinsics are inherently 2-D in the
// image plane, so a local alias keeps the public API readable without
// forcing every consumer to spell out the full Eigen type.
// ---------------------------------------------------------------------------
using Vector2 = Eigen::Matrix<Scalar, 2, 1>;

// ---------------------------------------------------------------------------
// CameraIntrinsics — pinhole intrinsics + Brown-Conrady distortion.
//
// Intrinsic matrix
//
//     K = [ fx   s   cx ]
//         [  0  fy   cy ]
//         [  0   0   1  ]
//
// Distortion is applied in the normalised camera plane (z = 1):
//
//     x_dist = x · (1 + k1·r² + k2·r⁴ + k3·r⁶)
//              + 2·p1·x·y + p2·(r² + 2·x²)
//     y_dist = y · (1 + k1·r² + k2·r⁴ + k3·r⁶)
//              + p1·(r² + 2·y²) + 2·p2·x·y
//     r²     = x² + y²
//
// Setting k1..k3 = 0 and p1 = p2 = 0 reduces to a pure pinhole.
// Setting `skew = 0` recovers the common rectangular-pixel model
// where the (u, v) axes are orthogonal in the image plane.
//
// All distances expressed in pixels except `pixel_pitch_um` (microns,
// informational — used by callers that need physical world geometry
// of the focal plane).
// ---------------------------------------------------------------------------
struct CameraIntrinsics {
    /// Focal length along the image x-axis (pixels). Must be > 0.
    Scalar fx = 0.0;
    /// Focal length along the image y-axis (pixels). Must be > 0.
    Scalar fy = 0.0;

    /// Principal point x-coordinate (pixels). May lie outside the
    /// image when the sensor is intentionally decentred — validation
    /// only requires it to be finite.
    Scalar cx = 0.0;
    /// Principal point y-coordinate (pixels).
    Scalar cy = 0.0;

    /// Off-axis coupling between u and v. Usually 0 for modern
    /// square-pixel detectors; non-zero only for old or anamorphic
    /// sensors. Not subject to a sign or magnitude check.
    Scalar skew = 0.0;

    /// Image width in pixels. Must be > 0.
    int image_width = 0;
    /// Image height in pixels. Must be > 0.
    int image_height = 0;

    /// Detector pixel pitch (microns) — informational, used by
    /// callers that need to convert pixel offsets into physical
    /// focal-plane displacements. Not range-checked.
    Scalar pixel_pitch_um = 0.0;

    /// Brown-Conrady radial distortion coefficient k1. Default 0.
    Scalar k1 = 0.0;
    /// Brown-Conrady radial distortion coefficient k2.
    Scalar k2 = 0.0;
    /// Brown-Conrady radial distortion coefficient k3.
    Scalar k3 = 0.0;
    /// Brown-Conrady tangential distortion coefficient p1.
    Scalar p1 = 0.0;
    /// Brown-Conrady tangential distortion coefficient p2.
    Scalar p2 = 0.0;
};

// ---------------------------------------------------------------------------
// ProjectionVerdict — categorical outcome of forward projection.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ProjectionVerdict requires:
//   - camera_intrinsics.cpp::project_world_to_pixel branch
//   - test_camera_intrinsics.cpp + downstream seeker projection consumers
//   - DAL D reviewer pass (design-time imaging-chain modelling)
// Rationale: 3 outcomes exhaust the projection geometry — point lies
// inside / behind / outside the imaging sensor plane. A 4th outcome is
// geometrically impossible in a pinhole/Brown-Conrady model.
enum class ProjectionVerdict {
    InsideImage,   ///< Pixel lies within [0, width) × [0, height).
    BehindCamera,  ///< Point has z ≤ 0 in camera frame (cannot be imaged).
    OutsideImage   ///< Point is in front of camera but pixel is off-sensor.
};

// ---------------------------------------------------------------------------
// ProjectionResult — full output of `project_world_to_pixel`.
//
// `pixel` is always populated. When the point is behind the camera
// `pixel` is set to (cx, cy) as a safe sentinel — callers MUST
// inspect `in_front_of_camera` before trusting the value.
// ---------------------------------------------------------------------------
struct ProjectionResult {
    /// Pixel coordinates (u, v). May lie outside the image for an
    /// OutsideImage verdict; meaningless under BehindCamera.
    Vector2 pixel = Vector2::Zero();
    /// True iff the source point has z > 0 in the camera frame.
    bool in_front_of_camera = false;
    /// True iff `pixel` lies within [0, width) × [0, height).
    bool within_image_bounds = false;
    /// Categorical verdict; redundant with the two booleans above
    /// but cheaper to switch on in client code.
    ProjectionVerdict verdict = ProjectionVerdict::BehindCamera;
};

// ---------------------------------------------------------------------------
// CameraIntrinsicsError — thrown on invalid intrinsic parameters.
//
// `design_only` code uses `std::runtime_error` subclasses directly
// — NOT the `JIHAD_THROW_OR_TRAP` macro (reserved for flight code
// where exceptions are forbidden under the `mcu` profile).
// ---------------------------------------------------------------------------
class CameraIntrinsicsError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_intrinsics — sanity-check focal lengths and image dims.
//
// Throws `CameraIntrinsicsError` when:
//   * fx ≤ 0 or fy ≤ 0
//   * image_width ≤ 0 or image_height ≤ 0
//
// Principal point and pixel pitch are NOT range-checked: cx, cy may
// legally lie outside the image (decentred sensor), and pitch is
// informational. Distortion coefficients are also not bounded — the
// undistortion routine may diverge for pathological values, but
// that is the caller's responsibility.
// ---------------------------------------------------------------------------
void validate_intrinsics(const CameraIntrinsics& K);

// ---------------------------------------------------------------------------
// project_world_to_pixel — forward projection.
//
// Input  : 3-D point expressed in the CAMERA frame (+z forward).
// Output : pixel coordinates with distortion applied.
//
// Behaviour
//   * point.z() > 0 → normalise (x/z, y/z), apply Brown-Conrady, then
//                     pixel = K · [x_d, y_d, 1]ᵀ. `in_front_of_camera
//                     = true`. Verdict is InsideImage when the pixel
//                     lies in [0, w) × [0, h), else OutsideImage.
//   * point.z() ≤ 0 → returns pixel = (cx, cy) as a safe sentinel,
//                     `in_front_of_camera = false`, verdict =
//                     BehindCamera. Caller MUST consult the flag
//                     before using `pixel`.
//
// Throws `CameraIntrinsicsError` if K is invalid (delegates to
// `validate_intrinsics`).
// ---------------------------------------------------------------------------
[[nodiscard]] ProjectionResult project_world_to_pixel(
    const CameraIntrinsics& K, const Vector3& point_camera_frame);

// ---------------------------------------------------------------------------
// unproject_pixel_to_ray — inverse projection.
//
// Returns a unit-length ray direction in the CAMERA frame
// corresponding to the given pixel coordinate. Brown-Conrady has no
// closed-form inverse, so the normalised-plane coordinates are
// recovered via the fixed-point iteration described in
// `undistort_brown_conrady`.
//
// Throws `CameraIntrinsicsError` if K is invalid.
// ---------------------------------------------------------------------------
Vector3 unproject_pixel_to_ray(
    const CameraIntrinsics& K, const Vector2& pixel,
    int max_iter = 20, Scalar tolerance = 1e-9);

// ---------------------------------------------------------------------------
// Horizontal / vertical full field of view in degrees.
//
//   fov_x = 2 · atan2(image_width  / 2, fx)
//   fov_y = 2 · atan2(image_height / 2, fy)
//
// `atan2` is preferred over `atan` because the closed form
// `atan(half_extent / focal_length)` loses precision for very long
// focal lengths. Throws `CameraIntrinsicsError` on invalid K.
// ---------------------------------------------------------------------------
Scalar field_of_view_x_deg(const CameraIntrinsics& K);
Scalar field_of_view_y_deg(const CameraIntrinsics& K);

// ---------------------------------------------------------------------------
// apply_brown_conrady — forward distortion on a normalised (z = 1)
// camera-plane point.
//
//   x_dist = x · (1 + k1·r² + k2·r⁴ + k3·r⁶)
//            + 2·p1·x·y + p2·(r² + 2·x²)
//   y_dist = y · (1 + k1·r² + k2·r⁴ + k3·r⁶)
//            + p1·(r² + 2·y²) + 2·p2·x·y
//
// Reference: Brown 1971, eq. 32–33 / Hartley & Zisserman §6.2.
// ---------------------------------------------------------------------------
Vector2 apply_brown_conrady(
    const CameraIntrinsics& K, const Vector2& normalised_xy);

// ---------------------------------------------------------------------------
// undistort_brown_conrady — iteratively REMOVE Brown-Conrady distortion
// from a normalised (z = 1) camera-plane point.
//
// Uses the OpenCV-style fixed-point iteration (matches
// `cvUndistortPoints`):
//
//     x_{n+1} = (x_dist − tangential_x(x_n, y_n)) / radial(x_n, y_n)
//     y_{n+1} = (y_dist − tangential_y(x_n, y_n)) / radial(x_n, y_n)
//
// Initial guess: x₀ = distorted_x, y₀ = distorted_y.
// Termination: ‖(x_{n+1}, y_{n+1}) − (x_n, y_n)‖ < tolerance OR
//              n + 1 == max_iter.
//
// For typical distortion (|k₁| ≤ 0.3 across the entire image) the
// iteration converges in fewer than 10 steps to a residual below
// 1e-9. `max_iter = 20` is comfortably above that.
// ---------------------------------------------------------------------------
Vector2 undistort_brown_conrady(
    const CameraIntrinsics& K, const Vector2& distorted_xy,
    int max_iter = 20, Scalar tolerance = 1e-9);

}  // namespace jihad::gnc
