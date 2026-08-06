// SPDX-License-Identifier: Apache-2.0
// core_cpp/src/rt/rt_logger.cpp — Implementation.
//
// CATEGORY: flight_essential

#include "jihad/rt/rt_logger.hpp"

#if !defined(__ARM_ARCH)
#include <pthread.h>
#endif

#include <cstdarg>
#include <cstdio>

namespace jihad::rt {

namespace {

uint64_t current_thread_id_u64() noexcept
{
#if !defined(__ARM_ARCH)
    pthread_t t = pthread_self();
    uint64_t v = 0;
    std::memcpy(&v, &t, sizeof(v) < sizeof(t) ? sizeof(v) : sizeof(t));
    return v;
#else
    return 0ULL;
#endif
}

const char* level_str(LogLevel l) noexcept
{
    switch (l) {
        case LogLevel::TRACE: return "T";
        case LogLevel::DEBUG: return "D";
        case LogLevel::INFO:  return "I";
        case LogLevel::WARN:  return "W";
        case LogLevel::ERROR: return "E";
        case LogLevel::FATAL: return "F";
    }
    return "?";
}

}  // namespace

RtLogger& RtLogger::instance()
{
    static RtLogger g;
    return g;
}

void RtLogger::default_sink(const LogRecord& rec, void* /*user_data*/) noexcept
{
    std::fprintf(stderr, "[%10llu us][%s][%s] %s\n",
                 static_cast<unsigned long long>(rec.ts_us),
                 level_str(rec.level),
                 rec.tag,
                 rec.message);
}

void RtLogger::emit(LogLevel level, const char* tag, const char* fmt, ...) noexcept
{
    va_list ap;
    va_start(ap, fmt);
    emitv(level, tag, fmt, ap);
    va_end(ap);
}

void RtLogger::emitv(LogLevel level, const char* tag, const char* fmt, va_list ap) noexcept
{
    if (level < min_level_.load(std::memory_order_relaxed)) return;

    LogRecord rec {};
    rec.ts_us     = steady_clock().now_us();
    rec.thread_id = current_thread_id_u64();
    rec.level     = level;
    if (tag) {
        std::strncpy(rec.tag, tag, sizeof(rec.tag) - 1);
    }
    std::vsnprintf(rec.message, sizeof(rec.message), fmt, ap);

    if (!ring_.push(rec)) {
        drops_.fetch_add(1, std::memory_order_relaxed);
    } else {
        emits_.fetch_add(1, std::memory_order_relaxed);
    }
}

size_t RtLogger::drain(size_t max_records) noexcept
{
    LogSink sink = sink_.load(std::memory_order_relaxed);
    void*   user = sink_data_.load(std::memory_order_relaxed);
    LogRecord rec;
    size_t n = 0;
    while (n < max_records && ring_.pop(rec)) {
        if (sink) sink(rec, user);
        ++n;
    }
    drained_.fetch_add(n, std::memory_order_relaxed);
    return n;
}

void RtLogger::set_sink(LogSink sink, void* user_data) noexcept
{
    sink_.store(sink ? sink : &RtLogger::default_sink, std::memory_order_relaxed);
    sink_data_.store(user_data, std::memory_order_relaxed);
}

}  // namespace jihad::rt
