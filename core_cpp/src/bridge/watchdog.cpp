// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/bridge/watchdog.cpp — Bridge command-link watchdog
// implementation (J-R4.8.3).
// @req SR-BRIDGE-WATCHDOG-001
// @req SR-BRIDGE-WATCHDOG-002
//
// CATEGORY: flight_essential

#include "jihad/bridge/watchdog.hpp"

namespace jihad::bridge {

Watchdog::Watchdog(WatchdogConfig cfg)
    : cfg_(cfg)
{
    timeout_us_ = static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(cfg_.timeout)
            .count());
}

Watchdog::Action
Watchdog::observe(bool fresh_command_arrived, uint64_t now_us) noexcept
{
    // Lazy init — first call sets the baseline. We grant a Forward
    // grace period so the daemon can heartbeat-republish even if no
    // command lands on tick 0; trip evaluation begins on the *next*
    // call.
    if (!initialized_) {
        last_command_us_ = now_us;
        state_           = State::Fresh;
        initialized_     = true;
        return Action::Forward;
    }

    if (fresh_command_arrived) {
        last_command_us_ = now_us;
        // Recovery is silent — no extra trip count on Tripped → Fresh.
        state_ = State::Fresh;
        return Action::Forward;
    }

    // No fresh command this tick. Compare against the saved baseline.
    // Defend against monotonic-violation / sub-microsecond truncation
    // (steady_clock truncated to integer µs can produce equal samples
    // across two close calls — age would underflow to uint64_t-max
    // and trip the watchdog by accident).
    if (now_us <= last_command_us_) {
        return Action::Forward;
    }
    const uint64_t age = now_us - last_command_us_;
    if (age > timeout_us_) {
        if (state_ == State::Fresh) {
            // Rising edge — count exactly once per Fresh → Tripped.
            state_ = State::Tripped;
            ++trip_count_;
        }
        return Action::Override;
    }

    return Action::Forward;
}

void Watchdog::reset_for_test() noexcept
{
    last_command_us_ = 0;
    trip_count_      = 0;
    state_           = State::Fresh;
    initialized_     = false;
}

}  // namespace jihad::bridge
