/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

// core_cpp/include/jihad/bridge/ws_codec.hpp — Minimal RFC 6455 WS frame
// codec for the bridge WS relay (J-R4.8.4).
//
// CATEGORY: design_only  (ground-side WS relay support — never flies; see the .cpp)
//
// @req SR-BRIDGE-WS-002
//
// Scope (the only WebSocket subset the bridge needs):
//   * Single-frame messages (FIN=1, no fragmentation).
//   * Binary opcodes (0x2) for bridge_v1 frame payloads.
//   * Control opcodes (0x8 close, 0x9 ping, 0xA pong) parsed but no
//     auto-responder logic — the relay handles those at a higher
//     level so it can update stats / drop the client cleanly.
//   * 7-bit + 16-bit payload-length encodings for client → server and
//     server → client.  64-bit length is emitted only when the payload
//     ≥ 65 536 bytes (bridge_v1 frames are at most 128 bytes, so this
//     branch is dead in practice but kept for completeness).
//   * Server → client frames are unmasked per RFC §5.1.
//   * Client → server frames MUST be masked; we validate and unmask.
//
// Out of scope (deliberate to keep the LOC small):
//   * Per-message DEFLATE / extensions.
//   * Subprotocol negotiation.
//   * Continuation frames.
//   * Streaming partial reads — every decode call expects the full
//     frame already buffered in the input span.

#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>

namespace jihad::bridge::ws {

// CLOSED-ENUM (Rule #24): adding Opcode requires:
//   - amending RFC 6455 §5.2 (Opcode is a wire-protocol enum, not a
//     JIHAD-owned taxonomy); reserved slots 0x3-0x7 and 0xB-0xF exist
//     for future IETF extensions
//   - ws_codec.cpp encode/decode branches per opcode
//   - test_ws_codec.cpp + ws_relay handling
//   - DAL C reviewer pass (bridge daemon protocol layer)
// Rationale: 6 opcodes mirror RFC 6455 §5.2 verbatim. Numeric values
// are IETF-fixed; renumbering breaks wire compatibility with every
// browser/client.
// Opcodes per RFC 6455 §5.2.
enum class Opcode : uint8_t {
    Continuation = 0x0,
    Text         = 0x1,
    Binary       = 0x2,
    // 0x3..0x7 reserved.
    Close        = 0x8,
    Ping         = 0x9,
    Pong         = 0xA,
    // 0xB..0xF reserved.
};

// Standard close codes (RFC 6455 §7.4.1).
inline constexpr uint16_t kCloseNormal           = 1000;
inline constexpr uint16_t kCloseGoingAway        = 1001;
inline constexpr uint16_t kCloseProtocolError    = 1002;
inline constexpr uint16_t kCloseUnsupportedData  = 1003;
inline constexpr uint16_t kCloseInternalError    = 1011;

// Decoded inbound frame.
struct DecodedFrame {
    Opcode               opcode  {Opcode::Binary};
    bool                 fin     {true};
    std::vector<uint8_t> payload {};   // already unmasked
    // For Close frames the payload is `[uint16_t close_code, utf8 reason]`.
    // The relay decodes that itself; ws_codec stays neutral.
};

// CLOSED-ENUM (Rule #24): adding DecodeError requires:
//   - ws_codec.cpp decode() branch + ws_relay error handling
//   - test_ws_codec.cpp + downstream relay frame-drop policy
//   - DAL C reviewer pass (bridge daemon protocol layer)
// Rationale: 5 errors cover the RFC 6455 frame-decode failure taxonomy
// (NeedMoreData / BadFormat / UnmaskedClient / Fragmented /
// UnsupportedOp). Tied to the wire-protocol contract — a new value =
// new wire-protocol violation, an architectural extension.
// Reasons a decode might fail.
enum class DecodeError : uint8_t {
    NeedMoreData    = 0,   // partial frame — try again after another read
    BadFormat       = 1,   // length encoding or reserved bits invalid
    UnmaskedClient  = 2,   // client → server frame missing MASK
    Fragmented      = 3,   // FIN==0 — bridge does not accept fragments
    UnsupportedOp   = 4,   // opcode 0x3-0x7 / 0xB-0xF
};

struct DecodeResult {
    std::optional<DecodedFrame> frame;       // populated on success
    DecodeError                 error  {DecodeError::NeedMoreData};
    std::size_t                 bytes_consumed {0};   // 0 if NeedMoreData
};

// Decode the leading frame from `buf`.  If a complete frame is present
// the result holds the DecodedFrame and `bytes_consumed` is the
// number of bytes the caller should drop from its read buffer.
//
// `is_from_client` controls the MASK validation (RFC §5.1: every frame
// from the client to the server MUST be masked; server → client MUST
// NOT be masked).  The relay's reader sets `is_from_client = true`.
[[nodiscard]] DecodeResult decode(const uint8_t* buf,
                    std::size_t    len,
                    bool           is_from_client) noexcept;

// Encode a binary message destined for a client.  Single frame, FIN=1,
// MASK=0.  Returns the wire bytes (header + payload).  Caller-side
// allocation; the bridge daemon's hot path uses small frames so this
// is fine.
std::vector<uint8_t> encode_binary_to_client(const uint8_t* payload,
                                              std::size_t    payload_len);

// Convenience overload for std::vector<uint8_t> payloads.
inline std::vector<uint8_t>
encode_binary_to_client(const std::vector<uint8_t>& payload) {
    return encode_binary_to_client(payload.data(), payload.size());
}

// Encode a Close frame with the given code + UTF-8 reason (server → client).
std::vector<uint8_t> encode_close_to_client(uint16_t code,
                                             const std::string& reason = {});

// Encode a Ping frame with up to 125 bytes of payload (server → client).
std::vector<uint8_t> encode_ping_to_client(const std::vector<uint8_t>& payload = {});

// Encode a Pong frame with up to 125 bytes of payload (server → client).
std::vector<uint8_t> encode_pong_to_client(const std::vector<uint8_t>& payload = {});

}  // namespace jihad::bridge::ws
