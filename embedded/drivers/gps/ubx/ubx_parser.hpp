// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/gps/ubx/ubx_parser.hpp
// @req SR-DRV-003, SR-HAL-001
//
// ─────────────────────────────────────────────────────────────────────
// J-R2.3.4 — UBX parser (state machine + Fletcher-16 checksum).
//
// Stateless-feed API: `feed(byte)` drives a single byte through the
// state machine; when a frame completes with a matching checksum,
// `feed()` returns `FrameReady` and the caller can read the frame
// out via `class_id()`, `msg_id()`, `payload()`, `payload_len()`.
//
// The parser is allocation-free and exception-free. Buffer size is
// fixed at `kMaxPayloadBytes` (128) — any incoming payload larger
// than this is rejected via `FrameTooLarge` and the parser resyncs
// on the next sync-1 byte.
//
// Adaptation from PX4 (ubx.cpp `parseChar()`):
//   * PX4 mixes message dispatch into the parser; JIHAD keeps the
//     parser stateless (it doesn't know what NAV-PVT is) and emits
//     a generic "frame ready" event with class/ID/payload pointers.
//   * PX4 uses a global `_rx_msg` discriminator; JIHAD packs the
//     class+ID into one `uint16_t` so the driver layer can switch
//     cleanly.
//   * Fletcher-16 verbatim against PX4's implementation (poly = sum
//     of bytes, ck_a += b, ck_b += ck_a).
// ─────────────────────────────────────────────────────────────────────

#pragma once

#include "ubx_messages.hpp"

#include <cstddef>
#include <cstdint>

namespace jihad::drivers::ubx {

// ─── Parser feedback ────────────────────────────────────────────────
enum class FeedResult : uint8_t {
    Continuing      = 0,   // mid-frame; keep feeding
    FrameReady      = 1,   // a frame just completed with valid checksum
    ChecksumFail    = 2,   // frame structure OK but ck_a/ck_b mismatched
    FrameTooLarge   = 3,   // length > kMaxPayloadBytes; resync
    SyncSearch      = 4,   // byte was not part of any frame (waiting for sync)
};

// ─── Parser state (introspectable for tests) ────────────────────────
enum class State : uint8_t {
    Sync1   = 0,
    Sync2   = 1,
    Class   = 2,
    MsgId   = 3,
    Length1 = 4,
    Length2 = 5,
    Payload = 6,
    CkA     = 7,
    CkB     = 8,
};

// ─── Operational counters ──────────────────────────────────────────
struct ParserCounters {
    uint32_t frames_ok          {0};
    uint32_t checksum_failures  {0};
    uint32_t frame_too_large    {0};
    uint32_t resyncs            {0};   // byte 0xB5 expected but absent → state reset
    uint32_t bytes_consumed     {0};
};

// ─────────────────────────────────────────────────────────────────────
// UbxParser — byte-at-a-time decoder. Caller pumps bytes from the
// serial port via `feed()` and reacts to the `FeedResult`.
// ─────────────────────────────────────────────────────────────────────
class UbxParser {
public:
    UbxParser() noexcept = default;

    // Feed one byte. Returns the post-feed state result.
    FeedResult feed(uint8_t b) noexcept;

    // Reset the state machine back to Sync1. Call after a non-recoverable
    // error or when re-arming the parser for a new session.
    void reset() noexcept;

    // Frame accessors — valid only immediately after `feed()` returned
    // FrameReady (until the next `feed()` call).
    uint8_t  class_id()    const noexcept { return class_id_; }
    uint8_t  msg_id()      const noexcept { return msg_id_; }
    uint16_t length()      const noexcept { return length_; }
    const uint8_t* payload() const noexcept { return payload_; }

    // Compose class+ID into one uint16_t for switch dispatch (low byte
    // = class, high byte = msg ID — same layout as PX4 `_rx_msg`).
    uint16_t class_and_id() const noexcept {
        return static_cast<uint16_t>(class_id_) |
               (static_cast<uint16_t>(msg_id_) << 8);
    }

    // Introspection helpers — public for tests.
    State              state()    const noexcept { return state_; }
    const ParserCounters& counters() const noexcept { return counters_; }

    // Pure Fletcher-16 over a buffer (independent of any frame state).
    // Public so tests / signing tools can replicate the math.
    struct Checksum { uint8_t ck_a; uint8_t ck_b; };
    static Checksum fletcher16(const uint8_t* data, std::size_t len) noexcept;

private:
    State    state_       {State::Sync1};
    uint8_t  class_id_    {0};
    uint8_t  msg_id_      {0};
    uint16_t length_      {0};
    uint16_t payload_idx_ {0};
    uint8_t  payload_[kMaxPayloadBytes] {};
    uint8_t  ck_a_        {0};
    uint8_t  ck_b_        {0};
    uint8_t  rx_ck_a_     {0};
    ParserCounters counters_ {};

    void mix_(uint8_t b) noexcept {
        ck_a_ = static_cast<uint8_t>(ck_a_ + b);
        ck_b_ = static_cast<uint8_t>(ck_b_ + ck_a_);
    }
};

// ─── Frame encoder helper (caller-side) ─────────────────────────────
//
// Build a UBX frame in `out` with the supplied class + ID + payload.
// Returns the total bytes written (8 + payload_len) or 0 on overflow.
// Used by the driver to encode UBX-CFG-VALSET configuration frames.
std::size_t encode_frame(uint8_t  class_id,
                         uint8_t  msg_id,
                         const uint8_t* payload,
                         uint16_t payload_len,
                         uint8_t* out,
                         std::size_t out_cap) noexcept;

}  // namespace jihad::drivers::ubx
