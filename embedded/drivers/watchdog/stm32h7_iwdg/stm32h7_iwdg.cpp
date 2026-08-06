// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional
// embedded/drivers/watchdog/stm32h7_iwdg/stm32h7_iwdg.cpp
//
// @req SR-DRV-015 — Watchdog (IWDG) shall reset the system on task hang
//                   within 200 ms; recovery boot path is deterministic.

#include "stm32h7_iwdg.hpp"

#include <algorithm>
#include <cstring>

namespace jihad::drivers::watchdog {

using jihad::hal::HalStatus;
using jihad::hal::Timestamp;
using jihad::hal::WatchdogSlot;
using jihad::hal::WatchdogStats;
using jihad::hal::WATCHDOG_INVALID_SLOT;
using jihad::hal::WatchdogTimeoutCallback;
using jihad::runtime::RtWdgChannelConfig;
using jihad::runtime::RtWdgChannelState;

namespace {

// Truncating string copy that always null-terminates. `dst` must be
// at least `dst_max` bytes wide.
void copy_name(char* dst, const char* src, std::size_t dst_max) noexcept {
    if (dst == nullptr || dst_max == 0) return;
    if (src == nullptr) { dst[0] = '\0'; return; }
    std::size_t i = 0;
    for (; i + 1 < dst_max && src[i] != '\0'; ++i) {
        dst[i] = src[i];
    }
    dst[i] = '\0';
}

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Construction
// ─────────────────────────────────────────────────────────────────────
Stm32H7IwdgDriver::Stm32H7IwdgDriver(const Stm32H7IwdgConfig& cfg) noexcept
    : cfg_(cfg),
      iwdg_(cfg.iwdg_base, cfg.writer, cfg.reader, cfg.user),
      rt_wdg_(&iwdg_)
{
    // All other state is zero-initialised by the in-class initialisers.
}

// ─────────────────────────────────────────────────────────────────────
// init()
// ─────────────────────────────────────────────────────────────────────
HalStatus Stm32H7IwdgDriver::init() {
    if (initialised_) {
        return HalStatus::OK;
    }

    // Program the IWDG for the requested hardware timeout. The Iwdg
    // primitive picks the smallest (prescaler, reload) pair that meets
    // or exceeds the request (never under-shoots — under-shooting would
    // mean the watchdog could fire before the deadline, a DAL-A
    // hazardous failure mode).
    jihad::platform::stm32::iwdg::Config iwdg_cfg{};
    iwdg_cfg.timeout_ms = cfg_.hardware_timeout_ms;
    iwdg_cfg.lsi_hz     = cfg_.lsi_hz;

    if (!iwdg_.init(iwdg_cfg)) {
        // compute_registers refused the request — most likely the caller
        // asked for > ~32 s @ /256 prescaler, or passed lsi_hz = 0.
        return HalStatus::INVALID_PARAM;
    }

    initialised_ = true;
    enabled_     = true;          // accept refresh decisions by default
    rt_wdg_.clear_force_starve(); // make sure we start in the "feed it" state

    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// register_module()
// ─────────────────────────────────────────────────────────────────────
WatchdogSlot Stm32H7IwdgDriver::register_module(
    const char* name,
    uint32_t    timeout_ms,
    WatchdogTimeoutCallback on_timeout,
    void*       user_data)
{
    if (!initialised_)              return WATCHDOG_INVALID_SLOT;
    if (timeout_ms == 0)            return WATCHDOG_INVALID_SLOT;

    // No locking: the IWatchdog contract requires registration to
    // complete during single-threaded boot before flight tasks start
    // kicking. The publish-once happens-before edge is the release
    // store on s.in_use at the bottom of this function — any later
    // `stats(slot)` / `kick(slot)` that observes in_use=true via
    // acquire load is guaranteed to see the fully-initialised
    // non-atomic fields (name, callback, timeout_ms).
    if (slot_count_ >= kStm32H7IwdgMaxSlots) {
        return WATCHDOG_INVALID_SLOT;
    }

    // Allocate the slot table entry FIRST so the name field is owned
    // by us (the caller's `name` pointer may go out of scope).
    const auto slot_id = static_cast<WatchdogSlot>(slot_count_);
    Stm32H7IwdgSlot& s = slots_[slot_id];
    copy_name(s.name, name, sizeof(s.name));
    s.timeout_ms = timeout_ms;
    s.callback   = on_timeout;
    s.user_data  = user_data;
    s.kicks.store(0,         std::memory_order_relaxed);
    s.missed.store(0,        std::memory_order_relaxed);
    s.last_kick_us.store(0,  std::memory_order_relaxed);
    s.last_miss_us.store(0,  std::memory_order_relaxed);
    s.miss_reported.store(false, std::memory_order_relaxed);
    // Release publish of the slot — any later acquire-load of in_use
    // sees all the non-atomic stores above.
    s.in_use.store(true, std::memory_order_release);

    // Mirror the slot into the underlying RtWatchdog channel. The
    // channel name points at OUR owned buffer so the lifetime is
    // tied to the driver instance — safe even if the caller's
    // `name` parameter was a temporary.
    RtWdgChannelConfig ch{};
    ch.name           = s.name;
    ch.max_silence_us = static_cast<jihad::rt::Duration_us>(timeout_ms) * 1000u;
    const int ch_idx  = rt_wdg_.add_channel(ch);
    if (ch_idx < 0) {
        // Defensive — should never happen since our capacity matches
        // RtWatchdog's. Roll back the slot allocation.
        s.in_use.store(false, std::memory_order_release);
        return WATCHDOG_INVALID_SLOT;
    }

    ++slot_count_;
    return slot_id;
}

// ─────────────────────────────────────────────────────────────────────
// kick() — ISR-safe hot path
// ─────────────────────────────────────────────────────────────────────
HalStatus Stm32H7IwdgDriver::kick(WatchdogSlot slot) {
    if (!initialised_) return HalStatus::NOT_INITIALIZED;

    const int ch_idx = slot_to_channel_(slot);
    if (ch_idx < 0)    return HalStatus::INVALID_PARAM;

    // Reuse the JIHAD steady clock so the kick timestamp is on the
    // same monotonic baseline that `poll()` uses (otherwise channel
    // staleness math would silently mis-fire). Tests can inject a
    // deterministic clock via `Stm32H7IwdgConfig::clock` so the kick
    // + poll timeline is reproducible.
    const auto now_us = (cfg_.clock != nullptr)
        ? cfg_.clock(cfg_.clock_user)
        : jihad::rt::now_us();

    Stm32H7IwdgSlot& s = slots_[static_cast<std::size_t>(slot)];
    s.last_kick_us.store(now_us, std::memory_order_relaxed);
    s.kicks.fetch_add(1u, std::memory_order_relaxed);
    s.miss_reported.store(false, std::memory_order_relaxed);

    rt_wdg_.checkpoint(ch_idx, now_us);
    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// enable() / disable()
// ─────────────────────────────────────────────────────────────────────
HalStatus Stm32H7IwdgDriver::enable() {
    if (!initialised_) return HalStatus::NOT_INITIALIZED;
    enabled_ = true;
    rt_wdg_.clear_force_starve();
    return HalStatus::OK;
}

HalStatus Stm32H7IwdgDriver::disable() {
    if (!initialised_) return HalStatus::NOT_INITIALIZED;
    enabled_ = false;
    // Raise the force-starve flag so poll() refuses to refresh the IWDG
    // even when channels report healthy. The hardware IWDG itself
    // CANNOT be disabled (STM32 one-way contract) — the chip will
    // reset `hardware_timeout_ms` after the last successful refresh.
    rt_wdg_.force_starve("Stm32H7IwdgDriver::disable()");
    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// poll() — called by the scheduler (typically the 10 Hz health task)
// ─────────────────────────────────────────────────────────────────────
HalStatus Stm32H7IwdgDriver::poll(Timestamp now_us) {
    if (!initialised_) return HalStatus::NOT_INITIALIZED;

    // Hand a synthetic "all-budgets-OK" WcetReport to RtWatchdog — the
    // WCET monitor wiring is a separate concern (Sprint A.5); this
    // driver's contract is purely heartbeat-based.
    jihad::runtime::WcetReport empty_report{};
    last_decision_ = rt_wdg_.tick(static_cast<jihad::rt::Timestamp_us>(now_us),
                                  empty_report);

    // Surface starvation events to the per-slot callbacks. Edge-trigger
    // so a sustained starve fires exactly once per starve event, not
    // on every poll.
    if (last_decision_.starved_channel_mask != 0) {
        for (std::size_t i = 0; i < slot_count_; ++i) {
            const bool starved = (last_decision_.starved_channel_mask
                                  >> i) & 1u;
            if (!starved) continue;

            Stm32H7IwdgSlot& s = slots_[i];
            const bool already_reported =
                s.miss_reported.exchange(true, std::memory_order_acq_rel);
            if (already_reported) continue;

            s.missed.fetch_add(1u, std::memory_order_relaxed);
            s.last_miss_us.store(now_us, std::memory_order_relaxed);

            if (s.callback != nullptr) {
                s.callback(static_cast<WatchdogSlot>(i), s.user_data);
            }
        }
    } else {
        // Healthy poll — clear all per-slot miss latches so the NEXT
        // starve event (if any) fires the callback again.
        for (std::size_t i = 0; i < slot_count_; ++i) {
            slots_[i].miss_reported.store(false, std::memory_order_relaxed);
        }
    }

    return HalStatus::OK;
}

// ─────────────────────────────────────────────────────────────────────
// stats()
// ─────────────────────────────────────────────────────────────────────
WatchdogStats Stm32H7IwdgDriver::stats(WatchdogSlot slot) const {
    WatchdogStats st{};
    if (slot >= kStm32H7IwdgMaxSlots) return st;
    const Stm32H7IwdgSlot& s = slots_[static_cast<std::size_t>(slot)];
    if (!s.in_use.load(std::memory_order_acquire)) return st;

    st.kicks            = s.kicks.load(std::memory_order_relaxed);
    st.missed_deadlines = s.missed.load(std::memory_order_relaxed);
    st.last_kick_us     = s.last_kick_us.load(std::memory_order_relaxed);
    st.last_miss_us     = s.last_miss_us.load(std::memory_order_relaxed);
    st.timeout_ms       = s.timeout_ms;
    st.enabled          = enabled_;
    return st;
}

// ─────────────────────────────────────────────────────────────────────
// Internal helpers
// ─────────────────────────────────────────────────────────────────────
int Stm32H7IwdgDriver::slot_to_channel_(WatchdogSlot slot) const noexcept {
    if (slot >= kStm32H7IwdgMaxSlots) return -1;
    const Stm32H7IwdgSlot& s = slots_[static_cast<std::size_t>(slot)];
    if (!s.in_use.load(std::memory_order_acquire)) return -1;
    // The slot id IS the channel id by construction (register_module()
    // pushes them in lock-step). We re-validate in_use to defend
    // against a malformed caller passing a slot from a previous boot.
    return static_cast<int>(slot);
}

}  // namespace jihad::drivers::watchdog
