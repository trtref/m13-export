// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/actuator/pwm_dshot/pwm_dshot_driver.cpp
// @req SR-DRV-021, SR-DRV-022, SR-DRV-023
//
// JIHAD-adapted PWM / DShot servo driver implementation.  See header
// for adaptation rationale + provenance.  The DShot CRC + 11-bit
// packing follow the AM32 / Betaflight reference layout; the rest is
// JIHAD-authored composition against `IPwmOut`.

#include "pwm_dshot_driver.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::drivers::pwm_dshot {

using jihad::hal::HalStatus;
using jihad::hal::IPwmOut;
using jihad::hal::PwmProtocol;
using jihad::hal::ServoCommand;
using jihad::hal::ServoFeedback;

namespace {

constexpr double kDegPerRad = 57.29577951308232;
constexpr double kRadPerDeg = 0.017453292519943295;

inline float clamp_angle(float angle_deg, float limit_deg) noexcept
{
    if (angle_deg >  limit_deg) { return  limit_deg; }
    if (angle_deg < -limit_deg) { return -limit_deg; }
    return angle_deg;
}

inline bool is_dshot(PwmProtocol p) noexcept
{
    return p == PwmProtocol::DSHOT150  || p == PwmProtocol::DSHOT300 ||
           p == PwmProtocol::DSHOT600  || p == PwmProtocol::DSHOT1200;
}

inline bool is_pwm(PwmProtocol p) noexcept
{
    return p == PwmProtocol::PWM_50HZ || p == PwmProtocol::PWM_400HZ;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Pure encoders — tested in isolation (no driver state required).
// ─────────────────────────────────────────────────────────────────────

uint16_t PwmDshotDriver::encode_pulse_us(float angle_deg,
                                         float limit_deg,
                                         uint16_t pulse_min_us,
                                         uint16_t pulse_max_us,
                                         uint16_t pulse_neutral_us) noexcept
{
    // Defensive guards against pathological config.
    if (limit_deg <= 0.0f) {
        return pulse_neutral_us;
    }
    if (pulse_min_us > pulse_max_us) {
        // Caller swapped the rails; treat as undefined and emit neutral.
        return pulse_neutral_us;
    }

    const float clamped = clamp_angle(angle_deg, limit_deg);
    // Linear map:
    //   angle = -limit_deg  → pulse_min_us
    //   angle =  0          → pulse_neutral_us
    //   angle = +limit_deg  → pulse_max_us
    // Split into two half-mappings so an asymmetric neutral (e.g.,
    // 1500 µs that's not exactly between 1000 and 2000) still resolves
    // exactly at the rails and the centre.
    const float ratio = clamped / limit_deg;            // [-1, +1]
    float pulse;
    if (ratio >= 0.0f) {
        pulse = static_cast<float>(pulse_neutral_us)
              + ratio * static_cast<float>(pulse_max_us - pulse_neutral_us);
    } else {
        pulse = static_cast<float>(pulse_neutral_us)
              + ratio * static_cast<float>(pulse_neutral_us - pulse_min_us);
    }

    // Round to nearest µs.  Clamp again to be paranoid about FP edge cases.
    if (pulse > static_cast<float>(pulse_max_us)) pulse = pulse_max_us;
    if (pulse < static_cast<float>(pulse_min_us)) pulse = pulse_min_us;
    return static_cast<uint16_t>(std::lroundf(pulse));
}

uint16_t PwmDshotDriver::encode_dshot(float angle_deg, float limit_deg) noexcept
{
    if (limit_deg <= 0.0f) {
        return DSHOT_NEUTRAL;
    }
    const float clamped = clamp_angle(angle_deg, limit_deg);
    const float ratio   = (clamped / limit_deg + 1.0f) * 0.5f;   // [0, 1]
    const float span    = static_cast<float>(DSHOT_MAX_VALUE - DSHOT_MIN_VALUE);
    const float value_f = static_cast<float>(DSHOT_MIN_VALUE) + ratio * span;
    long rounded = std::lroundf(value_f);
    if (rounded < DSHOT_MIN_VALUE) rounded = DSHOT_MIN_VALUE;
    if (rounded > DSHOT_MAX_VALUE) rounded = DSHOT_MAX_VALUE;
    return static_cast<uint16_t>(rounded);
}

// DShot 4-bit CRC (Betaflight / AM32 reference).
//   value12 = (throttle << 1) | telemetry
//   crc4    = (value12 ^ (value12 >> 4) ^ (value12 >> 8)) & 0x0F
uint8_t PwmDshotDriver::dshot_crc4(uint16_t value12) noexcept
{
    const uint16_t v = value12 & 0x0FFFu;
    return static_cast<uint8_t>((v ^ (v >> 4) ^ (v >> 8)) & 0x0Fu);
}

uint16_t PwmDshotDriver::dshot_pack_frame(uint16_t value11,
                                          bool telemetry_request) noexcept
{
    const uint16_t v11 = static_cast<uint16_t>(value11 & 0x07FFu);
    const uint16_t v12 = static_cast<uint16_t>((v11 << 1) | (telemetry_request ? 1u : 0u));
    const uint16_t crc = dshot_crc4(v12);
    return static_cast<uint16_t>((v12 << 4) | crc);
}

// ─────────────────────────────────────────────────────────────────────
// ctor + lifecycle
// ─────────────────────────────────────────────────────────────────────

PwmDshotDriver::PwmDshotDriver(const PwmDshotConfig& cfg) noexcept
    : cfg_{cfg}
{
    if (cfg_.angle_limit_deg <= 0.0f || cfg_.angle_limit_deg > MAX_LIMIT_DEG) {
        cfg_.angle_limit_deg = DEFAULT_LIMIT_DEG;
    }
    // Sanity on pulse rails — preserve the caller's intent if sane,
    // otherwise snap back to the JIHAD defaults.
    if (cfg_.pwm_min_pulse_us == 0 || cfg_.pwm_max_pulse_us == 0 ||
        cfg_.pwm_min_pulse_us >= cfg_.pwm_max_pulse_us) {
        cfg_.pwm_min_pulse_us = PWM_MIN_PULSE_US;
        cfg_.pwm_max_pulse_us = PWM_MAX_PULSE_US;
        cfg_.pwm_neutral_us   = PWM_NEUTRAL_US;
    }
    if (cfg_.pwm_neutral_us < cfg_.pwm_min_pulse_us ||
        cfg_.pwm_neutral_us > cfg_.pwm_max_pulse_us) {
        cfg_.pwm_neutral_us = static_cast<uint16_t>(
            (cfg_.pwm_min_pulse_us + cfg_.pwm_max_pulse_us) / 2);
    }
    for (auto& s : states_) {
        s = ServoState{};
        s.last_pulse_us = cfg_.pwm_neutral_us;
    }
}

double PwmDshotDriver::min_angle_rad() const
{
    return -static_cast<double>(cfg_.angle_limit_deg) * kRadPerDeg;
}

double PwmDshotDriver::max_angle_rad() const
{
    return  static_cast<double>(cfg_.angle_limit_deg) * kRadPerDeg;
}

const ServoState& PwmDshotDriver::state(unsigned idx) const noexcept
{
    static const ServoState empty{};
    if (idx >= MAX_SERVOS) return empty;
    return states_[idx];
}

HalStatus PwmDshotDriver::init()
{
    if (initialised_) return HalStatus::OK;
    if (cfg_.pwm == nullptr) return HalStatus::NOT_INITIALIZED;
    counters_.init_attempts++;

    if (cfg_.own_pwm_lifecycle) {
        const HalStatus rc = cfg_.pwm->init();
        if (rc != HalStatus::OK) {
            return rc;
        }
    }

    // Configure each channel for its protocol so the backend can pre-
    // arrange timer prescalers / DMA channels before the first write.
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const HalStatus rc = cfg_.pwm->configure_channel(cfg_.channels[i],
                                                         cfg_.protocols[i]);
        counters_.configure_calls++;
        if (rc != HalStatus::OK && rc != HalStatus::NOT_SUPPORTED) {
            // NOT_SUPPORTED is tolerated — backends that auto-detect from
            // the first write don't need configure_channel().
            return rc;
        }
    }

    // Push the safe-state output: PWM = neutral pulse, DShot = disarm.
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const PwmProtocol proto = cfg_.protocols[i];
        const uint8_t     ch    = cfg_.channels[i];
        HalStatus rc = HalStatus::OK;
        if (is_pwm(proto)) {
            rc = cfg_.pwm->write_pulse_us(ch, cfg_.pwm_neutral_us);
            states_[i].last_pulse_us  = cfg_.pwm_neutral_us;
            states_[i].last_was_dshot = false;
        } else if (is_dshot(proto)) {
            rc = cfg_.pwm->write_dshot(ch, DSHOT_DISARM_VALUE, /*tlm=*/false);
            states_[i].last_dshot     = DSHOT_DISARM_VALUE;
            states_[i].last_was_dshot = true;
        }
        // DISABLED channels are silently skipped.
        if (rc != HalStatus::OK) {
            counters_.tx_failures++;
            states_[i].tx_failures++;
            return rc;
        }
        if (is_pwm(proto) || is_dshot(proto)) {
            counters_.tx_total++;
            states_[i].tx_count++;
        }
    }

    initialised_ = true;
    counters_.init_completed++;
    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// Hot path — write() + send_channel()
// ─────────────────────────────────────────────────────────────────────

HalStatus PwmDshotDriver::send_channel(unsigned idx, double angle_rad) noexcept
{
    if (!initialised_ || cfg_.pwm == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    if (idx >= MAX_SERVOS) {
        return HalStatus::INVALID_PARAM;
    }

    counters_.cmd_total++;
    const PwmProtocol proto = cfg_.protocols[idx];
    const uint8_t     ch    = cfg_.channels[idx];

    const float angle_deg = static_cast<float>(angle_rad * kDegPerRad);
    const float clamped   = clamp_angle(angle_deg, cfg_.angle_limit_deg);
    if (clamped != angle_deg) {
        counters_.cmd_clamped++;
    }

    HalStatus rc = HalStatus::OK;
    if (is_pwm(proto)) {
        const uint16_t pulse = encode_pulse_us(clamped,
                                               cfg_.angle_limit_deg,
                                               cfg_.pwm_min_pulse_us,
                                               cfg_.pwm_max_pulse_us,
                                               cfg_.pwm_neutral_us);
        rc = cfg_.pwm->write_pulse_us(ch, pulse);
        states_[idx].last_pulse_us  = pulse;
        states_[idx].last_was_dshot = false;
    } else if (is_dshot(proto)) {
        const uint16_t v = encode_dshot(clamped, cfg_.angle_limit_deg);
        rc = cfg_.pwm->write_dshot(ch, v, /*tlm=*/false);
        states_[idx].last_dshot     = v;
        states_[idx].last_was_dshot = true;
    } else {
        // DISABLED channel — no-op success.
        return HalStatus::OK;
    }

    states_[idx].last_angle_deg = clamped;
    if (rc == HalStatus::OK) {
        counters_.tx_total++;
        states_[idx].tx_count++;
    } else {
        counters_.tx_failures++;
        states_[idx].tx_failures++;
    }
    return rc;
}

HalStatus PwmDshotDriver::write(const ServoCommand& cmd)
{
    if (!initialised_ || cfg_.pwm == nullptr) {
        return HalStatus::NOT_INITIALIZED;
    }
    HalStatus worst = HalStatus::OK;
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        const HalStatus rc = send_channel(i, cmd.angle_rad[i]);
        if (rc != HalStatus::OK && worst == HalStatus::OK) {
            worst = rc;
        }
    }
    return worst;
}

ServoFeedback PwmDshotDriver::read_feedback()
{
    if (!initialised_ || cfg_.pwm == nullptr) {
        ServoFeedback fb{};
        fb.status = HalStatus::NOT_INITIALIZED;
        return fb;
    }
    last_feedback_ = ServoFeedback{};
    for (unsigned i = 0; i < MAX_SERVOS; ++i) {
        last_feedback_.angle_rad[i] =
            static_cast<double>(states_[i].last_angle_deg) * kRadPerDeg;
        // PWM has no return path; reachable=true once a successful TX
        // landed on this channel so higher layers know the driver is
        // alive.  DShot bidirectional telemetry is R2.4.2-ext.
        last_feedback_.reachable[i] = (states_[i].tx_count > 0);
    }
    last_feedback_.status = HalStatus::OK;
    return last_feedback_;
}

}  // namespace jihad::drivers::pwm_dshot
