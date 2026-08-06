// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_ws_codec.cpp — RFC 6455 frame codec tests.
// @req SR-BRIDGE-WS-002

#include <gtest/gtest.h>

#include <cstring>
#include <vector>

#include "jihad/bridge/ws_codec.hpp"

namespace ws = jihad::bridge::ws;

namespace {

// Build a masked client frame manually so we can drive the decoder.
std::vector<uint8_t> mask_client_binary(const std::vector<uint8_t>& payload,
                                         uint8_t mask[4])
{
    std::vector<uint8_t> out;
    out.push_back(0x82u);   // FIN=1, opcode=Binary
    if (payload.size() <= 125u) {
        out.push_back(static_cast<uint8_t>(0x80u | payload.size()));   // MASK=1
    } else {
        out.push_back(static_cast<uint8_t>(0x80u | 126u));
        out.push_back(static_cast<uint8_t>((payload.size() >> 8) & 0xFFu));
        out.push_back(static_cast<uint8_t>(payload.size() & 0xFFu));
    }
    out.insert(out.end(), mask, mask + 4);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        out.push_back(static_cast<uint8_t>(payload[i] ^ mask[i & 0x3u]));
    }
    return out;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Encoding (server → client) — header layout + length forms.
// ─────────────────────────────────────────────────────────────────────

TEST(WsCodec, EncodeShortBinaryFrame)
{
    const std::vector<uint8_t> payload = {1, 2, 3, 4, 5};
    const auto wire = ws::encode_binary_to_client(payload);
    ASSERT_EQ(wire.size(), 2u + payload.size());
    EXPECT_EQ(wire[0], 0x82u);   // FIN=1, opcode=Binary
    EXPECT_EQ(wire[1], 5u);      // MASK=0, len=5
    for (std::size_t i = 0; i < payload.size(); ++i) {
        EXPECT_EQ(wire[2 + i], payload[i]);
    }
}

TEST(WsCodec, Encode126ByteFrameUses16BitLength)
{
    std::vector<uint8_t> payload(200, 0xABu);
    const auto wire = ws::encode_binary_to_client(payload);
    ASSERT_EQ(wire.size(), 4u + payload.size());
    EXPECT_EQ(wire[0], 0x82u);
    EXPECT_EQ(wire[1], 126u);    // 16-bit-length form
    EXPECT_EQ(wire[2], 0u);      // high byte of 200
    EXPECT_EQ(wire[3], 200u);    // low byte
}

TEST(WsCodec, EncodeBridgeV1FeedbackSize)
{
    // bridge_v1 ServoFeedbackFrame is 128 bytes — should use 16-bit form.
    std::vector<uint8_t> payload(128, 0x55u);
    const auto wire = ws::encode_binary_to_client(payload);
    EXPECT_EQ(wire[0], 0x82u);
    EXPECT_EQ(wire[1], 126u);
    EXPECT_EQ(wire[2], 0u);
    EXPECT_EQ(wire[3], 128u);
    EXPECT_EQ(wire.size(), 4u + 128u);
}

TEST(WsCodec, EncodeCloseHasCodeBE)
{
    const auto wire = ws::encode_close_to_client(ws::kCloseProtocolError, "bad");
    ASSERT_GE(wire.size(), 5u);
    EXPECT_EQ(wire[0], 0x88u);              // FIN=1, opcode=Close
    EXPECT_EQ(wire[1], 5u);                 // 2 bytes code + "bad"
    EXPECT_EQ(wire[2], 0x03u);              // 1002 high byte
    EXPECT_EQ(wire[3], 0xEAu);              // 1002 low byte (1002 = 0x03EA)
    EXPECT_EQ(wire[4], 'b');
    EXPECT_EQ(wire[5], 'a');
    EXPECT_EQ(wire[6], 'd');
}

TEST(WsCodec, EncodePingPongRoundTripOpcodes)
{
    const auto ping = ws::encode_ping_to_client({0xDE, 0xAD});
    const auto pong = ws::encode_pong_to_client({0xDE, 0xAD});
    EXPECT_EQ(ping[0], 0x89u);   // Ping
    EXPECT_EQ(pong[0], 0x8Au);   // Pong
    EXPECT_EQ(ping[1], 2u);
    EXPECT_EQ(pong[1], 2u);
}

// ─────────────────────────────────────────────────────────────────────
// Decoding (client → server).
// ─────────────────────────────────────────────────────────────────────

TEST(WsCodec, DecodeMaskedClientFrame)
{
    std::vector<uint8_t> payload = {10, 20, 30, 40, 50};
    uint8_t              mask[4] = {0x37, 0xFA, 0x21, 0x3D};
    const auto           wire    = mask_client_binary(payload, mask);

    auto res = ws::decode(wire.data(), wire.size(), /*is_from_client=*/true);
    ASSERT_TRUE(res.frame.has_value());
    EXPECT_EQ(res.frame->opcode, ws::Opcode::Binary);
    EXPECT_TRUE(res.frame->fin);
    EXPECT_EQ(res.frame->payload, payload);
    EXPECT_EQ(res.bytes_consumed, wire.size());
}

TEST(WsCodec, DecodeRejectsUnmaskedClientFrame)
{
    // Server-encoded (unmasked) frame, but we present it as if from the
    // client — must be rejected per RFC §5.1.
    const auto wire = ws::encode_binary_to_client({1, 2, 3});
    auto res = ws::decode(wire.data(), wire.size(), /*is_from_client=*/true);
    EXPECT_FALSE(res.frame.has_value());
    EXPECT_EQ(res.error, ws::DecodeError::UnmaskedClient);
}

TEST(WsCodec, DecodeRejectsFragmentedFrame)
{
    // FIN=0, opcode=Binary, MASK=1, len=3 — fragmented.
    std::vector<uint8_t> wire = {0x02u, 0x83u, 0, 0, 0, 0, 1, 2, 3};
    auto res = ws::decode(wire.data(), wire.size(), true);
    EXPECT_EQ(res.error, ws::DecodeError::Fragmented);
}

TEST(WsCodec, DecodeRejectsReservedOpcode)
{
    // opcode = 0x3 — reserved.
    std::vector<uint8_t> wire = {0x83u, 0x80u, 0, 0, 0, 0};
    auto res = ws::decode(wire.data(), wire.size(), true);
    EXPECT_EQ(res.error, ws::DecodeError::UnsupportedOp);
}

TEST(WsCodec, DecodeRejectsRsvBits)
{
    // FIN=1, RSV1=1, opcode=Binary, MASK=1, len=0
    std::vector<uint8_t> wire = {0xC2u, 0x80u, 0, 0, 0, 0};
    auto res = ws::decode(wire.data(), wire.size(), true);
    EXPECT_EQ(res.error, ws::DecodeError::BadFormat);
}

TEST(WsCodec, DecodeNeedsMoreDataForPartialHeader)
{
    std::vector<uint8_t> wire = {0x82u};   // only first byte
    auto res = ws::decode(wire.data(), wire.size(), true);
    EXPECT_EQ(res.error, ws::DecodeError::NeedMoreData);
}

TEST(WsCodec, DecodeNeedsMoreDataForPartialPayload)
{
    // Header announces 5 bytes, but only 3 are present.
    uint8_t mask[4] = {1, 2, 3, 4};
    const auto wire = mask_client_binary({1, 2, 3, 4, 5}, mask);
    auto res = ws::decode(wire.data(), wire.size() - 2, true);
    EXPECT_EQ(res.error, ws::DecodeError::NeedMoreData);
    EXPECT_EQ(res.bytes_consumed, 0u);
}

TEST(WsCodec, DecodePingFromClient)
{
    // FIN=1, opcode=Ping(0x9), MASK=1, len=2
    std::vector<uint8_t> payload = {0xDE, 0xAD};
    uint8_t              mask[4] = {0x10, 0x20, 0x30, 0x40};
    std::vector<uint8_t> wire    = {0x89u, 0x82u};
    wire.insert(wire.end(), mask, mask + 4);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        wire.push_back(payload[i] ^ mask[i & 0x3u]);
    }

    auto res = ws::decode(wire.data(), wire.size(), true);
    ASSERT_TRUE(res.frame.has_value());
    EXPECT_EQ(res.frame->opcode, ws::Opcode::Ping);
    EXPECT_EQ(res.frame->payload, payload);
}

TEST(WsCodec, RoundTripBridgeV1Sized)
{
    // Build a 72-byte payload (ServoCommandFrame size), mask it, decode,
    // and verify exact parity.
    std::vector<uint8_t> payload(72);
    for (std::size_t i = 0; i < payload.size(); ++i) {
        payload[i] = static_cast<uint8_t>((i * 17 + 31) & 0xFFu);
    }
    uint8_t mask[4] = {0xAA, 0x55, 0xCC, 0x33};
    const auto wire = mask_client_binary(payload, mask);

    auto res = ws::decode(wire.data(), wire.size(), true);
    ASSERT_TRUE(res.frame.has_value());
    EXPECT_EQ(res.frame->payload, payload);
    EXPECT_EQ(res.bytes_consumed, wire.size());
}
