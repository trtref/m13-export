// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/common/bench_runner.hpp
//
// Abstract runner shared by every R5 isolation bench. Concrete benches
// (direct, sensor, pil, lab, ground, e2e_latency, scheduler_jitter,
// thermal_stress, watchdog) implement the four pure-virtual hooks and
// inherit the lifecycle (init → capture → analyze → verdict) for free.
//
// Design rules (per PENDING_PLAN.md §R5.0 + .windsurfrules Rule #2):
//   * No dynamic allocation in capture phase (Hard-RT zone capable).
//   * Verdict is computed from metrics, not hand-rolled in derived class.
//   * State machine is observable: get_status() is callable from any
//     thread (used by the FastAPI bench endpoints to expose progress).
//   * BenchContext is the single source of truth — DerivedRunner does
//     not own its own clock or trace channel.
//
// @req SR-BEN-001, SR-BEN-002, SR-BEN-004

#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <string>
#include <string_view>

namespace jihad::bench {

// ---------------------------------------------------------------------------
// Lifecycle states
// ---------------------------------------------------------------------------
enum class BenchState : uint8_t {
    Idle = 0,        // ctor done, init() not yet called
    Initialised,     // init() returned OK
    Capturing,       // sample loop running
    Analyzing,       // post-capture metrics computation
    Done,            // verdict assigned, artifact ready
    Aborted,         // operator stop or fatal pre-condition fail
    Error,           // bench could not run (instrument absent, etc.)
};

constexpr std::string_view to_string(BenchState s) noexcept {
    switch (s) {
        case BenchState::Idle:        return "idle";
        case BenchState::Initialised: return "initialised";
        case BenchState::Capturing:   return "capturing";
        case BenchState::Analyzing:   return "analyzing";
        case BenchState::Done:        return "done";
        case BenchState::Aborted:     return "aborted";
        case BenchState::Error:       return "error";
    }
    return "unknown";
}

// ---------------------------------------------------------------------------
// Verdict — final outcome consumed by preflight_gate.py
// ---------------------------------------------------------------------------
enum class Verdict : uint8_t {
    Pass = 0,
    Fail = 1,
    Abort = 2,
};

constexpr std::string_view to_string(Verdict v) noexcept {
    switch (v) {
        case Verdict::Pass:  return "PASS";
        case Verdict::Fail:  return "FAIL";
        case Verdict::Abort: return "ABORT";
    }
    return "ABORT";
}

// ---------------------------------------------------------------------------
// Bench context — what every bench needs and nothing more.
// ---------------------------------------------------------------------------
struct BenchContext {
    std::string run_id;        // unique per invocation, supplied by dispatcher
    std::string unit_serial;   // board unit being tested
    std::string firmware_hash; // SHA-256 hex of running firmware image
    std::string toolchain_version;
    std::string output_dir;    // writable directory for CSV + metrics
    std::int64_t timestamp_ms; // UTC ms since epoch when run started

    // Optional: profile selector (per-bench presets, e.g. quick/standard)
    std::string profile;

    // Wall-time budget (Test taxonomy §2). The runner aborts with
    // Verdict::Abort if elapsed > deadline_ms.
    std::int64_t deadline_ms{0};
};

// ---------------------------------------------------------------------------
// Progress snapshot — published periodically while the bench runs.
// ---------------------------------------------------------------------------
struct BenchProgress {
    BenchState state{BenchState::Idle};
    float fraction{0.0f};        // 0.0 .. 1.0
    std::int64_t samples{0};
    std::int64_t elapsed_ms{0};
    char message[64]{};          // human-readable, ASCII only, null-terminated
};

// ---------------------------------------------------------------------------
// BenchRunner — abstract base.
// ---------------------------------------------------------------------------
class BenchRunner {
public:
    explicit BenchRunner(const BenchContext& ctx) noexcept
        : ctx_(ctx),
          state_(BenchState::Idle),
          start_time_(std::chrono::steady_clock::now()) {}

    virtual ~BenchRunner() = default;

    // Non-copyable, non-movable: a bench owns its context for its lifetime.
    BenchRunner(const BenchRunner&) = delete;
    BenchRunner& operator=(const BenchRunner&) = delete;
    BenchRunner(BenchRunner&&) = delete;
    BenchRunner& operator=(BenchRunner&&) = delete;

    // Runs the full lifecycle synchronously. Returns the verdict.
    // Safe to call once per instance.
    Verdict run() noexcept;

    // Cooperative stop — sets a flag the capture loop reads.
    void request_abort() noexcept { abort_requested_.store(true); }

    // Thread-safe observer for the FastAPI endpoint.
    void snapshot_progress(BenchProgress& out) const noexcept;

    BenchState state() const noexcept { return state_.load(); }
    Verdict    verdict() const noexcept { return verdict_; }
    const BenchContext& context() const noexcept { return ctx_; }

protected:
    // ---- Pure-virtual hooks: override in derived bench ---------------------

    // Test-specific identification (e.g. "direct", "sensor").
    virtual std::string_view bench_name() const noexcept = 0;

    // One-shot pre-flight: enumerate buses, open files, warm sensors.
    // Return false to abort with Verdict::Abort.
    virtual bool init() noexcept = 0;

    // Capture loop. Implementation MUST poll abort_requested() and
    // return early if true. MUST NOT allocate in Hard-RT benches.
    virtual void capture() noexcept = 0;

    // Post-capture analysis. Compute percentiles, detect anomalies,
    // populate the metrics table consumed by build_verdict().
    virtual void analyze() noexcept = 0;

    // Reduce metrics to a single Verdict. Default: PASS unless analyze()
    // marked any threshold violated.
    virtual Verdict build_verdict() noexcept = 0;

    // ---- Helpers for derived classes --------------------------------------

    bool abort_requested() const noexcept { return abort_requested_.load(); }
    bool deadline_exceeded() const noexcept;

    void set_progress(float fraction, std::int64_t samples,
                      std::string_view message) noexcept;

private:
    BenchContext ctx_;
    std::atomic<BenchState> state_;
    std::atomic<bool> abort_requested_{false};
    std::chrono::steady_clock::time_point start_time_;

    Verdict verdict_{Verdict::Abort};

    // Progress (single-writer = run(), multi-reader via snapshot).
    mutable std::atomic<float> progress_fraction_{0.0f};
    mutable std::atomic<std::int64_t> progress_samples_{0};
    mutable std::atomic<std::int64_t> progress_elapsed_ms_{0};
    mutable char progress_message_[64]{};
};

}  // namespace jihad::bench
