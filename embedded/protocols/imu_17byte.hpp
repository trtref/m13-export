// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/protocols/imu_17byte.hpp — STM32 → host 17-byte UART IMU frame.
// @req SR-HAL-003
//
// Frame format (per H/oc_p/stm32f405rgt6/Core/Src/main.c):
//   [0] = 0xAA           (SYNC1)
//   [1] = 0x55           (SYNC2)
//   [2..15] = 7 × int16_t little-endian
//             (X/Y/Z gyro, X/Y/Z accel, prod_id-or-temp)
//   [16] = XOR of bytes [2..15]
//
// Total: 17 bytes @ 38400 baud → ~225 frames/s theoretical, 100 Hz nominal.

#pragma once

#include <array>
#include <cstdint>

#include "../hal/hal_types.hpp"

namespace jihad::protocols::imu17 {

constexpr std::size_t FRAME_SIZE = 17;
constexpr uint8_t     SYNC1      = 0xAA;
constexpr uint8_t     SYNC2      = 0x55;

// Scaling factors defined by the retained 17-byte source contract.
constexpr double GYRO_SCALE_DEG_S = 0.02;       // °/s per LSB
constexpr double ACCEL_SCALE_G    = 0.0008;     // g per LSB (= 0.8 mg)
constexpr double GRAVITY_M_S2     = 9.80665;
constexpr double DEG2RAD          = 0.017453292519943295;

struct ParsedSample {
    int16_t raw[7] {0, 0, 0, 0, 0, 0, 0};
    bool    valid {false};
};

// Build a 17-byte frame from 7 int16 readings.
// out[16] is filled with XOR of out[2..15].
inline void build_frame(const int16_t imu[7], uint8_t out[FRAME_SIZE])
{
    out[0] = SYNC1;
    out[1] = SYNC2;
    for (int i = 0; i < 7; ++i) {
        out[2 + 2 * i]     = static_cast<uint8_t>( imu[i] & 0xFF);
        out[2 + 2 * i + 1] = static_cast<uint8_t>((imu[i] >> 8) & 0xFF);
    }
    uint8_t x = 0;
    for (int i = 2; i < 16; ++i) x ^= out[i];
    out[16] = x;
}

// Parse a single 17-byte frame.  Returns ParsedSample with valid=true on
// success.  The caller must have already aligned the buffer to start at SYNC1.
inline ParsedSample parse_frame(const uint8_t in[FRAME_SIZE])
{
    ParsedSample s;
    if (in[0] != SYNC1 || in[1] != SYNC2) return s;

    uint8_t x = 0;
    for (int i = 2; i < 16; ++i) x ^= in[i];
    if (x != in[16]) return s;

    for (int i = 0; i < 7; ++i) {
        const uint16_t lo = in[2 + 2 * i];
        const uint16_t hi = in[2 + 2 * i + 1];
        s.raw[i] = static_cast<int16_t>(static_cast<uint16_t>(lo | (hi << 8)));
    }
    s.valid = true;
    return s;
}

// Convert raw (±32767 scaled) to engineering units.
// out_gyro_rad_s, out_accel_m_s2 are 3-element arrays.
inline void to_engineering(const int16_t raw[7],
                           double out_gyro_rad_s[3],
                           double out_accel_m_s2[3],
                           double* out_temp_or_prodid_raw)
{
    for (int i = 0; i < 3; ++i) {
        out_gyro_rad_s[i]  = raw[i]     * GYRO_SCALE_DEG_S * DEG2RAD;
        out_accel_m_s2[i]  = raw[i + 3] * ACCEL_SCALE_G * GRAVITY_M_S2;
    }
    if (out_temp_or_prodid_raw) *out_temp_or_prodid_raw = raw[6];
}

// Streaming parser — feeds bytes one at a time, calls callback on each
// complete frame.  Recovers automatically from sync loss.
class FrameParser {
public:
    using Callback = void (*)(const ParsedSample& s, void* user_data);

    FrameParser() = default;

    void set_callback(Callback cb, void* user_data)
    {
        cb_ = cb; user_data_ = user_data;
    }

    void feed(const uint8_t* data, std::size_t len)
    {
        for (std::size_t i = 0; i < len; ++i) feed_byte(data[i]);
    }

    void feed_byte(uint8_t b)
    {
        switch (state_) {
            case 0:
                if (b == SYNC1) state_ = 1;
                else            ++desync_count_;
                break;
            case 1:
                if (b == SYNC2) { idx_ = 2; buf_[0] = SYNC1; buf_[1] = SYNC2; state_ = 2; }
                else if (b == SYNC1) state_ = 1;   // hold
                else                 state_ = 0;
                break;
            case 2:
                buf_[idx_++] = b;
                if (idx_ == FRAME_SIZE) {
                    auto s = parse_frame(buf_);
                    if (s.valid) {
                        ++msg_count_;
                        if (cb_) cb_(s, user_data_);
                    } else {
                        ++crc_errors_;
                    }
                    state_ = 0;
                    idx_ = 0;
                }
                break;
        }
        ++byte_count_;
    }

    uint64_t bytes_seen()   const { return byte_count_; }
    uint64_t messages_ok()  const { return msg_count_; }
    uint64_t crc_errors()   const { return crc_errors_; }
    uint64_t desync_count() const { return desync_count_; }

private:
    Callback cb_ {nullptr};
    void*    user_data_ {nullptr};
    uint8_t  buf_[FRAME_SIZE] {};
    int      state_ {0};
    std::size_t idx_ {0};
    uint64_t byte_count_   {0};
    uint64_t msg_count_    {0};
    uint64_t crc_errors_   {0};
    uint64_t desync_count_ {0};
};

}  // namespace jihad::protocols::imu17
