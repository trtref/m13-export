// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/common/bench_runner.cpp
//
// Lifecycle implementation for BenchRunner. Pure logic, no I/O — the
// derived bench is responsible for sensors, buses, and CSV emission.
//
// @req SR-BEN-001, SR-BEN-002, SR-BEN-004

#include "bench_runner.hpp"

#include <cstring>

namespace jihad::bench {

Verdict BenchRunner::run() noexcept {
    // Strict state machine — call once.
    BenchState expected = BenchState::Idle;
    if (!state_.compare_exchange_strong(expected, BenchState::Initialised)) {
        return Verdict::Abort;
    }

    if (abort_requested()) {
        state_.store(BenchState::Aborted);
        verdict_ = Verdict::Abort;
        return verdict_;
    }

    if (!init()) {
        state_.store(BenchState::Error);
        verdict_ = Verdict::Abort;
        return verdict_;
    }

    set_progress(0.0f, 0, "capturing");
    state_.store(BenchState::Capturing);
    capture();

    if (abort_requested()) {
        state_.store(BenchState::Aborted);
        verdict_ = Verdict::Abort;
        return verdict_;
    }

    if (deadline_exceeded()) {
        state_.store(BenchState::Aborted);
        verdict_ = Verdict::Abort;
        return verdict_;
    }

    set_progress(0.95f, 0, "analyzing");
    state_.store(BenchState::Analyzing);
    analyze();

    verdict_ = build_verdict();
    set_progress(1.0f, 0, to_string(verdict_).data());
    state_.store(BenchState::Done);
    return verdict_;
}

bool BenchRunner::deadline_exceeded() const noexcept {
    if (ctx_.deadline_ms <= 0) return false;
    auto now = std::chrono::steady_clock::now();
    auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                          now - start_time_)
                          .count();
    return elapsed_ms > ctx_.deadline_ms;
}

void BenchRunner::set_progress(float fraction, std::int64_t samples,
                               std::string_view message) noexcept {
    if (fraction < 0.0f) fraction = 0.0f;
    if (fraction > 1.0f) fraction = 1.0f;
    progress_fraction_.store(fraction);
    progress_samples_.store(samples);

    auto now = std::chrono::steady_clock::now();
    auto elapsed_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                          now - start_time_)
                          .count();
    progress_elapsed_ms_.store(elapsed_ms);

    // Bounded copy — leave room for null terminator.
    constexpr std::size_t kMax = sizeof(progress_message_) - 1;
    std::size_t n = message.size() < kMax ? message.size() : kMax;
    std::memcpy(progress_message_, message.data(), n);
    progress_message_[n] = '\0';
}

void BenchRunner::snapshot_progress(BenchProgress& out) const noexcept {
    out.state       = state_.load();
    out.fraction    = progress_fraction_.load();
    out.samples     = progress_samples_.load();
    out.elapsed_ms  = progress_elapsed_ms_.load();
    constexpr std::size_t kMax = sizeof(out.message) - 1;
    std::memcpy(out.message, progress_message_, kMax);
    out.message[kMax] = '\0';
}

}  // namespace jihad::bench
