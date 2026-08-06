// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/seeker_source.hpp
// @req SR-RT-FLIGHT-TASKS-001
// @req SR-HAL-001
//
// `ISeekerSource` — abstract reader for the latest terminal-phase seeker
// measurement (J-SEEKER-ACTIVATION). Mirrors the `IImuSource` pattern:
// concrete flight implementations adapt a `hal::ISeeker` driver
// (`embedded/drivers/seeker/gimbal_ir_serial/`, `.../rpi_camera_v3/`),
// host tests inject a fake that emits whatever measurement the test
// constructed.
//
// Keep this header free of HAL / FreeRTOS / pthread / Eigen headers so
// the runtime layer does NOT take a hard dependency on the HAL layer
// (the firmware-side adapter — `flight_bindings.cpp::SeekerSourceAdapter`
// — owns the `hal::ISeeker` → `SeekerMeasurement` translation, exactly
// like the IMU source adapter owns the `hal::IIMU` → `ImuSample` one).
//
// The seeker reports line-of-sight ANGLES + RATES in the BODY frame (the
// hardware's gimbal/strap-down convention). The runtime adapter
// (`flight_tasks.cpp`) rotates the body-frame LOS rate into NED and
// stamps `gnc::NavState.los_rate_meas_ned` so the same
// `ProportionalNavigationGuidance` the host sim uses consumes it (Rule
// #5 Track B axiom 1 — same code, sim and flight).

#pragma once

#include "jihad/common/types.hpp"

namespace jihad::runtime {

// Latest seeker measurement. POD; mirrors the flight-relevant subset of
// `jihad::hal::SeekerFrame` (the runtime layer must not include the HAL
// header, so the fields are duplicated here as plain `Scalar`/`bool`).
// `valid` is false until the driver has produced at least one frame;
// `lock` is the hardware's "I am tracking the target" bit (the physical
// acquisition gate the on-board PN-LOS feed ANDs with the uncage guard).
struct SeekerMeasurement {
    Scalar t                 = 0.0;    // source timestamp (s, monotonic)
    Scalar los_az_rad        = 0.0;    // body-frame azimuth (yaw) LOS angle
    Scalar los_el_rad        = 0.0;    // body-frame elevation (pitch) LOS angle
    Scalar los_az_rate_rad_s = 0.0;    // body-frame azimuth LOS rate
    Scalar los_el_rate_rad_s = 0.0;    // body-frame elevation LOS rate
    Scalar range_m           = 0.0;    // measured slant range to target
    bool   range_valid       = false;  // true when range_m is trustworthy
    bool   lock              = false;  // hardware lock (physical acquisition)
    bool   valid             = false;  // false = no frame produced yet
};

class ISeekerSource {
public:
    virtual ~ISeekerSource() = default;

    // Non-blocking — returns the most recent seeker measurement. If no
    // frame has ever been produced, `latest().valid` shall be false.
    // Must be safe to call from the hot path: O(1), allocation-free,
    // no exceptions.
    virtual SeekerMeasurement latest() noexcept = 0;
};

}  // namespace jihad::runtime
