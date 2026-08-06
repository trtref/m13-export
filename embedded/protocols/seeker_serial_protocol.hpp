// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/protocols/seeker_serial_protocol.hpp — gimballed IR-seeker
// serial wire protocol (RX status + TX gimbal command).
// @req SR-HAL-001
//
// Reference: a flight-proven gimballed IR-seeker serial link (OC753RS
// family `SEEKER.cpp`). This is a clean re-implementation of the wire
// FORMAT only — no source code copied. The byte layout + CRC are
// transcribed as protocol facts and remain a HIL-verification target
// against the actual seeker datasheet (see MOCK_DEBT
// `seeker-serial-byte-layout-hil`).
//
// ──────────────────────────────────────────────────────────────────────
// Wire format
// ──────────────────────────────────────────────────────────────────────
//
// RX (seeker → flight computer), 35 bytes:
//   [0]      sync1 = 0xAA
//   [1]      sync2 = 0xCC
//   [2..3]   yaw         (int16 LE, centi-degrees)
//   [4..5]   pitch       (int16 LE, centi-degrees)
//   [6..7]   yaw_rate    (int16 LE, raw)
//   [8..9]   pitch_rate  (int16 LE, raw)
//   [10..11] x_pos       (int16 LE, image-plane)
//   [12..13] y_pos       (int16 LE, image-plane)
//   [14]     yaw_gyro_temp
//   [15]     pitch_gyro_temp
//   [16]     gpu_temp
//   [17]     press
//   [18]     state    : bit0=in_work, bits1..3=result, bits4..7=seeker_state
//   [19]     errors
//   [20]     ipu      : bits0..2=ipu_status, bits3..5=find, bit6=lock
//   [21]     target_w
//   [22]     target_h
//   [23]     fire
//   [24..32] reserved (9 bytes)
//   [33..34] crc16     (LE; computed over bytes [0..32], the 33-byte payload)
//
// TX (flight computer → seeker), 20 bytes:
//   [0]      header1 = 0x55
//   [1]      header2 = 0xAA
//   [2]      stab        (0 = off, 1 = on)
//   [3]      mode        (SeekerProtoMode)
//   [4..5]   yaw_val     (int16 LE, centi-degrees commanded)
//   [6..7]   pitch_val   (int16 LE, centi-degrees commanded)
//   [8]      ctrl        : bits0..2=control, bit4=fire, bit5=link
//   [9..10]  time        (uint16 BE, centi-seconds)
//   [11]     target      : bits0..5=type, bits6..7=size
//   [12..14] slant_range (uint24 LE, metres)
//   [15]     mis_type
//   [16..17] reserved
//   [18..19] crc16       (LE; computed over bytes [0..17])
//
// CRC: CRC-16/CCITT (poly 0x1021, init 0x0000, MSB-first, no reflection,
// no final XOR) — a.k.a. CRC-16/XMODEM.

#pragma once

#include <cstddef>
#include <cstdint>

namespace jihad::protocols::seeker_serial {

// ── Framing constants ──────────────────────────────────────────────────
constexpr std::uint8_t RX_SYNC1    = 0xAAu;
constexpr std::uint8_t RX_SYNC2    = 0xCCu;
constexpr std::uint8_t TX_HEADER1  = 0x55u;
constexpr std::uint8_t TX_HEADER2  = 0xAAu;

constexpr std::size_t RX_PAYLOAD_SIZE = 33;                       // incl. sync bytes
constexpr std::size_t CRC_SIZE        = 2;
constexpr std::size_t RX_FRAME_SIZE   = RX_PAYLOAD_SIZE + CRC_SIZE;  // 35
constexpr std::size_t TX_FRAME_SIZE   = 20;
constexpr std::size_t TX_CRC_OFFSET   = TX_FRAME_SIZE - CRC_SIZE;    // 18

static_assert(RX_FRAME_SIZE == 35, "seeker RX frame must be 35 bytes");
static_assert(TX_FRAME_SIZE == 20, "seeker TX frame must be 20 bytes");

// ── RX byte offsets (within the 35-byte frame) ─────────────────────────
namespace rx {
constexpr std::size_t YAW        = 2;
constexpr std::size_t PITCH      = 4;
constexpr std::size_t YAW_RATE   = 6;
constexpr std::size_t PITCH_RATE = 8;
constexpr std::size_t X_POS      = 10;
constexpr std::size_t Y_POS      = 12;
constexpr std::size_t STATE      = 18;
constexpr std::size_t ERRORS     = 19;
constexpr std::size_t IPU        = 20;
constexpr std::size_t TARGET_W   = 21;
constexpr std::size_t TARGET_H   = 22;
constexpr std::size_t FIRE       = 23;
}  // namespace rx

// ── TX byte offsets ────────────────────────────────────────────────────
namespace tx {
constexpr std::size_t STAB        = 2;
constexpr std::size_t MODE        = 3;
constexpr std::size_t YAW_VAL     = 4;
constexpr std::size_t PITCH_VAL   = 6;
constexpr std::size_t CTRL        = 8;
constexpr std::size_t TIME        = 9;
constexpr std::size_t TARGET      = 11;
constexpr std::size_t SLANT_RANGE = 12;
constexpr std::size_t MIS_TYPE    = 15;
}  // namespace tx

// ── Protocol enums ─────────────────────────────────────────────────────
// Gimbal command mode (TX byte [3]).
enum class SeekerProtoMode : std::uint8_t {
    None     = 0,
    Position = 1,
    Rate     = 2,
    SelfTest = 3,
    SetZero  = 4,
};

// Search/track control field (TX byte [8] bits0..2).
enum class SeekerControl : std::uint8_t {
    None   = 0,
    Idle   = 1,
    Search = 2,
    Track  = 3,
};

// ── CRC-16/CCITT (poly 0x1021, init 0). Portable shift-and-xor (Rule #21
// — no __builtin_*). ───────────────────────────────────────────────────
inline std::uint16_t crc16_ccitt(const std::uint8_t* data, std::size_t n) noexcept {
    std::uint16_t crc = 0;
    for (std::size_t i = 0; i < n; ++i) {
        crc = static_cast<std::uint16_t>(crc ^ (static_cast<std::uint16_t>(data[i]) << 8));
        for (int bit = 0; bit < 8; ++bit) {
            if ((crc & 0x8000u) != 0u) {
                crc = static_cast<std::uint16_t>((crc << 1) ^ 0x1021u);
            } else {
                crc = static_cast<std::uint16_t>(crc << 1);
            }
        }
    }
    return crc;
}

// ── Little-endian field helpers (endianness explicit — Rule #21) ───────
inline std::int16_t read_le_i16(const std::uint8_t* p) noexcept {
    return static_cast<std::int16_t>(static_cast<std::uint16_t>(p[0]) |
                                     (static_cast<std::uint16_t>(p[1]) << 8));
}
inline void write_le_i16(std::uint8_t* p, std::int16_t v) noexcept {
    const auto u = static_cast<std::uint16_t>(v);
    p[0] = static_cast<std::uint8_t>(u & 0xFFu);
    p[1] = static_cast<std::uint8_t>((u >> 8) & 0xFFu);
}

// ── Decoded seeker status (from RX frame) ──────────────────────────────
struct SeekerStatus {
    std::int16_t yaw_centideg {0};      // ÷100 → degrees (azimuth LOS)
    std::int16_t pitch_centideg {0};    // ÷100 → degrees (elevation LOS)
    std::int16_t yaw_rate_raw {0};
    std::int16_t pitch_rate_raw {0};
    std::int16_t x_pos {0};             // image-plane target column
    std::int16_t y_pos {0};             // image-plane target row
    std::uint8_t state {0};
    std::uint8_t errors {0};
    std::uint8_t ipu {0};
    std::uint8_t target_w {0};
    std::uint8_t target_h {0};
    std::uint8_t fire {0};

    // Decoded bit-fields (state + ipu).
    bool         in_work {false};       // state bit0
    std::uint8_t result {0};            // state bits1..3
    std::uint8_t seeker_state {0};      // state bits4..7
    std::uint8_t ipu_status {0};        // ipu bits0..2
    std::uint8_t find {0};              // ipu bits3..5
    bool         lock {false};          // ipu bit6

    bool valid {false};
};

// Decode + validate a 35-byte RX frame. Returns false (and leaves *out
// with valid=false) on bad sync or CRC mismatch (Rule #13 fail-loud).
inline bool decode_rx(const std::uint8_t in[RX_FRAME_SIZE], SeekerStatus* out) noexcept {
    if (out == nullptr) {
        return false;
    }
    out->valid = false;
    if (in[0] != RX_SYNC1 || in[1] != RX_SYNC2) {
        return false;
    }
    const std::uint16_t crc = crc16_ccitt(in, RX_PAYLOAD_SIZE);
    const std::uint8_t crc_lo = in[RX_PAYLOAD_SIZE];
    const std::uint8_t crc_hi = in[RX_PAYLOAD_SIZE + 1];
    if ((crc & 0xFFu) != crc_lo || ((crc >> 8) & 0xFFu) != crc_hi) {
        return false;
    }

    out->yaw_centideg   = read_le_i16(&in[rx::YAW]);
    out->pitch_centideg = read_le_i16(&in[rx::PITCH]);
    out->yaw_rate_raw   = read_le_i16(&in[rx::YAW_RATE]);
    out->pitch_rate_raw = read_le_i16(&in[rx::PITCH_RATE]);
    out->x_pos          = read_le_i16(&in[rx::X_POS]);
    out->y_pos          = read_le_i16(&in[rx::Y_POS]);
    out->state   = in[rx::STATE];
    out->errors  = in[rx::ERRORS];
    out->ipu     = in[rx::IPU];
    out->target_w = in[rx::TARGET_W];
    out->target_h = in[rx::TARGET_H];
    out->fire    = in[rx::FIRE];

    out->in_work      = (out->state & 0x01u) != 0u;
    out->result       = static_cast<std::uint8_t>((out->state >> 1) & 0x07u);
    out->seeker_state = static_cast<std::uint8_t>((out->state >> 4) & 0x0Fu);
    out->ipu_status   = static_cast<std::uint8_t>(out->ipu & 0x07u);
    out->find         = static_cast<std::uint8_t>((out->ipu >> 3) & 0x07u);
    out->lock         = ((out->ipu >> 6) & 0x01u) != 0u;

    out->valid = true;
    return true;
}

// ── Gimbal command (to encode into a TX frame) ─────────────────────────
struct GimbalCommandFrame {
    std::uint8_t    stab {1};                              // 1 = stabilised
    SeekerProtoMode mode {SeekerProtoMode::Position};
    std::int16_t    yaw_centideg {0};
    std::int16_t    pitch_centideg {0};
    SeekerControl   control {SeekerControl::Idle};
    bool            fire {false};
    bool            link {true};
    std::uint16_t   time_centisec {0};
    std::uint8_t    target_type {0};                       // 6-bit
    std::uint8_t    target_size {0};                       // 2-bit
    std::uint32_t   slant_range_m {0};                     // 24-bit
    std::uint8_t    mis_type {0};
};

// Encode a command into a 20-byte TX frame (CRC appended).
inline void encode_tx(const GimbalCommandFrame& f, std::uint8_t out[TX_FRAME_SIZE]) noexcept {
    for (std::size_t i = 0; i < TX_FRAME_SIZE; ++i) {
        out[i] = 0;
    }
    out[0] = TX_HEADER1;
    out[1] = TX_HEADER2;
    out[tx::STAB] = f.stab;
    out[tx::MODE] = static_cast<std::uint8_t>(f.mode);
    write_le_i16(&out[tx::YAW_VAL], f.yaw_centideg);
    write_le_i16(&out[tx::PITCH_VAL], f.pitch_centideg);
    out[tx::CTRL] = static_cast<std::uint8_t>(
        (static_cast<std::uint8_t>(f.control) & 0x07u) |
        ((f.fire ? 1u : 0u) << 4) |
        ((f.link ? 1u : 0u) << 5));
    // time: big-endian (hi then lo) per the wire format.
    out[tx::TIME]     = static_cast<std::uint8_t>((f.time_centisec >> 8) & 0xFFu);
    out[tx::TIME + 1] = static_cast<std::uint8_t>(f.time_centisec & 0xFFu);
    out[tx::TARGET] = static_cast<std::uint8_t>(
        (f.target_type & 0x3Fu) | ((f.target_size << 6) & 0xC0u));
    // slant range: little-endian 24-bit.
    out[tx::SLANT_RANGE]     = static_cast<std::uint8_t>(f.slant_range_m & 0xFFu);
    out[tx::SLANT_RANGE + 1] = static_cast<std::uint8_t>((f.slant_range_m >> 8) & 0xFFu);
    out[tx::SLANT_RANGE + 2] = static_cast<std::uint8_t>((f.slant_range_m >> 16) & 0xFFu);
    out[tx::MIS_TYPE] = f.mis_type;

    const std::uint16_t crc = crc16_ccitt(out, TX_CRC_OFFSET);
    out[TX_CRC_OFFSET]     = static_cast<std::uint8_t>(crc & 0xFFu);
    out[TX_CRC_OFFSET + 1] = static_cast<std::uint8_t>((crc >> 8) & 0xFFu);
}

// ── Streaming RX parser (byte-at-a-time, same shape as rudder) ─────────
class FrameParser {
public:
    using Callback = void (*)(const SeekerStatus&, void* user_data);

    void set_callback(Callback cb, void* user_data) noexcept {
        cb_ = cb;
        user_data_ = user_data;
    }

    void feed(const std::uint8_t* data, std::size_t len) noexcept {
        for (std::size_t i = 0; i < len; ++i) {
            feed_byte(data[i]);
        }
    }

    void feed_byte(std::uint8_t b) noexcept {
        ++byte_count_;
        switch (state_) {
            case S_SYNC1:
                if (b == RX_SYNC1) {
                    buf_[0] = b;
                    state_ = S_SYNC2;
                }
                break;
            case S_SYNC2:
                if (b == RX_SYNC2) {
                    buf_[1] = b;
                    idx_ = 2;
                    state_ = S_DATA;
                } else {
                    // Resync: a stray byte; treat it as a possible new sync1.
                    state_ = (b == RX_SYNC1) ? S_SYNC2 : S_SYNC1;
                    if (b == RX_SYNC1) buf_[0] = b;
                }
                break;
            case S_DATA:
                buf_[idx_++] = b;
                if (idx_ == RX_FRAME_SIZE) {
                    SeekerStatus s;
                    if (decode_rx(buf_, &s)) {
                        ++msg_count_;
                        if (cb_ != nullptr) cb_(s, user_data_);
                    } else {
                        ++crc_errors_;
                    }
                    state_ = S_SYNC1;
                    idx_ = 0;
                }
                break;
        }
    }

    std::uint64_t messages_ok() const noexcept { return msg_count_; }
    std::uint64_t crc_errors()  const noexcept { return crc_errors_; }
    std::uint64_t bytes_seen()  const noexcept { return byte_count_; }

private:
    enum State { S_SYNC1, S_SYNC2, S_DATA };
    Callback      cb_ {nullptr};
    void*         user_data_ {nullptr};
    std::uint8_t  buf_[RX_FRAME_SIZE] {};
    std::size_t   idx_ {0};
    State         state_ {S_SYNC1};
    std::uint64_t msg_count_ {0};
    std::uint64_t crc_errors_ {0};
    std::uint64_t byte_count_ {0};
};

}  // namespace jihad::protocols::seeker_serial
