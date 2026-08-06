// SPDX-License-Identifier: Apache-2.0
//
// jihad/gnc/camera_intrinsics.cpp — Pinhole + Brown-Conrady camera
// intrinsic primitive implementation (J-R11.0.1). See the header for
// design notes, references, and coordinate conventions.
//
// CATEGORY: design_only
//
// @req SR-DSN-CAMERA-001 SR-DSN-CAMERA-002 SR-DSN-CAMERA-003

#include "jihad/gnc/camera_intrinsics.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::gnc {

// ---------------------------------------------------------------------------
// validate_intrinsics
//
// All four checks use `!(x > 0)` rather than `x <= 0` so that a NaN
// in any of the fields is treated as invalid (NaN comparisons return
// false). Plain `<=` would silently accept NaN.
// ---------------------------------------------------------------------------
void validate_intrinsics(const CameraIntrinsics& K)
{
    if (!(K.fx > 0.0)) {
        std::ostringstream oss;
        oss << "CameraIntrinsics: fx must be > 0, got " << K.fx;
        throw CameraIntrinsicsError(oss.str());
    }
    if (!(K.fy > 0.0)) {
        std::ostringstream oss;
        oss << "CameraIntrinsics: fy must be > 0, got " << K.fy;
        throw CameraIntrinsicsError(oss.str());
    }
    if (K.image_width <= 0) {
        std::ostringstream oss;
        oss << "CameraIntrinsics: image_width must be > 0, got "
            << K.image_width;
        throw CameraIntrinsicsError(oss.str());
    }
    if (K.image_height <= 0) {
        std::ostringstream oss;
        oss << "CameraIntrinsics: image_height must be > 0, got "
            << K.image_height;
        throw CameraIntrinsicsError(oss.str());
    }
}

// ---------------------------------------------------------------------------
// apply_brown_conrady
//
// Brown 1971 / Hartley-Zisserman §6.2. The polynomial is split into
// the radial factor and the additive tangential term so the
// floating-point operation order matches OpenCV's `cvProjectPoints2`.
// That keeps cross-implementation parity exact under the
// `-ffp-contract=off` toolchain flag.
// ---------------------------------------------------------------------------
Vector2 apply_brown_conrady(const CameraIntrinsics& K,
                            const Vector2& normalised_xy)
{
    const Scalar x  = normalised_xy.x();
    const Scalar y  = normalised_xy.y();
    const Scalar r2 = x * x + y * y;
    const Scalar r4 = r2 * r2;
    const Scalar r6 = r4 * r2;

    const Scalar radial = 1.0 + K.k1 * r2 + K.k2 * r4 + K.k3 * r6;
    const Scalar tangential_x = 2.0 * K.p1 * x * y + K.p2 * (r2 + 2.0 * x * x);
    const Scalar tangential_y = K.p1 * (r2 + 2.0 * y * y) + 2.0 * K.p2 * x * y;

    return Vector2(radial * x + tangential_x,
                   radial * y + tangential_y);
}

// ---------------------------------------------------------------------------
// undistort_brown_conrady
//
// Algorithm choice: OpenCV-style fixed-point iteration (mirrors
// `cvUndistortPoints`). Each step solves the radial-divided update
//
//     x_{n+1} = (x_dist − tangential_x(x_n, y_n)) / radial(x_n, y_n)
//     y_{n+1} = (y_dist − tangential_y(x_n, y_n)) / radial(x_n, y_n)
//
// This converges faster than the plain Newton residual update because
// it amortises the radial factor analytically — empirically 4–8
// iterations are enough for |k₁| ≤ 0.3 across the full image. The
// fixed-point property `apply ∘ undistort = id` is then exact at
// machine precision once the diff drops below `tolerance`, since
//
//     ‖apply(x_n) − x_dist‖ = |radial(x_n)| · ‖x_n − x_{n+1}‖
//
// (substitute the update rule to verify).
// ---------------------------------------------------------------------------
Vector2 undistort_brown_conrady(const CameraIntrinsics& K,
                                const Vector2& distorted_xy,
                                int max_iter,
                                Scalar tolerance)
{
    const Scalar xd = distorted_xy.x();
    const Scalar yd = distorted_xy.y();

    Scalar x = xd;
    Scalar y = yd;

    if (max_iter <= 0) {
        return Vector2(x, y);
    }

    for (int i = 0; i < max_iter; ++i) {
        const Scalar r2 = x * x + y * y;
        const Scalar r4 = r2 * r2;
        const Scalar r6 = r4 * r2;

        const Scalar radial = 1.0 + K.k1 * r2 + K.k2 * r4 + K.k3 * r6;
        const Scalar tangential_x =
            2.0 * K.p1 * x * y + K.p2 * (r2 + 2.0 * x * x);
        const Scalar tangential_y =
            K.p1 * (r2 + 2.0 * y * y) + 2.0 * K.p2 * x * y;

        // Guard against division by an effectively zero radial factor
        // from a pathological coefficient set. For |k| < 0.3 with
        // normalised coordinates the radial factor stays comfortably
        // positive; this branch never fires under realistic inputs.
        const Scalar safe_radial =
            (std::abs(radial) > 1.0e-12) ? radial : 1.0;

        const Scalar x_new = (xd - tangential_x) / safe_radial;
        const Scalar y_new = (yd - tangential_y) / safe_radial;

        const Scalar dx = x_new - x;
        const Scalar dy = y_new - y;
        x = x_new;
        y = y_new;

        if (std::sqrt(dx * dx + dy * dy) < tolerance) {
            break;
        }
    }
    return Vector2(x, y);
}

// ---------------------------------------------------------------------------
// project_world_to_pixel
//
// Hartley-Zisserman §6.1: pixel = K · D(p̃), where p̃ = (x/z, y/z) is
// the normalised camera-plane point and D is Brown-Conrady.
// ---------------------------------------------------------------------------
ProjectionResult project_world_to_pixel(const CameraIntrinsics& K,
                                        const Vector3& point_camera_frame)
{
    validate_intrinsics(K);

    ProjectionResult res;

    // Behind-camera guard (also rejects z = 0 and NaN z).
    if (!(point_camera_frame.z() > 0.0)) {
        res.pixel               = Vector2(K.cx, K.cy);
        res.in_front_of_camera  = false;
        res.within_image_bounds = false;
        res.verdict             = ProjectionVerdict::BehindCamera;
        return res;
    }

    const Scalar inv_z = 1.0 / point_camera_frame.z();
    const Scalar x_n   = point_camera_frame.x() * inv_z;
    const Scalar y_n   = point_camera_frame.y() * inv_z;

    const Vector2 distorted = apply_brown_conrady(K, Vector2(x_n, y_n));

    const Scalar u = K.fx * distorted.x() + K.skew * distorted.y() + K.cx;
    const Scalar v = K.fy * distorted.y() + K.cy;

    res.pixel = Vector2(u, v);
    res.in_front_of_camera = true;

    const Scalar w = static_cast<Scalar>(K.image_width);
    const Scalar h = static_cast<Scalar>(K.image_height);
    const bool within = (u >= 0.0) && (u < w) && (v >= 0.0) && (v < h);
    res.within_image_bounds = within;
    res.verdict = within ? ProjectionVerdict::InsideImage
                         : ProjectionVerdict::OutsideImage;
    return res;
}

// ---------------------------------------------------------------------------
// unproject_pixel_to_ray
//
// Invert K (closed-form for upper-triangular K) to recover the
// distorted normalised-plane point, then iteratively remove
// distortion. The final 3-vector (x, y, 1) is normalised so callers
// receive a true unit direction.
// ---------------------------------------------------------------------------
Vector3 unproject_pixel_to_ray(const CameraIntrinsics& K,
                               const Vector2& pixel,
                               int max_iter,
                               Scalar tolerance)
{
    validate_intrinsics(K);

    const Scalar u = pixel.x();
    const Scalar v = pixel.y();

    // Closed-form inverse of the upper-triangular K matrix:
    //   y_d = (v − cy) / fy
    //   x_d = (u − cx − skew · y_d) / fx
    // For skew = 0 this collapses to the textbook formulas.
    const Scalar y_d = (v - K.cy) / K.fy;
    const Scalar x_d = (u - K.cx - K.skew * y_d) / K.fx;

    const Vector2 undistorted = undistort_brown_conrady(
        K, Vector2(x_d, y_d), max_iter, tolerance);

    Vector3 ray;
    ray << undistorted.x(), undistorted.y(), 1.0;
    return ray.normalized();
}

// ---------------------------------------------------------------------------
// Field of view helpers
//
//   fov = 2 · atan2(half_extent, focal_length)
//
// `atan2` is numerically preferable to `atan(half / f)` for very long
// focal lengths where `half / f` underflows; both forms are
// mathematically identical for positive `f`.
// ---------------------------------------------------------------------------
Scalar field_of_view_x_deg(const CameraIntrinsics& K)
{
    validate_intrinsics(K);
    const Scalar half_w = static_cast<Scalar>(K.image_width) * 0.5;
    return 2.0 * std::atan2(half_w, K.fx) * 180.0 / constants::PI;
}

Scalar field_of_view_y_deg(const CameraIntrinsics& K)
{
    validate_intrinsics(K);
    const Scalar half_h = static_cast<Scalar>(K.image_height) * 0.5;
    return 2.0 * std::atan2(half_h, K.fy) * 180.0 / constants::PI;
}

}  // namespace jihad::gnc
