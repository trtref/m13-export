// SPDX-License-Identifier: Apache-2.0
// embedded/drivers/seeker/gimbal_ir_serial/gimbal_ir_serial_driver.cpp
// @req SR-HAL-001
//
// CATEGORY: flight_optional
//
// Implementation of the gimballed IR serial seeker driver. See the header
// for the wire-protocol mapping + HIL-verification targets.

#include "gimbal_ir_serial_driver.hpp"

namespace jihad::drivers::seeker::gimbal_ir_serial {

namespace ss = protocols::seeker_serial;
using jihad::hal::HalStatus;
using jihad::hal::SeekerFrame;
using jihad::hal::SeekerMode;

namespace {

// Angle conversions (Rule #25 — named, no magic literals in expressions).
constexpr double kDegToRad = 0.017453292519943295;   // pi / 180
constexpr double kRadToDeg = 57.29577951308232;      // 180 / pi

// Bounded serial-drain loop count (Rule #26 — no unbounded while).
constexpr int kMaxDrainIterations = 16;
constexpr std::size_t kDrainChunk = 64;

constexpr double saturate(double v, double lo, double hi) noexcept {
    return v < lo ? lo : (v > hi ? hi : v);
}

std::int16_t round_to_i16(double v) noexcept {
    const double r = v >= 0.0 ? v + 0.5 : v - 0.5;
    if (r > 32767.0)  return 32767;
    if (r < -32768.0) return -32768;
    return static_cast<std::int16_t>(r);
}

}  // namespace

GimbalIrSerialDriver::GimbalIrSerialDriver(jihad::hal::ISerial* serial,
                                           const GimbalIrSerialConfig& cfg) noexcept
    : serial_(serial), cfg_(cfg) {
    parser_.set_callback(&GimbalIrSerialDriver::on_frame, this);
}

void GimbalIrSerialDriver::on_frame(const ss::SeekerStatus& s, void* user) noexcept {
    auto* self = static_cast<GimbalIrSerialDriver*>(user);
    self->latest_ = s;
}

HalStatus GimbalIrSerialDriver::init() {
    if (serial_ == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    if (!serial_->is_open()) {
        return HalStatus::DEVICE_ABSENT;
    }
    initialized_ = true;
    return HalStatus::OK;
}

SeekerFrame GimbalIrSerialDriver::read() {
    SeekerFrame f;
    f.type      = jihad::hal::SeekerType::IR;
    f.gimballed = true;
    f.mode      = mode_;

    if (serial_ == nullptr || !initialized_) {
        f.status = HalStatus::NOT_INITIALIZED;
        return f;
    }

    // Drain whatever the UART has buffered (bounded) and feed the parser.
    std::uint8_t chunk[kDrainChunk];
    for (int iter = 0; iter < kMaxDrainIterations; ++iter) {
        std::size_t n = 0;
        const HalStatus rc = serial_->read(chunk, kDrainChunk, &n);
        if (rc != HalStatus::OK || n == 0) {
            break;
        }
        parser_.feed(chunk, n);
    }

    // Map the latest decoded status onto the generic SeekerFrame.
    const double inv_scale =
        cfg_.centideg_per_deg != 0.0 ? (1.0 / cfg_.centideg_per_deg) : 0.0;
    f.los_az_rad =
        static_cast<double>(latest_.yaw_centideg) * inv_scale * kDegToRad;
    f.los_el_rad =
        static_cast<double>(latest_.pitch_centideg) * inv_scale * kDegToRad;
    f.los_az_rate_rad_s =
        static_cast<double>(latest_.yaw_rate_raw) * cfg_.rate_rad_s_per_count;
    f.los_el_rate_rad_s =
        static_cast<double>(latest_.pitch_rate_raw) * cfg_.rate_rad_s_per_count;
    f.range_valid = false;
    f.snr_db      = 0.0;
    f.lock        = latest_.lock;
    f.status      = latest_.valid ? HalStatus::OK : HalStatus::NOT_INITIALIZED;
    return f;
}

ss::SeekerControl GimbalIrSerialDriver::mode_to_control(SeekerMode mode) noexcept {
    switch (mode) {
        case SeekerMode::OFF:     return ss::SeekerControl::None;
        case SeekerMode::SEARCH:  return ss::SeekerControl::Search;
        case SeekerMode::ACQUIRE: return ss::SeekerControl::Search;
        case SeekerMode::TRACK:   return ss::SeekerControl::Track;
        case SeekerMode::COAST:   return ss::SeekerControl::Track;
        default:                  return ss::SeekerControl::Idle;
    }
}

HalStatus GimbalIrSerialDriver::set_gimbal_command(const jihad::hal::GimbalCommand& cmd) {
    if (serial_ == nullptr || !initialized_) {
        return HalStatus::NOT_INITIALIZED;
    }

    // Saturate to gimbal mechanical limits (actuator command saturation).
    const double az_rad = saturate(cmd.az_rad, cfg_.az_min_rad, cfg_.az_max_rad);
    const double el_rad = saturate(cmd.el_rad, cfg_.el_min_rad, cfg_.el_max_rad);

    ss::GimbalCommandFrame frame;
    frame.mode = cmd.slew_to_position ? ss::SeekerProtoMode::Position
                                      : ss::SeekerProtoMode::Rate;
    frame.control = mode_to_control(mode_);
    frame.yaw_centideg   = round_to_i16(az_rad * kRadToDeg * cfg_.centideg_per_deg);
    frame.pitch_centideg = round_to_i16(el_rad * kRadToDeg * cfg_.centideg_per_deg);
    frame.mis_type = cfg_.mis_type;

    std::uint8_t out[ss::TX_FRAME_SIZE];
    ss::encode_tx(frame, out);

    std::size_t written = 0;
    const HalStatus rc = serial_->write(out, ss::TX_FRAME_SIZE, &written);
    if (rc != HalStatus::OK) {
        return rc;
    }
    if (written != ss::TX_FRAME_SIZE) {
        return HalStatus::BUS_ERROR;
    }
    return HalStatus::OK;
}

HalStatus GimbalIrSerialDriver::set_mode(SeekerMode mode) {
    mode_ = mode;
    return HalStatus::OK;
}

}  // namespace jihad::drivers::seeker::gimbal_ir_serial
