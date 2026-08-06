// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/tests/test_protocols_seeker_serial.cpp
// @req SR-HAL-001
//
// Host GTest for the gimballed IR-seeker serial wire protocol: CRC-16
// correctness, RX decode + bit-field extraction, fail-loud rejection of
// bad sync / CRC, TX encode round-trip, and the streaming FrameParser
// (resync + counters).

#include <gtest/gtest.h>

#include <cstdint>
#include <vector>

#include "protocols/seeker_serial_protocol.hpp"

namespace ss = jihad::protocols::seeker_serial;

namespace {

std::vector<std::uint8_t> make_rx_frame(std::int16_t yaw_cd, std::int16_t pitch_cd,
                                        std::uint8_t state, std::uint8_t ipu) {
    std::vector<std::uint8_t> f(ss::RX_FRAME_SIZE, 0);
    f[0] = ss::RX_SYNC1;
    f[1] = ss::RX_SYNC2;
    ss::write_le_i16(&f[ss::rx::YAW], yaw_cd);
    ss::write_le_i16(&f[ss::rx::PITCH], pitch_cd);
    f[ss::rx::STATE] = state;
    f[ss::rx::IPU]   = ipu;
    const std::uint16_t crc = ss::crc16_ccitt(f.data(), ss::RX_PAYLOAD_SIZE);
    f[ss::RX_PAYLOAD_SIZE]     = static_cast<std::uint8_t>(crc & 0xFFu);
    f[ss::RX_PAYLOAD_SIZE + 1] = static_cast<std::uint8_t>((crc >> 8) & 0xFFu);
    return f;
}

}  // namespace

// ── CRC ────────────────────────────────────────────────────────────────
TEST(SeekerProtoCrc, Xmodem_123456789) {
    // CRC-16/XMODEM (poly 0x1021, init 0) of "123456789" is the published
    // check value 0x31C3.
    const std::uint8_t msg[] = {'1','2','3','4','5','6','7','8','9'};
    EXPECT_EQ(ss::crc16_ccitt(msg, sizeof(msg)), 0x31C3u);
}

// ── RX decode ───────────────────────────────────────────────────────────
TEST(SeekerProtoRx, DecodesFieldsAndBitfields) {
    // state: in_work=1, result=2 (<<1), seeker_state=3 (<<4) → 0b0011_0101
    // ipu:   ipu_status=4, find=2 (<<3), lock=1 (<<6)        → 0b0101_0100
    const std::uint8_t state = 0x01u | (2u << 1) | (3u << 4);
    const std::uint8_t ipu   = 4u | (2u << 3) | (1u << 6);
    const auto frame = make_rx_frame(/*yaw*/ -1234, /*pitch*/ 4321, state, ipu);

    ss::SeekerStatus s;
    ASSERT_TRUE(ss::decode_rx(frame.data(), &s));
    EXPECT_TRUE(s.valid);
    EXPECT_EQ(s.yaw_centideg, -1234);
    EXPECT_EQ(s.pitch_centideg, 4321);
    EXPECT_TRUE(s.in_work);
    EXPECT_EQ(s.result, 2u);
    EXPECT_EQ(s.seeker_state, 3u);
    EXPECT_EQ(s.ipu_status, 4u);
    EXPECT_EQ(s.find, 2u);
    EXPECT_TRUE(s.lock);
}

TEST(SeekerProtoRx, RejectsBadSync) {
    auto frame = make_rx_frame(0, 0, 0, 0);
    frame[1] = 0x00;   // wrong sync2
    ss::SeekerStatus s;
    EXPECT_FALSE(ss::decode_rx(frame.data(), &s));
    EXPECT_FALSE(s.valid);
}

TEST(SeekerProtoRx, RejectsBadCrc) {
    auto frame = make_rx_frame(500, -500, 0, 0);
    frame[ss::RX_PAYLOAD_SIZE + 1] ^= 0xFFu;   // corrupt CRC high byte
    ss::SeekerStatus s;
    EXPECT_FALSE(ss::decode_rx(frame.data(), &s));
}

TEST(SeekerProtoRx, RejectsNullptr) {
    auto frame = make_rx_frame(0, 0, 0, 0);
    EXPECT_FALSE(ss::decode_rx(frame.data(), nullptr));
}

// ── TX encode ───────────────────────────────────────────────────────────
TEST(SeekerProtoTx, EncodesHeaderFieldsAndCrc) {
    ss::GimbalCommandFrame f;
    f.mode = ss::SeekerProtoMode::Position;
    f.control = ss::SeekerControl::Track;
    f.fire = false;
    f.link = true;
    f.yaw_centideg = 1500;
    f.pitch_centideg = -250;
    f.slant_range_m = 0x123456u;
    f.mis_type = 0x04u;

    std::uint8_t out[ss::TX_FRAME_SIZE];
    ss::encode_tx(f, out);

    EXPECT_EQ(out[0], ss::TX_HEADER1);
    EXPECT_EQ(out[1], ss::TX_HEADER2);
    EXPECT_EQ(out[ss::tx::MODE], static_cast<std::uint8_t>(ss::SeekerProtoMode::Position));
    EXPECT_EQ(ss::read_le_i16(&out[ss::tx::YAW_VAL]), 1500);
    EXPECT_EQ(ss::read_le_i16(&out[ss::tx::PITCH_VAL]), -250);
    // ctrl: control(3) | link bit5.
    EXPECT_EQ(out[ss::tx::CTRL], static_cast<std::uint8_t>(0x03u | (1u << 5)));
    // slant range little-endian 24-bit.
    EXPECT_EQ(out[ss::tx::SLANT_RANGE],     0x56u);
    EXPECT_EQ(out[ss::tx::SLANT_RANGE + 1], 0x34u);
    EXPECT_EQ(out[ss::tx::SLANT_RANGE + 2], 0x12u);
    EXPECT_EQ(out[ss::tx::MIS_TYPE], 0x04u);
    // CRC over [0..17] appended LE.
    const std::uint16_t crc = ss::crc16_ccitt(out, ss::TX_CRC_OFFSET);
    EXPECT_EQ(out[ss::TX_CRC_OFFSET],     static_cast<std::uint8_t>(crc & 0xFFu));
    EXPECT_EQ(out[ss::TX_CRC_OFFSET + 1], static_cast<std::uint8_t>((crc >> 8) & 0xFFu));
}

// ── Streaming parser ─────────────────────────────────────────────────────
namespace {
struct ParserSink {
    ss::SeekerStatus last;
    int count {0};
    static void cb(const ss::SeekerStatus& s, void* user) {
        auto* self = static_cast<ParserSink*>(user);
        self->last = s;
        ++self->count;
    }
};
}  // namespace

TEST(SeekerProtoParser, ResyncsAndCounts) {
    ss::FrameParser parser;
    ParserSink sink;
    parser.set_callback(&ParserSink::cb, &sink);

    // Leading garbage, then a valid frame.
    const std::uint8_t garbage[] = {0x00, 0xAA, 0x11, 0x55};
    parser.feed(garbage, sizeof(garbage));
    const auto frame = make_rx_frame(777, -333, 0x00, (1u << 6));
    parser.feed(frame.data(), frame.size());

    EXPECT_EQ(sink.count, 1);
    EXPECT_EQ(parser.messages_ok(), 1u);
    EXPECT_EQ(sink.last.yaw_centideg, 777);
    EXPECT_TRUE(sink.last.lock);
}

TEST(SeekerProtoParser, CountsCrcErrors) {
    ss::FrameParser parser;
    ParserSink sink;
    parser.set_callback(&ParserSink::cb, &sink);

    auto frame = make_rx_frame(1, 2, 0, 0);
    frame[ss::RX_PAYLOAD_SIZE] ^= 0xFFu;   // corrupt CRC
    parser.feed(frame.data(), frame.size());

    EXPECT_EQ(sink.count, 0);
    EXPECT_EQ(parser.messages_ok(), 0u);
    EXPECT_GE(parser.crc_errors(), 1u);
}
