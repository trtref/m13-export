// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_calibration_mode_entry.cpp
// @req SR-CAL-001
//
// Host tests for the explicit on-board calibration-mode entry.

#include "jihad/runtime/calibration_mode_entry.hpp"

#include "hal/i_mag.hpp"
#include "jihad/runtime/imu_source.hpp"

#include <gtest/gtest.h>

using jihad::runtime::CalibrationOrchestrator;
using jihad::runtime::CalPhase;
using jihad::runtime::enter_calibration_mode;
using jihad::runtime::IImuSource;
using jihad::runtime::ImuSample;

using jihad::hal::HalStatus;
using jihad::hal::IMag;
using jihad::hal::MagSample;

namespace {

// Programmable IMU source — emits a fixed valid sample.
class MockImuSource : public IImuSource {
public:
    void set_next(const ImuSample& s) { next_ = s; }
    ImuSample latest() noexcept override { return next_; }
private:
    ImuSample next_ {};
};

class MockMag : public IMag {
public:
    HalStatus init() override { return HalStatus::OK; }
    MagSample read() override { return next_; }
    double nominal_rate_hz() const override { return 100.0; }
    const char* name() const override { return "mock-mag"; }
private:
    MagSample next_ {{0, 0, 0}, 0.0, 0u, 0u, HalStatus::NOT_INITIALIZED};
};

}  // namespace

TEST(CalibrationModeEntry, NullImuSourceRefused)
{
    MockMag mag;
    EXPECT_EQ(nullptr, enter_calibration_mode(nullptr, &mag));
}

TEST(CalibrationModeEntry, ConstructsAndWiresOrchestrator)
{
    MockImuSource imu;
    MockMag mag;
    CalibrationOrchestrator* orch = enter_calibration_mode(&imu, &mag);
    ASSERT_NE(nullptr, orch);
    // Wired correctly: start_gyro returns true only when an IMU source is
    // set (it refuses on a null source), so success proves the wiring.
    EXPECT_TRUE(orch->start_gyro(0.0));
    EXPECT_EQ(CalPhase::GYRO, orch->phase());
}

TEST(CalibrationModeEntry, SingletonIdentityAcrossCalls)
{
    MockImuSource imu_a;
    MockImuSource imu_b;
    MockMag mag;
    CalibrationOrchestrator* a = enter_calibration_mode(&imu_a, &mag);
    CalibrationOrchestrator* b = enter_calibration_mode(&imu_b, nullptr);
    // Firmware-lifetime singleton: the same instance is returned, re-wired
    // to the latest sources (mag may now be null — mag phase unavailable).
    EXPECT_EQ(a, b);
}
