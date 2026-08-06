// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/protocols/ubx_parser.hpp — Minimal u-blox UBX binary protocol parser.
// @req SR-HAL-003
//
// This is a *minimal* UBX parser sufficient for the HAL layer to obtain
// position/velocity/satellite information.  Full UBX support (configuration
// messages, RTCM, etc.) lives in PX4 and is brought in via the px4 bridge.
//
// Frame layout:
//   [0..1]  = 0xB5 0x62        SYNC chars
//   [2]     = class
//   [3]     = id
//   [4..5]  = length (little-endian, payload bytes)
//   [6..6+L-1] = payload
//   [6+L]   = CK_A (Fletcher-8 over class..payload-end)
//   [7+L]   = CK_B
//
// Supported messages here:
//   NAV-PVT (class=0x01 id=0x07, len=92)  — position/velocity/time
//   NAV-DOP (class=0x01 id=0x04, len=18)  — DOP values
//   NAV-SAT (class=0x01 id=0x35, var-len) — satellite status

#pragma once

#include <array>
#include <cstdint>
#include <cstring>

namespace jihad::protocols::ubx {

constexpr uint8_t SYNC1 = 0xB5;
constexpr uint8_t SYNC2 = 0x62;

constexpr uint8_t CLASS_NAV = 0x01;
constexpr uint8_t ID_NAV_PVT = 0x07;
constexpr uint8_t ID_NAV_DOP = 0x04;
constexpr uint8_t ID_NAV_SAT = 0x35;

constexpr std::size_t MAX_PAYLOAD = 256;   // matches u-blox NAV-SAT for ≤ ~16 sats

struct Pvt {
    bool     valid {false};
    uint32_t itow_ms {0};
    uint16_t year {0};
    uint8_t  month {0};
    uint8_t  day {0};
    uint8_t  hour {0};
    uint8_t  minute {0};
    uint8_t  second {0};
    uint8_t  fix_type {0};   // 0=no fix, 2=2D, 3=3D, 4=GNSS+DR, 5=time-only
    uint8_t  num_sv {0};
    double   lon_deg {0.0};
    double   lat_deg {0.0};
    double   height_msl_m {0.0};
    double   height_ellipsoid_m {0.0};
    double   horiz_acc_m {0.0};
    double   vert_acc_m {0.0};
    double   vel_n_m_s {0.0};
    double   vel_e_m_s {0.0};
    double   vel_d_m_s {0.0};
    double   speed_acc_m_s {0.0};
    double   heading_deg {0.0};
    double   pdop {99.0};
};

struct Dop {
    bool   valid {false};
    double gdop {99.0};
    double pdop {99.0};
    double tdop {99.0};
    double vdop {99.0};
    double hdop {99.0};
};

inline void fletcher8(const uint8_t* data, std::size_t len,
                      uint8_t& ck_a, uint8_t& ck_b)
{
    ck_a = 0; ck_b = 0;
    for (std::size_t i = 0; i < len; ++i) {
        ck_a = static_cast<uint8_t>(ck_a + data[i]);
        ck_b = static_cast<uint8_t>(ck_b + ck_a);
    }
}

// Decode NAV-PVT payload (92 bytes). Returns Pvt with valid=true on success.
inline Pvt decode_pvt(const uint8_t* p, std::size_t len)
{
    Pvt v;
    if (len < 92) return v;
    auto u32 = [&](std::size_t off) {
        uint32_t x = 0; std::memcpy(&x, p + off, 4); return x;
    };
    auto i32 = [&](std::size_t off) {
        int32_t x = 0; std::memcpy(&x, p + off, 4); return x;
    };
    auto u16 = [&](std::size_t off) {
        uint16_t x = 0; std::memcpy(&x, p + off, 2); return x;
    };

    v.itow_ms          = u32(0);
    v.year             = u16(4);
    v.month            = p[6];
    v.day              = p[7];
    v.hour             = p[8];
    v.minute           = p[9];
    v.second           = p[10];
    v.fix_type         = p[20];
    v.num_sv           = p[23];
    v.lon_deg          = i32(24) * 1e-7;
    v.lat_deg          = i32(28) * 1e-7;
    v.height_ellipsoid_m = i32(32) * 1e-3;
    v.height_msl_m     = i32(36) * 1e-3;
    v.horiz_acc_m      = u32(40) * 1e-3;
    v.vert_acc_m       = u32(44) * 1e-3;
    v.vel_n_m_s        = i32(48) * 1e-3;
    v.vel_e_m_s        = i32(52) * 1e-3;
    v.vel_d_m_s        = i32(56) * 1e-3;
    /* offsets 60..63 = ground speed */
    v.heading_deg      = i32(64) * 1e-5;
    v.speed_acc_m_s    = u32(68) * 1e-3;
    /* offsets 72..75 = heading accuracy */
    v.pdop             = u16(76) * 0.01;
    v.valid = true;
    return v;
}

inline Dop decode_dop(const uint8_t* p, std::size_t len)
{
    Dop d;
    if (len < 18) return d;
    auto u16 = [&](std::size_t off) {
        uint16_t x = 0; std::memcpy(&x, p + off, 2); return x;
    };
    /* offsets 0..3 = iTOW */
    d.gdop = u16(4)  * 0.01;
    d.pdop = u16(6)  * 0.01;
    d.tdop = u16(8)  * 0.01;
    d.vdop = u16(10) * 0.01;
    d.hdop = u16(12) * 0.01;
    /* offsets 14..15 = ndop, 16..17 = edop */
    d.valid = true;
    return d;
}

// Streaming UBX parser.  Detects framing, validates checksum, and dispatches
// callbacks per supported message.
class FrameParser {
public:
    using PvtCallback = void (*)(const Pvt&, void*);
    using DopCallback = void (*)(const Dop&, void*);

    void set_pvt_callback(PvtCallback cb, void* ud) { pvt_cb_ = cb; pvt_ud_ = ud; }
    void set_dop_callback(DopCallback cb, void* ud) { dop_cb_ = cb; dop_ud_ = ud; }

    void feed(const uint8_t* data, std::size_t len)
    {
        for (std::size_t i = 0; i < len; ++i) feed_byte(data[i]);
    }

    void feed_byte(uint8_t b)
    {
        ++byte_count_;
        switch (state_) {
            case S_INIT:
                if (b == SYNC1) state_ = S_GOT_SYNC1;
                break;
            case S_GOT_SYNC1:
                state_ = (b == SYNC2) ? S_CLASS : S_INIT;
                break;
            case S_CLASS:
                msg_class_ = b;        cksum_buf_[0] = b; state_ = S_ID;
                break;
            case S_ID:
                msg_id_ = b;           cksum_buf_[1] = b; state_ = S_LEN_LO;
                break;
            case S_LEN_LO:
                payload_len_ = b;      cksum_buf_[2] = b; state_ = S_LEN_HI;
                break;
            case S_LEN_HI:
                payload_len_ |= (static_cast<uint16_t>(b) << 8);
                cksum_buf_[3] = b;
                if (payload_len_ > MAX_PAYLOAD) { state_ = S_INIT; ++drops_; break; }
                payload_idx_ = 0;
                state_ = (payload_len_ == 0) ? S_CK_A : S_PAYLOAD;
                break;
            case S_PAYLOAD:
                payload_[payload_idx_++] = b;
                if (payload_idx_ >= payload_len_) state_ = S_CK_A;
                break;
            case S_CK_A: ck_a_ = b; state_ = S_CK_B; break;
            case S_CK_B: {
                uint8_t a = 0, c = 0;
                a = static_cast<uint8_t>(cksum_buf_[0] + cksum_buf_[1] + cksum_buf_[2] + cksum_buf_[3]);
                c = a;
                for (uint16_t i = 0; i < payload_len_; ++i) {
                    a = static_cast<uint8_t>(a + payload_[i]);
                    c = static_cast<uint8_t>(c + a);
                }
                /* Re-do Fletcher correctly: it accumulates over class+id+len+payload. */
                {
                    uint8_t aa = 0, bb = 0;
                    aa = static_cast<uint8_t>(aa + cksum_buf_[0]); bb = static_cast<uint8_t>(bb + aa);
                    aa = static_cast<uint8_t>(aa + cksum_buf_[1]); bb = static_cast<uint8_t>(bb + aa);
                    aa = static_cast<uint8_t>(aa + cksum_buf_[2]); bb = static_cast<uint8_t>(bb + aa);
                    aa = static_cast<uint8_t>(aa + cksum_buf_[3]); bb = static_cast<uint8_t>(bb + aa);
                    for (uint16_t i = 0; i < payload_len_; ++i) {
                        aa = static_cast<uint8_t>(aa + payload_[i]);
                        bb = static_cast<uint8_t>(bb + aa);
                    }
                    if (aa == ck_a_ && bb == b) {
                        ++msg_count_;
                        dispatch_message();
                    } else {
                        ++crc_errors_;
                    }
                }
                state_ = S_INIT;
                break;
            }
        }
    }

    uint64_t messages_ok() const { return msg_count_; }
    uint64_t crc_errors()  const { return crc_errors_; }
    uint64_t bytes_seen()  const { return byte_count_; }
    uint64_t drops()       const { return drops_; }

private:
    enum State { S_INIT, S_GOT_SYNC1, S_CLASS, S_ID, S_LEN_LO, S_LEN_HI,
                 S_PAYLOAD, S_CK_A, S_CK_B };

    void dispatch_message()
    {
        if (msg_class_ == CLASS_NAV) {
            if (msg_id_ == ID_NAV_PVT) {
                Pvt v = decode_pvt(payload_, payload_len_);
                if (v.valid && pvt_cb_) pvt_cb_(v, pvt_ud_);
            } else if (msg_id_ == ID_NAV_DOP) {
                Dop d = decode_dop(payload_, payload_len_);
                if (d.valid && dop_cb_) dop_cb_(d, dop_ud_);
            }
        }
    }

    PvtCallback pvt_cb_ {nullptr}; void* pvt_ud_ {nullptr};
    DopCallback dop_cb_ {nullptr}; void* dop_ud_ {nullptr};

    State state_ {S_INIT};
    uint8_t msg_class_ {0}, msg_id_ {0};
    uint16_t payload_len_ {0};
    uint16_t payload_idx_ {0};
    uint8_t  cksum_buf_[4] {};
    uint8_t  payload_[MAX_PAYLOAD] {};
    uint8_t  ck_a_ {0};
    uint64_t byte_count_ {0};
    uint64_t msg_count_  {0};
    uint64_t crc_errors_ {0};
    uint64_t drops_      {0};
};

}  // namespace jihad::protocols::ubx
