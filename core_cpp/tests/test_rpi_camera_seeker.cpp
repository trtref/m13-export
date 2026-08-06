// SPDX-License-Identifier: Apache-2.0
//
// core_cpp/tests/test_rpi_camera_seeker.cpp — Unit tests for the
// Raspberry Pi Camera v3 NoIR (IMX708) seeker driver (J-R11.7.2).
// See `embedded/drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.hpp`
// for design notes and the full reference list (libcamera, IMX708
// product brief, V4L2 API).
//
// @req SR-DSN-RPI-CAMERA-001 SR-DSN-RPI-CAMERA-002 SR-DSN-RPI-CAMERA-003

#include "drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.hpp"

#include <gtest/gtest.h>

#include <Eigen/Dense>

using namespace jihad::drivers::rpi_camera_v3;

namespace {

// ---------------------------------------------------------------------------
// default_config — canonical 720p / 60 fps / 5 ms exposure / unity-gain
// baseline that every lifecycle / frame-read test starts from. Mirrors
// the struct defaults declared in `RpiCameraV3Config`.
// ---------------------------------------------------------------------------
RpiCameraV3Config default_config()
{
    RpiCameraV3Config c;
    c.resolution            = RpiCameraResolution::HD1280x720;
    c.raw_mode              = RpiCameraRawMode::Compressed_YUV420;
    c.frame_rate_hz         = 60;
    c.exposure_time_ms      = 5.0;
    c.analog_gain           = 1.0;
    c.device_path           = "/dev/video0";
    c.noir_filter_installed = true;
    return c;
}

// ---------------------------------------------------------------------------
// constant_grey_source — mock frame source that returns a flat
// `height × width` matrix filled with `grey`. Used by every test
// that needs a "successful read" path.
// ---------------------------------------------------------------------------
MockFrameSource constant_grey_source(int width, int height, double grey)
{
    MockFrameSource m;
    m.frame_width  = width;
    m.frame_height = height;
    m.next_frame   = [width, height, grey]() -> Eigen::MatrixXd {
        return Eigen::MatrixXd::Constant(height, width, grey);
    };
    return m;
}

// ---------------------------------------------------------------------------
// empty_source — mock that returns a 0×0 matrix to exercise the
// FrameDropped fault path.
// ---------------------------------------------------------------------------
MockFrameSource empty_source()
{
    MockFrameSource m;
    m.frame_width  = 1280;
    m.frame_height = 720;
    m.next_frame   = []() -> Eigen::MatrixXd { return Eigen::MatrixXd(); };
    return m;
}

}  // namespace

// ---------------------------------------------------------------------------
// CONFIG (3 tests)
// ---------------------------------------------------------------------------

TEST(RpiCameraSeeker, ConfigureValidArguments)
{
    RpiCameraV3Driver seeker;
    const auto cfg = default_config();
    ASSERT_NO_THROW(seeker.configure(cfg));

    EXPECT_EQ(seeker.config().resolution, RpiCameraResolution::HD1280x720);
    EXPECT_EQ(seeker.config().raw_mode, RpiCameraRawMode::Compressed_YUV420);
    EXPECT_EQ(seeker.config().frame_rate_hz, 60);
    EXPECT_DOUBLE_EQ(seeker.config().exposure_time_ms, 5.0);
    EXPECT_DOUBLE_EQ(seeker.config().analog_gain, 1.0);
    EXPECT_EQ(seeker.config().device_path, "/dev/video0");
    EXPECT_TRUE(seeker.config().noir_filter_installed);
}

TEST(RpiCameraSeeker, ConfigureRejectsInvalidFrameRate)
{
    RpiCameraV3Driver seeker;
    auto cfg = default_config();
    cfg.frame_rate_hz = 15;   // not in {30, 60, 120}
    EXPECT_THROW(seeker.configure(cfg), RpiCameraV3DriverError);
}

TEST(RpiCameraSeeker, ConfigureRejectsZeroExposure)
{
    RpiCameraV3Driver seeker;
    auto cfg = default_config();
    cfg.exposure_time_ms = 0.0;
    EXPECT_THROW(seeker.configure(cfg), RpiCameraV3DriverError);
}

// ---------------------------------------------------------------------------
// LIFECYCLE (3 tests)
// ---------------------------------------------------------------------------

TEST(RpiCameraSeeker, StartFailsWithoutMockOrDevice)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    EXPECT_THROW(seeker.start(), RpiCameraV3DriverError);
    EXPECT_FALSE(seeker.is_started());
}

TEST(RpiCameraSeeker, StartSucceedsWithMock)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    seeker.use_mock_source(constant_grey_source(1280, 720, 128.0));
    ASSERT_NO_THROW(seeker.start());
    EXPECT_TRUE(seeker.is_started());
}

TEST(RpiCameraSeeker, StopResetsStartedFlag)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    seeker.use_mock_source(constant_grey_source(1280, 720, 128.0));
    seeker.start();
    ASSERT_TRUE(seeker.is_started());

    seeker.stop();
    EXPECT_FALSE(seeker.is_started());
}

// ---------------------------------------------------------------------------
// FRAME READ (3 tests)
// ---------------------------------------------------------------------------

TEST(RpiCameraSeeker, ReadLatestFrameReturnsMockFrame)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    seeker.use_mock_source(constant_grey_source(1280, 720, 128.0));
    seeker.start();

    const Eigen::MatrixXd frame = seeker.read_latest_frame();
    ASSERT_EQ(frame.rows(), 720);
    ASSERT_EQ(frame.cols(), 1280);
    EXPECT_DOUBLE_EQ(frame.minCoeff(), 128.0);
    EXPECT_DOUBLE_EQ(frame.maxCoeff(), 128.0);
}

TEST(RpiCameraSeeker, ReadIncrementsFramesCounter)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    seeker.use_mock_source(constant_grey_source(1280, 720, 128.0));
    seeker.start();

    for (int i = 0; i < 5; ++i) {
        ASSERT_NO_THROW(seeker.read_latest_frame());
    }
    EXPECT_EQ(seeker.diagnostics().frames_captured, 5);
    EXPECT_EQ(seeker.diagnostics().frames_dropped, 0);
    EXPECT_EQ(seeker.diagnostics().last_fault, RpiCameraFault::None);
}

TEST(RpiCameraSeeker, EmptyFrameTriggersFrameDroppedFault)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    seeker.use_mock_source(empty_source());
    seeker.start();

    EXPECT_THROW(seeker.read_latest_frame(), RpiCameraV3DriverError);
    EXPECT_EQ(seeker.diagnostics().last_fault, RpiCameraFault::FrameDropped);
    EXPECT_EQ(seeker.diagnostics().frames_dropped, 1);
}

// ---------------------------------------------------------------------------
// CONTROL (2 tests)
// ---------------------------------------------------------------------------

TEST(RpiCameraSeeker, SetExposureUpdatesConfig)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    ASSERT_NO_THROW(seeker.set_exposure_time_ms(10.0));
    EXPECT_DOUBLE_EQ(seeker.config().exposure_time_ms, 10.0);
}

TEST(RpiCameraSeeker, SetGainOutOfRangeThrows)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    EXPECT_THROW(seeker.set_analog_gain(20.0), RpiCameraV3DriverError);
    // Config field must remain unchanged on failure.
    EXPECT_DOUBLE_EQ(seeker.config().analog_gain, 1.0);
}

// ---------------------------------------------------------------------------
// DIAGNOSTICS (1 test)
// ---------------------------------------------------------------------------

TEST(RpiCameraSeeker, DiagnosticsResetOnStart)
{
    RpiCameraV3Driver seeker;
    seeker.configure(default_config());
    seeker.use_mock_source(constant_grey_source(1280, 720, 128.0));
    seeker.start();

    ASSERT_NO_THROW(seeker.read_latest_frame());
    ASSERT_EQ(seeker.diagnostics().frames_captured, 1);

    seeker.stop();
    seeker.start();   // restart resets diagnostics
    EXPECT_EQ(seeker.diagnostics().frames_captured, 0);
    EXPECT_EQ(seeker.diagnostics().frames_dropped, 0);
    EXPECT_EQ(seeker.diagnostics().last_fault, RpiCameraFault::None);
}
