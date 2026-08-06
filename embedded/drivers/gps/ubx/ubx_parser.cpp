// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/gps/ubx/ubx_parser.cpp
// @req SR-DRV-003
//
// Adapted from PX4-Autopilot src/drivers/gps/devices/src/ubx.cpp
// (BSD-3 © 2012-2024 PX4 Development Team).  Parser logic only —
// the message-dispatch layer lives in `ubx_driver.cpp`.

#include "ubx_parser.hpp"

namespace jihad::drivers::ubx {

UbxParser::Checksum UbxParser::fletcher16(const uint8_t* data, std::size_t len) noexcept {
    uint8_t ck_a = 0, ck_b = 0;
    for (std::size_t i = 0; i < len; ++i) {
        ck_a = static_cast<uint8_t>(ck_a + data[i]);
        ck_b = static_cast<uint8_t>(ck_b + ck_a);
    }
    return { ck_a, ck_b };
}

void UbxParser::reset() noexcept {
    state_       = State::Sync1;
    class_id_    = 0;
    msg_id_      = 0;
    length_      = 0;
    payload_idx_ = 0;
    ck_a_        = 0;
    ck_b_        = 0;
    rx_ck_a_     = 0;
}

FeedResult UbxParser::feed(uint8_t b) noexcept {
    ++counters_.bytes_consumed;

    switch (state_) {
        case State::Sync1:
            if (b == kSync1) {
                state_ = State::Sync2;
            }
            // Bytes outside a frame are not errors — they're noise on
            // the wire (boot banner, partial NMEA, etc.). We only
            // report SyncSearch so the caller can ignore.
            return State::Sync1 == state_ ? FeedResult::SyncSearch
                                           : FeedResult::Continuing;

        case State::Sync2:
            if (b == kSync2) {
                state_   = State::Class;
                ck_a_    = 0;
                ck_b_    = 0;
            } else {
                // Failed sync — drop back to looking for SYNC1. If `b`
                // itself is SYNC1, restart on the very next byte.
                state_ = (b == kSync1) ? State::Sync2 : State::Sync1;
                ++counters_.resyncs;
                return FeedResult::SyncSearch;
            }
            return FeedResult::Continuing;

        case State::Class:
            class_id_ = b;
            mix_(b);
            state_ = State::MsgId;
            return FeedResult::Continuing;

        case State::MsgId:
            msg_id_ = b;
            mix_(b);
            state_ = State::Length1;
            return FeedResult::Continuing;

        case State::Length1:
            length_ = b;
            mix_(b);
            state_ = State::Length2;
            return FeedResult::Continuing;

        case State::Length2:
            length_ = static_cast<uint16_t>(length_ | (static_cast<uint16_t>(b) << 8));
            mix_(b);
            if (length_ > kMaxPayloadBytes) {
                ++counters_.frame_too_large;
                reset();
                return FeedResult::FrameTooLarge;
            }
            payload_idx_ = 0;
            // Zero-length payloads (some ACK messages) are legal —
            // jump straight to checksum.
            state_ = (length_ == 0) ? State::CkA : State::Payload;
            return FeedResult::Continuing;

        case State::Payload:
            payload_[payload_idx_++] = b;
            mix_(b);
            if (payload_idx_ >= length_) {
                state_ = State::CkA;
            }
            return FeedResult::Continuing;

        case State::CkA:
            rx_ck_a_ = b;
            state_   = State::CkB;
            return FeedResult::Continuing;

        case State::CkB: {
            const bool ok = (rx_ck_a_ == ck_a_) && (b == ck_b_);
            state_ = State::Sync1;   // reset for next frame regardless
            if (ok) {
                ++counters_.frames_ok;
                return FeedResult::FrameReady;
            }
            ++counters_.checksum_failures;
            return FeedResult::ChecksumFail;
        }
    }
    return FeedResult::SyncSearch;
}

// ─── Frame encoder ──────────────────────────────────────────────────
std::size_t encode_frame(uint8_t  class_id,
                         uint8_t  msg_id,
                         const uint8_t* payload,
                         uint16_t payload_len,
                         uint8_t* out,
                         std::size_t out_cap) noexcept {
    const std::size_t needed = 8 + payload_len;
    if (out == nullptr || out_cap < needed) {
        return 0;
    }
    out[0] = kSync1;
    out[1] = kSync2;
    out[2] = class_id;
    out[3] = msg_id;
    out[4] = static_cast<uint8_t>(payload_len & 0xFF);
    out[5] = static_cast<uint8_t>((payload_len >> 8) & 0xFF);
    for (uint16_t i = 0; i < payload_len; ++i) {
        out[6 + i] = payload[i];
    }
    // Fletcher-16 over class + ID + length + payload (NOT sync chars).
    const auto cs = UbxParser::fletcher16(out + 2, 4 + payload_len);
    out[6 + payload_len]     = cs.ck_a;
    out[6 + payload_len + 1] = cs.ck_b;
    return needed;
}

}  // namespace jihad::drivers::ubx
