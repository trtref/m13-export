// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/bit.cpp
// @req SR-RT-BIT-001
//
// J-R2.6.5 — Pre-flight BIT runner implementation.

#include "jihad/runtime/bit.hpp"

#include <cmath>
#include <cstdio>
#include <cstring>

namespace jihad::runtime {

namespace {

// Append a NUL-terminated, length-capped string into a fixed buffer.
// Truncates safely; never writes past `cap`.
void copy_capped(char* dst, std::size_t cap, const char* src) noexcept
{
    if (dst == nullptr || cap == 0) return;
    if (src == nullptr) { dst[0] = '\0'; return; }
    std::size_t i = 0;
    while (i + 1 < cap && src[i] != '\0') {
        dst[i] = src[i];
        ++i;
    }
    dst[i] = '\0';
}

// snprintf into a fixed buffer; suppress warnings about truncation
// (it's the intended behaviour for an embedded-safe diagnostic).
template <std::size_t N, typename... Args>
void fmt_capped(char (&dst)[N], const char* fmt, Args... args) noexcept
{
    int n = std::snprintf(dst, N, fmt, args...);
    (void)n;
    dst[N - 1] = '\0';
}

uint64_t now_or_zero(BitRunner::NowProvider provider) noexcept
{
    return provider ? provider() : 0u;
}

bool timed_out(uint64_t t_start_us,
               uint64_t t_now_us,
               rt::Duration_us total_timeout_us) noexcept
{
    if (total_timeout_us == 0) return false;
    return (t_now_us - t_start_us) >= total_timeout_us;
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Constructor + registration
// ─────────────────────────────────────────────────────────────────────

BitRunner::BitRunner(BitConfig config) noexcept
    : config_(config)
{
}

int BitRunner::add_sensor(ISensorProbe* probe) noexcept
{
    if (probe == nullptr) return -1;
    if (sensor_count_ >= kMaxSensors) return -1;
    const std::size_t idx = sensor_count_++;
    sensors_[idx] = probe;
    return static_cast<int>(idx);
}

int BitRunner::add_actuator(IActuatorProbe* probe) noexcept
{
    if (probe == nullptr) return -1;
    if (actuator_count_ >= kMaxActuators) return -1;
    const std::size_t idx = actuator_count_++;
    actuators_[idx] = probe;
    return static_cast<int>(idx);
}

void BitRunner::set_clock_probe(IClockProbe* probe) noexcept { clock_probe_ = probe; }
void BitRunner::set_heap_probe (IHeapProbe*  probe) noexcept { heap_probe_  = probe; }

// ─────────────────────────────────────────────────────────────────────
// run()
// ─────────────────────────────────────────────────────────────────────

BitReport BitRunner::run(NowProvider now_provider) noexcept
{
    last_report_ = BitReport{};
    last_report_.sensor_count   = static_cast<uint8_t>(sensor_count_);
    last_report_.actuator_count = static_cast<uint8_t>(actuator_count_);
    last_report_.status         = BitStatus::InProgress;

    const uint64_t t_start = now_or_zero(now_provider);

    // ── Phase 1: Sensors ────────────────────────────────────────────
    last_report_.failure_phase = BitPhase::Sensors;
    for (std::size_t i = 0; i < sensor_count_; ++i) {
        if (now_provider && timed_out(t_start, now_provider(), config_.total_timeout_us)) {
            last_report_.status = BitStatus::Timeout;
            fmt_capped(last_report_.failure_reason,
                       "timeout in sensors phase at probe #%zu", i);
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_provider() - t_start);
            return last_report_;
        }

        ISensorProbe* probe = sensors_[i];
        BitProbeResult& slot = last_report_.sensor_results[i];
        const uint64_t t_probe_start = now_or_zero(now_provider);

        uint32_t actual_id = 0;
        const bool ok = probe->probe(&actual_id, &slot);

        const uint64_t t_probe_end = now_or_zero(now_provider);
        if (slot.duration_us == 0) {
            slot.duration_us = static_cast<uint32_t>(t_probe_end - t_probe_start);
        }

        if (!ok) {
            last_report_.first_failed_sensor = static_cast<int8_t>(i);
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "sensor[%zu] '%s' failed: %s",
                       i, probe->name(),
                       slot.detail[0] ? slot.detail : "no detail");
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }

        // ID match check — only meaningful when the probe declared one.
        const uint32_t expected = probe->expected_id();
        if (expected != 0 && actual_id != expected) {
            slot.ok = false;
            slot.error_code = 0xA1;  // ID mismatch
            fmt_capped(slot.detail, "id mismatch: expected 0x%X got 0x%X",
                       expected, actual_id);
            last_report_.first_failed_sensor = static_cast<int8_t>(i);
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "sensor[%zu] '%s' id mismatch: expected 0x%X got 0x%X",
                       i, probe->name(), expected, actual_id);
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }

        ++last_report_.sensors_passed;
    }

    // ── Phase 2: Actuators ──────────────────────────────────────────
    last_report_.failure_phase = BitPhase::Actuators;
    for (std::size_t i = 0; i < actuator_count_; ++i) {
        if (now_provider && timed_out(t_start, now_provider(), config_.total_timeout_us)) {
            last_report_.status = BitStatus::Timeout;
            fmt_capped(last_report_.failure_reason,
                       "timeout in actuators phase at probe #%zu", i);
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_provider() - t_start);
            return last_report_;
        }

        IActuatorProbe* probe = actuators_[i];
        BitProbeResult& slot = last_report_.actuator_results[i];
        const uint64_t t_probe_start = now_or_zero(now_provider);

        const bool ok = probe->probe(config_.actuator_test_command,
                                     config_.actuator_tolerance_norm,
                                     &slot);
        const uint64_t t_probe_end = now_or_zero(now_provider);
        if (slot.duration_us == 0) {
            slot.duration_us = static_cast<uint32_t>(t_probe_end - t_probe_start);
        }

        if (!ok) {
            last_report_.first_failed_actuator = static_cast<int8_t>(i);
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "actuator[%zu] '%s' failed: %s",
                       i, probe->name(),
                       slot.detail[0] ? slot.detail : "no detail");
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }

        ++last_report_.actuators_passed;
    }

    // ── Phase 3: Clock ──────────────────────────────────────────────
    last_report_.failure_phase = BitPhase::Clock;
    if (clock_probe_ != nullptr) {
        if (now_provider && timed_out(t_start, now_provider(), config_.total_timeout_us)) {
            last_report_.status = BitStatus::Timeout;
            copy_capped(last_report_.failure_reason,
                        BitReport::kReasonCap,
                        "timeout in clock phase");
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_provider() - t_start);
            return last_report_;
        }
        last_report_.clock_phase_run = true;
        Scalar skew = 0.0;
        const bool ok = clock_probe_->measure_skew_ppm(&skew, &last_report_.clock_result);
        last_report_.measured_clock_skew_ppm = skew;

        if (!ok) {
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "clock probe failed: %s",
                       last_report_.clock_result.detail[0]
                           ? last_report_.clock_result.detail
                           : "no detail");
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }
        if (!std::isfinite(skew) || std::fabs(skew) > config_.clock_skew_max_ppm) {
            last_report_.clock_result.ok = false;
            last_report_.clock_result.error_code = 0xC1;
            fmt_capped(last_report_.clock_result.detail,
                       "skew %.3f ppm > limit %.3f ppm",
                       static_cast<double>(skew),
                       static_cast<double>(config_.clock_skew_max_ppm));
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "clock skew %.3f ppm > limit %.3f ppm",
                       static_cast<double>(skew),
                       static_cast<double>(config_.clock_skew_max_ppm));
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }
    }

    // ── Phase 4: Heap ───────────────────────────────────────────────
    last_report_.failure_phase = BitPhase::Heap;
    if (heap_probe_ != nullptr) {
        if (now_provider && timed_out(t_start, now_provider(), config_.total_timeout_us)) {
            last_report_.status = BitStatus::Timeout;
            copy_capped(last_report_.failure_reason,
                        BitReport::kReasonCap,
                        "timeout in heap phase");
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_provider() - t_start);
            return last_report_;
        }
        last_report_.heap_phase_run = true;
        Scalar pct = 0.0;
        const bool ok = heap_probe_->measure_fragmentation_pct(&pct, &last_report_.heap_result);
        last_report_.measured_heap_frag_pct = pct;

        if (!ok) {
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "heap probe failed: %s",
                       last_report_.heap_result.detail[0]
                           ? last_report_.heap_result.detail
                           : "no detail");
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }
        if (!std::isfinite(pct) || pct > config_.heap_fragmentation_max_pct) {
            last_report_.heap_result.ok = false;
            last_report_.heap_result.error_code = 0xD1;
            fmt_capped(last_report_.heap_result.detail,
                       "frag %.2f%% > limit %.2f%%",
                       static_cast<double>(pct),
                       static_cast<double>(config_.heap_fragmentation_max_pct));
            last_report_.status = BitStatus::Failed;
            fmt_capped(last_report_.failure_reason,
                       "heap fragmentation %.2f%% > limit %.2f%%",
                       static_cast<double>(pct),
                       static_cast<double>(config_.heap_fragmentation_max_pct));
            last_report_.total_duration_us =
                static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
            return last_report_;
        }
    }

    // ── All phases passed ───────────────────────────────────────────
    last_report_.failure_phase     = BitPhase::Done;
    last_report_.status            = BitStatus::Passed;
    last_report_.total_duration_us =
        static_cast<uint32_t>(now_or_zero(now_provider) - t_start);
    last_report_.failure_reason[0] = '\0';
    return last_report_;
}

bool BitRunner::arming_ok() const noexcept
{
    return last_report_.status == BitStatus::Passed;
}

// ─────────────────────────────────────────────────────────────────────
// Pure-logic helper
// ─────────────────────────────────────────────────────────────────────

void BitRunner::evaluate_report(const BitReport& report,
                                bool*            out_arming_ok,
                                char           (*reason)[BitReport::kReasonCap]
                                ) noexcept
{
    if (out_arming_ok == nullptr) return;
    *out_arming_ok = (report.status == BitStatus::Passed);

    if (reason == nullptr) return;
    if (*out_arming_ok) {
        (*reason)[0] = '\0';
        return;
    }
    // Copy the first-failure reason verbatim; fallback if empty.
    if (report.failure_reason[0] != '\0') {
        copy_capped(*reason, BitReport::kReasonCap, report.failure_reason);
    } else {
        copy_capped(*reason, BitReport::kReasonCap,
                    report.status == BitStatus::Timeout
                        ? "BIT timed out"
                        : "BIT failed (no detail)");
    }
}

}  // namespace jihad::runtime
