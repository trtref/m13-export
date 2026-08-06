// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/power_budget_verifier.cpp
// @req SR-PWR-BUDGET-001
// J-R2.4.6 — see header for design notes.

#include "jihad/runtime/power_budget_verifier.hpp"

#include "hal/i_battery.hpp"
#include "hal/i_power.hpp"
#include "hal/hal_types.hpp"

#include <algorithm>
#include <cmath>

namespace jihad::runtime {

namespace {

inline Scalar sec_to_hours(Scalar s) noexcept { return s / 3600.0; }

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Source wiring.
// ─────────────────────────────────────────────────────────────────────
bool PowerBudgetVerifier::add_power_source(jihad::hal::IPower* src) noexcept {
    if (src == nullptr || rail_count_ >= kMaxRails) return false;
    rails_[rail_count_++] = src;
    return true;
}

void PowerBudgetVerifier::clear_power_sources() noexcept {
    for (auto& r : rails_) r = nullptr;
    rail_count_ = 0;
}

// ─────────────────────────────────────────────────────────────────────
// Lifecycle.
// ─────────────────────────────────────────────────────────────────────
bool PowerBudgetVerifier::start(const MissionProfile& profile, Scalar now_s) noexcept {
    if (rail_count_ == 0)            return false;
    if (profile.phase_count <= 0)    return false;
    if (profile.phase_count > kMaxPhases) return false;

    profile_                  = profile;
    state_                    = State::RUNNING;
    phase_idx_                = 0;
    run_started_s_            = now_s;
    phase_started_s_          = now_s;
    last_sample_s_            = now_s;
    have_prev_sample_         = false;
    prev_power_w_             = 0.0;

    // Reset per-phase accumulators.
    for (auto& p : phases_) p = PhaseActual{};

    // Capture initial SOC if battery is wired.
    battery_initial_captured_ = false;
    initial_soc_              = 0.0;
    latest_soc_               = 0.0;
    latest_current_a_         = 0.0;
    latest_remaining_mah_     = 0.0;

    counters_                 = PowerBudgetCounters{};

    if (battery_ != nullptr) {
        const auto bs = battery_->read();
        counters_.battery_reads += 1;
        if (bs.status == jihad::hal::HalStatus::OK) {
            initial_soc_              = bs.soc_percent;
            latest_soc_               = bs.soc_percent;
            latest_current_a_         = bs.current_a;
            latest_remaining_mah_     = bs.remaining_mah;
            battery_initial_captured_ = true;
        } else {
            counters_.battery_skipped += 1;
        }
    }

    return true;
}

PowerBudgetVerifier::State
PowerBudgetVerifier::update(Scalar now_s) noexcept {
    if (state_ != State::RUNNING) return state_;

    sample_rails_(now_s);
    sample_battery_(now_s);
    advance_phase_if_due_(now_s);

    return state_;
}

bool PowerBudgetVerifier::transition_to_phase(int phase_idx, Scalar now_s) noexcept {
    if (state_ != State::RUNNING) return false;
    if (phase_idx < 0 || phase_idx >= profile_.phase_count) return false;

    close_phase_(now_s);
    phase_idx_                = phase_idx;
    phase_started_s_          = now_s;
    have_prev_sample_         = false;
    counters_.phase_transitions += 1;
    counters_.manual_transitions += 1;
    return true;
}

PowerBudgetReport PowerBudgetVerifier::finalize(Scalar now_s) noexcept {
    if (state_ == State::RUNNING) {
        close_phase_(now_s);
        state_ = State::DONE;
    }

    PowerBudgetReport report{};
    report.phase_count = profile_.phase_count;
    for (int i = 0; i < profile_.phase_count; ++i) {
        evaluate_phase_(i);
        report.phases[i] = phases_[i];
    }
    report.total_energy_wh        = total_energy_wh();
    report.total_energy_budget_wh = profile_.total_energy_budget_wh;
    report.total_energy_pass      =
        (profile_.total_energy_budget_wh <= 0.0) ||
        (report.total_energy_wh <= profile_.total_energy_budget_wh);

    report.battery_present       = battery_initial_captured_;
    report.initial_soc_percent   = initial_soc_;
    report.final_soc_percent     = latest_soc_;
    report.soc_drop_percent      = battery_initial_captured_
                                   ? (initial_soc_ - latest_soc_) : 0.0;
    report.max_soc_drop_percent  = profile_.max_soc_drop_percent;
    report.soc_pass              =
        (profile_.max_soc_drop_percent <= 0.0) ||
        !battery_initial_captured_ ||
        (report.soc_drop_percent <= profile_.max_soc_drop_percent);

    // Time-to-empty: at the latest current draw, how long until
    // remaining capacity hits zero?
    if (battery_initial_captured_ && latest_current_a_ > 1e-3) {
        // remaining_mAh / (current_A * 1000 mA) → hours, × 3600 → s
        const Scalar rem_mah = latest_remaining_mah_;
        const Scalar i_ma    = latest_current_a_ * 1000.0;
        report.est_time_to_empty_s = (rem_mah / i_ma) * 3600.0;
    } else if (battery_initial_captured_ && latest_current_a_ < -1e-3) {
        report.est_time_to_empty_s = -1.0;   // sentinel: charging
    }

    // Aggregate verdict.
    bool all_phase_pass = true;
    for (int i = 0; i < report.phase_count; ++i) {
        if (!report.phases[i].energy_pass || !report.phases[i].peak_pass) {
            all_phase_pass = false;
            break;
        }
    }
    report.overall_pass = all_phase_pass &&
                          report.total_energy_pass &&
                          report.soc_pass;

    return report;
}

// ─────────────────────────────────────────────────────────────────────
// Internal helpers.
// ─────────────────────────────────────────────────────────────────────
void PowerBudgetVerifier::sample_rails_(Scalar now_s) noexcept {
    counters_.samples_total += 1;

    // Sum power across all rails. Skip rails whose latest read is
    // not OK — partial telemetry is better than dropping the whole
    // sample.
    Scalar power_now    = 0.0;
    Scalar current_now  = 0.0;
    int    rails_ok     = 0;
    for (int i = 0; i < rail_count_; ++i) {
        if (rails_[i] == nullptr) continue;
        const auto s = rails_[i]->read();
        if (s.status != jihad::hal::HalStatus::OK) continue;
        power_now   += s.power_w;
        current_now += s.current_a;
        rails_ok    += 1;
    }

    if (rails_ok == 0) {
        counters_.samples_skipped += 1;
        return;
    }

    auto& slot = phases_[phase_idx_];

    // Update peaks.
    if (std::fabs(power_now) > std::fabs(slot.peak_power_w)) {
        slot.peak_power_w = power_now;
    }
    if (std::fabs(current_now) > std::fabs(slot.peak_current_a)) {
        slot.peak_current_a = current_now;
    }

    // Trapezoidal energy integration.
    if (have_prev_sample_) {
        const Scalar dt_s = std::max<Scalar>(now_s - last_sample_s_, 0.0);
        if (dt_s > 0.0) {
            const Scalar avg_w = 0.5 * (prev_power_w_ + power_now);
            slot.energy_wh   += avg_w * sec_to_hours(dt_s);
            slot.duration_s  += dt_s;
        }
    } else {
        have_prev_sample_ = true;
    }

    prev_power_w_  = power_now;
    last_sample_s_ = now_s;
}

void PowerBudgetVerifier::sample_battery_(Scalar /*now_s*/) noexcept {
    if (battery_ == nullptr) return;
    const auto bs = battery_->read();
    counters_.battery_reads += 1;
    if (bs.status != jihad::hal::HalStatus::OK) {
        counters_.battery_skipped += 1;
        return;
    }
    if (!battery_initial_captured_) {
        initial_soc_              = bs.soc_percent;
        battery_initial_captured_ = true;
    }
    latest_soc_           = bs.soc_percent;
    latest_current_a_     = bs.current_a;
    latest_remaining_mah_ = bs.remaining_mah;
}

void PowerBudgetVerifier::advance_phase_if_due_(Scalar now_s) noexcept {
    const auto& phase = profile_.phases[phase_idx_];
    if (phase.duration_s <= 0.0) return;   // open-ended phase

    const Scalar elapsed = now_s - phase_started_s_;
    if (elapsed >= phase.duration_s) {
        // Auto-advance unless we're already at the last phase.
        if (phase_idx_ + 1 < profile_.phase_count) {
            close_phase_(now_s);
            phase_idx_              += 1;
            phase_started_s_         = now_s;
            have_prev_sample_        = false;
            counters_.phase_transitions += 1;
            counters_.auto_transitions  += 1;
        } else {
            // Last phase done.
            close_phase_(now_s);
            state_ = State::DONE;
        }
    }
}

void PowerBudgetVerifier::close_phase_(Scalar now_s) noexcept {
    auto& slot = phases_[phase_idx_];
    if (slot.duration_s <= 0.0) {
        // No samples landed — synthesize duration from elapsed time
        // so the report shows what was scheduled.
        slot.duration_s = std::max<Scalar>(now_s - phase_started_s_, 0.0);
    }
    if (slot.duration_s > 0.0) {
        slot.mean_power_w = slot.energy_wh / sec_to_hours(slot.duration_s);
    }
}

void PowerBudgetVerifier::evaluate_phase_(int idx) noexcept {
    auto& slot              = phases_[idx];
    const auto& budget      = profile_.phases[idx];

    slot.energy_pass = (budget.max_energy_wh <= 0.0) ||
                       (slot.energy_wh <= budget.max_energy_wh);
    slot.peak_pass   = (budget.max_power_w <= 0.0) ||
                       (std::fabs(slot.peak_power_w) <= budget.max_power_w);
}

Scalar PowerBudgetVerifier::total_energy_wh() const noexcept {
    Scalar s = 0.0;
    for (int i = 0; i < profile_.phase_count; ++i) s += phases_[i].energy_wh;
    return s;
}

}  // namespace jihad::runtime
