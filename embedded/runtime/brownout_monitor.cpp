// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/brownout_monitor.cpp
// @req SR-PWR-BROWNOUT-001

#include "jihad/runtime/brownout_monitor.hpp"

namespace jihad::runtime {

// ─────────────────────────────────────────────────────────────────────
// Pure-LOGIC primitives.
// ─────────────────────────────────────────────────────────────────────

bool validate_thresholds(const BrownoutThresholds& t) noexcept {
    // Absolute-rated range covers 1.8 / 3.3 / 5.0 V rails with margin.
    constexpr uint32_t kMinAbs = 800u;
    constexpr uint32_t kMaxAbs = 5500u;

    if (t.warning_mv < kMinAbs || t.warning_mv > kMaxAbs)
        return false;
    if (t.critical_mv < kMinAbs || t.critical_mv > kMaxAbs)
        return false;
    if (t.warning_mv <= t.critical_mv)
        return false;
    if (t.hysteresis_mv >= (t.warning_mv - t.critical_mv))
        return false;
    return true;
}

BrownoutState classify_voltage(uint32_t                  mv,
                               const BrownoutThresholds& t,
                               BrownoutState             prev) noexcept {
    // Hysteresis: rising-edge transitions need to clear `+hysteresis`
    // above the threshold; falling edges trip exactly at the threshold.
    // This prevents chatter when the rail oscillates near a boundary.

    // Critical path — falls below critical_mv unconditionally.
    if (mv <= t.critical_mv) {
        return BrownoutState::Critical;
    }

    // Recovery path — was below warning, now above warning + hysteresis.
    if (prev == BrownoutState::Critical || prev == BrownoutState::Warning) {
        if (mv > t.warning_mv + t.hysteresis_mv) {
            return BrownoutState::Recovered;
        }
        // Still below warning + hysteresis — stay Warning (already
        // above critical_mv per the first guard).
        return BrownoutState::Warning;
    }

    // Nominal / Recovered → Warning when below warning_mv.
    if (mv <= t.warning_mv) {
        return BrownoutState::Warning;
    }

    // Above warning_mv — Nominal (Recovered collapses to Nominal once
    // we're confidently above warning_mv + hysteresis).
    return BrownoutState::Nominal;
}

bool should_persist_breadcrumb(BrownoutState prev,
                               BrownoutState state) noexcept {
    // No persist if state didn't change — at most one BBSRAM write
    // per transition.
    return prev != state;
}

uint32_t compute_recovery_delay_ms(uint64_t critical_duration_us) noexcept {
    // Linear ramp: 100 ms base + 1 ms per ms of critical exposure,
    // clamped to 5000 ms. Quick recovery for short blips, conservative
    // for sustained brown-outs (= recovering rail capacitor likely).
    const uint64_t critical_ms = critical_duration_us / 1000u;
    uint64_t delay_ms = 100u + critical_ms;
    if (delay_ms > 5000u) delay_ms = 5000u;
    return static_cast<uint32_t>(delay_ms);
}

// ─────────────────────────────────────────────────────────────────────
// MANAGER — BrownoutMonitor.
// ─────────────────────────────────────────────────────────────────────

bool BrownoutMonitor::initialize(const BrownoutThresholds& thresholds,
                                 IPwrDriver*               pwr,
                                 IBrownoutBreadcrumbSink*  sink) noexcept {
    if (pwr == nullptr) return false;
    if (!validate_thresholds(thresholds)) return false;

    thresholds_ = thresholds;
    pwr_        = pwr;
    sink_       = sink;        // sink may be nullptr — host tests / dev
    state_.store(static_cast<uint8_t>(BrownoutState::Nominal),
                 std::memory_order_relaxed);
    last_mv_.store(0, std::memory_order_relaxed);
    warning_count_.store(0, std::memory_order_relaxed);
    critical_count_.store(0, std::memory_order_relaxed);
    critical_start_us_.store(0, std::memory_order_relaxed);

    // Arm the PVD at warning_mv. Implementation may snap to the
    // nearest discrete level — caller handles the truncation.
    if (!pwr_->arm_pvd(thresholds_.warning_mv)) return false;

    initialized_.store(true, std::memory_order_release);
    return true;
}

void BrownoutMonitor::on_pvd_irq(uint64_t now_us, uint32_t current_mv) noexcept {
    process_reading_(now_us, current_mv);
}

void BrownoutMonitor::poll(uint64_t now_us, uint32_t current_mv) noexcept {
    process_reading_(now_us, current_mv);
}

BrownoutState BrownoutMonitor::current_state() const noexcept {
    return static_cast<BrownoutState>(state_.load(std::memory_order_acquire));
}

uint32_t BrownoutMonitor::total_warning_events() const noexcept {
    return warning_count_.load(std::memory_order_acquire);
}

uint32_t BrownoutMonitor::total_critical_events() const noexcept {
    return critical_count_.load(std::memory_order_acquire);
}

uint32_t BrownoutMonitor::last_voltage_mv() const noexcept {
    return last_mv_.load(std::memory_order_acquire);
}

void BrownoutMonitor::reset_stats() noexcept {
    warning_count_.store(0, std::memory_order_relaxed);
    critical_count_.store(0, std::memory_order_relaxed);
    critical_start_us_.store(0, std::memory_order_relaxed);
    state_.store(static_cast<uint8_t>(BrownoutState::Nominal),
                 std::memory_order_relaxed);
}

// Internal — shared between IRQ + polled paths.
void BrownoutMonitor::process_reading_(uint64_t now_us,
                                       uint32_t current_mv) noexcept {
    if (!initialized_.load(std::memory_order_acquire)) return;

    last_mv_.store(current_mv, std::memory_order_relaxed);

    const auto prev = static_cast<BrownoutState>(
        state_.load(std::memory_order_acquire));
    const auto state = classify_voltage(current_mv, thresholds_, prev);

    // Track critical-region duration for recovery debounce.
    if (state == BrownoutState::Critical && prev != BrownoutState::Critical) {
        critical_start_us_.store(now_us, std::memory_order_relaxed);
    }

    if (should_persist_breadcrumb(prev, state)) {
        // Transition counters.
        if (state == BrownoutState::Warning) {
            warning_count_.fetch_add(1, std::memory_order_relaxed);
        } else if (state == BrownoutState::Critical) {
            critical_count_.fetch_add(1, std::memory_order_relaxed);
        }

        // Persist breadcrumb (if a sink is bound).
        if (sink_ != nullptr) {
            BrownoutBreadcrumb bc;
            bc.voltage_mv   = current_mv;
            bc.timestamp_us = now_us;
            bc.state        = state;
            bc.prev_state   = prev;
            sink_->persist(bc);
        }

        // Force reset on Critical — call comes LAST so persist + counters
        // are committed before the request_reset() may not return.
        if (state == BrownoutState::Critical && pwr_ != nullptr) {
            pwr_->request_reset();
            // Real hardware: this never returns. Tests: returns and we
            // continue, so update state below.
        }
    }

    // Commit state last so observers always see consistent telemetry
    // (counters first, then state).
    state_.store(static_cast<uint8_t>(state), std::memory_order_release);
}

}  // namespace jihad::runtime
