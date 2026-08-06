// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/imu_source.hpp
// @req SR-RT-FLIGHT-TASKS-001
//
// `IImuSource` — abstract reader for the latest IMU sample.  Concrete
// flight implementations come from the IMU drivers (`embedded/drivers/imu/
// invensense/icm42688p/`, etc.); host tests inject a `MockImuSource`
// that emits whatever sample the test constructed.
//
// Keep this header free of FreeRTOS / pthread / Eigen headers so that
// every IMU driver can include it without picking up a heavy transitive.
// The runtime adapter (`flight_tasks.cpp`) converts `ImuSample` into the
// `gnc::SimSnapshot` field set the NavigationBackend expects.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/gnc/types.hpp"

namespace jihad::runtime {

// Latest IMU sample.  Mirrors the subset of `gnc::SimSnapshot` that an
// IMU produces — no GPS / baro / mass / thrust.  Time is the source's
// best estimate of when the sample was acquired (monotonic, seconds).
struct ImuSample {
    Scalar              t                = 0.0;
    gnc::StoredVec3     angular_velocity = gnc::StoredVec3::Zero();   // body, rad/s
    gnc::StoredVec3     accel_body       = gnc::StoredVec3::Zero();   // m/s², specific force
    bool                has_accel        = false;
    bool                valid            = false;  // false = no sample yet
};

class IImuSource {
public:
    virtual ~IImuSource() = default;

    // Non-blocking — returns the most recent sample available.  If no
    // sample has ever been produced, `latest().valid` shall be false.
    // Must be safe to call from the hot path: O(1), allocation-free,
    // no exceptions.
    virtual ImuSample latest() noexcept = 0;
};

}  // namespace jihad::runtime
