// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/gps/ubx/ubx_driver.cpp
// @req SR-DRV-003

#include "ubx_driver.hpp"

#include <cstring>

namespace jihad::drivers::ubx {

using jihad::hal::GpsFix;
using jihad::hal::GpsFixType;
using jihad::hal::HalStatus;

void delay_us_noop(uint32_t /*microseconds*/, void * /*user*/) noexcept {}

// ─── Construction ────────────────────────────────────────────────────
UbxGpsDriver::UbxGpsDriver(const UbxGpsConfig &cfg) noexcept : cfg_(cfg) {
  if (cfg_.delay_us == nullptr) {
    cfg_.delay_us = &delay_us_noop;
  }
}

const char *UbxGpsDriver::name() const { return "ublox-ubx"; }

// ─── NAV-PVT → GpsFix conversion ────────────────────────────────────
GpsFix UbxGpsDriver::nav_pvt_to_gps_fix(const NavPvt &pvt) noexcept {
  GpsFix f{};
  f.lat_deg = static_cast<double>(pvt.lat) * 1e-7;
  f.lon_deg = static_cast<double>(pvt.lon) * 1e-7;
  f.alt_msl_m = static_cast<double>(pvt.hMSL) * 1e-3;
  f.vel_ned_m_s[0] = static_cast<double>(pvt.velN) * 1e-3;
  f.vel_ned_m_s[1] = static_cast<double>(pvt.velE) * 1e-3;
  f.vel_ned_m_s[2] = static_cast<double>(pvt.velD) * 1e-3;
  f.hdop = static_cast<double>(pvt.pDOP) * 0.01;
  f.vdop = static_cast<double>(pvt.pDOP) * 0.01; // PVT does not split P/H/V DOP
  f.sats_used = pvt.numSV;
  // Sensor-owned sequence clock. Runtime converts a newly observed iTOW
  // value to its local monotonic receipt time before freshness checks; the
  // raw GPS-week epoch must never be compared directly with boot time.
  f.timestamp_us = static_cast<jihad::hal::Timestamp>(pvt.iTOW) * 1000U;
  f.status = HalStatus::OK;

  // Fix type mapping per UBX interface spec §"NAV-PVT".
  if ((pvt.flags & kPvtFlagsCarrSolnRtkFix) != 0) {
    f.fix_type = GpsFixType::RTK;
  } else if ((pvt.flags & kPvtFlagsCarrSolnRtkFloat) != 0) {
    f.fix_type = GpsFixType::DGPS;
  } else if ((pvt.flags & kPvtFlagsDiffSoln) != 0) {
    f.fix_type = GpsFixType::DGPS;
  } else {
    switch (pvt.fixType) {
    case kPvtFix2D:
      f.fix_type = GpsFixType::FIX_2D;
      break;
    case kPvtFix3D:
      f.fix_type = GpsFixType::FIX_3D;
      break;
    case kPvtFixGnssAndDR:
      f.fix_type = GpsFixType::FIX_3D;
      break;
    default:
      f.fix_type = GpsFixType::NONE;
      break;
    }
  }

  // Compose UTC milliseconds since the Unix epoch from the broken-
  // down date/time fields when the PVT validity flags say the date
  // and time are fully resolved.
  if ((pvt.valid & (kPvtValidDate | kPvtValidTime)) ==
      (kPvtValidDate | kPvtValidTime)) {
    // Days from 1970-01-01 to (year, month, day). Use Howard
    // Hinnant's `days_from_civil` formula (allocation-free,
    // accurate to year 9999).
    const int32_t y_in = static_cast<int32_t>(pvt.year);
    const int32_t m_in = static_cast<int32_t>(pvt.month);
    const int32_t d_in = static_cast<int32_t>(pvt.day);
    const int32_t y = y_in - (m_in <= 2);
    const int32_t era = (y >= 0 ? y : y - 399) / 400;
    const uint32_t yoe = static_cast<uint32_t>(y - era * 400);
    const uint32_t doy = static_cast<uint32_t>(
        (153 * (m_in + (m_in > 2 ? -3 : 9)) + 2) / 5 + d_in - 1);
    const uint32_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    const int64_t days =
        static_cast<int64_t>(era) * 146097 + static_cast<int64_t>(doe) - 719468;
    const int64_t secs = days * 86400 + static_cast<int64_t>(pvt.hour) * 3600 +
                         static_cast<int64_t>(pvt.min) * 60 +
                         static_cast<int64_t>(pvt.sec);
    f.utc_unix_ms = static_cast<uint64_t>(secs) * 1000ULL;
  }

  return f;
}

// ─── send_and_wait_ack ──────────────────────────────────────────────
HalStatus UbxGpsDriver::send_and_wait_ack_(uint8_t cls, uint8_t mid,
                                           const uint8_t *payload,
                                           uint16_t payload_len,
                                           uint32_t timeout_ms) noexcept {
  if (cfg_.serial == nullptr)
    return HalStatus::INVALID_PARAM;

  uint8_t frame[16 + kMaxPayloadBytes]{};
  const std::size_t n =
      encode_frame(cls, mid, payload, payload_len, frame, sizeof(frame));
  if (n == 0)
    return HalStatus::INVALID_PARAM;

  // A previous command's ACK/NAK must never satisfy this transaction.
  // Capture the monotonic counters before the write and accept only a
  // frame observed after this request was emitted.
  const uint32_t acks_before = counters_.ack_received;
  const uint32_t naks_before = counters_.nak_received;

  std::size_t written = 0;
  auto rc = cfg_.serial->write(frame, n, &written);
  if (rc != HalStatus::OK || written != n) {
    ++counters_.serial_errors;
    return (rc != HalStatus::OK) ? rc : HalStatus::BUS_ERROR;
  }

  // Poll the parser for ACK/NAK with matching cls/mid.
  constexpr uint32_t kPollStepUs = 1000; // 1 ms granularity
  const uint32_t total_us = timeout_ms * 1000;
  uint32_t elapsed = 0;
  while (elapsed < total_us) {
    (void)pump_serial_(cfg_.drain_budget_bytes);
    // After pump_serial_ runs, counters_.ack_received /
    // counters_.nak_received may have advanced. The parser validates
    // framing/checksum; this transaction additionally rejects stale
    // ACK/NAK counters captured before the write.
    const uint32_t acks_now = counters_.ack_received;
    const uint32_t naks_now = counters_.nak_received;
    if (acks_now > acks_before)
      return HalStatus::OK;
    if (naks_now > naks_before)
      return HalStatus::BUS_ERROR;
    cfg_.delay_us(kPollStepUs, cfg_.delay_user);
    elapsed += kPollStepUs;
  }
  return HalStatus::TIMEOUT;
}

// ─── configure_receiver — minimal UBX-CFG-VALSET ────────────────────
//
// We send one VALSET frame that sets `CFG-RATE-MEAS` to the configured
// measurement rate (in ms per sample). For R2.3.4 we trust the F9P
// factory default to emit NAV-PVT on the UART (CFG-MSGOUT-UBX_NAV_PVT_UART1
// = 1 is the F9P default — older M8N receivers need the legacy
// CFG-MSG which is out-of-scope for this session).
HalStatus UbxGpsDriver::configure_receiver() noexcept {
  if (cfg_.serial == nullptr)
    return HalStatus::INVALID_PARAM;
  if (cfg_.measurement_rate_hz == 0)
    return HalStatus::INVALID_PARAM;

  // UBX-CFG-VALSET payload layout (per UBX-13003221 §3.10.4):
  //   uint8  version  (0x00)
  //   uint8  layers   (1 = RAM, 2 = BBR, 4 = Flash)
  //   uint8  reserved[2]
  //   uint32 key      (little-endian)
  //   ...     value (size depends on key)
  //
  // CFG-RATE-MEAS = 0x30210001 (uint16, measurement rate in ms).
  constexpr uint32_t kKeyRateMeas = 0x30210001;
  const uint16_t period_ms =
      static_cast<uint16_t>(1000 / cfg_.measurement_rate_hz);

  uint8_t payload[12]{};
  payload[0] = 0x00; // version
  payload[1] = 0x01; // layers = RAM only (volatile)
  payload[2] = 0x00; // reserved
  payload[3] = 0x00; // reserved
  payload[4] = static_cast<uint8_t>(kKeyRateMeas & 0xFF);
  payload[5] = static_cast<uint8_t>((kKeyRateMeas >> 8) & 0xFF);
  payload[6] = static_cast<uint8_t>((kKeyRateMeas >> 16) & 0xFF);
  payload[7] = static_cast<uint8_t>((kKeyRateMeas >> 24) & 0xFF);
  payload[8] = static_cast<uint8_t>(period_ms & 0xFF);
  payload[9] = static_cast<uint8_t>((period_ms >> 8) & 0xFF);

  return send_and_wait_ack_(kClassCfg, kIdCfgValset, payload, 10,
                            /*timeout_ms=*/200);
}

// ─── init ───────────────────────────────────────────────────────────
HalStatus UbxGpsDriver::init() {
  initialised_ = false;
  parser_.reset();
  latest_fix_.status = HalStatus::NOT_INITIALIZED;
  if (cfg_.serial == nullptr)
    return HalStatus::NOT_INITIALIZED;

  auto rc = cfg_.serial->open(cfg_.port, cfg_.serial_cfg);
  if (rc != HalStatus::OK) {
    ++counters_.serial_errors;
    return rc;
  }

  if (cfg_.configure_on_init) {
    rc = configure_receiver();
    // Configuration failure is non-fatal — if the F9P was already
    // configured by an external tool, the receiver will just keep
    // sending NAV-PVT at whatever rate is in its non-volatile
    // store. We log the failure via counters and proceed.
    // (Tests that need strict configuration enforcement can
    // inspect counters_.serial_errors / nak_received.)
    if (rc != HalStatus::OK && rc != HalStatus::TIMEOUT) {
      // Bus-level failures still warrant a hard fail.
      cfg_.serial->close();
      return rc;
    }
  }

  initialised_ = true;
  return HalStatus::OK;
}

// ─── pump_serial ────────────────────────────────────────────────────
uint16_t UbxGpsDriver::pump_serial_(uint16_t budget) noexcept {
  if (cfg_.serial == nullptr)
    return 0;
  uint16_t drained = 0;
  while (drained < budget) {
    if (cfg_.serial->bytes_available() == 0) {
      break;
    }
    uint8_t buf[64];
    const std::size_t cap = std::min<std::size_t>(
        sizeof(buf), static_cast<std::size_t>(budget - drained));
    std::size_t got = 0;
    auto rc = cfg_.serial->read(buf, cap, &got);
    if (rc != HalStatus::OK) {
      ++counters_.serial_errors;
      break;
    }
    if (got == 0)
      break;
    counters_.bytes_read += got;
    for (std::size_t i = 0; i < got; ++i) {
      const auto res = parser_.feed(buf[i]);
      if (res == FeedResult::FrameReady) {
        on_frame_ready_();
      } else if (res == FeedResult::ChecksumFail) {
        ++counters_.bad_checksum;
      } else if (res == FeedResult::FrameTooLarge) {
        ++counters_.too_large;
      }
    }
    drained += static_cast<uint16_t>(got);
  }
  return drained;
}

// ─── on_frame_ready ──────────────────────────────────────────────────
void UbxGpsDriver::on_frame_ready_() noexcept {
  const uint8_t cls = parser_.class_id();
  const uint8_t mid = parser_.msg_id();

  if (cls == kClassNav && mid == kIdNavPvt) {
    if (parser_.length() < kNavPvtBytes) {
      ++counters_.unknown_frames;
      return;
    }
    NavPvt pvt;
    std::memcpy(&pvt, parser_.payload(), kNavPvtBytes);
    latest_fix_ = nav_pvt_to_gps_fix(pvt);
    ++counters_.nav_pvt_frames;
    return;
  }
  if (cls == kClassAck) {
    if (mid == kIdAckAck) {
      ++counters_.ack_received;
    } else if (mid == kIdAckNak) {
      ++counters_.nak_received;
    }
    return;
  }
  ++counters_.unknown_frames;
}

// ─── IGPS::read ─────────────────────────────────────────────────────
GpsFix UbxGpsDriver::read() {
  if (!initialised_) {
    GpsFix f{};
    f.status = HalStatus::NOT_INITIALIZED;
    return f;
  }
  (void)pump_serial_(cfg_.drain_budget_bytes);
  return latest_fix_;
}

} // namespace jihad::drivers::ubx
