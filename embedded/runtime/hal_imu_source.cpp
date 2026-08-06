// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/hal_imu_source.cpp
// @req SR-HW-IMU-VOTE-001, SR-RT-FLIGHT-TASKS-001

#include "jihad/runtime/hal_imu_source.hpp"

#include "hal/hal_types.hpp"
#include "hal/i_imu.hpp"

#include <chrono>
#include <cmath>

namespace jihad::runtime {

// ─── System-clock default ────────────────────────────────────────────
double system_clock_seconds() noexcept {
    using namespace std::chrono;
    static const auto epoch = steady_clock::now();
    const auto delta = steady_clock::now() - epoch;
    return duration_cast<duration<double>>(delta).count();
}

// ─── HalImuSource ────────────────────────────────────────────────────
HalImuSource::HalImuSource(jihad::hal::IIMU*    driver,
                           ClockSecondsCallback clock) noexcept
    : driver_(driver),
      clock_(clock != nullptr ? clock : &system_clock_seconds) {}

void HalImuSource::set_driver(jihad::hal::IIMU* driver) noexcept {
    driver_ = driver;
    last_sample_ = {};
    last_sample_count_ = 0U;
    last_driver_timestamp_us_ = 0U;
    last_receipt_time_s_ = 0.0;
    has_sample_ = false;
}

const char* HalImuSource::driver_name() const noexcept {
    return (driver_ != nullptr) ? driver_->name() : nullptr;
}

ImuSample HalImuSource::latest() noexcept {
    ImuSample out{};

    if (driver_ == nullptr) {
        out.valid = false;
        return out;
    }

    const double receipt_time_s = clock_();
    const auto hal_sample = driver_->read();

    if (hal_sample.status != jihad::hal::HalStatus::OK) {
        ++reads_failed_;
        out.valid = false;
        // Stamp anyway so the voter's stale-detector sees timely "bad"
        // updates instead of mistaking a busy driver for a stuck one.
        out.t = receipt_time_s;
        return out;
    }
    ++reads_ok_;

    // sample_count is the authoritative identity when a driver returns its
    // cached OK value.  Zero cannot distinguish "first" from "same again",
    // so accepting it would recreate the stale-sample re-stamping defect.
    if (hal_sample.sample_count == 0U || !std::isfinite(receipt_time_s) ||
        receipt_time_s < 0.0) {
        ++samples_invalid_identity_;
        out.t = receipt_time_s;
        out.valid = false;
        return out;
    }

    if (has_sample_) {
        const uint32_t delta = hal_sample.sample_count - last_sample_count_;
        if (delta == 0U) {
            if (hal_sample.timestamp_us != last_driver_timestamp_us_) {
                ++samples_regressed_;
                out.t = receipt_time_s;
                out.valid = false;
                return out;
            }
            ++samples_duplicate_;
            out = last_sample_;
            const double rate_hz = driver_->nominal_rate_hz();
            const double age_s = receipt_time_s - last_receipt_time_s_;
            constexpr double kMaxMissedSamples = 3.0;
            const bool fresh = std::isfinite(rate_hz) && rate_hz > 0.0 &&
                               std::isfinite(age_s) && age_s >= 0.0 &&
                               age_s <= kMaxMissedSamples / rate_hz;
            if (!fresh) {
                out.valid = false;
                ++samples_stale_;
            }
            return out;
        }
        // Unsigned forward distance handles uint32 wrap.  A jump spanning
        // half the sequence space is a reset/regression, never a new sample.
        if (delta >= 0x80000000U) {
            ++samples_regressed_;
            out.t = receipt_time_s;
            out.valid = false;
            return out;
        }
        if (last_driver_timestamp_us_ != 0U &&
            (hal_sample.timestamp_us == 0U ||
             hal_sample.timestamp_us <= last_driver_timestamp_us_)) {
            ++samples_regressed_;
            out.t = receipt_time_s;
            out.valid = false;
            return out;
        }
    }

    const double sample_time_s = hal_sample.timestamp_us != 0U
        ? static_cast<double>(hal_sample.timestamp_us) * 1e-6
        : receipt_time_s;
    if (!std::isfinite(sample_time_s) || sample_time_s < 0.0 ||
        (has_sample_ && sample_time_s <= last_sample_.t)) {
        ++samples_regressed_;
        out.t = receipt_time_s;
        out.valid = false;
        return out;
    }
    out.t = sample_time_s;

    out.angular_velocity =
        gnc::StoredVec3(hal_sample.gyro_rad_s[0],
                         hal_sample.gyro_rad_s[1],
                         hal_sample.gyro_rad_s[2]);
    out.accel_body =
        gnc::StoredVec3(hal_sample.accel_m_s2[0],
                         hal_sample.accel_m_s2[1],
                         hal_sample.accel_m_s2[2]);
    out.has_accel = true;
    out.valid     = true;
    last_sample_ = out;
    last_sample_count_ = hal_sample.sample_count;
    last_driver_timestamp_us_ = hal_sample.timestamp_us;
    last_receipt_time_s_ = receipt_time_s;
    has_sample_ = true;
    ++samples_new_;
    return out;
}

}  // namespace jihad::runtime
