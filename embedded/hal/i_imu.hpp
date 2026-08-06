/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/hal/i_imu.hpp — IMU (gyro + accel + temperature) abstract interface.
// @req SR-HAL-001
// @req SR-TIM-002

#pragma once

#include "hal_types.hpp"

namespace jihad::hal {

// IIMU — single inertial measurement unit interface.
//
// Implementations must be thread-safe for concurrent read() from a single
// reader thread; multi-reader is NOT required (the hot path uses one reader).
//
// read() shall NEVER allocate dynamic memory.
// read() shall return immediately (non-blocking). If no new sample is
// available, return the last cached one with status=OK and the same
// sample_count as the previous read.
class IIMU {
public:
    virtual ~IIMU() = default;

    // One-time configuration (e.g., open SPI bus and configure the IMU).
    // Returns OK on success. Idempotent if called twice.
    virtual HalStatus init() = 0;

    // Latest sample. For sensors that publish periodically (e.g., DMA-driven
    // SPI), this returns the most-recent buffered value.
    virtual ImuSample read() = 0;

    // Optional: nominal sample rate (Hz). Used by the scheduler / FDIR.
    virtual double nominal_rate_hz() const = 0;

    // Optional: human-readable identification ("ICM42688", "BMI088", "mock-imu").
    virtual const char* name() const = 0;
};

}  // namespace jihad::hal
