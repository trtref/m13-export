// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_protocols_bridge_v1.cpp — bridge v1 protocol tests.
// @req SR-BRIDGE-PROTO-001
// @req SR-BRIDGE-PROTO-002
// @req SR-BRIDGE-PROTO-003
// @req SR-BRIDGE-TELEM-001
// @req SR-BRIDGE-TELEM-002
// @req SR-BRIDGE-TELEM-003

#include <gtest/gtest.h>

#include <array>
#include <cstring>
#include <limits>

#include "embedded/protocols/bridge_v1.hpp"

namespace bv1 = jihad::protocols::bridge::v1;

// ─────────────────────────────────────────────────────────────────────
// Wire constants — pinned so any drift breaks the build.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1Constants, MagicAndSizes)
{
    // 'JHDB' little-endian = 0x4244484A.
    EXPECT_EQ(bv1::kMagic,             0x4244484Au);
    EXPECT_EQ(bv1::kSchemaVersion,     1u);
    EXPECT_EQ(bv1::kHeaderBytes,       8u);
    EXPECT_EQ(bv1::kServoCommandBytes, 72u);
    EXPECT_EQ(bv1::kServoFeedbackBytes, 128u);
    EXPECT_EQ(bv1::kBridgeStatusBytes,  96u);
    EXPECT_EQ(bv1::kHalPlatformMaxLen,  31u);
    EXPECT_EQ(bv1::kHalPlatformBufBytes, 32u);
    EXPECT_EQ(bv1::kFinChannels,        4u);
}

TEST(BridgeV1Constants, MagicBytesAreJHDB)
{
    // Encode any frame and verify the first 4 bytes spell "JHDB".
    std::array<uint8_t, bv1::kServoCommandBytes> buf {};
    bv1::ServoCommandFrame f;
    f.seq = 1;
    EXPECT_TRUE(bv1::encode(f, buf.data(), buf.size()));
    EXPECT_EQ(buf[0], 'J');
    EXPECT_EQ(buf[1], 'H');
    EXPECT_EQ(buf[2], 'D');
    EXPECT_EQ(buf[3], 'B');
}

// ─────────────────────────────────────────────────────────────────────
// probe_frame — version negotiation surface.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1Probe, RecognisesAllThreeFrameTypes)
{
    std::array<uint8_t, bv1::kServoFeedbackBytes> buf {};

    bv1::ServoCommandFrame  cmd;
    bv1::ServoFeedbackFrame fb;
    bv1::BridgeStatusFrame  st;

    ASSERT_TRUE(bv1::encode(cmd, buf.data(), buf.size()));
    auto p1 = bv1::probe_frame(buf.data(), buf.size());
    ASSERT_TRUE(p1.has_value());
    EXPECT_EQ(p1->type,           bv1::FrameType::Command);
    EXPECT_EQ(p1->schema_version, 1u);

    ASSERT_TRUE(bv1::encode(fb, buf.data(), buf.size()));
    auto p2 = bv1::probe_frame(buf.data(), buf.size());
    ASSERT_TRUE(p2.has_value());
    EXPECT_EQ(p2->type, bv1::FrameType::Feedback);

    ASSERT_TRUE(bv1::encode(st, buf.data(), buf.size()));
    auto p3 = bv1::probe_frame(buf.data(), buf.size());
    ASSERT_TRUE(p3.has_value());
    EXPECT_EQ(p3->type, bv1::FrameType::Status);
}

TEST(BridgeV1Probe, RejectsBadMagic)
{
    std::array<uint8_t, 8> buf = {'X', 'Y', 'Z', 'W', 1, 0, 1, 0};
    auto p = bv1::probe_frame(buf.data(), buf.size());
    EXPECT_FALSE(p.has_value());
}

TEST(BridgeV1Probe, RejectsShortBuffer)
{
    std::array<uint8_t, 7> buf = {'J', 'H', 'D', 'B', 1, 0, 1};
    auto p = bv1::probe_frame(buf.data(), buf.size());
    EXPECT_FALSE(p.has_value());
}

TEST(BridgeV1Probe, RejectsNullData)
{
    auto p = bv1::probe_frame(nullptr, 0);
    EXPECT_FALSE(p.has_value());
}

TEST(BridgeV1Probe, RejectsInvalidFrameType)
{
    // magic OK, schema_version=1. Accepted: frame_type ∈ {1..7}.
    // Rejected: 0 (Invalid), 8+ (reserved for a future extension).
    std::array<uint8_t, 8> buf = {'J', 'H', 'D', 'B', 0, 0, 1, 0};
    EXPECT_FALSE(bv1::probe_frame(buf.data(), buf.size()).has_value());
    buf[4] = 8;     // first value above kMaxFrameTypeRaw
    EXPECT_FALSE(bv1::probe_frame(buf.data(), buf.size()).has_value());
    buf[4] = 255;
    EXPECT_FALSE(bv1::probe_frame(buf.data(), buf.size()).has_value());
}

TEST(BridgeV1Probe, AcceptsTelemetryFrameTypes)
{
    // J-R2.6.3: frame_type=4..7 are HealthBeacon/StatusText/SysStatus/NavState.
    std::array<uint8_t, 8> buf = {'J', 'H', 'D', 'B', 0, 0, 1, 0};
    constexpr std::array<uint8_t, 4> telemetry_types{4u, 5u, 6u, 7u};
    for (const uint8_t t : telemetry_types) {
        buf[4] = t;
        auto p = bv1::probe_frame(buf.data(), buf.size());
        ASSERT_TRUE(p.has_value()) << "frame_type=" << +t;
        EXPECT_EQ(static_cast<uint8_t>(p->type), t);
        EXPECT_EQ(p->schema_version, 1u);
    }
}

TEST(BridgeV1Probe, ReportsForeignSchemaVersion)
{
    // probe_frame must NOT reject foreign versions — it's a negotiation
    // surface; it just reports what was on the wire.  is_supported_version
    // is the gate.
    std::array<uint8_t, 8> buf = {'J', 'H', 'D', 'B', 1, 0, 0xFF, 0x01};
    auto p = bv1::probe_frame(buf.data(), buf.size());
    ASSERT_TRUE(p.has_value());
    EXPECT_EQ(p->type, bv1::FrameType::Command);
    EXPECT_EQ(p->schema_version, 0x01FFu);   // 511
    EXPECT_FALSE(bv1::is_supported_version(p->schema_version));
    EXPECT_TRUE (bv1::is_supported_version(1));
    EXPECT_FALSE(bv1::is_supported_version(0));
    EXPECT_FALSE(bv1::is_supported_version(2));
    EXPECT_TRUE(bv1::is_supported_frame_version(
        bv1::FrameType::NavState, bv1::kNavStateSchemaVersion));
    EXPECT_FALSE(bv1::is_supported_frame_version(
        bv1::FrameType::NavState, bv1::kSchemaVersion));
    EXPECT_TRUE(bv1::is_supported_frame_version(
        bv1::FrameType::Command, bv1::kSchemaVersion));
}

// ─────────────────────────────────────────────────────────────────────
// ServoCommandFrame round-trip.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1Command, EncodeRejectsShortBuffer)
{
    std::array<uint8_t, bv1::kServoCommandBytes - 1> buf {};
    bv1::ServoCommandFrame f;
    EXPECT_FALSE(bv1::encode(f, buf.data(), buf.size()));
}

TEST(BridgeV1Command, EncodeRejectsUnsupportedVersion)
{
    std::array<uint8_t, bv1::kServoCommandBytes> buf {};
    bv1::ServoCommandFrame f;
    f.schema_version = 99;
    EXPECT_FALSE(bv1::encode(f, buf.data(), buf.size()));
}

TEST(BridgeV1Command, RoundTripPreservesAllFields)
{
    bv1::ServoCommandFrame in;
    in.schema_version = 1;
    in.mode           = bv1::ControlMode::Hybrid;
    in.watchdog_ms    = 175;
    in.seq            = 0xDEAD'BEEF'CAFE'BABEull;
    in.sim_time_us    = 1'234'567'890ull;
    in.wall_time_us   = 9'876'543'210ull;
    in.fin_rad        = {-0.25, 0.5, -1.0e-3, 3.141592653589793};

    std::array<uint8_t, bv1::kServoCommandBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_command(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->schema_version, in.schema_version);
    EXPECT_EQ(out->mode,           in.mode);
    EXPECT_EQ(out->watchdog_ms,    in.watchdog_ms);
    EXPECT_EQ(out->seq,            in.seq);
    EXPECT_EQ(out->sim_time_us,    in.sim_time_us);
    EXPECT_EQ(out->wall_time_us,   in.wall_time_us);
    for (std::size_t i = 0; i < bv1::kFinChannels; ++i) {
        // Bit-exact equality on doubles — no FP drift in encode/decode.
        uint64_t a, b;
        std::memcpy(&a, &out->fin_rad[i], sizeof(a));
        std::memcpy(&b, &in.fin_rad[i],   sizeof(b));
        EXPECT_EQ(a, b) << "fin_rad[" << i << "] drifted";
    }
}

TEST(BridgeV1Command, ReservedBytesEmittedAsZero)
{
    std::array<uint8_t, bv1::kServoCommandBytes> wire {};
    bv1::ServoCommandFrame f;
    f.watchdog_ms = 100;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // Offsets 35..39 are reserved.
    for (std::size_t i = 35; i < 40; ++i) {
        EXPECT_EQ(wire[i], 0u) << "reserved byte " << i << " is non-zero";
    }
    // Byte 5 of header is reserved too.
    EXPECT_EQ(wire[5], 0u);
}

TEST(BridgeV1Command, DecodeRejectsBadFrameType)
{
    // Encode a Feedback frame, then try to decode_command.
    std::array<uint8_t, bv1::kServoFeedbackBytes> wire {};
    bv1::ServoFeedbackFrame fb;
    ASSERT_TRUE(bv1::encode(fb, wire.data(), wire.size()));
    auto out = bv1::decode_command(wire.data(), wire.size());
    EXPECT_FALSE(out.has_value());
}

TEST(BridgeV1Command, DecodeRejectsUnsupportedVersion)
{
    std::array<uint8_t, bv1::kServoCommandBytes> wire {};
    bv1::ServoCommandFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // Tamper schema_version to 2 → unsupported.
    wire[6] = 2;
    wire[7] = 0;
    auto out = bv1::decode_command(wire.data(), wire.size());
    EXPECT_FALSE(out.has_value());
}

TEST(BridgeV1Command, DecodeRejectsOutOfRangeMode)
{
    std::array<uint8_t, bv1::kServoCommandBytes> wire {};
    bv1::ServoCommandFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    wire[32] = 99;   // mode byte
    auto out = bv1::decode_command(wire.data(), wire.size());
    EXPECT_FALSE(out.has_value());
}

// ─────────────────────────────────────────────────────────────────────
// ServoFeedbackFrame round-trip.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1Feedback, RoundTripPreservesAllFields)
{
    bv1::ServoFeedbackFrame in;
    in.schema_version = 1;
    in.status         = 0x05;
    in.seq            = 42;
    in.recv_time_us   = 1000;
    in.reachable      = {true, false, true, true};
    in.fin_meas_rad   = {0.1, -0.2, 0.3, -0.4};
    in.current_a      = {1.5, 1.6, 1.7, 1.8};
    in.temp_c         = {25.0, 26.0, 27.0, 28.0};

    std::array<uint8_t, bv1::kServoFeedbackBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_feedback(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->status,       in.status);
    EXPECT_EQ(out->seq,          in.seq);
    EXPECT_EQ(out->recv_time_us, in.recv_time_us);
    for (std::size_t i = 0; i < bv1::kFinChannels; ++i) {
        EXPECT_EQ(out->reachable[i],    in.reachable[i]);
        EXPECT_DOUBLE_EQ(out->fin_meas_rad[i], in.fin_meas_rad[i]);
        EXPECT_DOUBLE_EQ(out->current_a[i],    in.current_a[i]);
        EXPECT_DOUBLE_EQ(out->temp_c[i],       in.temp_c[i]);
    }
}

TEST(BridgeV1Feedback, ReachableMaskBitMapping)
{
    std::array<uint8_t, bv1::kServoFeedbackBytes> wire {};
    bv1::ServoFeedbackFrame f;
    f.reachable = {true, false, true, false};
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // mask at bytes 24..27 little-endian = 0b0101 = 0x05
    EXPECT_EQ(wire[24], 0x05);
    EXPECT_EQ(wire[25], 0x00);
    EXPECT_EQ(wire[26], 0x00);
    EXPECT_EQ(wire[27], 0x00);
}

// ─────────────────────────────────────────────────────────────────────
// BridgeStatusFrame round-trip.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1Status, RoundTripPreservesAllFields)
{
    bv1::BridgeStatusFrame in;
    in.daemon_uptime_s = 3600;
    in.cmds_received   = 1'000'000;
    in.cmds_dropped    = 3;
    in.fb_published    = 999'997;
    in.watchdog_trips  = 1;
    in.hal_platform    = "linux-canopen";

    std::array<uint8_t, bv1::kBridgeStatusBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_status(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->daemon_uptime_s, in.daemon_uptime_s);
    EXPECT_EQ(out->cmds_received,   in.cmds_received);
    EXPECT_EQ(out->cmds_dropped,    in.cmds_dropped);
    EXPECT_EQ(out->fb_published,    in.fb_published);
    EXPECT_EQ(out->watchdog_trips,  in.watchdog_trips);
    EXPECT_EQ(out->hal_platform,    in.hal_platform);
}

TEST(BridgeV1Status, EncodeRejectsOversizedHalPlatform)
{
    bv1::BridgeStatusFrame f;
    f.hal_platform = std::string(bv1::kHalPlatformMaxLen + 1, 'x');
    std::array<uint8_t, bv1::kBridgeStatusBytes> wire {};
    EXPECT_FALSE(bv1::encode(f, wire.data(), wire.size()));
}

TEST(BridgeV1Status, AcceptsExactly31ByteHalPlatform)
{
    bv1::BridgeStatusFrame in;
    in.hal_platform = std::string(bv1::kHalPlatformMaxLen, 'a');   // 31 chars
    std::array<uint8_t, bv1::kBridgeStatusBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));
    // The 32nd slot must be NUL.
    EXPECT_EQ(wire[64 + 31], 0u);
    auto out = bv1::decode_status(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->hal_platform, in.hal_platform);
    EXPECT_EQ(out->hal_platform.size(), bv1::kHalPlatformMaxLen);
}

TEST(BridgeV1Status, EmptyHalPlatformRoundTrips)
{
    bv1::BridgeStatusFrame in;
    in.hal_platform = "";
    std::array<uint8_t, bv1::kBridgeStatusBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));
    auto out = bv1::decode_status(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->hal_platform, "");
}

TEST(BridgeV1Status, ReservedBytesEmittedAsZero)
{
    std::array<uint8_t, bv1::kBridgeStatusBytes> wire {};
    bv1::BridgeStatusFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // Offsets 48..63 are reserved.
    for (std::size_t i = 48; i < 64; ++i) {
        EXPECT_EQ(wire[i], 0u);
    }
}

// ─────────────────────────────────────────────────────────────────────
// Cross-frame error handling.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1, DecodeShortBufferReturnsNullopt)
{
    std::array<uint8_t, 4> wire = {'J', 'H', 'D', 'B'};
    EXPECT_FALSE(bv1::decode_command (wire.data(), wire.size()));
    EXPECT_FALSE(bv1::decode_feedback(wire.data(), wire.size()));
    EXPECT_FALSE(bv1::decode_status  (wire.data(), wire.size()));
}

TEST(BridgeV1, DecodeMagicMismatchReturnsNullopt)
{
    std::array<uint8_t, bv1::kServoCommandBytes> wire {};
    bv1::ServoCommandFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    wire[0] = 'X';
    EXPECT_FALSE(bv1::decode_command(wire.data(), wire.size()));
}

// ─────────────────────────────────────────────────────────────────────
// Determinism — encoding the same frame twice yields the same bytes.
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1, EncodeIsDeterministic)
{
    bv1::ServoCommandFrame f;
    f.seq         = 7;
    f.sim_time_us = 1'000'000;
    f.fin_rad     = {0.1, 0.2, 0.3, 0.4};

    std::array<uint8_t, bv1::kServoCommandBytes> a {}, b {};
    ASSERT_TRUE(bv1::encode(f, a.data(), a.size()));
    ASSERT_TRUE(bv1::encode(f, b.data(), b.size()));
    EXPECT_EQ(0, std::memcmp(a.data(), b.data(), a.size()));
}

// ─────────────────────────────────────────────────────────────────────
// J-R2.6.3 — Telemetry frame tests (HealthBeacon / StatusText /
// SysStatus / NavState).
// ─────────────────────────────────────────────────────────────────────

TEST(BridgeV1TelemetryConstants, Sizes)
{
    EXPECT_EQ(bv1::kHealthBeaconBytes,  40u);
    EXPECT_EQ(bv1::kStatusTextBytes,    96u);
    EXPECT_EQ(bv1::kSysStatusBytes,     96u);
    EXPECT_EQ(bv1::kNavStateBytes,      96u);
    EXPECT_EQ(bv1::kStatusTextMaxLen,   63u);
    EXPECT_EQ(bv1::kStatusTextBufBytes, 64u);
    EXPECT_EQ(bv1::kMaxFrameTypeRaw,    7u);
    EXPECT_EQ(bv1::kNavStateSchemaVersion, 3u);
}

// HealthBeaconFrame ---------------------------------------------------

TEST(BridgeV1HealthBeacon, RoundTripPreservesAllFields)
{
    bv1::HealthBeaconFrame in;
    in.uptime_us   = 12'345'678ULL;
    in.state       = bv1::FlightState::Armed;
    in.flags       = bv1::beacon_flags::kArmed
                   | bv1::beacon_flags::kBitPassed
                   | bv1::beacon_flags::kMissionLoaded;
    in.reset_count = 3;

    std::array<uint8_t, bv1::kHealthBeaconBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_health_beacon(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->schema_version, 1u);
    EXPECT_EQ(out->uptime_us,      in.uptime_us);
    EXPECT_EQ(out->state,          in.state);
    EXPECT_EQ(out->flags,          in.flags);
    EXPECT_EQ(out->reset_count,    in.reset_count);
}

TEST(BridgeV1HealthBeacon, ReservedBytesEmittedAsZero)
{
    std::array<uint8_t, bv1::kHealthBeaconBytes> wire {};
    bv1::HealthBeaconFrame f;
    f.flags = 0xDEADBEEFu;       // non-zero data
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // state_pad_3 (17..19), reserved_4 (28..31), reserved_8 (32..39).
    for (std::size_t i : {17u, 18u, 19u, 28u, 29u, 30u, 31u,
                          32u, 33u, 34u, 35u, 36u, 37u, 38u, 39u}) {
        EXPECT_EQ(wire[i], 0u) << "offset " << i;
    }
}

TEST(BridgeV1HealthBeacon, EncodeRejectsShortBuffer)
{
    std::array<uint8_t, bv1::kHealthBeaconBytes - 1> wire {};
    bv1::HealthBeaconFrame f;
    EXPECT_FALSE(bv1::encode(f, wire.data(), wire.size()));
}

TEST(BridgeV1HealthBeacon, DecodeRejectsBadFrameType)
{
    // Encode a ServoCommand, then try to decode_health_beacon.
    std::array<uint8_t, bv1::kServoCommandBytes> wire {};
    bv1::ServoCommandFrame cmd;
    ASSERT_TRUE(bv1::encode(cmd, wire.data(), wire.size()));
    auto out = bv1::decode_health_beacon(wire.data(), wire.size());
    EXPECT_FALSE(out.has_value());
}

TEST(BridgeV1HealthBeacon, EncodeIsDeterministic)
{
    bv1::HealthBeaconFrame f;
    f.uptime_us   = 999;
    f.state       = bv1::FlightState::Active;
    f.flags       = 0xABCD1234u;
    f.reset_count = 7;

    std::array<uint8_t, bv1::kHealthBeaconBytes> a {}, b {};
    ASSERT_TRUE(bv1::encode(f, a.data(), a.size()));
    ASSERT_TRUE(bv1::encode(f, b.data(), b.size()));
    EXPECT_EQ(0, std::memcmp(a.data(), b.data(), a.size()));
}

// StatusTextFrame -----------------------------------------------------

TEST(BridgeV1StatusText, RoundTripPreservesAllFields)
{
    bv1::StatusTextFrame in;
    in.wall_time_us = 7'700'700ULL;
    in.severity     = bv1::StatusSeverity::Warning;
    in.source       = bv1::StatusSource::Boot;
    in.text         = "Recovered watchdog reset; PC=0xDEADBEEF";

    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_status_text(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->wall_time_us, in.wall_time_us);
    EXPECT_EQ(out->severity,     in.severity);
    EXPECT_EQ(out->source,       in.source);
    EXPECT_EQ(out->text,         in.text);
}

TEST(BridgeV1StatusText, AcceptsExactly63ByteText)
{
    bv1::StatusTextFrame in;
    in.text = std::string(bv1::kStatusTextMaxLen, 'a');   // 63 chars

    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_status_text(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->text.size(), bv1::kStatusTextMaxLen);
    EXPECT_EQ(out->text,        in.text);
}

TEST(BridgeV1StatusText, RejectsOversizedText)
{
    bv1::StatusTextFrame in;
    in.text = std::string(bv1::kStatusTextMaxLen + 1, 'x');

    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    EXPECT_FALSE(bv1::encode(in, wire.data(), wire.size()));
}

TEST(BridgeV1StatusText, EmptyTextRoundTrips)
{
    bv1::StatusTextFrame in;
    in.text = "";

    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_status_text(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->text, "");
}

TEST(BridgeV1StatusText, ReservedBytesEmittedAsZero)
{
    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    bv1::StatusTextFrame f;
    f.severity = bv1::StatusSeverity::Error;
    f.source   = bv1::StatusSource::Fdir;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // severity_pad (17..19), source_pad (21..23), reserved_8 (24..31).
    for (std::size_t i : {17u, 18u, 19u, 21u, 22u, 23u,
                          24u, 25u, 26u, 27u, 28u, 29u, 30u, 31u}) {
        EXPECT_EQ(wire[i], 0u) << "offset " << i;
    }
}

TEST(BridgeV1StatusText, DecodeRejectsOutOfRangeSeverity)
{
    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    bv1::StatusTextFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    wire[16] = 5;   // severity max is 4
    EXPECT_FALSE(bv1::decode_status_text(wire.data(), wire.size()));
}

TEST(BridgeV1StatusText, DecodeRejectsOutOfRangeSource)
{
    std::array<uint8_t, bv1::kStatusTextBytes> wire {};
    bv1::StatusTextFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    wire[20] = 8;   // source max is 7
    EXPECT_FALSE(bv1::decode_status_text(wire.data(), wire.size()));
}

// SysStatusFrame ------------------------------------------------------

TEST(BridgeV1SysStatus, RoundTripPreservesAllFields)
{
    bv1::SysStatusFrame in;
    in.wall_time_us     = 1'234'567'890ULL;
    in.battery_mv       = 11400;       // 11.4 V
    in.current_ma       = -250;        // charging
    in.brownout_count   = 2;
    in.watchdog_trips   = 0;
    in.cpu_load_pct_x10 = 482;         // 48.2 %
    in.fdir_state       = 3;
    in.uptime_us        = 60'000'000ULL;
    in.imu_temp_c       = 37.25;
    in.baro_pressure_pa = 95'432.125;
    in.baro_altitude_m  = 521.875;

    std::array<uint8_t, bv1::kSysStatusBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_sys_status(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->wall_time_us,     in.wall_time_us);
    EXPECT_EQ(out->battery_mv,       in.battery_mv);
    EXPECT_EQ(out->current_ma,       in.current_ma);
    EXPECT_EQ(out->brownout_count,   in.brownout_count);
    EXPECT_EQ(out->watchdog_trips,   in.watchdog_trips);
    EXPECT_EQ(out->cpu_load_pct_x10, in.cpu_load_pct_x10);
    EXPECT_EQ(out->fdir_state,       in.fdir_state);
    EXPECT_EQ(out->uptime_us,        in.uptime_us);
    EXPECT_DOUBLE_EQ(out->imu_temp_c,       in.imu_temp_c);
    EXPECT_DOUBLE_EQ(out->baro_pressure_pa, in.baro_pressure_pa);
    EXPECT_DOUBLE_EQ(out->baro_altitude_m,  in.baro_altitude_m);
}

TEST(BridgeV1SysStatus, NegativeCurrentRoundTrips)
{
    bv1::SysStatusFrame in;
    in.current_ma = -2'000'000'000;    // near INT32_MIN

    std::array<uint8_t, bv1::kSysStatusBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_sys_status(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->current_ma, in.current_ma);
}

TEST(BridgeV1SysStatus, ReservedBytesEmittedAsZero)
{
    std::array<uint8_t, bv1::kSysStatusBytes> wire {};
    bv1::SysStatusFrame f;
    ASSERT_TRUE(bv1::encode(f, wire.data(), wire.size()));
    // reserved_24 at 72..95
    for (std::size_t i = 72; i < 96; ++i) {
        EXPECT_EQ(wire[i], 0u) << "offset " << i;
    }
}

// NavStateFrame -------------------------------------------------------

TEST(BridgeV1NavState, RoundTripPreservesAllFields)
{
    bv1::NavStateFrame in;
    in.sample_time_us = 9'000'000ULL;
    in.pos_n_m   =  100.5;
    in.pos_e_m   = -250.25;
    in.pos_d_m   = -1200.75;
    in.vel_n_mps =   45.125;
    in.vel_e_mps =  -10.5;
    in.vel_d_mps =    2.0;
    in.q_w       =  0.7071067811865475;
    in.q_x       =  0.7071067811865475;
    in.q_y       =  0.0;
    in.q_z       =  0.0;
    in.nav_health = 2u;
    in.failure_reason = 9u;
    in.state_valid = true;
    in.flight_phase = 11u;
    in.reset_count = 7u;
    in.nav_failed_ticks = 1234u;
    in.phase_start_time_us = 8'750'000ULL;
    in.phase_epoch = 6u;
    in.phase_transition_reason = 7u;
    in.burnout_evidence = 2u;
    in.burnout_accel_body_x_m_s2 = 4.5;
    in.burnout_threshold_m_s2 = 9.80665;

    std::array<uint8_t, bv1::kNavStateBytes> wire {};
    ASSERT_TRUE(bv1::encode(in, wire.data(), wire.size()));

    auto out = bv1::decode_nav_state(wire.data(), wire.size());
    ASSERT_TRUE(out.has_value());
    EXPECT_EQ(out->schema_version, bv1::kNavStateSchemaVersion);
    EXPECT_EQ(out->sample_time_us, in.sample_time_us);
    EXPECT_FLOAT_EQ(static_cast<float>(out->pos_n_m),
                    static_cast<float>(in.pos_n_m));
    EXPECT_FLOAT_EQ(static_cast<float>(out->pos_e_m),
                    static_cast<float>(in.pos_e_m));
    EXPECT_FLOAT_EQ(static_cast<float>(out->pos_d_m),
                    static_cast<float>(in.pos_d_m));
    EXPECT_FLOAT_EQ(static_cast<float>(out->vel_n_mps),
                    static_cast<float>(in.vel_n_mps));
    EXPECT_FLOAT_EQ(static_cast<float>(out->vel_e_mps),
                    static_cast<float>(in.vel_e_mps));
    EXPECT_FLOAT_EQ(static_cast<float>(out->vel_d_mps),
                    static_cast<float>(in.vel_d_mps));
    EXPECT_FLOAT_EQ(static_cast<float>(out->q_w), static_cast<float>(in.q_w));
    EXPECT_FLOAT_EQ(static_cast<float>(out->q_x), static_cast<float>(in.q_x));
    EXPECT_FLOAT_EQ(static_cast<float>(out->q_y), static_cast<float>(in.q_y));
    EXPECT_FLOAT_EQ(static_cast<float>(out->q_z), static_cast<float>(in.q_z));
    EXPECT_EQ(out->nav_health, in.nav_health);
    EXPECT_EQ(out->failure_reason, in.failure_reason);
    EXPECT_EQ(out->state_valid, in.state_valid);
    EXPECT_EQ(out->flight_phase, in.flight_phase);
    EXPECT_EQ(out->reset_count, in.reset_count);
    EXPECT_EQ(out->nav_failed_ticks, in.nav_failed_ticks);
    EXPECT_EQ(out->phase_start_time_us, in.phase_start_time_us);
    EXPECT_EQ(out->phase_epoch, in.phase_epoch);
    EXPECT_EQ(out->phase_transition_reason, in.phase_transition_reason);
    EXPECT_EQ(out->burnout_evidence, in.burnout_evidence);
    EXPECT_FLOAT_EQ(
        static_cast<float>(out->burnout_accel_body_x_m_s2),
        static_cast<float>(in.burnout_accel_body_x_m_s2));
    EXPECT_FLOAT_EQ(static_cast<float>(out->burnout_threshold_m_s2),
                    static_cast<float>(in.burnout_threshold_m_s2));
}

TEST(BridgeV1NavState, RejectsLegacySchemasAndInvalidBoolean)
{
    bv1::NavStateFrame frame;
    std::array<uint8_t, bv1::kNavStateBytes> wire {};

    frame.schema_version = bv1::kSchemaVersion;
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));
    frame.schema_version = 2u;
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));

    frame.schema_version = bv1::kNavStateSchemaVersion;
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[6] = 2u;
    wire[7] = 0u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[58] = 2u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
}

TEST(BridgeV1NavState, RejectsNonFiniteAndOutOfBinary32Range)
{
    bv1::NavStateFrame frame;
    std::array<uint8_t, bv1::kNavStateBytes> wire {};

    frame.pos_n_m = std::numeric_limits<double>::quiet_NaN();
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));
    frame.pos_n_m =
        static_cast<double>(std::numeric_limits<float>::max()) * 2.0;
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));

    frame.pos_n_m = 0.0;
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    bv1::detail::write_u32_le(wire.data() + 16u, 0x7FC00000u);
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
}

TEST(BridgeV1NavState, RejectsOutOfRangeEnumCodes)
{
    bv1::NavStateFrame frame;
    std::array<uint8_t, bv1::kNavStateBytes> wire {};

    frame.nav_health = 4u;
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));
    frame.nav_health = 0u;
    frame.failure_reason = 13u;
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));
    frame.failure_reason = 0u;
    frame.flight_phase = 15u;
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));

    frame.flight_phase = bv1::kSafeModeFlightPhaseRaw;
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[56] = 4u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[57] = 13u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[59] = 15u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));

    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[84] = 23u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    wire[85] = 3u;
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
}

TEST(BridgeV1NavState, RejectsCausallyImpossiblePhaseStart)
{
    bv1::NavStateFrame frame;
    frame.sample_time_us = 1000u;
    frame.phase_start_time_us = 1001u;
    std::array<uint8_t, bv1::kNavStateBytes> wire {};
    EXPECT_FALSE(bv1::encode(frame, wire.data(), wire.size()));

    frame.phase_start_time_us = 900u;
    ASSERT_TRUE(bv1::encode(frame, wire.data(), wire.size()));
    EXPECT_EQ(wire[86], 0u);
    EXPECT_EQ(wire[87], 0u);
}

TEST(BridgeV1NavState, EncodeIsDeterministic)
{
    bv1::NavStateFrame f;
    f.pos_n_m = 1.0; f.pos_e_m = 2.0; f.pos_d_m = 3.0;
    f.vel_n_mps = 0.1; f.vel_e_mps = 0.2; f.vel_d_mps = 0.3;
    f.q_w = 1.0; f.q_x = 0.0; f.q_y = 0.0; f.q_z = 0.0;

    std::array<uint8_t, bv1::kNavStateBytes> a {}, b {};
    ASSERT_TRUE(bv1::encode(f, a.data(), a.size()));
    ASSERT_TRUE(bv1::encode(f, b.data(), b.size()));
    EXPECT_EQ(0, std::memcmp(a.data(), b.data(), a.size()));
}

TEST(BridgeV1NavState, DecodeRejectsBadFrameType)
{
    // A SysStatus frame is the same size but a different frame_type;
    // decode_nav_state must reject it.
    std::array<uint8_t, bv1::kSysStatusBytes> wire {};
    bv1::SysStatusFrame ss;
    ASSERT_TRUE(bv1::encode(ss, wire.data(), wire.size()));
    EXPECT_FALSE(bv1::decode_nav_state(wire.data(), wire.size()));
}

TEST(BridgeV1Telemetry, AllNewDecodersRejectShortBuffer)
{
    std::array<uint8_t, 4> wire = {'J', 'H', 'D', 'B'};
    EXPECT_FALSE(bv1::decode_health_beacon(wire.data(), wire.size()));
    EXPECT_FALSE(bv1::decode_status_text  (wire.data(), wire.size()));
    EXPECT_FALSE(bv1::decode_sys_status   (wire.data(), wire.size()));
    EXPECT_FALSE(bv1::decode_nav_state    (wire.data(), wire.size()));
}
