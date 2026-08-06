// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// core_cpp/include/jihad/bridge/bridge_daemon.hpp — DAL-B real-time
// bridge daemon class (J-R4.8.2).
//
// applicable_profiles: [linux, accelerated]   (NOT mcu — Rule #8)
//
// Host-threaded servo command relay: std::thread tick loop + sleep_until.
// Flight code for the linux / accelerated profiles (RPi/Jetson companion
// bridge + HIL bench) ONLY — excluded from the bare-metal `mcu` cross
// build (see core_cpp/CMakeLists.txt + tools/check_arm_canary.sh; Rule
// #6 / #8 / #26, bridge-audit F2). The pure command-link Watchdog
// (watchdog.hpp) is flight_essential and ARM-safe on every profile.
//
// @req SR-BRIDGE-DAEMON-002
// @req SR-BRIDGE-DAEMON-003
//
// Lifecycle:
//   1. Construct: BridgeDaemon(cfg, hal_unique_ptr).
//      - cfg validated (ring slots power-of-2, tick > 0, hal != null).
//      - Throws std::invalid_argument on invalid config / null hal.
//   2. start(): launches tick thread (idempotent — second call is no-op).
//   3. tick thread loop: pops one command per tick, writes to HAL,
//      reads HAL feedback, pushes feedback frame.
//   4. request_stop(): async-signal-safe atomic flag flip.
//   5. join(): blocks until tick thread exits cleanly.
//
// Channels:
//   * cmd_ring  — producer (sim/WS relay) → daemon. Filled with
//                  ServoCommandFrame.
//   * fb_ring   — daemon → consumer (status endpoint, log writer).
//                  Filled with ServoFeedbackFrame.
//   Both are typed `SpscRing<frame_v1::FrameType, kDefaultRingSlots>`.
//
// Stats (lock-free reads from any thread):
//   BridgeStats { cmds_received, cmds_dropped, fb_published,
//                 tick_count, last_tick_us, mean_tick_us, max_tick_us }
//
// What R4.8.2 does NOT yet implement (deferred to later sessions):
//   * Watchdog (J-R4.8.3) — daemon currently keeps republishing the
//     last feedback indefinitely if the cmd ring runs dry. The
//     watchdog session adds the timeout-to-neutral behaviour.
//   * SCHED_FIFO + mlockall — production daemons should pin themselves
//     for low jitter. R4.8.2 leaves this to a future RT-hardening
//     session; the current loop uses `std::this_thread::sleep_until`
//     which is sufficient for software-only soak.
//   * POSIX shm wiring — R4.8.2 ships in-process std::array backing
//     so unit tests run without /dev/shm. The shm wrapper class lives
//     here in spsc_ring.hpp; a future session bolts it onto a separate
//     `apps/bridge_daemon/main.cpp` build.

#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <thread>

#include "protocols/bridge_v1.hpp"   // -I<repo>/embedded (CMake + canary)
#include "i_servo_hal.hpp"
#include "spsc_ring.hpp"
#include "watchdog.hpp"

namespace jihad::bridge {

namespace bv1 = jihad::protocols::bridge::v1;

// Default tick = 1 ms (1 kHz). 100 µs jitter budget.
struct BridgeDaemonConfig {
    std::chrono::microseconds tick_period {std::chrono::microseconds(1000)};
    // Maximum number of consecutive ticks the daemon may process
    // before yielding stats. Exposed for tests that want to drive a
    // bounded number of ticks via `step_n_for_test`.
    std::size_t max_ticks_for_test {0};   // 0 = run until stop
    // J-R4.8.3 — Watchdog config nested here so a single
    // `BridgeDaemonConfig` carries everything the daemon needs.
    WatchdogConfig watchdog {};
};

// Snapshot of daemon stats. Populated atomically per-tick. All counters
// are monotonic except max_tick_us which reflects the largest tick
// duration observed since start.
// @req SR-BRIDGE-WATCHDOG-003
// @req SR-BRIDGE-STATUS-001
struct BridgeStats {
    uint64_t cmds_received    {0};
    uint64_t cmds_dropped     {0};
    uint64_t fb_published     {0};
    uint64_t tick_count       {0};
    uint64_t last_tick_us     {0};
    uint64_t mean_tick_us     {0};
    uint64_t max_tick_us      {0};
    // J-R4.8.3 — watchdog telemetry. trips counts rising-edge
    // Fresh→Tripped transitions. tripped is 1 if currently Tripped.
    uint64_t watchdog_trips   {0};
    uint8_t  watchdog_tripped {0};
    // J-R4.8.5 — tick-latency percentiles for the /api/bridge/status
    // endpoint. Computed lock-free from a 64-bucket power-of-2
    // histogram (see kLatencyHistogramBuckets below). Each bucket i
    // covers durations in [2^i us, 2^(i+1) us). The reported value is
    // the upper bound of the bucket containing the percentile —
    // accurate to within 2x of the true percentile, which is far more
    // than enough for "is daemon healthy?" UX. Values are 0 until the
    // first tick has been executed.
    uint64_t p50_tick_us      {0};
    uint64_t p99_tick_us      {0};
};

// J-R4.8.5 — Number of power-of-2 buckets in the tick-latency
// histogram. 64 buckets cover durations from 1 µs to 2^63 µs (~292
// thousand years). Indexed by `floor_log2_u64(dur_us | 1)` (portable
// highest-set-bit; see bridge_daemon.cpp — Rule #21, replaces clzll).
// @req SR-BRIDGE-STATUS-002
constexpr std::size_t kLatencyHistogramBuckets = 64;

// Concrete ring types — bridge_v1 frames are POD per SR-BRIDGE-PROTO-002.
using CommandRing  = SpscRing<bv1::ServoCommandFrame,  kDefaultRingSlots>;
using FeedbackRing = SpscRing<bv1::ServoFeedbackFrame, kDefaultRingSlots>;

// ─────────────────────────────────────────────────────────────────────
// BridgeDaemon
// ─────────────────────────────────────────────────────────────────────
class BridgeDaemon {
public:
    BridgeDaemon(BridgeDaemonConfig    cfg,
                 std::unique_ptr<IServoHal> hal);
    ~BridgeDaemon();

    BridgeDaemon(const BridgeDaemon&)            = delete;
    BridgeDaemon& operator=(const BridgeDaemon&) = delete;
    BridgeDaemon(BridgeDaemon&&)                 = delete;
    BridgeDaemon& operator=(BridgeDaemon&&)      = delete;

    // Start the tick thread. Idempotent.
    void start();

    // Async-signal-safe stop request. Sets atomic flag only.
    void request_stop() noexcept {
        stop_flag_.store(true, std::memory_order_release);
    }

    // Block until the tick thread has exited. Safe to call repeatedly.
    void join();

    // True if the tick thread is currently running (start() called and
    // join() not yet completed).
    bool running() const noexcept {
        return running_.load(std::memory_order_acquire);
    }

    // Atomic stats snapshot for the status endpoint (J-R4.8.5).
    BridgeStats stats() const noexcept;

    // Producer-side handle. The owner of the producer thread (e.g. WS
    // relay) calls cmd_ring().try_push(...).
    CommandRing&  cmd_ring()  noexcept { return cmd_ring_; }
    // Consumer-side handle for any feedback observer.
    FeedbackRing& fb_ring()   noexcept { return fb_ring_; }

    // HAL accessor — useful for tests that want to inspect MockServoHal
    // state. Lifetime is the daemon's; do NOT delete.
    IServoHal* hal() noexcept { return hal_.get(); }

    // Watchdog accessor — exposes state machine + trip count for tests
    // and for the J-R4.8.5 status endpoint. Read-only by convention;
    // mutating from external code is undefined behaviour.
    const Watchdog& watchdog() const noexcept { return watchdog_; }

    // Test-only synchronous tick driver. Bypasses the thread; runs N
    // ticks inline and returns. Throws if start() has been called.
    void step_n_for_test(std::size_t n);

private:
    void tick_loop();
    void execute_one_tick();

    BridgeDaemonConfig         cfg_;
    std::unique_ptr<IServoHal> hal_;
    CommandRing                cmd_ring_;
    FeedbackRing               fb_ring_;
    Watchdog                   watchdog_;

    std::thread                worker_;
    std::atomic<bool>          stop_flag_ {false};
    std::atomic<bool>          running_   {false};
    std::atomic<bool>          started_   {false};

    // Stats — written from the tick thread; read from any thread via
    // stats(). Cache-padded individual atomics for lock-free reads.
    alignas(kCacheLineBytes) std::atomic<uint64_t> cmds_received_   {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> cmds_dropped_    {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> fb_published_    {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> tick_count_      {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> last_tick_us_    {0};
    // F1 (bridge-audit): running sum of per-tick durations (µs). stats()
    // derives the exact mean = tick_us_sum_ / tick_count_ on read,
    // replacing the old incremental estimator that could only ratchet
    // upward (its unsigned-underflow guard dropped the negative delta to
    // 0, so the mean never fell when ticks got faster). uint64 sum is
    // safe for >500k years at 1 kHz (UINT64_MAX / 1e6 µs/s ≈ 5.8e5 yr).
    alignas(kCacheLineBytes) std::atomic<uint64_t> tick_us_sum_     {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> max_tick_us_     {0};
    alignas(kCacheLineBytes) std::atomic<uint64_t> watchdog_trips_  {0};
    alignas(kCacheLineBytes) std::atomic<uint8_t>  watchdog_tripped_ {0};

    // J-R4.8.5 — power-of-2 tick-latency histogram. Writer is the
    // tick thread (single producer) via fetch_add(release); readers
    // (stats()) load each bucket independently and tolerate the small
    // race where one bucket is bumped between two loads — the
    // estimate stays within +/- one bucket of the truth.
    // @req SR-BRIDGE-STATUS-002
    std::array<std::atomic<uint64_t>, kLatencyHistogramBuckets>
        tick_us_hist_ {};

    // Daemon-internal state for heartbeat republish when the command
    // ring is empty AND the watchdog is still Fresh. While Tripped the
    // daemon writes neutral every tick — heartbeat path is suppressed
    // (per SR-BRIDGE-WATCHDOG-002).
    bv1::ServoFeedbackFrame last_fb_       {};
    bool                    last_fb_valid_ {false};

    // Synthetic seq counter for watchdog Override frames, distinct from
    // upstream command seq so observers can tell apart forward vs
    // override (per SR-BRIDGE-WATCHDOG-002).
    uint64_t override_seq_ {0};

    // Wall clock origin so wall_time_us values are tractable in stats.
    std::chrono::steady_clock::time_point t_origin_ {};
};

}  // namespace jihad::bridge
