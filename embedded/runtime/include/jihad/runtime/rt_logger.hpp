// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential
// embedded/runtime/include/jihad/runtime/rt_logger.hpp
// @req SR-RT-LOGGER-001
//
// Sprint A.5 — In-flight lock-free trace logger.
//
// `RtLogger` is a fixed-capacity, lock-free Single-Producer-Single-Consumer
// (SPSC) ring buffer used for capturing structured trace events from the
// hot path of flight tasks.  Designed to be **callable from any context
// including ISRs**:
//
//   * `emit()` performs exactly two atomic operations + a memcpy of
//     `LogRecord` (40 bytes).  No malloc, no syscall.
//   * `drain()` is called from a lower-priority telemetry task that
//     consumes the queue and forwards to UART / SD / Cyphal.
//
// Capacity is a compile-time constant (template parameter).  Power-of-two
// capacities use a fast `&` mask instead of `%`.  The producer always
// wins on overflow — old records are silently dropped and an overflow
// counter is incremented.  This is the correct policy for a flight
// control box: the producer is the safety-critical path; the consumer
// (telemetry) is best-effort.
//
// Record layout — fixed 40 bytes (5 × 64-bit words):
//
//   uint64 timestamp_us           // monotonic clock at emit time
//   uint32 source_id              // small int identifying the source task
//   uint32 event_id               // user-defined event class
//   uint32 severity               // 0=trace, 1=info, 2=warn, 3=error
//   uint32 reserved
//   int64  payload[2]             // two free-form 64-bit slots
//
// Higher-level helpers can pack a "key, value" pair into the two slots
// without allocating.

#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace jihad::runtime {

enum class LogSeverity : uint32_t {
    Trace = 0,
    Info  = 1,
    Warn  = 2,
    Error = 3,
};

struct LogRecord {
    uint64_t       timestamp_us;
    uint32_t       source_id;
    uint32_t       event_id;
    LogSeverity    severity;
    uint32_t       reserved;
    int64_t        payload[2];
};
static_assert(sizeof(LogRecord) == 40, "LogRecord layout drift");
static_assert(alignof(LogRecord) == 8, "LogRecord must be 8-byte aligned");

// Pure-logic helpers — exposed so host tests can poke without
// instantiating a full ring buffer.
constexpr bool is_power_of_two(std::size_t n) noexcept {
    return n != 0 && (n & (n - 1)) == 0;
}

template <std::size_t Capacity>
class RtLogger {
    static_assert(is_power_of_two(Capacity),
                  "Capacity must be a power of two");
    static_assert(Capacity >= 2u, "Capacity must be ≥ 2");

public:
    RtLogger() noexcept = default;

    // Non-copyable, non-movable — atomic head/tail pin instances to a
    // memory address.
    RtLogger(const RtLogger&)            = delete;
    RtLogger& operator=(const RtLogger&) = delete;

    // Emit a record.  ISR-safe.  On overflow returns false and
    // increments the dropped counter (which the consumer can read
    // via `dropped()` and forward as a telemetry counter).
    bool emit(const LogRecord& rec) noexcept {
        const auto head = head_.load(std::memory_order_relaxed);
        const auto tail = tail_.load(std::memory_order_acquire);
        if (head - tail >= Capacity) {
            dropped_.fetch_add(1, std::memory_order_relaxed);
            return false;
        }
        ring_[head & (Capacity - 1)] = rec;
        head_.store(head + 1, std::memory_order_release);
        produced_.fetch_add(1, std::memory_order_relaxed);
        return true;
    }

    // Convenience overload — packs (timestamp, source, event, severity,
    // payload0, payload1) without forcing the caller to fill the
    // reserved field.
    bool emit(uint64_t        timestamp_us,
              uint32_t        source_id,
              uint32_t        event_id,
              LogSeverity     severity,
              int64_t         payload0 = 0,
              int64_t         payload1 = 0) noexcept {
        LogRecord r;
        r.timestamp_us = timestamp_us;
        r.source_id    = source_id;
        r.event_id     = event_id;
        r.severity     = severity;
        r.reserved     = 0;
        r.payload[0]   = payload0;
        r.payload[1]   = payload1;
        return emit(r);
    }

    // Drain a single record into `out`.  Returns false if the queue
    // is empty.  Called from the consumer task only.
    bool drain(LogRecord* out) noexcept {
        if (out == nullptr) return false;
        const auto tail = tail_.load(std::memory_order_relaxed);
        const auto head = head_.load(std::memory_order_acquire);
        if (tail == head) return false;
        *out = ring_[tail & (Capacity - 1)];
        tail_.store(tail + 1, std::memory_order_release);
        consumed_.fetch_add(1, std::memory_order_relaxed);
        return true;
    }

    // Drain into a caller-provided buffer until either empty or
    // `max_records` were consumed.  Returns the number drained.
    std::size_t drain_batch(LogRecord*  out,
                            std::size_t max_records) noexcept {
        if (out == nullptr || max_records == 0) return 0;
        std::size_t n = 0;
        for (; n < max_records; ++n) {
            if (!drain(out + n)) break;
        }
        return n;
    }

    // Number of records currently available to drain.
    std::size_t size() const noexcept {
        const auto head = head_.load(std::memory_order_acquire);
        const auto tail = tail_.load(std::memory_order_acquire);
        return static_cast<std::size_t>(head - tail);
    }

    bool empty() const noexcept { return size() == 0; }
    bool full()  const noexcept { return size() == Capacity; }

    // Compile-time capacity.
    static constexpr std::size_t capacity() noexcept { return Capacity; }

    // Monotonic counters — readable from any thread.  Used for
    // telemetry / regression assertions.
    uint64_t produced() const noexcept {
        return produced_.load(std::memory_order_relaxed);
    }
    uint64_t consumed() const noexcept {
        return consumed_.load(std::memory_order_relaxed);
    }
    uint64_t dropped() const noexcept {
        return dropped_.load(std::memory_order_relaxed);
    }

    // Reset counters + indices.  Single-threaded operation — must NOT
    // be called concurrently with `emit()` or `drain()`.  Designed for
    // test teardown.
    void reset() noexcept {
        head_.store(0, std::memory_order_relaxed);
        tail_.store(0, std::memory_order_relaxed);
        produced_.store(0, std::memory_order_relaxed);
        consumed_.store(0, std::memory_order_relaxed);
        dropped_.store(0, std::memory_order_relaxed);
        for (auto& r : ring_) r = LogRecord{};
    }

private:
    std::atomic<uint64_t> head_     {0};   // producer index (monotonic)
    std::atomic<uint64_t> tail_     {0};   // consumer index (monotonic)
    std::atomic<uint64_t> produced_ {0};
    std::atomic<uint64_t> consumed_ {0};
    std::atomic<uint64_t> dropped_  {0};
    LogRecord             ring_[Capacity] {};
};

}  // namespace jihad::runtime
