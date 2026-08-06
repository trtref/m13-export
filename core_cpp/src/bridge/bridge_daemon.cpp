// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/bridge/bridge_daemon.cpp — DAL-B real-time bridge
// daemon implementation (J-R4.8.2).
// @req SR-BRIDGE-DAEMON-002
// @req SR-BRIDGE-DAEMON-003
//
// CATEGORY: flight_optional
// applicable_profiles: [linux, accelerated]   (NOT mcu — Rule #8)
//
// BridgeDaemon spawns a std::thread tick loop (start/join) and paces it
// with std::this_thread::sleep_until — host/RTOS-hosted primitives that
// do not exist on the bare-metal `mcu` profile (arm-none-eabi has no
// <thread>). It is flight code for the linux / accelerated profiles only
// (RPi/Jetson companion bridge + the HIL bench) and is excluded from the
// bare-metal cross build in core_cpp/CMakeLists.txt, matching the
// `src/bridge/*` exclusion in tools/check_arm_canary.sh (Rule #6 / #8 /
// #26 — bridge-audit F2 closure). On the `mcu` profile the servo command
// path is driven by jihad::runtime register_flight_tasks() over the RTOS
// scheduler, not by this host daemon. The pure command-link watchdog
// (watchdog.cpp) stays flight-wide and cross-compiles for ARM.

#include "jihad/common/no_exceptions.hpp"
#include "jihad/bridge/bridge_daemon.hpp"

#include <algorithm>

namespace jihad::bridge {

namespace {

constexpr uint64_t to_us(std::chrono::steady_clock::duration d) noexcept
{
    return static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::microseconds>(d).count());
}

// Portable floor(log2(v)) — the 0-indexed position of the highest set
// bit. This replaces the GCC/Clang-specific `__builtin_clzll` (Rule #21
// portability): the project is C++17, so `std::countl_zero` (<bit>,
// C++20) is unavailable, and `__builtin_*` breaks MSVC + is fragile
// across cross-compile targets. The result equals `63 - clzll(v)` for
// v >= 1. The loop is bounded to 63 iterations (Rule #26 WCET / Rule
// #27 single-level break, no goto/continue); at 1 kHz this runs once
// per tick and costs tens of ns worst case.
constexpr int floor_log2_u64(uint64_t v) noexcept
{
    int msb = 0;
    for (int i = 1; i < 64; ++i) {
        if ((v >> i) == 0ull) {
            break;
        }
        msb = i;
    }
    return msb;
}

// Compile-time correctness + adversarial edge proof (Rule #12 / #29).
// Boundaries of every power-of-2 histogram bucket the daemon can hit.
static_assert(floor_log2_u64(1ull)  == 0, "floor_log2_u64(1)");
static_assert(floor_log2_u64(2ull)  == 1, "floor_log2_u64(2)");
static_assert(floor_log2_u64(3ull)  == 1, "floor_log2_u64(3)");
static_assert(floor_log2_u64(255ull) == 7, "floor_log2_u64(255)");
static_assert(floor_log2_u64(256ull) == 8, "floor_log2_u64(256)");
static_assert(floor_log2_u64(0xFFFFFFFFFFFFFFFFull) == 63,
              "floor_log2_u64(UINT64_MAX)");

// Exact arithmetic mean of all per-tick durations seen so far, in µs.
// The previous estimator (J-R4.8.5) updated the mean incrementally and
// clamped the negative delta to 0 to dodge unsigned underflow, so the
// reported mean only ever ratcheted upward and never fell when ticks got
// faster (bridge-audit F1). Tracking sum + count and dividing on read is
// exact: the mean falls the instant lighter samples arrive.
constexpr uint64_t running_mean_us(uint64_t sum_us, uint64_t count) noexcept
{
    return count == 0ull ? 0ull : sum_us / count;
}

// Compile-time regression lock for F1 (Rule #12 / #20 / #29 — the tick
// duration is wall-measured and so cannot be injected deterministically
// at runtime; the math is proved here instead, mirroring floor_log2_u64).
static_assert(running_mean_us(0, 0)    == 0,   "no ticks → 0");
static_assert(running_mean_us(100, 1)  == 100, "one 100us tick → 100");
// The exact-mean property the old ratcheting estimator broke: after one
// 100µs tick, three 0µs ticks MUST pull the mean down to 25, not keep it
// pinned near the maximum.
static_assert(running_mean_us(100, 4)  == 25,  "mean falls as fast ticks arrive");
static_assert(running_mean_us(10 + 20 + 30, 3) == 20, "arithmetic mean");

}  // namespace

BridgeDaemon::BridgeDaemon(BridgeDaemonConfig    cfg,
                           std::unique_ptr<IServoHal> hal)
    : cfg_(cfg)
    , hal_(std::move(hal))
    , watchdog_(cfg.watchdog)
{
    if (hal_ == nullptr) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BridgeDaemon: IServoHal must not be null"));
    }
    if (cfg_.tick_period.count() <= 0) {
        JIHAD_THROW_OR_TRAP(std::invalid_argument(
            "BridgeDaemon: tick_period must be > 0"));
    }
    // SpscRing static_assert already enforces power-of-2 capacity at
    // compile time; no runtime check needed.
    t_origin_ = std::chrono::steady_clock::now();
}

BridgeDaemon::~BridgeDaemon()
{
    request_stop();
    join();
}

void BridgeDaemon::start()
{
    bool expected = false;
    if (!started_.compare_exchange_strong(expected, true,
                                          std::memory_order_acq_rel)) {
        // Already started — idempotent no-op per SR-BRIDGE-DAEMON-003.
        return;
    }
    running_.store(true, std::memory_order_release);
    worker_ = std::thread([this] { this->tick_loop(); });
}

void BridgeDaemon::join()
{
    if (worker_.joinable()) {
        worker_.join();
    }
    running_.store(false, std::memory_order_release);
}

BridgeStats BridgeDaemon::stats() const noexcept
{
    BridgeStats s;
    s.cmds_received    = cmds_received_.load(std::memory_order_acquire);
    s.cmds_dropped     = cmds_dropped_.load(std::memory_order_acquire);
    s.fb_published     = fb_published_.load(std::memory_order_acquire);
    s.tick_count       = tick_count_.load(std::memory_order_acquire);
    s.last_tick_us     = last_tick_us_.load(std::memory_order_acquire);
    // F1: derive the exact mean on read (sum / count) instead of storing
    // a ratcheting incremental estimate. The two loads can race by one
    // tick under concurrent reads — tolerated, same as the histogram.
    s.mean_tick_us     =
        running_mean_us(tick_us_sum_.load(std::memory_order_acquire),
                        s.tick_count);
    s.max_tick_us      = max_tick_us_.load(std::memory_order_acquire);
    s.watchdog_trips   = watchdog_trips_.load(std::memory_order_acquire);
    s.watchdog_tripped = watchdog_tripped_.load(std::memory_order_acquire);

    // J-R4.8.5 — compute p50 / p99 from the power-of-2 histogram. Each
    // bucket i covers [2^i us, 2^(i+1) us). The reported value is the
    // upper bound of the bucket containing the percentile — accurate
    // to within 2x. We scan all 64 buckets to compute the total then
    // walk again to find the percentile cuts. Lock-free reads; a small
    // race where a bucket is bumped between the two passes is
    // tolerated (off by at most one bucket).
    // @req SR-BRIDGE-STATUS-002
    std::array<uint64_t, kLatencyHistogramBuckets> snap {};
    uint64_t total = 0;
    for (std::size_t i = 0; i < kLatencyHistogramBuckets; ++i) {
        snap[i] = tick_us_hist_[i].load(std::memory_order_acquire);
        total += snap[i];
    }
    if (total == 0) {
        s.p50_tick_us = 0;
        s.p99_tick_us = 0;
    } else {
        // Use ceil for the targets so a single-sample histogram still
        // returns that sample as both p50 and p99 (target = 1).
        const uint64_t target_p50 = (total + 1u) / 2u;          // ceil(0.5 * total)
        const uint64_t target_p99 = (total * 99u + 99u) / 100u; // ceil(0.99 * total)
        uint64_t cum  = 0;
        bool got_p50  = false;
        bool got_p99  = false;
        for (std::size_t i = 0; i < kLatencyHistogramBuckets; ++i) {
            cum += snap[i];
            // Upper bound of bucket i = 2^(i+1) us.  Clamp the last
            // bucket to UINT64_MAX rather than overflowing.
            const uint64_t upper = (i + 1u >= 63u)
                ? UINT64_MAX
                : (uint64_t{1} << (i + 1u));
            if (!got_p50 && cum >= target_p50) {
                s.p50_tick_us = upper;
                got_p50 = true;
            }
            if (!got_p99 && cum >= target_p99) {
                s.p99_tick_us = upper;
                got_p99 = true;
            }
            if (got_p50 && got_p99) {
                break;
            }
        }
    }
    return s;
}

void BridgeDaemon::step_n_for_test(std::size_t n)
{
    if (started_.load(std::memory_order_acquire)) {
        JIHAD_THROW_OR_TRAP(std::logic_error(
            "BridgeDaemon: step_n_for_test called after start()"));
    }
    for (std::size_t i = 0; i < n; ++i) {
        execute_one_tick();
    }
}

void BridgeDaemon::execute_one_tick()
{
    using clock = std::chrono::steady_clock;
    const auto      t0      = clock::now();
    const uint64_t  wall_us = to_us(t0 - t_origin_);

    // 1. Try to pop one command.
    bv1::ServoCommandFrame cmd {};
    const bool got_cmd = cmd_ring_.try_pop(cmd);
    if (got_cmd) {
        cmds_received_.fetch_add(1, std::memory_order_release);
    }

    // 2. Ask the watchdog what to do this tick.
    // @req SR-BRIDGE-WATCHDOG-001
    const auto action = watchdog_.observe(got_cmd, wall_us);

    // Reflect the watchdog state in the lock-free stats counters so a
    // status endpoint reader sees the up-to-date value.
    // @req SR-BRIDGE-WATCHDOG-003
    watchdog_tripped_.store(
        watchdog_.state() == Watchdog::State::Tripped ? 1u : 0u,
        std::memory_order_release);
    watchdog_trips_.store(watchdog_.trip_count(),
                          std::memory_order_release);

    // 3. Drive the HAL + build an outgoing feedback frame depending on
    // (action, got_cmd):
    //   - action=Override            → write neutral every tick
    //                                   (SR-BRIDGE-WATCHDOG-002).
    //   - action=Forward + got_cmd   → forward the user command.
    //   - action=Forward + !got_cmd  → heartbeat republish only,
    //                                   no HAL write.
    bool publish_fresh = false;

    if (action == Watchdog::Action::Override) {
        // Watchdog has us — write neutral. This happens every tick
        // until a fresh command lands; SR-BRIDGE-WATCHDOG-002 forbids
        // republishing the last user feedback during override.
        ++override_seq_;
        const auto neutral = watchdog_.neutral();
        hal_->write_command(override_seq_, neutral, wall_us);

        HalFeedback hf;
        hal_->read_feedback(override_seq_, hf);

        bv1::ServoFeedbackFrame fb {};
        fb.schema_version = bv1::kSchemaVersion;
        fb.seq            = override_seq_;
        fb.recv_time_us   = wall_us;
        fb.reachable      = hf.reachable;
        fb.fin_meas_rad   = hf.fin_meas_rad;
        fb.current_a      = hf.current_a;
        fb.temp_c         = hf.temp_c;
        fb.status         = hf.status;

        last_fb_       = fb;
        last_fb_valid_ = true;
        publish_fresh  = true;
    } else if (got_cmd) {
        // action == Forward, fresh command in hand.
        hal_->write_command(cmd.seq, cmd.fin_rad, wall_us);

        HalFeedback hf;
        hal_->read_feedback(cmd.seq, hf);

        bv1::ServoFeedbackFrame fb {};
        fb.schema_version = bv1::kSchemaVersion;
        fb.seq            = cmd.seq;
        fb.recv_time_us   = wall_us;
        fb.reachable      = hf.reachable;
        fb.fin_meas_rad   = hf.fin_meas_rad;
        fb.current_a      = hf.current_a;
        fb.temp_c         = hf.temp_c;
        fb.status         = hf.status;

        last_fb_       = fb;
        last_fb_valid_ = true;
        publish_fresh  = true;
    }
    // else: action == Forward, no fresh command → heartbeat republish
    // (only if we have a valid last_fb_ from a prior tick).

    // 4. Publish feedback. The published frame keeps last_fb_.seq, which
    // mirrors the originating command seq (Forward) or override_seq_
    // (Override) so a consumer can match feedback to command — round-trip
    // parity locked by the FeedbackContentReflectsCommand test. The
    // monotonic count of frames emitted is fb_published_ (exposed via
    // BridgeStats), so no separate per-frame publish counter is needed.
    if (publish_fresh || last_fb_valid_) {
        bv1::ServoFeedbackFrame to_publish = last_fb_;
        if (fb_ring_.try_push(to_publish)) {
            fb_published_.fetch_add(1, std::memory_order_release);
        } else {
            cmds_dropped_.fetch_add(1, std::memory_order_release);
        }
    }

    // 5. Update tick-timing stats.
    const auto     t1   = clock::now();
    const uint64_t dur  = to_us(t1 - t0);
    last_tick_us_.store(dur, std::memory_order_release);

    const uint64_t prev_max = max_tick_us_.load(std::memory_order_acquire);
    if (dur > prev_max) {
        max_tick_us_.store(dur, std::memory_order_release);
    }

    tick_count_.fetch_add(1, std::memory_order_acq_rel);
    // F1: accumulate the running sum and let stats() divide by the tick
    // count on read. This yields the exact arithmetic mean and replaces
    // the J-R4.8.5 incremental estimator whose unsigned-underflow guard
    // made the mean ratchet upward and never fall (see running_mean_us
    // and its compile-time regression locks above).
    tick_us_sum_.fetch_add(dur, std::memory_order_release);

    // J-R4.8.5 — bump the power-of-2 latency histogram for p50/p99.
    // Bucket i covers [2^i us, 2^(i+1) us). `dur | 1` guarantees a
    // non-zero argument (log2 of 0 is undefined). `floor_log2_u64` is
    // the portable replacement for `63 - __builtin_clzll(...)` (Rule
    // #21 — see the helper in the anonymous namespace above).
    // @req SR-BRIDGE-STATUS-002
    {
        const int bucket = floor_log2_u64(dur | 1ull);
        const int idx =
            (bucket < 0)
                ? 0
                : (bucket >= static_cast<int>(kLatencyHistogramBuckets)
                       ? static_cast<int>(kLatencyHistogramBuckets) - 1
                       : bucket);
        tick_us_hist_[static_cast<std::size_t>(idx)]
            .fetch_add(1, std::memory_order_release);
    }
}

void BridgeDaemon::tick_loop()
{
    using clock = std::chrono::steady_clock;
    auto next   = clock::now() + cfg_.tick_period;

    std::size_t bounded_ticks = 0;
    while (!stop_flag_.load(std::memory_order_acquire)) {
        execute_one_tick();
        if (cfg_.max_ticks_for_test != 0 &&
            ++bounded_ticks >= cfg_.max_ticks_for_test) {
            break;
        }
        // Pace the loop. sleep_until preferred over sleep_for so
        // accumulated drift does not push subsequent ticks late. If a
        // tick overruns by a full period, rebase instead of emitting a
        // catch-up burst of back-to-back ticks.
        std::this_thread::sleep_until(next);
        next += cfg_.tick_period;
        const auto now = clock::now();
        if (next <= now) {
            next = now + cfg_.tick_period;
        }
    }
    running_.store(false, std::memory_order_release);
}

}  // namespace jihad::bridge
