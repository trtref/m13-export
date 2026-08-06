// SPDX-License-Identifier: Apache-2.0
//
// embedded/drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.cpp —
// Raspberry Pi Camera v3 NoIR (Sony IMX708) seeker driver — J-R11.7.2.
//
// CATEGORY: design_only
//
// @req SR-DSN-RPI-CAMERA-001 SR-DSN-RPI-CAMERA-002 SR-DSN-RPI-CAMERA-003
//
// This translation unit is host-only in the J-R11.7.2 scope: it does
// NOT call any libcamera or v4l2 API. The state machine, validation,
// diagnostics, and `MockFrameSource` plumbing all live here; the
// silicon-side bring-up (`libcamera::CameraManager::start()`,
// `Camera::configure()`, `Request::reuse()`, `Stream*` mapping, and
// the v4l2 `VIDIOC_QBUF`/`VIDIOC_DQBUF` polling loop) lands in the
// R11.9 HIL bench session behind a compile-time guard. See
// `rpi_camera_v3_driver.hpp` for the full reference list (libcamera
// API, IMX708 product brief, V4L2 kernel API).

#include "drivers/seeker/rpi_camera_v3/rpi_camera_v3_driver.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <sstream>

namespace jihad::drivers::rpi_camera_v3 {

namespace {

// IMX708 / libcamera-supported frame rates exposed by this driver.
// The full sensor supports more rates, but the closed-loop scheduler
// only ever runs at one of these three; constraining the surface
// avoids surprises in the R11.9 integration.
constexpr int kAllowedFrameRates[] = {30, 60, 120};

bool is_allowed_frame_rate(int fps) {
    for (int allowed : kAllowedFrameRates) {
        if (fps == allowed) {
            return true;
        }
    }
    return false;
}

}  // namespace

// ---------------------------------------------------------------------------
// Construction
// ---------------------------------------------------------------------------
RpiCameraV3Driver::RpiCameraV3Driver()
    : config_(),
      mock_source_(),
      has_mock_(false),
      started_(false),
      diag_() {}

// ---------------------------------------------------------------------------
// configure — validate every field before storing.
// ---------------------------------------------------------------------------
void RpiCameraV3Driver::configure(const RpiCameraV3Config& cfg) {
    if (!is_allowed_frame_rate(cfg.frame_rate_hz)) {
        std::ostringstream oss;
        oss << "RpiCameraV3Driver::configure: frame_rate_hz="
            << cfg.frame_rate_hz << " not in {30, 60, 120}";
        throw RpiCameraV3DriverError(oss.str());
    }
    if (!(cfg.exposure_time_ms > 0.0) || !(cfg.exposure_time_ms <= 100.0)) {
        std::ostringstream oss;
        oss << "RpiCameraV3Driver::configure: exposure_time_ms="
            << cfg.exposure_time_ms << " must be in (0, 100] ms";
        throw RpiCameraV3DriverError(oss.str());
    }
    if (!(cfg.analog_gain >= 1.0) || !(cfg.analog_gain <= 16.0)) {
        std::ostringstream oss;
        oss << "RpiCameraV3Driver::configure: analog_gain="
            << cfg.analog_gain << " must be in [1.0, 16.0] (IMX708)";
        throw RpiCameraV3DriverError(oss.str());
    }
    if (cfg.device_path.empty()) {
        throw RpiCameraV3DriverError(
            "RpiCameraV3Driver::configure: device_path must be non-empty");
    }
    config_ = cfg;
}

// ---------------------------------------------------------------------------
// use_mock_source — host-only test seam.
// ---------------------------------------------------------------------------
void RpiCameraV3Driver::use_mock_source(const MockFrameSource& mock) {
    if (mock.frame_width <= 0 || mock.frame_height <= 0) {
        std::ostringstream oss;
        oss << "RpiCameraV3Driver::use_mock_source: frame dims must be > 0 "
               "(got "
            << mock.frame_width << "x" << mock.frame_height << ")";
        throw RpiCameraV3DriverError(oss.str());
    }
    mock_source_ = mock;
    has_mock_    = true;
}

// ---------------------------------------------------------------------------
// start — reset diagnostics, flip state. Real-device opening is
// deferred to the R11.9 HIL bench session, so the host build refuses
// to start without a mock.
// ---------------------------------------------------------------------------
void RpiCameraV3Driver::start() {
    if (started_) {
        return;
    }
    if (!has_mock_) {
        throw RpiCameraV3DriverError(
            "RpiCameraV3Driver::start: no mock source configured and the real "
            "libcamera/v4l2 backend lands in R11.9 (HIL bench); host build "
            "requires use_mock_source() before start()");
    }
    diag_.frames_captured       = 0;
    diag_.frames_dropped        = 0;
    diag_.actual_frame_rate_hz  = 0.0;
    diag_.last_frame_latency_ms = 0.0;
    diag_.last_fault            = RpiCameraFault::None;
    started_                    = true;
}

void RpiCameraV3Driver::stop() {
    started_ = false;
}

// ---------------------------------------------------------------------------
// read_latest_frame — call once per scheduler tick.
// ---------------------------------------------------------------------------
Eigen::MatrixXd RpiCameraV3Driver::read_latest_frame() {
    if (!started_) {
        throw RpiCameraV3DriverError(
            "RpiCameraV3Driver::read_latest_frame: not started");
    }
    if (!has_mock_) {
        throw RpiCameraV3DriverError(
            "RpiCameraV3Driver::read_latest_frame: no frame source");
    }
    if (!mock_source_.next_frame) {
        throw RpiCameraV3DriverError(
            "RpiCameraV3Driver::read_latest_frame: mock has null callback");
    }

    const auto t_start = std::chrono::steady_clock::now();
    Eigen::MatrixXd frame = mock_source_.next_frame();
    const auto t_end = std::chrono::steady_clock::now();
    const Scalar latency_ms =
        std::chrono::duration<Scalar, std::milli>(t_end - t_start).count();

    if (frame.size() == 0) {
        diag_.last_fault = RpiCameraFault::FrameDropped;
        diag_.frames_dropped++;
        throw RpiCameraV3DriverError(
            "RpiCameraV3Driver::read_latest_frame: empty frame from mock");
    }

    diag_.frames_captured++;
    diag_.last_frame_latency_ms = latency_ms;
    diag_.last_fault            = RpiCameraFault::None;
    // Rolling rate is a coarse proxy here — derived from per-frame
    // latency only, capped at the maximum supported sensor rate so
    // sub-millisecond mock callbacks (very common in unit tests)
    // don't synthesise wildly large numbers.
    diag_.actual_frame_rate_hz =
        (latency_ms > 0.0)
            ? std::min<Scalar>(static_cast<Scalar>(120.0), 1000.0 / latency_ms)
            : 0.0;

    return frame;
}

// ---------------------------------------------------------------------------
// Run-time exposure / gain knobs (mirror libcamera ExposureTime /
// AnalogueGain controls).
// ---------------------------------------------------------------------------
void RpiCameraV3Driver::set_exposure_time_ms(Scalar exposure_ms) {
    if (!(exposure_ms > 0.0) || !(exposure_ms <= 100.0)) {
        std::ostringstream oss;
        oss << "RpiCameraV3Driver::set_exposure_time_ms: exposure_time_ms="
            << exposure_ms << " must be in (0, 100] ms";
        throw RpiCameraV3DriverError(oss.str());
    }
    config_.exposure_time_ms = exposure_ms;
}

void RpiCameraV3Driver::set_analog_gain(Scalar gain) {
    if (!(gain >= 1.0) || !(gain <= 16.0)) {
        std::ostringstream oss;
        oss << "RpiCameraV3Driver::set_analog_gain: analog_gain=" << gain
            << " must be in [1.0, 16.0] (IMX708)";
        throw RpiCameraV3DriverError(oss.str());
    }
    config_.analog_gain = gain;
}

// ---------------------------------------------------------------------------
// Accessors
// ---------------------------------------------------------------------------
const RpiCameraV3Config& RpiCameraV3Driver::config() const {
    return config_;
}

const RpiCameraDiagnostics& RpiCameraV3Driver::diagnostics() const {
    return diag_;
}

bool RpiCameraV3Driver::is_started() const {
    return started_;
}

RpiCameraFault RpiCameraV3Driver::last_fault() const {
    return diag_.last_fault;
}

}  // namespace jihad::drivers::rpi_camera_v3
