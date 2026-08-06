// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/orientation_detector.cpp
// @req SR-CAL-001
// J-R2.3.10 — see header for design notes.

#include "jihad/runtime/orientation_detector.hpp"

#include <cmath>

namespace jihad::runtime {

OrientationDetector::OrientationDetector(OrientationDetectorConfig cfg) noexcept
    : cfg_(cfg) {}

Pose OrientationDetector::classify(const Vector3& a) const noexcept {
    const Scalar g   = cfg_.gravity_m_s2;
    const Scalar thr = cfg_.accept_threshold;

    auto near = [thr](Scalar v, Scalar target) noexcept {
        return std::fabs(v - target) < thr;
    };

    if (near(a(0),  g) && near(a(1), 0.0) && near(a(2), 0.0)) return Pose::TAIL_DOWN;
    if (near(a(0), -g) && near(a(1), 0.0) && near(a(2), 0.0)) return Pose::NOSE_DOWN;
    if (near(a(0), 0.0) && near(a(1),  g) && near(a(2), 0.0)) return Pose::LEFT;
    if (near(a(0), 0.0) && near(a(1), -g) && near(a(2), 0.0)) return Pose::RIGHT;
    if (near(a(0), 0.0) && near(a(1), 0.0) && near(a(2),  g)) return Pose::UPSIDE_DOWN;
    if (near(a(0), 0.0) && near(a(1), 0.0) && near(a(2), -g)) return Pose::RIGHTSIDE_UP;

    return Pose::UNKNOWN;
}

Matrix3 OrientationDetector::expected_body_to_ned(Pose pose) const noexcept {
    // Build R such that R · [0,0,1] = unit gravity direction in body
    // frame for the given pose. Then R · [0,0,+g] = expected accel
    // reading at rest.
    //
    // Each rotation below maps NED's gravity vector (down = +Z_NED)
    // into the body axis along which gravity falls in that pose.
    //
    // Rows of R are the body-axes expressed in NED frame.

    Matrix3 R = Matrix3::Identity();

    switch (pose) {
        case Pose::RIGHTSIDE_UP:
            // body = NED. gravity along +Z_body.
            R = Matrix3::Identity();
            break;
        case Pose::UPSIDE_DOWN:
            // 180° roll about X. gravity along -Z_body (+g in NED → -g
            // body Z): Diag(1, -1, -1).
            R << 1,  0,  0,
                 0, -1,  0,
                 0,  0, -1;
            break;
        case Pose::TAIL_DOWN:
            // Nose up: 90° pitch up about Y. gravity along +X_body.
            //    R · [0,0,1]_NED = [+1,0,0]_body
            R << 0, 0, 1,
                 0, 1, 0,
                -1, 0, 0;
            break;
        case Pose::NOSE_DOWN:
            // Nose down: -90° pitch about Y. gravity along -X_body.
            R <<  0, 0, -1,
                  0, 1,  0,
                  1, 0,  0;
            break;
        case Pose::LEFT:
            // Right side down (left up): 90° roll about X. gravity along +Y_body.
            R << 1,  0, 0,
                 0,  0, 1,
                 0, -1, 0;
            break;
        case Pose::RIGHT:
            // Left side down: -90° roll about X. gravity along -Y_body.
            R << 1, 0,  0,
                 0, 0, -1,
                 0, 1,  0;
            break;
        case Pose::UNKNOWN:
        default:
            R = Matrix3::Identity();
            break;
    }
    return R;
}

const char* OrientationDetector::label(Pose pose) noexcept {
    switch (pose) {
        case Pose::TAIL_DOWN:    return "tail_down";
        case Pose::NOSE_DOWN:    return "nose_down";
        case Pose::LEFT:         return "left";
        case Pose::RIGHT:        return "right";
        case Pose::UPSIDE_DOWN:  return "upside_down";
        case Pose::RIGHTSIDE_UP: return "rightside_up";
        case Pose::UNKNOWN:
        default:                 return "unknown";
    }
}

}  // namespace jihad::runtime
