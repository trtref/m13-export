// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_camera_intrinsics.cpp — Unit tests for the
// pinhole + Brown-Conrady camera intrinsic primitive (J-R11.0.1).
//
// @req SR-DSN-CAMERA-001 @req SR-DSN-CAMERA-002 @req SR-DSN-CAMERA-003

#include "jihad/gnc/camera_intrinsics.hpp"

#include <gtest/gtest.h>

#include <cmath>

using namespace jihad::gnc;
using jihad::Scalar;
using jihad::Vector3;

namespace {

constexpr Scalar kPi = 3.14159265358979323846;

// Canonical 640×480 pinhole used by every test. Mirrors a typical
// industrial machine-vision camera with 525 px focal length and the
// principal point at the geometric centre.
static CameraIntrinsics make_pinhole_640x480()
{
    CameraIntrinsics K;
    K.fx = 525.0;
    K.fy = 525.0;
    K.cx = 319.5;
    K.cy = 239.5;
    K.image_width  = 640;
    K.image_height = 480;
    K.pixel_pitch_um = 6.0;
    return K;
}

}  // namespace

// ---------------------------------------------------------------------------
// Basic projection (tests 1–4)
// ---------------------------------------------------------------------------

TEST(CameraIntrinsics, ProjectsOpticalAxisToPrincipalPoint)
{
    const auto K = make_pinhole_640x480();
    Vector3 p_cam;
    p_cam << 0.0, 0.0, 5.0;
    const ProjectionResult r = project_world_to_pixel(K, p_cam);
    EXPECT_TRUE(r.in_front_of_camera);
    EXPECT_TRUE(r.within_image_bounds);
    EXPECT_EQ(r.verdict, ProjectionVerdict::InsideImage);
    EXPECT_NEAR(r.pixel.x(), K.cx, 1e-9);
    EXPECT_NEAR(r.pixel.y(), K.cy, 1e-9);
}

TEST(CameraIntrinsics, ProjectsOffAxisLinearly)
{
    const auto K = make_pinhole_640x480();
    Vector3 p_cam;
    p_cam << 1.0, 0.0, 10.0;
    const ProjectionResult r = project_world_to_pixel(K, p_cam);
    EXPECT_TRUE(r.in_front_of_camera);
    EXPECT_EQ(r.verdict, ProjectionVerdict::InsideImage);
    // x_pixel = cx + fx · (x/z) = 319.5 + 525 · 0.1 = 372.0
    EXPECT_NEAR(r.pixel.x(), K.cx + K.fx / 10.0, 1e-9);
    EXPECT_NEAR(r.pixel.y(), K.cy, 1e-9);
}

TEST(CameraIntrinsics, ProjectBehindCameraVerdictBehind)
{
    const auto K = make_pinhole_640x480();
    Vector3 p_cam;
    p_cam << 0.0, 0.0, -1.0;
    const ProjectionResult r = project_world_to_pixel(K, p_cam);
    EXPECT_EQ(r.verdict, ProjectionVerdict::BehindCamera);
    EXPECT_FALSE(r.in_front_of_camera);
    EXPECT_FALSE(r.within_image_bounds);
}

TEST(CameraIntrinsics, ProjectFarOutsideVerdictOutside)
{
    const auto K = make_pinhole_640x480();
    Vector3 p_cam;
    p_cam << 100.0, 0.0, 1.0;
    const ProjectionResult r = project_world_to_pixel(K, p_cam);
    EXPECT_TRUE(r.in_front_of_camera);
    EXPECT_EQ(r.verdict, ProjectionVerdict::OutsideImage);
    EXPECT_FALSE(r.within_image_bounds);
    EXPECT_GT(r.pixel.x(), static_cast<Scalar>(K.image_width));
}

// ---------------------------------------------------------------------------
// Round-trip unproject (tests 5–7)
// ---------------------------------------------------------------------------

TEST(CameraIntrinsics, UnprojectPrincipalPointIsForward)
{
    const auto K = make_pinhole_640x480();
    const Vector3 ray = unproject_pixel_to_ray(K, Vector2(K.cx, K.cy));
    EXPECT_NEAR(ray.x(), 0.0, 1e-9);
    EXPECT_NEAR(ray.y(), 0.0, 1e-9);
    EXPECT_NEAR(ray.z(), 1.0, 1e-9);
}

TEST(CameraIntrinsics, RoundTripPixelWorldPixelMatches)
{
    const auto K = make_pinhole_640x480();
    const Vector2 pixel0(200.0, 150.0);

    const Vector3 ray = unproject_pixel_to_ray(K, pixel0);
    ASSERT_GT(ray.z(), 0.0);

    // Scale the ray so its endpoint lies on the camera-frame plane
    // z = 5. project_world_to_pixel only depends on x/z and y/z so
    // any positive scaling reproduces the same pixel.
    const Vector3 p_cam = ray * (5.0 / ray.z());

    const ProjectionResult r = project_world_to_pixel(K, p_cam);
    EXPECT_TRUE(r.in_front_of_camera);
    EXPECT_NEAR(r.pixel.x(), pixel0.x(), 1e-6);
    EXPECT_NEAR(r.pixel.y(), pixel0.y(), 1e-6);
}

TEST(CameraIntrinsics, RoundTripWithDistortion)
{
    auto K = make_pinhole_640x480();
    K.k1 = -0.2;
    K.k2 =  0.05;
    K.p1 =  0.001;
    K.p2 = -0.002;

    const Vector2 pixel0(200.0, 150.0);
    const Vector3 ray = unproject_pixel_to_ray(K, pixel0);
    ASSERT_GT(ray.z(), 0.0);

    const Vector3 p_cam = ray * (5.0 / ray.z());
    const ProjectionResult r = project_world_to_pixel(K, p_cam);

    EXPECT_TRUE(r.in_front_of_camera);
    // 1e-5 tolerance — slack added for the iterative undistort step
    // (apply ∘ undistort is identity only to machine precision once
    // the fixed-point diff drops below the tolerance argument).
    EXPECT_NEAR(r.pixel.x(), pixel0.x(), 1e-5);
    EXPECT_NEAR(r.pixel.y(), pixel0.y(), 1e-5);
}

// ---------------------------------------------------------------------------
// Distortion behaviour (tests 8–10)
// ---------------------------------------------------------------------------

TEST(CameraIntrinsics, PureRadialPincushion)
{
    auto K = make_pinhole_640x480();
    Vector3 p_cam;
    p_cam << 0.5, 0.0, 1.0;

    const ProjectionResult r_pin = project_world_to_pixel(K, p_cam);

    // Positive k1 ⇒ pincushion ⇒ image point pushed AWAY from cx.
    K.k1 = 0.1;
    const ProjectionResult r_dis = project_world_to_pixel(K, p_cam);

    const Scalar d_pin = std::abs(r_pin.pixel.x() - K.cx);
    const Scalar d_dis = std::abs(r_dis.pixel.x() - K.cx);
    EXPECT_GT(d_dis, d_pin);
}

TEST(CameraIntrinsics, PureRadialBarrel)
{
    auto K = make_pinhole_640x480();
    Vector3 p_cam;
    p_cam << 0.5, 0.0, 1.0;

    const ProjectionResult r_pin = project_world_to_pixel(K, p_cam);

    // Negative k1 ⇒ barrel ⇒ image point pulled TOWARD cx.
    K.k1 = -0.2;
    const ProjectionResult r_dis = project_world_to_pixel(K, p_cam);

    const Scalar d_pin = std::abs(r_pin.pixel.x() - K.cx);
    const Scalar d_dis = std::abs(r_dis.pixel.x() - K.cx);
    EXPECT_LT(d_dis, d_pin);
}

TEST(CameraIntrinsics, UndistortConvergesQuickly)
{
    auto K = make_pinhole_640x480();
    K.k1 = -0.15;
    K.k2 =  0.02;

    const Vector2 distorted(0.3, 0.2);

    // Cap iterations at 10 — the OpenCV-style fixed point converges
    // in 4–8 steps for moderate distortion.
    const Vector2 undistorted = undistort_brown_conrady(
        K, distorted, /*max_iter=*/10, /*tolerance=*/1e-9);

    // Round-trip residual: apply ∘ undistort must reproduce the
    // input within machine precision once the iteration has settled.
    const Vector2 redistorted = apply_brown_conrady(K, undistorted);
    const Scalar  residual    = (redistorted - distorted).norm();
    EXPECT_LE(residual, 1e-9);
}

// ---------------------------------------------------------------------------
// Validation + FOV (tests 11–12)
// ---------------------------------------------------------------------------

TEST(CameraIntrinsics, ValidateThrowsOnZeroFx)
{
    auto K = make_pinhole_640x480();
    K.fx = 0.0;
    EXPECT_THROW(validate_intrinsics(K), CameraIntrinsicsError);
}

TEST(CameraIntrinsics, FieldOfViewMatchesAtan)
{
    const auto K = make_pinhole_640x480();
    // fov_x = 2 · atan2(half_width, fx) · 180 / π
    //       = 2 · atan2(320, 525)       · 180 / π   ≈ 62.7°
    const Scalar half_w   = static_cast<Scalar>(K.image_width) / 2.0;
    const Scalar expected = 2.0 * std::atan2(half_w, K.fx) * 180.0 / kPi;
    EXPECT_NEAR(field_of_view_x_deg(K), expected, 0.1);
}
