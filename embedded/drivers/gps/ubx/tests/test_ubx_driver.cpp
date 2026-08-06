// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/drivers/gps/ubx/tests/test_ubx_driver.cpp
// @req SR-DRV-003
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.4 — Host-side tests for the u-blox UBX GPS driver.
//
// Three test groups:
//   1. UbxParserPure   — Fletcher-16 + state machine byte-by-byte.
//   2. UbxFrameCodec   — encode_frame round-trip + golden-frame fixture.
//   3. UbxGpsDriver    — driver pumping a `MockSerial` that pre-loads
//                        canned UBX frames; verifies NAV-PVT → GpsFix.
// ─────────────────────────────────────────────────────────────────────

#include <gtest/gtest.h>

#include "drivers/gps/ubx/ubx_driver.hpp"
#include "drivers/gps/ubx/ubx_messages.hpp"
#include "drivers/gps/ubx/ubx_parser.hpp"
#include "hal/hal_types.hpp"
#include "hal/i_serial.hpp"

#include <array>
#include <cstdint>
#include <cstring>
#include <vector>

using namespace jihad::drivers::ubx;
using jihad::hal::GpsFixType;
using jihad::hal::HalStatus;
using jihad::hal::ISerial;
using jihad::hal::SerialConfig;

namespace {

// Helper — build a NAV-PVT frame around a populated payload.
std::vector<uint8_t> build_nav_pvt_frame(const NavPvt &pvt) {
  std::vector<uint8_t> out(8 + sizeof(NavPvt));
  const auto written = encode_frame(kClassNav, kIdNavPvt,
                                    reinterpret_cast<const uint8_t *>(&pvt),
                                    sizeof(NavPvt), out.data(), out.size());
  out.resize(written);
  return out;
}

// Helper — build an ACK-ACK frame for a given cls/mid.
std::vector<uint8_t> build_ack_frame(uint8_t cls, uint8_t mid,
                                     bool ack = true) {
  AckMsg payload{cls, mid};
  std::vector<uint8_t> out(8 + sizeof(AckMsg));
  const uint8_t id = ack ? kIdAckAck : kIdAckNak;
  const auto written =
      encode_frame(kClassAck, id, reinterpret_cast<const uint8_t *>(&payload),
                   sizeof(AckMsg), out.data(), out.size());
  out.resize(written);
  return out;
}

// MockSerial — FIFO-backed `ISerial` that feeds the driver pre-canned
// bytes. write() captures TX bytes so tests can inspect them.
class MockSerial final : public ISerial {
public:
  HalStatus open(const char *, const SerialConfig &) override {
    open_ = true;
    return HalStatus::OK;
  }
  HalStatus close() override {
    open_ = false;
    return HalStatus::OK;
  }

  HalStatus write(const uint8_t *data, std::size_t len,
                  std::size_t *written) override {
    if (force_write_error_) {
      if (written)
        *written = 0;
      return HalStatus::BUS_ERROR;
    }
    tx_buf_.insert(tx_buf_.end(), data, data + len);
    if (written)
      *written = len;
    return HalStatus::OK;
  }

  HalStatus read(uint8_t *buf, std::size_t cap,
                 std::size_t *bytes_read) override {
    if (force_read_error_) {
      if (bytes_read)
        *bytes_read = 0;
      return HalStatus::BUS_ERROR;
    }
    const std::size_t avail = rx_buf_.size();
    const std::size_t n = std::min(avail, cap);
    for (std::size_t i = 0; i < n; ++i)
      buf[i] = rx_buf_[i];
    rx_buf_.erase(rx_buf_.begin(), rx_buf_.begin() + n);
    if (bytes_read)
      *bytes_read = n;
    return HalStatus::OK;
  }

  std::size_t bytes_available() override { return rx_buf_.size(); }
  bool is_open() const override { return open_; }
  const char *name() const override { return "mock-serial"; }

  // Test helpers.
  void inject_rx(const std::vector<uint8_t> &bytes) {
    rx_buf_.insert(rx_buf_.end(), bytes.begin(), bytes.end());
  }
  void inject_rx(const uint8_t *data, std::size_t len) {
    rx_buf_.insert(rx_buf_.end(), data, data + len);
  }
  const std::vector<uint8_t> &tx() const { return tx_buf_; }
  void force_read_error(bool v) { force_read_error_ = v; }
  void force_write_error(bool v) { force_write_error_ = v; }

private:
  std::vector<uint8_t> rx_buf_{};
  std::vector<uint8_t> tx_buf_{};
  bool open_{false};
  bool force_read_error_{false};
  bool force_write_error_{false};
};

// Populate a NAV-PVT structure for a known fix (San Francisco-ish, 3D
// fix, 14 satellites, 1.2 m hAcc).
NavPvt make_3d_fix_pvt() {
  NavPvt p{};
  p.iTOW = 12'345'678;
  p.year = 2026;
  p.month = 5;
  p.day = 17;
  p.hour = 7;
  p.min = 0;
  p.sec = 0;
  p.valid = kPvtValidDate | kPvtValidTime | kPvtValidFullyResolv;
  p.fixType = kPvtFix3D;
  p.flags = kPvtFlagsGnssFixOk;
  p.numSV = 14;
  // UBX-NAV-PVT stores latitude/longitude as int32_t in 1e-7 deg.
  // 37.7749° = 377'749'000  (San Francisco-ish).
  // -122.4194° = -1'224'194'000 (fits in int32_t which spans ±2.14e9).
  p.lat = static_cast<int32_t>(377'749'000);
  p.lon = static_cast<int32_t>(-1'224'194'000);
  p.height = 18'500; // mm
  p.hMSL = 16'000;   // mm
  p.hAcc = 1'200;    // mm
  p.vAcc = 1'800;    // mm
  p.velN = 500;      // mm/s
  p.velE = -300;
  p.velD = 100;
  p.gSpeed = 583;
  p.pDOP = 150; // 1.50
  return p;
}

} // namespace

// ─────────────────────────────────────────────────────────────────────
// Fletcher-16 — known vectors from PX4 reference.
// ─────────────────────────────────────────────────────────────────────
TEST(UbxParserPure, Fletcher16OfEmptyIsZeros) {
  const auto cs = UbxParser::fletcher16(nullptr, 0);
  EXPECT_EQ(cs.ck_a, 0);
  EXPECT_EQ(cs.ck_b, 0);
}

TEST(UbxParserPure, Fletcher16OfSingleByteIsThatByte) {
  const uint8_t data[] = {0x42};
  const auto cs = UbxParser::fletcher16(data, 1);
  EXPECT_EQ(cs.ck_a, 0x42);
  EXPECT_EQ(cs.ck_b, 0x42);
}

TEST(UbxParserPure, Fletcher16IsAdditive) {
  // Fletcher-16 over [a, b] = ck_a = a+b, ck_b = a + (a+b) = 2a+b.
  const uint8_t data[] = {0x10, 0x20};
  const auto cs = UbxParser::fletcher16(data, 2);
  EXPECT_EQ(cs.ck_a, 0x30);
  EXPECT_EQ(cs.ck_b, 0x40); // 0x10 + 0x30
}

// ─────────────────────────────────────────────────────────────────────
// Parser state machine.
// ─────────────────────────────────────────────────────────────────────
TEST(UbxParser, IgnoresNonSyncBytes) {
  UbxParser p;
  EXPECT_EQ(p.feed(0x00), FeedResult::SyncSearch);
  EXPECT_EQ(p.feed(0xAA), FeedResult::SyncSearch);
  EXPECT_EQ(p.feed(0xFF), FeedResult::SyncSearch);
  EXPECT_EQ(p.state(), State::Sync1);
  EXPECT_EQ(p.counters().bytes_consumed, 3u);
}

TEST(UbxParser, FullFrameYieldsFrameReady) {
  UbxParser p;
  const auto frame = build_ack_frame(0x06, 0x8A);
  FeedResult last = FeedResult::Continuing;
  for (uint8_t b : frame) {
    last = p.feed(b);
  }
  EXPECT_EQ(last, FeedResult::FrameReady);
  EXPECT_EQ(p.class_id(), kClassAck);
  EXPECT_EQ(p.msg_id(), kIdAckAck);
  EXPECT_EQ(p.length(), sizeof(AckMsg));
  EXPECT_EQ(p.counters().frames_ok, 1u);
}

TEST(UbxParser, CorruptedChecksumIsRejected) {
  UbxParser p;
  auto frame = build_ack_frame(0x06, 0x8A);
  frame.back() ^= 0xFF; // flip the last byte (ck_b)
  FeedResult last = FeedResult::Continuing;
  for (uint8_t b : frame) {
    last = p.feed(b);
  }
  EXPECT_EQ(last, FeedResult::ChecksumFail);
  EXPECT_EQ(p.counters().checksum_failures, 1u);
  EXPECT_EQ(p.counters().frames_ok, 0u);
}

TEST(UbxParser, OverlongLengthIsRejected) {
  UbxParser p;
  // Feed: SYNC1, SYNC2, CLS, ID, LEN_LO=0x00, LEN_HI=0x02 (=512)
  p.feed(kSync1);
  p.feed(kSync2);
  p.feed(0x01);
  p.feed(0x02);
  p.feed(0x00);
  const auto res = p.feed(0x02); // length = 0x0200 = 512 > 128
  EXPECT_EQ(res, FeedResult::FrameTooLarge);
  EXPECT_EQ(p.counters().frame_too_large, 1u);
  EXPECT_EQ(p.state(), State::Sync1);
}

TEST(UbxParser, ResyncAfterBadSync2) {
  UbxParser p;
  // SYNC1 followed by something other than SYNC2 → reset.
  EXPECT_EQ(p.feed(kSync1), FeedResult::Continuing);
  EXPECT_EQ(p.feed(0x00), FeedResult::SyncSearch);
  EXPECT_EQ(p.state(), State::Sync1);
  EXPECT_GE(p.counters().resyncs, 1u);

  // Now feed a clean frame — parser must complete it.
  const auto frame = build_ack_frame(0x06, 0x8A);
  FeedResult last = FeedResult::Continuing;
  for (uint8_t b : frame)
    last = p.feed(b);
  EXPECT_EQ(last, FeedResult::FrameReady);
}

TEST(UbxParser, BackToBackFramesParse) {
  UbxParser p;
  const auto a = build_ack_frame(0x06, 0x8A);
  const auto b = build_ack_frame(0x06, 0x01, /*ack=*/false);
  std::vector<uint8_t> combined;
  combined.insert(combined.end(), a.begin(), a.end());
  combined.insert(combined.end(), b.begin(), b.end());

  uint32_t ready_count = 0;
  for (uint8_t byte : combined) {
    if (p.feed(byte) == FeedResult::FrameReady)
      ++ready_count;
  }
  EXPECT_EQ(ready_count, 2u);
  EXPECT_EQ(p.counters().frames_ok, 2u);
}

// ─────────────────────────────────────────────────────────────────────
// Frame codec — encode + decode round-trip.
// ─────────────────────────────────────────────────────────────────────
TEST(UbxFrameCodec, EncodeWritesCorrectChecksum) {
  const uint8_t payload[] = {0x01, 0x02, 0x03};
  uint8_t buf[16]{};
  const auto n = encode_frame(0x06, 0x8A, payload, 3, buf, sizeof(buf));
  ASSERT_EQ(n, 11u);
  EXPECT_EQ(buf[0], kSync1);
  EXPECT_EQ(buf[1], kSync2);
  EXPECT_EQ(buf[2], 0x06);
  EXPECT_EQ(buf[3], 0x8A);
  EXPECT_EQ(buf[4], 0x03);
  EXPECT_EQ(buf[5], 0x00);
  EXPECT_EQ(buf[6], 0x01);
  EXPECT_EQ(buf[9], buf[6] + buf[7] + buf[8] + 0x06 + 0x8A + 0x03); // ck_a
}

TEST(UbxFrameCodec, EncodeRespectsCapacity) {
  const uint8_t payload[] = {0x01, 0x02, 0x03};
  uint8_t tiny[4]{};
  const auto n = encode_frame(0x06, 0x8A, payload, 3, tiny, sizeof(tiny));
  EXPECT_EQ(n, 0u);
}

TEST(UbxFrameCodec, EncodeDecodeRoundTrip) {
  const auto pvt = make_3d_fix_pvt();
  const auto frame = build_nav_pvt_frame(pvt);
  UbxParser p;
  FeedResult last = FeedResult::Continuing;
  for (uint8_t b : frame)
    last = p.feed(b);
  ASSERT_EQ(last, FeedResult::FrameReady);
  NavPvt parsed{};
  std::memcpy(&parsed, p.payload(), sizeof(parsed));
  EXPECT_EQ(parsed.iTOW, pvt.iTOW);
  EXPECT_EQ(parsed.lat, pvt.lat);
  EXPECT_EQ(parsed.lon, pvt.lon);
  EXPECT_EQ(parsed.numSV, pvt.numSV);
}

// ─────────────────────────────────────────────────────────────────────
// NAV-PVT → GpsFix conversion.
// ─────────────────────────────────────────────────────────────────────
TEST(NavPvtConversion, ThreeDFixMapsThrough) {
  const auto pvt = make_3d_fix_pvt();
  const auto f = UbxGpsDriver::nav_pvt_to_gps_fix(pvt);
  EXPECT_EQ(f.timestamp_us,
            static_cast<jihad::hal::Timestamp>(pvt.iTOW) * 1000U);
  EXPECT_EQ(f.fix_type, GpsFixType::FIX_3D);
  EXPECT_NEAR(f.lat_deg, 37.7749, 1e-3);
  EXPECT_NEAR(f.lon_deg, -122.4194, 1e-3);
  EXPECT_NEAR(f.alt_msl_m, 16.0, 0.1);
  // NED velocity: velN/velE/velD from the populated PVT.
  EXPECT_NEAR(f.vel_ned_m_s[0], 0.500, 0.001); // 500 mm/s
  EXPECT_NEAR(f.vel_ned_m_s[1], -0.300, 0.001);
  EXPECT_NEAR(f.vel_ned_m_s[2], 0.100, 0.001);
  EXPECT_EQ(f.sats_used, 14u);
  EXPECT_EQ(f.status, HalStatus::OK);
}

TEST(NavPvtConversion, RtkFixMapsToRtk) {
  auto pvt = make_3d_fix_pvt();
  pvt.flags |= kPvtFlagsCarrSolnRtkFix;
  const auto f = UbxGpsDriver::nav_pvt_to_gps_fix(pvt);
  EXPECT_EQ(f.fix_type, GpsFixType::RTK);
}

TEST(NavPvtConversion, RtkFloatMapsToDgps) {
  auto pvt = make_3d_fix_pvt();
  pvt.flags |= kPvtFlagsCarrSolnRtkFloat;
  const auto f = UbxGpsDriver::nav_pvt_to_gps_fix(pvt);
  EXPECT_EQ(f.fix_type, GpsFixType::DGPS);
}

TEST(NavPvtConversion, NoFixMapsToNone) {
  NavPvt pvt{};
  pvt.fixType = kPvtFixNone;
  const auto f = UbxGpsDriver::nav_pvt_to_gps_fix(pvt);
  EXPECT_EQ(f.fix_type, GpsFixType::NONE);
}

TEST(NavPvtConversion, UtcUnixMsZeroWhenInvalid) {
  NavPvt pvt{};
  pvt.valid = 0; // no date / time validity
  const auto f = UbxGpsDriver::nav_pvt_to_gps_fix(pvt);
  EXPECT_EQ(f.utc_unix_ms, 0u);
}

TEST(NavPvtConversion, UtcUnixMsNonZeroWhenValid) {
  const auto pvt = make_3d_fix_pvt();
  const auto f = UbxGpsDriver::nav_pvt_to_gps_fix(pvt);
  EXPECT_GT(f.utc_unix_ms, 1'700'000'000'000ULL); // post-2024
}

// ─────────────────────────────────────────────────────────────────────
// Driver — init + read pipeline.
// ─────────────────────────────────────────────────────────────────────
TEST(UbxGpsDriver, InitRejectsNullSerial) {
  UbxGpsConfig cfg{};
  cfg.serial = nullptr;
  UbxGpsDriver d(cfg);
  EXPECT_EQ(d.init(), HalStatus::NOT_INITIALIZED);
  EXPECT_FALSE(d.is_initialised());
}

TEST(UbxGpsDriver, ReadBeforeInitYieldsNotInitialized) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  UbxGpsDriver d(cfg);
  const auto f = d.read();
  EXPECT_EQ(f.status, HalStatus::NOT_INITIALIZED);
}

TEST(UbxGpsDriver, InitConfiguresAndAccepts) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = true;
  cfg.measurement_rate_hz = 10;
  // Pre-load an ACK so the configure handshake completes immediately.
  s.inject_rx(build_ack_frame(kClassCfg, kIdCfgValset, /*ack=*/true));
  UbxGpsDriver d(cfg);
  EXPECT_EQ(d.init(), HalStatus::OK);
  EXPECT_TRUE(d.is_initialised());
  // The driver should have written a UBX-CFG-VALSET frame.
  EXPECT_GE(s.tx().size(), 8u + 10u); // 8 envelope + 10 payload
}

TEST(UbxGpsDriver, InitProceedsOnAckTimeoutWhenConfigureFails) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = true;
  cfg.measurement_rate_hz = 10;
  // No ACK in the RX buffer — configure_receiver() will TIMEOUT but
  // init() treats that as soft-failure (the F9P may be pre-configured).
  UbxGpsDriver d(cfg);
  EXPECT_EQ(d.init(), HalStatus::OK);
  EXPECT_TRUE(d.is_initialised());
}

TEST(UbxGpsDriver, PreviousAckCannotSatisfyANewConfigurationTransaction) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);

  s.inject_rx(build_ack_frame(kClassCfg, kIdCfgValset, /*ack=*/true));
  EXPECT_EQ(d.configure_receiver(), HalStatus::OK);
  ASSERT_EQ(d.counters().ack_received, 1u);

  // No second ACK is injected. A stale-counter implementation returned OK.
  EXPECT_EQ(d.configure_receiver(), HalStatus::TIMEOUT);
  EXPECT_EQ(d.counters().ack_received, 1u);
}

TEST(UbxGpsDriver, DelayCallbackReceivesItsCallerContext) {
  struct DelayProbe {
    uint32_t calls{0};
    uint64_t total_us{0};
  } probe;
  const auto delay = [](uint32_t duration_us, void *user) noexcept {
    auto *state = static_cast<DelayProbe *>(user);
    ++state->calls;
    state->total_us += duration_us;
  };

  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  cfg.delay_us = delay;
  cfg.delay_user = &probe;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);

  EXPECT_EQ(d.configure_receiver(), HalStatus::TIMEOUT);
  EXPECT_EQ(probe.calls, 200u);
  EXPECT_EQ(probe.total_us, 200'000u);
}

TEST(UbxGpsDriver, ReadProducesFixFromInjectedNavPvt) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);

  const auto pvt = make_3d_fix_pvt();
  const auto frame = build_nav_pvt_frame(pvt);
  s.inject_rx(frame);

  const auto f = d.read();
  EXPECT_EQ(f.status, HalStatus::OK);
  EXPECT_EQ(f.fix_type, GpsFixType::FIX_3D);
  EXPECT_EQ(f.sats_used, 14u);
  EXPECT_EQ(d.counters().nav_pvt_frames, 1u);
}

TEST(UbxGpsDriver, ReadEatsBackToBackFrames) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);

  auto pvt = make_3d_fix_pvt();
  pvt.numSV = 12;
  s.inject_rx(build_nav_pvt_frame(pvt));
  pvt.numSV = 16;
  pvt.lat = pvt.lat + 10;
  s.inject_rx(build_nav_pvt_frame(pvt));

  const auto f = d.read();
  EXPECT_EQ(f.sats_used, 16u); // latest one wins
  EXPECT_EQ(d.counters().nav_pvt_frames, 2u);
}

TEST(UbxGpsDriver, ReadIgnoresUnknownFrames) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);
  // NAV-STATUS frame (cls 0x01 id 0x03) — driver knows the class but
  // doesn't parse this ID, so it counts as "unknown".
  uint8_t payload[16]{};
  uint8_t frame[24]{};
  const auto n =
      encode_frame(kClassNav, kIdNavStatus, payload, 16, frame, sizeof(frame));
  s.inject_rx(frame, n);
  const auto f = d.read();
  EXPECT_EQ(d.counters().unknown_frames, 1u);
  EXPECT_EQ(d.counters().nav_pvt_frames, 0u);
  (void)f;
}

TEST(UbxGpsDriver, ReadCountsCorruptedChecksums) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);

  auto frame = build_nav_pvt_frame(make_3d_fix_pvt());
  frame.back() ^= 0xFF; // flip ck_b
  s.inject_rx(frame);
  (void)d.read();
  EXPECT_EQ(d.counters().bad_checksum, 1u);
  EXPECT_EQ(d.counters().nav_pvt_frames, 0u);
}

TEST(UbxGpsDriver, ReadSurvivesGarbageBetweenFrames) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.configure_on_init = false;
  UbxGpsDriver d(cfg);
  ASSERT_EQ(d.init(), HalStatus::OK);

  std::vector<uint8_t> stream;
  // Boot banner + NMEA-ish garbage.
  const char *preamble = "RxM-RAWX bla bla";
  stream.insert(stream.end(), preamble, preamble + std::strlen(preamble));
  const auto frame = build_nav_pvt_frame(make_3d_fix_pvt());
  stream.insert(stream.end(), frame.begin(), frame.end());
  s.inject_rx(stream);

  const auto f = d.read();
  EXPECT_EQ(f.status, HalStatus::OK);
  EXPECT_EQ(d.counters().nav_pvt_frames, 1u);
}

TEST(UbxGpsDriver, NameAndNominalRate) {
  MockSerial s;
  UbxGpsConfig cfg{};
  cfg.serial = &s;
  cfg.measurement_rate_hz = 5;
  UbxGpsDriver d(cfg);
  EXPECT_STREQ(d.name(), "ublox-ubx");
  EXPECT_DOUBLE_EQ(d.nominal_rate_hz(), 5.0);
}
