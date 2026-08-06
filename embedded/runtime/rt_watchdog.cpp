// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/rt_watchdog.cpp
// @req SR-RT-WDG-001

#include "jihad/runtime/rt_watchdog.hpp"

namespace jihad::runtime {

RtWatchdog::RtWatchdog(platform::stm32::iwdg::Iwdg* iwdg) noexcept
    : iwdg_(iwdg)
{}

int RtWatchdog::add_channel(const RtWdgChannelConfig& cfg) noexcept
{
    if (channel_count_ >= kRtWdgMaxChannels) return -1;
    auto& ch = channels_[channel_count_];
    ch.name           = cfg.name;
    ch.max_silence_us = cfg.max_silence_us;
    ch.last_us.store(0, std::memory_order_relaxed);
    ch.checkpoints.store(0, std::memory_order_relaxed);
    return static_cast<int>(channel_count_++);
}

void RtWatchdog::checkpoint(int channel_id, rt::Timestamp_us now_us) noexcept
{
    if (channel_id < 0 ||
        static_cast<std::size_t>(channel_id) >= channel_count_) {
        return;
    }
    auto& ch = channels_[static_cast<std::size_t>(channel_id)];
    ch.last_us.store(now_us, std::memory_order_release);
    ch.checkpoints.fetch_add(1, std::memory_order_relaxed);
}

void RtWatchdog::force_starve(const char* /*reason*/) noexcept
{
    forced_starve_.store(true, std::memory_order_release);
}

void RtWatchdog::clear_force_starve() noexcept
{
    forced_starve_.store(false, std::memory_order_release);
}

bool RtWatchdog::is_force_starved() const noexcept
{
    return forced_starve_.load(std::memory_order_acquire);
}

bool RtWatchdog::read_channel(int channel_id, RtWdgChannelState* out) const noexcept
{
    if (out == nullptr) return false;
    if (channel_id < 0 ||
        static_cast<std::size_t>(channel_id) >= channel_count_) {
        return false;
    }
    const auto& ch = channels_[static_cast<std::size_t>(channel_id)];
    out->name               = ch.name;
    out->max_silence_us     = ch.max_silence_us;
    out->last_checkpoint_us = ch.last_us.load(std::memory_order_acquire);
    out->checkpoints        = ch.checkpoints.load(std::memory_order_relaxed);
    out->starved            = false;   // filled-in by evaluate
    return true;
}

// ─────────────────────────────────────────────────────────────────────
// Pure LOGIC — evaluate_decision
// ─────────────────────────────────────────────────────────────────────

RtWdgDecision RtWatchdog::evaluate_decision(
    const RtWdgChannelState*   channels,
    std::size_t                channel_count,
    const WcetReport&          wcet,
    bool                       forced_starve,
    rt::Timestamp_us           now_us) noexcept
{
    RtWdgDecision d;
    d.should_refresh_iwdg = true;

    if (forced_starve) {
        d.forced_starve       = true;
        d.should_refresh_iwdg = false;
    }

    if (!wcet.all_within_budget) {
        d.wcet_blocking       = true;
        d.should_refresh_iwdg = false;
    }

    if (channels != nullptr) {
        for (std::size_t i = 0; i < channel_count; ++i) {
            const auto& ch = channels[i];
            if (ch.max_silence_us == 0) continue;     // disabled

            // Bootstrap allowance — a channel that has never checked
            // in yet is given one full silence-budget window before
            // being marked starved.  This avoids spurious starvation
            // immediately after boot when the task hasn't run yet.
            if (ch.last_checkpoint_us == 0) {
                if (now_us > ch.max_silence_us) {
                    d.starved_channel_mask |= static_cast<uint8_t>(1u << i);
                    if (d.first_starved_index < 0) {
                        d.first_starved_index = static_cast<int>(i);
                    }
                    d.should_refresh_iwdg = false;
                }
                continue;
            }

            const rt::Duration_us silence = now_us - ch.last_checkpoint_us;
            if (silence > ch.max_silence_us) {
                d.starved_channel_mask |= static_cast<uint8_t>(1u << i);
                if (d.first_starved_index < 0) {
                    d.first_starved_index = static_cast<int>(i);
                }
                d.should_refresh_iwdg = false;
            }
        }
    }
    return d;
}

// ─────────────────────────────────────────────────────────────────────
// tick() — gather, evaluate, optionally refresh IWDG
// ─────────────────────────────────────────────────────────────────────

RtWdgDecision RtWatchdog::tick(rt::Timestamp_us       now_us,
                               const WcetReport&      wcet) noexcept
{
    // Snapshot channel states first (atomic loads), then run the
    // pure logic.
    RtWdgChannelState states[kRtWdgMaxChannels];
    for (std::size_t i = 0; i < channel_count_; ++i) {
        const auto& ch = channels_[i];
        states[i].name               = ch.name;
        states[i].max_silence_us     = ch.max_silence_us;
        states[i].last_checkpoint_us = ch.last_us.load(std::memory_order_acquire);
        states[i].checkpoints        = ch.checkpoints.load(std::memory_order_relaxed);
        states[i].starved            = false;
    }

    const bool forced = forced_starve_.load(std::memory_order_acquire);
    const auto decision = evaluate_decision(states, channel_count_,
                                            wcet, forced, now_us);
    last_decision_ = decision;

    if (decision.should_refresh_iwdg) {
        if (iwdg_ != nullptr) {
            iwdg_->refresh();
        }
        ++refresh_count_;
    } else {
        ++starve_count_;
    }
    return decision;
}

}  // namespace jihad::runtime
