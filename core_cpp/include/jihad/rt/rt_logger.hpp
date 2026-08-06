/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/rt/rt_logger.hpp — Allocation-free logger for HARD_RT zones.
// @req SR-RES-003
//
// Hot-path semantics
// ------------------
// `RtLogger::emit()` formats into a fixed-size POD record (256 bytes
// including header) using `vsnprintf` with a stack buffer.  No heap
// access, no synchronisation primitive other than the SPSC ring
// buffer between producer and consumer.
//
// The drain side runs on the BEST_EFFORT thread and dumps records
// to stdout (or any user-installed sink).  Drops are counted but
// never block the producer.

#pragma once

#include <atomic>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstring>

#include "bus/ring_buffer.hpp"
#include "clock.hpp"

namespace jihad::rt {

// CLOSED-ENUM (Rule #24): adding LogLevel requires:
//   - rt_logger.cpp severity-comparison branch + format string
//   - structured_logger.{py,hpp} mirror level mapping (Rule #33)
//   - DAL C reviewer pass (audit-log stable values; renumber = breaking)
// Rationale: 6 levels mirror the syslog/RFC 5424 taxonomy (TRACE/DEBUG/
// INFO/WARN/ERROR/FATAL). Numeric values stable. A new level = new
// severity slot — extremely rare in industry-standard logging.
enum class LogLevel : uint8_t {
    TRACE = 0,
    DEBUG = 1,
    INFO  = 2,
    WARN  = 3,
    ERROR = 4,
    FATAL = 5,
};

// Single log entry.  Fixed-size POD so it copies cheaply through the
// ring buffer.  Total size = 8 + 8 + 1 + 1 + 18 + 220 = 256 bytes.
struct LogRecord {
    Timestamp_us ts_us;
    uint64_t     thread_id;
    LogLevel     level;
    uint8_t      _reserved;
    char         tag[18];
    char         message[220];
};

// Sink callback — receives one decoded record at a time.  Default sink
// writes to stderr.  Replaceable for tests.
using LogSink = void(*)(const LogRecord& rec, void* user_data);

class RtLogger {
public:
    static constexpr size_t kCapacity = 1024;   // power of two

    static RtLogger& instance();

    // Producer side — safe to call from HARD_RT.
    void emit(LogLevel level, const char* tag, const char* fmt, ...) noexcept
        __attribute__((format(printf, 4, 5)));

    void emitv(LogLevel level, const char* tag, const char* fmt, va_list ap) noexcept;

    // Consumer side — drains up to `max_records` and forwards each to
    // the installed sink.  Returns the number drained.  Call this from
    // BEST_EFFORT thread.  Safe to call from a single drainer.
    size_t drain(size_t max_records = kCapacity) noexcept;

    void set_sink(LogSink sink, void* user_data = nullptr) noexcept;
    void set_min_level(LogLevel l) noexcept { min_level_.store(l, std::memory_order_relaxed); }

    uint64_t dropped_count() const noexcept { return drops_.load(std::memory_order_relaxed); }
    uint64_t emitted_count() const noexcept { return emits_.load(std::memory_order_relaxed); }
    uint64_t drained_count() const noexcept { return drained_.load(std::memory_order_relaxed); }

private:
    RtLogger() = default;

    static void default_sink(const LogRecord& rec, void* user_data) noexcept;

    jihad::bus::RingBuffer<LogRecord, kCapacity> ring_;
    std::atomic<LogSink>   sink_       {&RtLogger::default_sink};
    std::atomic<void*>     sink_data_  {nullptr};
    std::atomic<LogLevel>  min_level_  {LogLevel::INFO};
    std::atomic<uint64_t>  drops_      {0};
    std::atomic<uint64_t>  emits_      {0};
    std::atomic<uint64_t>  drained_    {0};
};

#define JIHAD_LOG(level, tag, ...)                                                  \
    do {                                                                            \
        ::jihad::rt::RtLogger::instance().emit((level), (tag), __VA_ARGS__);        \
    } while (0)

#define JIHAD_LOG_INFO(tag, ...)  JIHAD_LOG(::jihad::rt::LogLevel::INFO,  tag, __VA_ARGS__)
#define JIHAD_LOG_WARN(tag, ...)  JIHAD_LOG(::jihad::rt::LogLevel::WARN,  tag, __VA_ARGS__)
#define JIHAD_LOG_ERROR(tag, ...) JIHAD_LOG(::jihad::rt::LogLevel::ERROR, tag, __VA_ARGS__)

}  // namespace jihad::rt
