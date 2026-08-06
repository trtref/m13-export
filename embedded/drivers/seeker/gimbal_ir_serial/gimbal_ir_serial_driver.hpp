// SPDX-License-Identifier: Apache-2.0
// embedded/drivers/seeker/gimbal_ir_serial/gimbal_ir_serial_driver.hpp —
// Gimballed IR seeker over a serial link, implementing jihad::hal::ISeeker.
//
// @req SR-HAL-001
//
// CATEGORY: flight_optional
// (selected only when the airframe carries a serial gimballed IR seeker)
//
// This driver maps the `jihad::protocols::seeker_serial` wire protocol
// (RX status frame + TX gimbal command) onto the generic ISeeker contract:
//
//   ISeeker::read()                <- decoded RX SeekerStatus → SeekerFrame
//   ISeeker::set_gimbal_command()  -> encoded TX position/rate command
//   ISeeker::set_mode()            -> protocol control (search/track/off)
//
// I/O is performed through an injected jihad::hal::ISerial. Unlike the
// design-only rpi_camera_v3 mock backend, the UART transport here is the
// board-supplied production ISerial implementation; host unit tests inject
// a mock ISerial that replays
// canned RX bytes and records TX writes. The driver logic (framing,
// scaling, mode mapping, command saturation) is fully host-tested.
//
// HIL-verification targets (MOCK_DEBT `seeker-serial-byte-layout-hil`):
//   * exact byte layout + CRC against the seeker datasheet,
//   * the centi-degree position scaling + the raw LOS-rate scaling,
//   * the gimbal mechanical limits,
//   * a board.yaml seeker entry naming the concrete part (Rule #2 — this
//     driver is dormant until a board declares the hardware).

#pragma once

#include "hal/i_seeker.hpp"
#include "hal/i_serial.hpp"
#include "protocols/seeker_serial_protocol.hpp"

namespace jihad::drivers::seeker::gimbal_ir_serial {

struct GimbalIrSerialConfig {
    // Protocol position scaling: wire value = degrees × this (the OC753RS
    // family uses centi-degrees → 100). HIL-confirm against the datasheet.
    double centideg_per_deg = 100.0;

    // LOS-rate scaling: rad/s = raw × this. The raw rate units are not
    // documented in the reference; default mirrors the position scaling
    // (centi-deg/s). HIL-confirm.
    double rate_rad_s_per_count = 0.0;   // 0 ⇒ rates reported as 0 until confirmed

    // Gimbal mechanical limits (radians) — command saturation bounds.
    double az_min_rad = -0.5;            // ≈ −28.6° (placeholder; HIL-confirm)
    double az_max_rad =  0.5;
    double el_min_rad = -0.5;
    double el_max_rad =  0.5;

    // Matches the mPilot/Pixhawk external-installation catalog contract.
    double       nominal_rate_hz = 50.0;
    std::uint8_t mis_type = 0;
};

class GimbalIrSerialDriver : public jihad::hal::ISeeker {
public:
    // The driver does not own the serial transport; the board (or the
    // host test) supplies an opened ISerial.
    GimbalIrSerialDriver(jihad::hal::ISerial* serial,
                         const GimbalIrSerialConfig& cfg) noexcept;

    jihad::hal::HalStatus init() override;
    jihad::hal::SeekerFrame read() override;
    jihad::hal::HalStatus set_gimbal_command(const jihad::hal::GimbalCommand& cmd) override;
    jihad::hal::HalStatus set_mode(jihad::hal::SeekerMode mode) override;

    jihad::hal::SeekerType type() const override { return jihad::hal::SeekerType::IR; }
    bool        is_gimballed() const override { return true; }
    double      nominal_rate_hz() const override { return cfg_.nominal_rate_hz; }
    const char* name() const override { return "gimbal_ir_serial"; }

    // Diagnostics (parser counters) — for telemetry + tests.
    std::uint64_t frames_ok() const noexcept { return parser_.messages_ok(); }
    std::uint64_t crc_errors() const noexcept { return parser_.crc_errors(); }

private:
    // Map the SeekerMode enum onto the protocol control + mode fields.
    static protocols::seeker_serial::SeekerControl mode_to_control(
        jihad::hal::SeekerMode mode) noexcept;

    // Streaming-parser callback trampoline (cached into latest_).
    static void on_frame(const protocols::seeker_serial::SeekerStatus& s, void* user) noexcept;

    jihad::hal::ISerial*                 serial_;
    GimbalIrSerialConfig                 cfg_;
    protocols::seeker_serial::FrameParser parser_;
    protocols::seeker_serial::SeekerStatus latest_{};
    jihad::hal::SeekerMode               mode_{jihad::hal::SeekerMode::OFF};
    bool                                 initialized_{false};
};

}  // namespace jihad::drivers::seeker::gimbal_ir_serial
