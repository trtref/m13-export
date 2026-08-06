// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/bridge/ws_codec.cpp — RFC 6455 frame codec implementation.
// @req SR-BRIDGE-WS-002
//
// CATEGORY: design_only
// (Ground-side WebSocket relay support — DAL C, never flies. The relay
//  bridges a browser/host sim to bench servos; a missile has no TCP/IP
//  stack. Lives in jihad_core_design; moved out of jihad_core_flight in
//  J-R7.39.6 to close bridge-audit H1 — Rule #6.)

#include "jihad/bridge/ws_codec.hpp"

namespace jihad::bridge::ws {

namespace {

// 4 octets of mask key XOR-applied to the payload (RFC §5.3).
inline void xor_mask_inplace(uint8_t*       data,
                             std::size_t    len,
                             const uint8_t  mask[4]) noexcept
{
    for (std::size_t i = 0; i < len; ++i) {
        data[i] ^= mask[i & 0x3];
    }
}

// Build a frame header (no payload).  Server → client frames are not
// masked.  Returns the 2 / 4 / 10-byte header in `header`, length in
// `header_len`.  fin=true and rsv bits 0.
void write_header_unmasked(uint8_t        header[10],
                           std::size_t&   header_len,
                           Opcode         op,
                           std::size_t    payload_len) noexcept
{
    header[0] = 0x80u | static_cast<uint8_t>(op);   // FIN=1, RSV=0, opcode
    if (payload_len <= 125u) {
        header[1]  = static_cast<uint8_t>(payload_len);   // MASK=0
        header_len = 2;
    } else if (payload_len < 65536u) {
        header[1] = 126u;
        header[2] = static_cast<uint8_t>((payload_len >> 8) & 0xFFu);
        header[3] = static_cast<uint8_t>( payload_len       & 0xFFu);
        header_len = 4;
    } else {
        header[1] = 127u;
        // 64-bit BE length.  Bridge frames never reach this path but
        // keep it complete to avoid silent footguns.
        const uint64_t pl = static_cast<uint64_t>(payload_len);
        for (int i = 0; i < 8; ++i) {
            header[2 + i] = static_cast<uint8_t>((pl >> (8 * (7 - i))) & 0xFFu);
        }
        header_len = 10;
    }
}

}  // namespace

DecodeResult
decode(const uint8_t* buf, std::size_t len, bool is_from_client) noexcept
{
    DecodeResult res;
    if (buf == nullptr || len < 2u) {
        res.error = DecodeError::NeedMoreData;
        return res;
    }

    // Byte 0: FIN | RSV1..3 | opcode
    const uint8_t b0 = buf[0];
    const bool    fin = (b0 & 0x80u) != 0u;
    const uint8_t rsv = static_cast<uint8_t>(b0 & 0x70u);
    const uint8_t op  = static_cast<uint8_t>(b0 & 0x0Fu);

    // No extensions are negotiated, so any RSV bit is a protocol error.
    if (rsv != 0u) {
        res.error = DecodeError::BadFormat;
        return res;
    }

    // Validate opcode is in the allowed set.
    switch (op) {
        case static_cast<uint8_t>(Opcode::Continuation):
        case static_cast<uint8_t>(Opcode::Text):
        case static_cast<uint8_t>(Opcode::Binary):
        case static_cast<uint8_t>(Opcode::Close):
        case static_cast<uint8_t>(Opcode::Ping):
        case static_cast<uint8_t>(Opcode::Pong):
            break;
        default:
            res.error = DecodeError::UnsupportedOp;
            return res;
    }

    // Bridge does not accept fragmented messages — bridge_v1 frames
    // always fit in a single WS frame (max 128 bytes).
    if (!fin) {
        res.error = DecodeError::Fragmented;
        return res;
    }

    // Byte 1: MASK | payload-length-7
    const uint8_t b1     = buf[1];
    const bool    masked = (b1 & 0x80u) != 0u;
    const uint8_t plen7  = static_cast<uint8_t>(b1 & 0x7Fu);

    // Per RFC §5.1: client → server frames MUST be masked.
    if (is_from_client && !masked) {
        res.error = DecodeError::UnmaskedClient;
        return res;
    }
    // Server → client frames MUST NOT be masked, but the relay only
    // ever decodes from the client — we tolerate the bit either way
    // when is_from_client=false to keep this codec usable in symmetric
    // testing.

    std::size_t cursor = 2;
    std::size_t plen   = 0;
    if (plen7 < 126u) {
        plen = static_cast<std::size_t>(plen7);
    } else if (plen7 == 126u) {
        if (len < 4u) { res.error = DecodeError::NeedMoreData; return res; }
        plen   = (static_cast<std::size_t>(buf[2]) << 8)
               |  static_cast<std::size_t>(buf[3]);
        cursor = 4;
    } else {
        // 127 → 64-bit length.  Bridge_v1 frames never need this but
        // we still parse it correctly.
        if (len < 10u) { res.error = DecodeError::NeedMoreData; return res; }
        uint64_t p64 = 0;
        for (int i = 0; i < 8; ++i) {
            p64 = (p64 << 8) | static_cast<uint64_t>(buf[2 + i]);
        }
        // Reject lengths that would not fit on the host (extremely
        // defensive — 16-EB messages are not real).
        if (p64 > static_cast<uint64_t>(SIZE_MAX)) {
            res.error = DecodeError::BadFormat;
            return res;
        }
        plen   = static_cast<std::size_t>(p64);
        cursor = 10;
    }

    uint8_t mask[4] = {0, 0, 0, 0};
    if (masked) {
        if (len < cursor + 4) { res.error = DecodeError::NeedMoreData; return res; }
        for (int i = 0; i < 4; ++i) mask[i] = buf[cursor + i];
        cursor += 4;
    }

    if (len < cursor + plen) {
        res.error = DecodeError::NeedMoreData;
        return res;
    }

    DecodedFrame frame;
    frame.opcode = static_cast<Opcode>(op);
    frame.fin    = fin;
    frame.payload.assign(buf + cursor, buf + cursor + plen);
    if (masked && plen > 0) {
        xor_mask_inplace(frame.payload.data(), frame.payload.size(), mask);
    }

    res.frame          = std::move(frame);
    res.error          = DecodeError::NeedMoreData;   // reset to "ok" sentinel
    res.bytes_consumed = cursor + plen;
    return res;
}

std::vector<uint8_t>
encode_binary_to_client(const uint8_t* payload, std::size_t payload_len)
{
    uint8_t     header[10];
    std::size_t header_len = 0;
    write_header_unmasked(header, header_len, Opcode::Binary, payload_len);

    std::vector<uint8_t> out;
    out.reserve(header_len + payload_len);
    out.insert(out.end(), header, header + header_len);
    if (payload != nullptr && payload_len > 0) {
        out.insert(out.end(), payload, payload + payload_len);
    }
    return out;
}

std::vector<uint8_t>
encode_close_to_client(uint16_t code, const std::string& reason)
{
    // Close payload is `[code:uint16_be][reason:utf8]`.
    // RFC §5.5.1: control frame payload ≤ 125 bytes (so reason ≤ 123).
    std::vector<uint8_t> payload;
    payload.reserve(2 + std::min<std::size_t>(reason.size(), 123));
    payload.push_back(static_cast<uint8_t>((code >> 8) & 0xFFu));
    payload.push_back(static_cast<uint8_t>(code & 0xFFu));
    const std::size_t reason_len = std::min<std::size_t>(reason.size(), 123);
    payload.insert(payload.end(),
                   reinterpret_cast<const uint8_t*>(reason.data()),
                   reinterpret_cast<const uint8_t*>(reason.data()) + reason_len);

    uint8_t     header[2];
    header[0] = 0x80u | static_cast<uint8_t>(Opcode::Close);   // FIN=1
    header[1] = static_cast<uint8_t>(payload.size());          // MASK=0

    std::vector<uint8_t> out;
    out.reserve(2 + payload.size());
    out.insert(out.end(), header, header + 2);
    out.insert(out.end(), payload.begin(), payload.end());
    return out;
}

static std::vector<uint8_t>
encode_control_to_client(Opcode op, const std::vector<uint8_t>& payload)
{
    const std::size_t plen = std::min<std::size_t>(payload.size(), 125);
    uint8_t     header[2];
    header[0] = 0x80u | static_cast<uint8_t>(op);   // FIN=1
    header[1] = static_cast<uint8_t>(plen);         // MASK=0

    std::vector<uint8_t> out;
    out.reserve(2 + plen);
    out.insert(out.end(), header, header + 2);
    out.insert(out.end(), payload.begin(), payload.begin() + plen);
    return out;
}

std::vector<uint8_t>
encode_ping_to_client(const std::vector<uint8_t>& payload)
{
    return encode_control_to_client(Opcode::Ping, payload);
}

std::vector<uint8_t>
encode_pong_to_client(const std::vector<uint8_t>& payload)
{
    return encode_control_to_client(Opcode::Pong, payload);
}

}  // namespace jihad::bridge::ws
