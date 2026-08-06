// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// embedded/drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.hpp —
// Raspberry Pi Camera v3 NoIR (Sony IMX708) seeker driver — J-R11.7.2.
//
// @req SR-DSN-RPI-CAMERA-001 SR-DSN-RPI-CAMERA-002 SR-DSN-RPI-CAMERA-003
//
// Design/simulation driver class for a future visible-light seeker chain on a
// Raspberry Pi 5 (or Compute Module 5) companion. It is not a production
// libcamera backend and is never linked into an STM32 flight image. The
// intended companion-side path is:
//
//   CameraFrame --> CentroidExtractor --> SceneMatcher
//                   (R11.4.1)            (R11.5.x)
//
// In this session the driver compiles host-only with a `MockFrameSource`
// so unit tests and the design reviewer can exercise the configuration,
// lifecycle, frame-read, and diagnostics paths without touching real
// silicon. The actual `libcamera`/`v4l2` calls — opening `/dev/video0`,
// negotiating the IMX708 format, queueing/dequeueing v4l2 buffers, and
// mapping the YUV/raw plane into the returned `Eigen::MatrixXd` — remain
// unimplemented. A future R11.9 companion/HIL integration must also provide a
// separately catalogued LOS-data bridge to the flight computer. Until then
// the host build requires `MockFrameSource` and makes no silicon claim.
//
// Placed under `embedded/drivers/seeker/rpi_camera_v3/` (NOT
// `embedded/rpi/`) so it follows the JIHAD driver-tree convention
// `embedded/drivers/<sensor_type>/<chip>/` used by the imu/baro/gps
// drivers (e.g. `embedded/drivers/imu/bmi088/`). Platform-specific
// folders (`embedded/rpi/`, `embedded/stm32/`, `embedded/linux/`) are
// reserved for platform HAL factories, not device drivers.
//
// References (consulted while authoring this header; no external
// dependencies pulled into the host build):
//
//   * libcamera API (Raspberry Pi fork) — application-layer camera
//     pipeline (Camera, Request, ControlList, Stream) and pixel
//     format negotiation:
//         https://libcamera.org/api-html/
//         https://github.com/raspberrypi/libcamera
//     The R11.9 integration uses libcamera's request/response model
//     to keep allocation off the hot path; this header reserves the
//     `mock_source_` slot as the seam where the real `Stream*` will
//     be plugged in.
//
//   * Raspberry Pi Camera v3 NoIR — product brief and Sony IMX708
//     sensor datasheet (1/2.43", 11.9 MP, 4608×2592 max @ 14 fps,
//     1080p @ 50 fps, 720p @ 120 fps, on-chip HDR, analog gain
//     1.0..16.0, exposure window 6..1e6 µs):
//         https://datasheets.raspberrypi.com/camera/camera-module-3-product-brief.pdf
//     The NoIR variant ships without the IR-cut filter, which is
//     what makes it usable for low-light visible-band seeking and
//     for NIR scene-matching tests at dawn/dusk — hence the
//     `noir_filter_installed` flag in `RpiCameraV3Config`.
//
//   * V4L2 (Video for Linux 2) kernel API — `/dev/videoN` device
//     model, format negotiation (`VIDIOC_S_FMT`), buffer queueing
//     (`VIDIOC_QBUF`/`VIDIOC_DQBUF`), and poll/select integration:
//         https://www.kernel.org/doc/html/latest/userspace-api/media/v4l/v4l2.html
//     Even when libcamera owns the pipeline, the underlying device
//     path is still `/dev/video0` on the RPi 5 carrier — recorded
//     in `RpiCameraV3Config::device_path` for diagnostics.

#pragma once

// HAL interface this driver implements (left as include only — the
// concrete `ISeeker` adapter is wired in R11.9, after the libcamera
// backend lands; this session only ships the device-side state
// machine + diagnostics).
#include "hal/hal_types.hpp"
#include "hal/i_seeker.hpp"

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

#include <cstddef>
#include <functional>
#include <stdexcept>
#include <string>

namespace jihad::drivers::rpi_camera_v3 {

// ---------------------------------------------------------------------------
// Configuration enums
// ---------------------------------------------------------------------------

// Resolution presets supported by the IMX708. The numeric values map to
// libcamera `StreamConfiguration::size` selections; only modes that
// actually exist on the RPi v3 sensor are exposed.
enum class RpiCameraResolution {
    Q640x480,        // QVGA-ish — low-bandwidth telemetry, 120 fps capable.
    HD1280x720,      // 720p — default closed-loop target (60 fps).
    FullHD1920x1080, // 1080p — high-detail acquisition (50 fps cap).
    Raw4608x2592     // Full IMX708 sensor — diagnostics only (~14 fps).
};

// Pixel format / packing. `Compressed_YUV420` is the standard libcamera
// `formats::YUV420` path; raw modes expose the Bayer-pattern data for
// sub-pixel centroid processing (R11.4.1).
enum class RpiCameraRawMode {
    Compressed_YUV420,  // formats::YUV420 — 12 bpp planar, ISP-corrected.
    Raw10,              // formats::SRGGB10 packed — 10-bit Bayer.
    Raw12               // formats::SRGGB12 packed — 12-bit Bayer, max DR.
};

// Driver-side fault classification (independent from `hal::HalStatus`
// so that the diagnostics surface can carry RPi-specific causes while
// the eventual `ISeeker::read()` adapter maps to `HalStatus`).
enum class RpiCameraFault {
    None,
    DeviceNotFound,        // `/dev/video0` missing on the RPi target.
    ConfigurationFailed,   // libcamera `Camera::configure()` rejected request.
    FrameDropped,          // v4l2 buffer-queue overrun or empty mock frame.
    TimeoutWaitingFrame    // > 2 frame periods elapsed without a buffer.
};

// ---------------------------------------------------------------------------
// Configuration struct
// ---------------------------------------------------------------------------
struct RpiCameraV3Config {
    RpiCameraResolution resolution = RpiCameraResolution::HD1280x720;
    RpiCameraRawMode    raw_mode   = RpiCameraRawMode::Compressed_YUV420;
    int                 frame_rate_hz = 60;                  // 30, 60, 120 supported
    Scalar              exposure_time_ms = 5.0;              // manual exposure (0, 100] ms
    Scalar              analog_gain      = 1.0;              // [1.0, 16.0] IMX708 range
    std::string         device_path      = "/dev/video0";    // V4L2 node (informational)
    bool                noir_filter_installed = true;        // v3 NoIR: no IR-cut filter
};

// ---------------------------------------------------------------------------
// Diagnostics struct — exposed via `diagnostics()`
// ---------------------------------------------------------------------------
struct RpiCameraDiagnostics {
    int            frames_captured        = 0;
    int            frames_dropped         = 0;
    Scalar         actual_frame_rate_hz   = 0.0;
    Scalar         last_frame_latency_ms  = 0.0;
    RpiCameraFault last_fault             = RpiCameraFault::None;
};

// ---------------------------------------------------------------------------
// MockFrameSource — host-only seam.
//
// Tests + the design reviewer inject synthetic frames here. The
// `next_frame` callback returns a single greyscale `Eigen::MatrixXd`
// shaped (`frame_height` × `frame_width`); an empty matrix signals
// a dropped frame to exercise the fault path.
// ---------------------------------------------------------------------------
struct MockFrameSource {
    int                              frame_width  = 1280;
    int                              frame_height = 720;
    std::function<Eigen::MatrixXd()> next_frame;   // nullable; throws if null on read.
};

// ---------------------------------------------------------------------------
// Exception type — all validation / state errors flow through this class
// (kept distinct from `std::runtime_error` callers so test code can
// assert on the concrete type without catching unrelated errors).
// ---------------------------------------------------------------------------
class RpiCameraV3DriverError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// RpiCameraV3Driver — the driver class.
//
// Naming follows the JIHAD driver convention: `<ChipName>Driver`
// (matches `Bmi088Driver`, `Bmp388Driver`, `UbxGpsDriver`, ...).
//
// Lifecycle:
//   1. construct (no resources held).
//   2. configure(cfg)           // validate + store
//   3. use_mock_source(mock)    // host tests only; R11.9 will open device
//   4. start()                  // resets diagnostics, flips `started_`
//   5. read_latest_frame() ...  // call per scheduler tick
//   6. stop()                   // flip `started_` off; safe to start() again
// ---------------------------------------------------------------------------
class RpiCameraV3Driver {
   public:
    RpiCameraV3Driver();

    void configure(const RpiCameraV3Config& cfg);
    void use_mock_source(const MockFrameSource& mock);
    void start();
    void stop();

    // Returns latest frame as a greyscale matrix
    // (`frame.rows()` × `frame.cols()` = height × width).
    //
    // Throws `RpiCameraV3DriverError` if:
    //   * not started,
    //   * no mock source configured and the real camera path is
    //     unavailable (the R11.9 libcamera backend has not landed yet),
    //   * the mock callback is null,
    //   * the callback returned an empty matrix (recorded as
    //     `FrameDropped`).
    Eigen::MatrixXd read_latest_frame();

    // Throttle / gain control mid-flight (mirrors the libcamera
    // `controls::ExposureTime` and `controls::AnalogueGain` knobs).
    void set_exposure_time_ms(Scalar exposure_ms);
    void set_analog_gain(Scalar gain);

    // Diagnostic accessors.
    const RpiCameraV3Config&     config() const;
    const RpiCameraDiagnostics&  diagnostics() const;
    bool                         is_started() const;
    RpiCameraFault               last_fault() const;

   private:
    RpiCameraV3Config     config_;
    MockFrameSource       mock_source_;
    bool                  has_mock_ = false;
    bool                  started_  = false;
    RpiCameraDiagnostics  diag_;
};

}  // namespace jihad::drivers::rpi_camera_v3
