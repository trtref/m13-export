# SPDX-License-Identifier: Apache-2.0
"""J-R11.0.4 — Python parity tests for the pinhole + Brown-Conrady camera
intrinsic primitive (`jihad::gnc::CameraIntrinsics` and free functions
`project_world_to_pixel`, `unproject_pixel_to_ray`, `apply_brown_conrady`,
`undistort_brown_conrady`, `field_of_view_*_deg`).

The C++ implementation in `core_cpp/src/gnc/camera_intrinsics.cpp` is
ground truth (DAL D, design_only).  These tests exercise the same 640×480
pinhole fixture used by the GoogleTest suite
(`core_cpp/tests/test_camera_intrinsics.cpp::make_pinhole_640x480`)
through the pybind11 binding to confirm Python parity.

@req SR-DSN-CAMERA-001, SR-DSN-CAMERA-002, SR-DSN-CAMERA-003
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "py_glue"))

import m13_py  # noqa: E402

if not (hasattr(m13_py, "gnc") and hasattr(m13_py.gnc, "CameraIntrinsics")):
    pytest.skip(
        "jihad::gnc::CameraIntrinsics native module not built — rebuild "
        "py_glue with `cmake --build py_glue/build --target jihad_py`",
        allow_module_level=True,
    )

g = m13_py.gnc


# ---------------------------------------------------------------------------
# Fixture — mirrors `make_pinhole_640x480` from
# core_cpp/tests/test_camera_intrinsics.cpp.
# ---------------------------------------------------------------------------

def make_pinhole_640x480() -> "g.CameraIntrinsics":
    K = g.CameraIntrinsics()
    K.fx = 525.0
    K.fy = 525.0
    K.cx = 319.5
    K.cy = 239.5
    K.image_width = 640
    K.image_height = 480
    K.pixel_pitch_um = 6.0
    return K


# ---------------------------------------------------------------------------
# 1. Projection — center, off-axis, behind-camera
# ---------------------------------------------------------------------------

def test_project_center_of_image() -> None:
    """A point on the optical axis (x = y = 0, z > 0) projects to the
    principal point (cx, cy).  Verdict = InsideImage when within bounds.
    """
    K = make_pinhole_640x480()
    r = g.project_world_to_pixel(K, np.array([0.0, 0.0, 5.0]))
    assert r.in_front_of_camera
    assert r.within_image_bounds
    assert r.verdict == g.ProjectionVerdict.InsideImage
    assert r.pixel[0] == pytest.approx(K.cx, abs=1e-9)
    assert r.pixel[1] == pytest.approx(K.cy, abs=1e-9)


def test_project_offset_point_matches_pinhole_formula() -> None:
    """Pinhole projection: pixel_x = cx + fx · (x/z), pixel_y = cy + fy · (y/z).

    For (x, z) = (1.0, 10.0) and fx = 525 the expected pixel is
    cx + 525 / 10 = 319.5 + 52.5 = 372.0 on the x axis.
    """
    K = make_pinhole_640x480()
    r = g.project_world_to_pixel(K, np.array([1.0, 0.0, 10.0]))
    assert r.in_front_of_camera
    assert r.verdict == g.ProjectionVerdict.InsideImage
    assert r.pixel[0] == pytest.approx(K.cx + K.fx / 10.0, abs=1e-9)
    assert r.pixel[1] == pytest.approx(K.cy, abs=1e-9)


# ---------------------------------------------------------------------------
# 2. Unprojection — pixel → ray
# ---------------------------------------------------------------------------

def test_unproject_principal_point_returns_forward_ray() -> None:
    """Unprojecting the principal point (cx, cy) must yield the pure
    forward ray (0, 0, 1) since the corresponding normalised camera
    coordinates are (0, 0).
    """
    K = make_pinhole_640x480()
    ray = g.unproject_pixel_to_ray(K, np.array([K.cx, K.cy]))
    assert ray[0] == pytest.approx(0.0, abs=1e-9)
    assert ray[1] == pytest.approx(0.0, abs=1e-9)
    assert ray[2] == pytest.approx(1.0, abs=1e-9)


# ---------------------------------------------------------------------------
# 3. Round-trip — project ∘ unproject
# ---------------------------------------------------------------------------

def test_round_trip_project_unproject_recovers_pixel() -> None:
    """Picking an arbitrary pixel, unprojecting to a ray, scaling the ray
    to camera-frame z = 5, and re-projecting must recover the original
    pixel to within iterative-undistort tolerance (1e-6 on either axis).
    """
    K = make_pinhole_640x480()
    pixel0 = np.array([200.0, 150.0])

    ray = g.unproject_pixel_to_ray(K, pixel0)
    assert ray[2] > 0.0
    p_cam = ray * (5.0 / ray[2])

    r = g.project_world_to_pixel(K, p_cam)
    assert r.in_front_of_camera
    assert r.pixel[0] == pytest.approx(pixel0[0], abs=1e-6)
    assert r.pixel[1] == pytest.approx(pixel0[1], abs=1e-6)


# ---------------------------------------------------------------------------
# 4. Distortion — zero coefficients = identity
# ---------------------------------------------------------------------------

def test_distortion_zero_returns_input_unchanged() -> None:
    """With all distortion coefficients = 0, `apply_brown_conrady` is the
    identity on normalised camera coordinates.
    """
    K = make_pinhole_640x480()
    K.k1 = K.k2 = K.k3 = K.p1 = K.p2 = 0.0
    point = np.array([0.3, -0.2])
    out = g.apply_brown_conrady(K, point)
    assert out[0] == pytest.approx(point[0], abs=1e-12)
    assert out[1] == pytest.approx(point[1], abs=1e-12)


# ---------------------------------------------------------------------------
# 5. Distortion round-trip
# ---------------------------------------------------------------------------

def test_distortion_apply_then_undistort_round_trip() -> None:
    """`undistort_brown_conrady` is the fixed-point inverse of
    `apply_brown_conrady`.  Composing the two must recover the input
    within the iterative tolerance (1e-9 by default).
    """
    K = make_pinhole_640x480()
    K.k1 = -0.15
    K.k2 = 0.02
    K.p1 = 0.001
    K.p2 = -0.002

    point = np.array([0.3, 0.2])
    distorted = g.apply_brown_conrady(K, point)
    recovered = g.undistort_brown_conrady(K, distorted)
    assert recovered[0] == pytest.approx(point[0], abs=1e-9)
    assert recovered[1] == pytest.approx(point[1], abs=1e-9)


# ---------------------------------------------------------------------------
# 6. Distortion direction — pincushion vs barrel
# ---------------------------------------------------------------------------

def test_positive_k1_is_pincushion_pushes_edges_outward() -> None:
    """Positive k1 → pincushion distortion → off-centre image points
    move FURTHER from the principal point.  Negative k1 → barrel →
    points move CLOSER to the principal point.  Mirrors the
    `PureRadialPincushion` / `PureRadialBarrel` GoogleTests.
    """
    K = make_pinhole_640x480()
    p_cam = np.array([0.5, 0.0, 1.0])
    r_pinhole = g.project_world_to_pixel(K, p_cam)
    d_pin = abs(r_pinhole.pixel[0] - K.cx)

    K.k1 = 0.1
    r_pincushion = g.project_world_to_pixel(K, p_cam)
    d_dist = abs(r_pincushion.pixel[0] - K.cx)
    assert d_dist > d_pin

    K.k1 = -0.2
    r_barrel = g.project_world_to_pixel(K, p_cam)
    d_barrel = abs(r_barrel.pixel[0] - K.cx)
    assert d_barrel < d_pin


# ---------------------------------------------------------------------------
# 7. Intrinsic-matrix structure
# ---------------------------------------------------------------------------

def test_intrinsics_matrix_is_3x3_upper_triangular() -> None:
    """K = [[fx, skew, cx], [0, fy, cy], [0, 0, 1]] — verify shape and
    the exact element pattern with skew = 0 (standard rectangular-pixel
    sensor).
    """
    K = make_pinhole_640x480()
    K.skew = 0.0
    mat = K.K
    assert mat.shape == (3, 3)
    assert mat[0, 0] == pytest.approx(K.fx, abs=1e-12)
    assert mat[0, 1] == pytest.approx(0.0, abs=1e-12)
    assert mat[0, 2] == pytest.approx(K.cx, abs=1e-12)
    assert mat[1, 0] == pytest.approx(0.0, abs=1e-12)
    assert mat[1, 1] == pytest.approx(K.fy, abs=1e-12)
    assert mat[1, 2] == pytest.approx(K.cy, abs=1e-12)
    assert mat[2, 0] == pytest.approx(0.0, abs=1e-12)
    assert mat[2, 1] == pytest.approx(0.0, abs=1e-12)
    assert mat[2, 2] == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# 8. Field-of-view helper
# ---------------------------------------------------------------------------

def test_field_of_view_matches_atan2_formula() -> None:
    """fov_x = 2 · atan2(width/2, fx).  For a 640-px sensor at fx = 525
    the expected horizontal FOV is ≈ 62.7°; the binding must reproduce
    the closed-form value to within 0.1°.
    """
    K = make_pinhole_640x480()
    expected_x = 2.0 * math.degrees(math.atan2(K.image_width / 2.0, K.fx))
    expected_y = 2.0 * math.degrees(math.atan2(K.image_height / 2.0, K.fy))
    assert g.field_of_view_x_deg(K) == pytest.approx(expected_x, abs=0.1)
    assert g.field_of_view_y_deg(K) == pytest.approx(expected_y, abs=0.1)
