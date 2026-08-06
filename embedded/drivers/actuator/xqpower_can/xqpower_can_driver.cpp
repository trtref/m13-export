// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/actuator/xqpower_can/xqpower_can_driver.cpp
// @req SR-DRV-016, SR-PROT-001
//
// JIHAD-adapted XQPOWER CANopen servo driver implementation.  See
// header for adaptation rationale + provenance.  The on-the-wire
// protocol bytes are vendor-mandated by the can-sd-v022 spec; the
// driver class is JIHAD-authored composition with i_can_bus + i_servo.

#include "xqpower_can_driver.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::drivers::xqpower_can {

using jihad::hal::CanFrame;
using jihad::hal::HalStatus;
using jihad::hal::ICanBus;
using jihad::hal::ServoCommand;
using jihad::hal::ServoFeedback;

namespace {

// Encode an int16 little-endian into bytes [hi_idx-1, hi_idx] of the
// 8-byte CAN data array.  The XQPOWER position bytes occupy data[4]
// (low) and data[5] (high) per can-sd-v022 §2.8.
inline void store_le16(std::array<uint8_t, 8>& buf, uint8_t low_idx,
                       int16_t value) noexcept
{
    const uint16_t u = static_cast<uint16_t>(value);
    buf[low_idx]     = static_cast<uint8_t>(u & 0xFF);
    buf[low_idx + 1] = static_cast<uint8_t>((u >> 8) & 0xFF);
}

inline float clamp_angle(float angle_deg, float limit_deg) noexcept
{
    if (angle_deg >  limit_deg) { return  limit_deg; }
    if (angle_deg < -limit_deg) { return -limit_deg; }
    return angle_deg;
}

constexpr double kDegPerRad = 57.29577951308232;
constexpr double kRadPerDeg = 0.017453292519943295;

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Static encoders — pure functions, used by both the live driver and
// the test harness to verify on-the-wire bytes.
// ─────────────────────────────────────────────────────────────────────

int16_t XqpowerCanDriver::encode_angle_raw(float angle_deg, float limit_deg) noexcept
{
    const float clamped = clamp_angle(angle_deg, limit_deg);
    const float scaled  = clamped * RAW_PER_DEG;
    // Round-half-away-from-zero to match PX4 driver's `(int16_t)(... * 18.0f)`
    // truncation when scaled is non-negative; for negatives we mirror.
    return static_cast<int16_t>(scaled);
}

float XqpowerCanDriver::decode_position_bytes(uint8_t low, uint8_t high) noexcept
{
    const auto u = static_cast<uint16_t>(
        (static_cast<uint32_t>(high) << 8U) | static_cast<uint32_t>(low));
    const int16_t  s = static_cast<int16_t>(u);
    return static_cast<float>(s) / RAW_PER_DEG;
}

void XqpowerCanDriver::build_position_frame(uint8_t node_id, float angle_deg,
                                            CanFrame* out) noexcept
{
    if (out == nullptr) return;
    out->id        = static_cast<uint32_t>(SDO_TX_ID_BASE + node_id);
    out->extended  = false;
    out->remote    = false;
    out->dlc       = 8;
    out->data.fill(0);
    out->data[0]   = SDO_CMD_WRITE;     // 4-byte expedited write
    out->data[1]   = 0x03;              // index low  = 0x6003
    out->data[2]   = 0x60;              // index high
    out->data[3]   = 0x00;              // sub
    const int16_t raw = encode_angle_raw(angle_deg, MAX_LIMIT_DEG);
    store_le16(out->data, /*low_idx=*/4, raw);
    // bytes 6..7 already zero
}

CanFrame XqpowerCanDriver::build_nmt_start(uint8_t node_id) noexcept
{
    CanFrame f{};
    f.id     = static_cast<uint32_t>(NMT_ID_BASE + node_id);
    f.dlc    = 2;
    f.data[0] = 0x01;       // Start reporting
    f.data[1] = 0x00;
    return f;
}

CanFrame XqpowerCanDriver::build_pdo_interval(uint8_t node_id,
                                              uint8_t interval_ms) noexcept
{
    CanFrame f{};
    f.id     = static_cast<uint32_t>(SDO_TX_ID_BASE + node_id);
    f.dlc    = 8;
    if (interval_ms < MIN_PDO_MS) interval_ms = MIN_PDO_MS;
    f.data[0] = SDO_CMD_WRITE_1B;       // expedited 1-byte write
    f.data[1] = 0x00;                   // index low  = 0x2200
    f.data[2] = 0x22;                   // index high
    f.data[3] = 0x00;                   // sub
    f.data[4] = interval_ms;
    return f;
}

CanFrame XqpowerCanDriver::build_save_to_flash(uint8_t node_id) noexcept
{
    CanFrame f{};
    f.id     = static_cast<uint32_t>(SDO_TX_ID_BASE + node_id);
    f.dlc    = 8;
    f.data[0] = SDO_CMD_WRITE;          // 4-byte write
    f.data[1] = 0x10;                   // index low  = 0x1010
    f.data[2] = 0x10;                   // index high
    f.data[3] = 0x01;                   // sub = 1
    f.data[4] = 0x73;  // 's'
    f.data[5] = 0x61;  // 'a'
    f.data[6] = 0x76;  // 'v'
    f.data[7] = 0x65;  // 'e'
    return f;
}

CanFrame XqpowerCanDriver::build_calibrate(uint8_t node_id) noexcept
{
    CanFrame f{};
    f.id     = static_cast<uint32_t>(SDO_TX_ID_BASE + node_id);
    f.dlc    = 8;
    f.data[0] = SDO_CMD_WRITE;
    f.data[1] = 0x09;                   // index low  = 0x3009
    f.data[2] = 0x30;                   // index high
    f.data[3] = 0x00;                   // sub
    f.data[4] = 0x01;                   // value = 1 (set midpoint)
    return f;
}

// ─────────────────────────────────────────────────────────────────────
// ctor + lifecycle
// ─────────────────────────────────────────────────────────────────────

XqpowerCanDriver::XqpowerCanDriver(const XqpowerCanConfig& cfg) noexcept
    : cfg_{cfg}
{
    if (cfg_.angle_limit_deg <= 0.0f || cfg_.angle_limit_deg > MAX_LIMIT_DEG) {
        cfg_.angle_limit_deg = DEFAULT_LIMIT_DEG;
    }
    if (cfg_.pdo_interval_ms < MIN_PDO_MS) {
        cfg_.pdo_interval_ms = MIN_PDO_MS;
    }
    // Initialise per-servo state (all offline until first PDO).
    for (auto& s : states_) {
        s = ServoState{};
    }
}

double XqpowerCanDriver::min_angle_rad() const
{
    return -static_cast<double>(cfg_.angle_limit_deg) * kRadPerDeg;
}

double XqpowerCanDriver::max_angle_rad() const
{
    return  static_cast<double>(cfg_.angle_limit_deg) * kRadPerDeg;
}

uint8_t XqpowerCanDriver::node_for_(unsigned idx) const noexcept
{
    if (idx >= MAX_SERVOS) return 0;
    return cfg_.node_ids[idx];
}

unsigned XqpowerCanDriver::index_for_(uint8_t node_id) const noexcept
{
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        if (cfg_.node_ids[i] == node_id) return i;
    }
    return MAX_SERVOS;
}

const ServoState& XqpowerCanDriver::state(unsigned idx) const noexcept
{
    static const ServoState empty{};
    if (idx >= MAX_SERVOS) return empty;
    return states_[idx];
}

// ─────────────────────────────────────────────────────────────────────
// Frame senders
// ─────────────────────────────────────────────────────────────────────

HalStatus XqpowerCanDriver::send_position(unsigned servo_idx, float angle_deg) noexcept
{
    if (cfg_.bus == nullptr || servo_idx >= MAX_SERVOS) {
        return HalStatus::INVALID_PARAM;
    }
    const float clamped = clamp_angle(angle_deg, cfg_.angle_limit_deg);
    if (clamped != angle_deg) {
        counters_.cmd_pos_clamped++;
    }
    CanFrame f{};
    build_position_frame(node_for_(servo_idx), clamped, &f);
    const HalStatus rc = cfg_.bus->send_frame(f);
    if (rc == HalStatus::OK) {
        counters_.cmd_pos_sent++;
    } else {
        counters_.tx_failures++;
    }
    return rc;
}

HalStatus XqpowerCanDriver::send_nmt_start(unsigned servo_idx) noexcept
{
    if (cfg_.bus == nullptr || servo_idx >= MAX_SERVOS) {
        return HalStatus::INVALID_PARAM;
    }
    const CanFrame f = build_nmt_start(node_for_(servo_idx));
    return cfg_.bus->send_frame(f);
}

HalStatus XqpowerCanDriver::send_pdo_interval(unsigned servo_idx,
                                              uint8_t interval_ms) noexcept
{
    if (cfg_.bus == nullptr || servo_idx >= MAX_SERVOS) {
        return HalStatus::INVALID_PARAM;
    }
    const CanFrame f = build_pdo_interval(node_for_(servo_idx), interval_ms);
    return cfg_.bus->send_frame(f);
}

// ─────────────────────────────────────────────────────────────────────
// Init sequence (4 steps, M130-fleet-validated).
//
// NOTE: timing is left to the caller (or a higher-layer scheduler).
// For host unit tests the warmup_gap_us / NMT settle / interval settle
// are skipped.  On real silicon the JIHAD RT scheduler (R2.6) inserts
// the prescribed delays between each block.
// ─────────────────────────────────────────────────────────────────────

HalStatus XqpowerCanDriver::run_init_sequence() noexcept
{
    if (cfg_.bus == nullptr) return HalStatus::NOT_INITIALIZED;
    counters_.init_attempts++;

    // Step 1: 5 warm-up frames to ghost node 0x25 (no servo affected).
    if (cfg_.run_warmup_sequence) {
        for (uint32_t i = 0; i < INIT_WARMUP_FRAMES; ++i) {
            CanFrame f{};
            f.id   = static_cast<uint32_t>(SDO_TX_ID_BASE + INIT_WARMUP_NODE);
            f.dlc  = 8;
            f.data = {SDO_CMD_WRITE, 0x03, 0x60, 0x00, 0xE8, 0x03, 0x00, 0x00};
            const HalStatus rc = cfg_.bus->send_frame(f);
            if (rc != HalStatus::OK && rc != HalStatus::BUSY) {
                counters_.tx_failures++;
                return rc;
            }
        }
    }

    // Step 2: NMT Start Node per servo.
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const HalStatus rc = send_nmt_start(i);
        if (rc != HalStatus::OK && rc != HalStatus::BUSY) {
            counters_.tx_failures++;
            return rc;
        }
    }

    // Step 3: Configure PDO interval (10 ms = 100 Hz default).
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const HalStatus rc = send_pdo_interval(i, cfg_.pdo_interval_ms);
        if (rc != HalStatus::OK && rc != HalStatus::BUSY) {
            counters_.tx_failures++;
            return rc;
        }
    }

    // Step 4: Position warm-up (+1° × 2 → 0°) — exits post-NMT dead-zone.
    for (int pass = 0; pass < 2; ++pass) {
        for (unsigned i = 0; i < MAX_SERVOS; ++i) {
            const HalStatus rc = send_position(i, 1.0f);
            if (rc != HalStatus::OK && rc != HalStatus::BUSY) {
                counters_.tx_failures++;
                return rc;
            }
        }
    }
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const HalStatus rc = send_position(i, 0.0f);
        if (rc != HalStatus::OK && rc != HalStatus::BUSY) {
            counters_.tx_failures++;
            return rc;
        }
    }

    counters_.init_completed++;
    return HalStatus::OK;
}

HalStatus XqpowerCanDriver::init()
{
    if (initialised_) return HalStatus::OK;
    if (cfg_.bus == nullptr) return HalStatus::NOT_INITIALIZED;

    // The bus is assumed already opened by the caller (i_can_bus::init() ran
    // at boot for the platform-specific FDCAN/SocketCAN backend).  We do
    // not call bus->init() here because the bus may be shared with L431
    // PUI + STM32 GPIO drivers (single CAN bus, multiple consumers).

    const HalStatus rc = run_init_sequence();
    if (rc != HalStatus::OK) return rc;

    initialised_ = true;
    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// Hot path: write() + read_feedback()
// ─────────────────────────────────────────────────────────────────────

HalStatus XqpowerCanDriver::write(const ServoCommand& cmd)
{
    if (!initialised_ || cfg_.bus == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    HalStatus worst = HalStatus::OK;
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const float angle_deg = static_cast<float>(cmd.angle_rad[i] * kDegPerRad);
        const HalStatus rc = send_position(i, angle_deg);
        if (rc != HalStatus::OK && worst == HalStatus::OK) {
            worst = rc;
        }
    }
    return worst;
}

ServoFeedback XqpowerCanDriver::read_feedback()
{
    if (!initialised_ || cfg_.bus == nullptr) {
        ServoFeedback fb{};
        fb.status = HalStatus::NOT_INITIALIZED;
        return fb;
    }

    // Drain whatever PDO/SDO frames have accumulated since the last call.
    drain_rx();

    // Project per-servo state into ServoFeedback.
    last_feedback_ = ServoFeedback{};
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const auto& s = states_[i];
        last_feedback_.angle_rad[i]    = static_cast<double>(s.position_deg) * kRadPerDeg;
        last_feedback_.reachable[i]    = s.online;
        // current_a / temperature_c stay at 0 — XQPOWER PDO does not
        // include them; they would arrive via SDO 0x5600 reads which
        // are not yet wired (R2.4.1-ext).
        if (s.last_rx_us > last_feedback_.timestamp_us) {
            last_feedback_.timestamp_us = s.last_rx_us;
        }
    }
    last_feedback_.status = HalStatus::OK;
    return last_feedback_;
}

unsigned XqpowerCanDriver::drain_rx() noexcept
{
    if (cfg_.bus == nullptr) return 0;
    unsigned consumed = 0;
    // Bound the loop to avoid starving higher-priority tasks.  100
    // frames @ 100 Hz/servo × 4 servos = ≈ 25 ms of buffered traffic.
    constexpr unsigned MAX_FRAMES_PER_DRAIN = 64;
    for (unsigned k = 0; k < MAX_FRAMES_PER_DRAIN; ++k) {
        CanFrame f{};
        const HalStatus rc = cfg_.bus->recv_frame(&f);
        if (rc != HalStatus::OK) break;  // TIMEOUT / BUSY / nothing pending
        ++consumed;

        // Decode the ID to figure out which kind of frame this is.
        if (f.id >= PDO_RX_ID_BASE && f.id < PDO_RX_ID_BASE + 0x80) {
            const uint8_t node_id = static_cast<uint8_t>(f.id - PDO_RX_ID_BASE);
            process_pdo_(node_id, f);
        } else if (f.id >= SDO_RX_ID_BASE && f.id < SDO_RX_ID_BASE + 0x80) {
            const uint8_t node_id = static_cast<uint8_t>(f.id - SDO_RX_ID_BASE);
            process_sdo_reply_(node_id, f);
        } else if (f.id >= LV_ALARM_ID_BASE && f.id < LV_ALARM_ID_BASE + 0x80) {
            const uint8_t node_id = static_cast<uint8_t>(f.id - LV_ALARM_ID_BASE);
            process_lv_alarm_(node_id);
        }
        // Ignore frames that don't belong to XQPOWER (other consumers
        // on the shared CAN bus, e.g., L431 PUI 0x010 / 0x100 / 0x405).
    }
    return consumed;
}

void XqpowerCanDriver::process_pdo_(uint8_t node_id, const CanFrame& f) noexcept
{
    const unsigned idx = index_for_(node_id);
    if (idx >= MAX_SERVOS) return;
    if (f.dlc < 2) return;
    states_[idx].position_deg = decode_position_bytes(f.data[0], f.data[1]);
    states_[idx].online = true;
    states_[idx].pdo_count++;
    states_[idx].last_rx_us = f.timestamp_us;
    counters_.pdo_total++;
}

void XqpowerCanDriver::process_sdo_reply_(uint8_t node_id, const CanFrame& f) noexcept
{
    const unsigned idx = index_for_(node_id);
    if (idx >= MAX_SERVOS) return;
    states_[idx].sdo_reply_count++;
    states_[idx].last_rx_us = f.timestamp_us;
    counters_.sdo_reply_total++;

    // SDO 0x6002 (read position) reply: 0x4B 0x02 0x60 0x00 Low High 0 0.
    if (f.dlc >= 6 &&
        f.data[0] == 0x4B && f.data[1] == 0x02 &&
        f.data[2] == 0x60 && f.data[3] == 0x00) {
        states_[idx].position_deg = decode_position_bytes(f.data[4], f.data[5]);
        states_[idx].online = true;
    }
}

void XqpowerCanDriver::process_lv_alarm_(uint8_t node_id) noexcept
{
    counters_.lv_alarm_total++;
    const unsigned idx = index_for_(node_id);
    if (idx < MAX_SERVOS) {
        // Mark online (the servo is still alive, just under-volted) but
        // higher layers should react via the lv_alarm_total counter.
        states_[idx].online = true;
    }
}

}  // namespace jihad::drivers::xqpower_can
