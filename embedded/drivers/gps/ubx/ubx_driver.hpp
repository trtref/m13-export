// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/gps/ubx/ubx_driver.hpp
// @req SR-DRV-003, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// JIHAD u-blox UBX GPS driver — adapted from PX4 vendored fork.
//
// Status:    R2.3.4 (DAL B). Opens the **nav stack** — first time
//            position + velocity sources enter the JIHAD pipeline.
//            Sprint 3 entry; Sprint 1 + Sprint 2 silicon are all
//            already in tree (8/8 sensor drivers).
// Sensor:    u-blox ZED-F9P (multi-band L1/L2/E5b RTK-ready GNSS).
//            Older M8N / M9N also covered by the same UBX parser
//            because NAV-PVT is the same wire format.
// Bus:       **UART** via `hal::ISerial` (115 200 baud default,
//            921 600 supported by F9P). UBX binary protocol only —
//            JIHAD does not parse NMEA on the same line.
// Sample:    NAV-PVT at 10 Hz. The driver pumps `ISerial::read()`
//            on every `read()` call and emits the **latest** fix
//            (drains queued bytes until empty). Older fixes are
//            overwritten — only the freshest survives.
//
// Architectural choice for R2.3.4 (focused scope):
//   PX4's `ubx.cpp` is 2780 lines covering NAV-PVT, NAV-POSLLH,
//   NAV-VELNED, NAV-DOP, NAV-SOL, NAV-TIMEUTC, NAV-RELPOSNED, NAV-SAT,
//   NAV-SVINFO, NAV-SVIN, NAV-STATUS, NAV-HPPOSLLH, MON-VER, MON-HW,
//   MON-HW2, MON-RF, RXM-RAWX, RXM-SFRBX, INF-*, ACK-ACK, ACK-NAK,
//   TIM-TM2 — plus legacy CFG-MSG / CFG-PRT / CFG-RATE / CFG-NAV5 /
//   CFG-VALSET configuration. JIHAD R2.3.4 lands the **minimum
//   viable** GPS stack:
//     * UBX parser (sync → class → ID → length → payload → checksum)
//     * Fletcher-16 checksum
//     * NAV-PVT consumption → `GpsFix`
//     * ACK-ACK / ACK-NAK gating
//     * UBX-CFG-VALSET key-value configuration (F9 series only)
//   RTK (NAV-RELPOSNED + RTCM injection), HPPOSLLH, multi-GNSS tuning,
//   MON-* hardware telemetry, INF-* logging, and survey-in are deferred
//   to R2.3.4-ext.
//
// PX4 reference (vendored fork base):
//   src/drivers/gps/devices/src/
//     ubx.{h,cpp}              ← parser + state machine + dispatch
//     crc.{h,cpp}              ← Fletcher-16
//
// Adaptation summary:
//   * `device::Serial` base → composition with `hal::ISerial`.
//   * `uORB::PublicationMulti<sensor_gps_s>` → `GpsFix` via IGPS::read().
//   * `ScheduledWorkItem` + RX/TX state machines → synchronous `init()`
//     (open + configure + ACK-wait) + non-blocking `read()`.
//   * `ScheduleDelayed(N_ms)` → caller-supplied `DelayUsCallback`.
//   * `Param<>` lookups (GPS_BAUD, GPS_UBX_DYNMODEL, etc.) → hard-coded
//     cookbook in `UbxGpsConfig` (R3.15.7-ext introduces MDB lookups).
//   * `perf_counter_t` → POD `UbxDriverCounters`.
//   * **Verbatim**: UBX frame envelope (kSync1/2), NAV-PVT struct
//     layout, Fletcher-16 polynomial, ACK-ACK semantics.
//
// Provenance row: docs/system/PROVENANCE.md §4 (R2.3.4 fork).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "../../../hal/hal_types.hpp"
#include "../../../hal/i_gps.hpp"
#include "../../../hal/i_serial.hpp"
#include "ubx_messages.hpp"
#include "ubx_parser.hpp"

#include <cstdint>

namespace jihad::drivers::ubx {

// ─── DelayUsCallback ─────────────────────────────────────────────────
using DelayUsCallback = void (*)(uint32_t microseconds, void *user);
void delay_us_noop(uint32_t microseconds, void *user) noexcept;

// ─── Operational counters ──────────────────────────────────────────
struct UbxDriverCounters {
  uint64_t bytes_read{0};
  uint32_t nav_pvt_frames{0};
  uint32_t ack_received{0};
  uint32_t nak_received{0};
  uint32_t unknown_frames{0};
  uint32_t bad_checksum{0};
  uint32_t too_large{0};
  uint32_t serial_errors{0};
};

// ─── Configuration ──────────────────────────────────────────────────
struct UbxGpsConfig {
  jihad::hal::ISerial *serial{nullptr}; // caller-owned
  const char *port{""};                 // serial port path
  DelayUsCallback delay_us{&delay_us_noop};
  void *delay_user{nullptr};

  // Whether init() should send UBX-CFG-VALSET frames to enable
  // NAV-PVT at the configured rate. When false the driver opens the
  // port + parses whatever stream the receiver is already sending
  // (matches the case where another tool configured the receiver
  // out of band).
  bool configure_on_init{true};

  // NAV-PVT measurement rate. F9P default is 10 Hz; M8N maxes at
  // 5 Hz. The driver writes this value into UBX-CFG-VALSET key
  // `CFG-RATE-MEAS`.
  uint16_t measurement_rate_hz{10};

  // Serial port configuration. F9P defaults to 38400, JIHAD raises
  // to 115 200 as standard.  Aggregate-initialised (C++17-compatible):
  // baud_rate, data_bits, parity, stop_bits, hw_flow_control.
  jihad::hal::SerialConfig serial_cfg{
      115200, 8, jihad::hal::Parity::NONE, jihad::hal::StopBits::ONE, false,
  };

  // Per-call drain budget — how many bytes to consume in one
  // `read()` invocation. The hot path drains queued bytes until the
  // serial buffer is empty OR this budget is exhausted; whichever
  // comes first.
  uint16_t drain_budget_bytes{512};
};

// ─── Driver class ───────────────────────────────────────────────────
class UbxGpsDriver : public jihad::hal::IGPS {
public:
  explicit UbxGpsDriver(const UbxGpsConfig &cfg) noexcept;
  ~UbxGpsDriver() override = default;

  // IGPS contract.
  jihad::hal::HalStatus init() override;
  jihad::hal::GpsFix read() override;
  double nominal_rate_hz() const override {
    return static_cast<double>(cfg_.measurement_rate_hz);
  }
  const char *name() const override;

  // Telemetry helpers.
  const UbxDriverCounters &counters() const noexcept { return counters_; }
  const UbxParser &parser() const noexcept { return parser_; }
  bool is_initialised() const noexcept { return initialised_; }

  // Configure the receiver via UBX-CFG-VALSET. Public so tests can
  // exercise this path without running the full init.
  jihad::hal::HalStatus configure_receiver() noexcept;

  // Convert one decoded NAV-PVT to a HAL GpsFix. Public for tests.
  static jihad::hal::GpsFix nav_pvt_to_gps_fix(const NavPvt &pvt) noexcept;

private:
  UbxGpsConfig cfg_;
  UbxParser parser_{};
  bool initialised_{false};
  UbxDriverCounters counters_{};
  jihad::hal::GpsFix latest_fix_{};

  // Pump bytes from the serial port through the parser. Updates
  // `latest_fix_` when a NAV-PVT lands. Returns the total bytes
  // drained.
  uint16_t pump_serial_(uint16_t budget) noexcept;
  void on_frame_ready_() noexcept;

  // Send a pre-encoded frame and wait for ACK-ACK/NAK with the
  // matching class+ID. Returns OK on ACK, BUS_ERROR on NAK, TIMEOUT
  // if neither arrives within `timeout_ms`.
  jihad::hal::HalStatus send_and_wait_ack_(uint8_t cls, uint8_t mid,
                                           const uint8_t *payload,
                                           uint16_t payload_len,
                                           uint32_t timeout_ms) noexcept;
};

} // namespace jihad::drivers::ubx
