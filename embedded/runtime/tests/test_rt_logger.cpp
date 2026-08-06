// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/runtime/tests/test_rt_logger.cpp
// @req SR-RT-LOGGER-001

#include <gtest/gtest.h>

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <thread>
#include <vector>

#include "jihad/runtime/rt_logger.hpp"

namespace jr = jihad::runtime;

// =====================================================================
// Basic structural invariants
// =====================================================================

TEST(RtLogger, RecordSizeAndCapacityAssertionsHoldAtRuntime) {
    EXPECT_EQ(sizeof(jr::LogRecord), 40u);
    jr::RtLogger<16> log;
    EXPECT_EQ(log.capacity(), 16u);
    EXPECT_TRUE(log.empty());
    EXPECT_FALSE(log.full());
    EXPECT_EQ(log.size(), 0u);
}

TEST(RtLogger, EmitAndDrainSingleRecord) {
    jr::RtLogger<8> log;
    jr::LogRecord rec;
    rec.timestamp_us = 100;
    rec.source_id    = 1;
    rec.event_id     = 42;
    rec.severity     = jr::LogSeverity::Info;
    rec.reserved     = 0;
    rec.payload[0]   = 0xDEAD;
    rec.payload[1]   = 0xBEEF;
    EXPECT_TRUE(log.emit(rec));
    EXPECT_EQ(log.size(), 1u);

    jr::LogRecord out;
    EXPECT_TRUE(log.drain(&out));
    EXPECT_EQ(out.timestamp_us, 100u);
    EXPECT_EQ(out.event_id,     42u);
    EXPECT_EQ(out.payload[0],   0xDEAD);
    EXPECT_EQ(out.payload[1],   0xBEEF);
    EXPECT_EQ(out.severity,     jr::LogSeverity::Info);
    EXPECT_TRUE(log.empty());

    EXPECT_EQ(log.produced(), 1u);
    EXPECT_EQ(log.consumed(), 1u);
    EXPECT_EQ(log.dropped(),  0u);
}

TEST(RtLogger, ConvenienceEmitOverloadFillsRecord) {
    jr::RtLogger<8> log;
    EXPECT_TRUE(log.emit(/*ts=*/200, /*src=*/3, /*evt=*/7,
                         jr::LogSeverity::Warn,
                         /*p0=*/-1, /*p1=*/+12345));
    jr::LogRecord out;
    ASSERT_TRUE(log.drain(&out));
    EXPECT_EQ(out.timestamp_us, 200u);
    EXPECT_EQ(out.source_id,    3u);
    EXPECT_EQ(out.event_id,     7u);
    EXPECT_EQ(out.severity,     jr::LogSeverity::Warn);
    EXPECT_EQ(out.payload[0],   -1);
    EXPECT_EQ(out.payload[1],   12345);
    EXPECT_EQ(out.reserved,     0u);
}

TEST(RtLogger, OverflowDropsAndIncrementsCounter) {
    jr::RtLogger<8> log;
    for (int i = 0; i < 8; ++i) {
        EXPECT_TRUE(log.emit(i, 0, 0, jr::LogSeverity::Trace));
    }
    EXPECT_TRUE(log.full());
    // Ninth emit drops.
    EXPECT_FALSE(log.emit(99, 0, 0, jr::LogSeverity::Trace));
    EXPECT_EQ(log.dropped(),  1u);
    EXPECT_EQ(log.produced(), 8u);

    // Drain one → space for one more producer.
    jr::LogRecord tmp;
    ASSERT_TRUE(log.drain(&tmp));
    EXPECT_TRUE(log.emit(100, 0, 0, jr::LogSeverity::Trace));
    EXPECT_EQ(log.produced(), 9u);
    EXPECT_EQ(log.dropped(),  1u);
}

TEST(RtLogger, DrainEmptyReturnsFalse) {
    jr::RtLogger<8> log;
    jr::LogRecord out;
    EXPECT_FALSE(log.drain(&out));
    EXPECT_FALSE(log.drain(nullptr));
}

TEST(RtLogger, DrainBatchRespectsLimitAndStopsAtEmpty) {
    jr::RtLogger<8> log;
    for (int i = 0; i < 5; ++i) {
        log.emit(i, 0, 0, jr::LogSeverity::Trace);
    }
    std::array<jr::LogRecord, 10> buf{};
    EXPECT_EQ(log.drain_batch(buf.data(), 3), 3u);   // capped
    EXPECT_EQ(log.size(), 2u);
    EXPECT_EQ(log.drain_batch(buf.data(), 10), 2u);  // remainder
    EXPECT_TRUE(log.empty());

    EXPECT_EQ(log.drain_batch(nullptr, 5), 0u);
    EXPECT_EQ(log.drain_batch(buf.data(), 0), 0u);
}

TEST(RtLogger, FifoOrderingIsPreservedAcrossWraps) {
    jr::RtLogger<4> log;   // small ring → wraps quickly
    for (uint64_t i = 0; i < 16; ++i) {
        // Drain old then push new — keeps queue at size 1.
        if (i >= 1) {
            jr::LogRecord out;
            ASSERT_TRUE(log.drain(&out));
            EXPECT_EQ(out.timestamp_us, i - 1);
        }
        ASSERT_TRUE(log.emit(i, 0, 0, jr::LogSeverity::Trace));
    }
}

TEST(RtLogger, ResetClearsState) {
    jr::RtLogger<8> log;
    for (int i = 0; i < 5; ++i) {
        log.emit(i, 0, 0, jr::LogSeverity::Trace);
    }
    log.emit(99, 0, 0, jr::LogSeverity::Trace);
    EXPECT_GT(log.produced(), 0u);

    log.reset();
    EXPECT_EQ(log.produced(), 0u);
    EXPECT_EQ(log.consumed(), 0u);
    EXPECT_EQ(log.dropped(),  0u);
    EXPECT_TRUE(log.empty());
    EXPECT_FALSE(log.full());
}

// =====================================================================
// SPSC threading — single producer thread + single consumer thread
// =====================================================================

TEST(RtLogger, ConcurrentSpscRoundTripPreservesData) {
    constexpr std::size_t kCapacity = 128;
    constexpr uint64_t    kRecords  = 100'000;

    jr::RtLogger<kCapacity> log;

    std::atomic<uint64_t> consumed{0};
    std::atomic<uint64_t> mismatches{0};
    std::atomic<bool>     producer_done{false};

    std::thread consumer([&]{
        uint64_t expect = 0;
        jr::LogRecord rec;
        while (consumed.load(std::memory_order_relaxed) < kRecords) {
            if (log.drain(&rec)) {
                if (rec.timestamp_us != expect) {
                    mismatches.fetch_add(1, std::memory_order_relaxed);
                }
                ++expect;
                consumed.fetch_add(1, std::memory_order_relaxed);
            } else if (producer_done.load(std::memory_order_acquire) &&
                       log.empty()) {
                break;
            } else {
                std::this_thread::yield();
            }
        }
    });

    std::thread producer([&]{
        for (uint64_t i = 0; i < kRecords; ) {
            if (log.emit(i, 0, 0, jr::LogSeverity::Trace,
                         static_cast<int64_t>(i),
                         static_cast<int64_t>(-static_cast<int64_t>(i)))) {
                ++i;
            } else {
                std::this_thread::yield();
            }
        }
        producer_done.store(true, std::memory_order_release);
    });

    producer.join();
    consumer.join();

    EXPECT_EQ(consumed.load(),     kRecords);
    EXPECT_EQ(mismatches.load(),   0u);
    EXPECT_EQ(log.produced(),      kRecords);
    EXPECT_EQ(log.consumed(),      kRecords);
    // `dropped()` counts failed emit attempts (the producer retried on
    // back-pressure, so every record eventually reached the consumer).
    // No data loss; the counter is useful for diagnosing throughput
    // contention.  We just check it didn't blow up.
    EXPECT_LE(log.dropped(), kRecords)
        << "back-pressure retries must not exceed record count";
}

TEST(RtLogger, ProducerOverrunIncrementsDroppedWhenConsumerStarves) {
    constexpr std::size_t kCapacity = 8;
    constexpr uint64_t    kEmits    = 1000;
    jr::RtLogger<kCapacity> log;

    // Producer floods without retry — consumer never runs.
    for (uint64_t i = 0; i < kEmits; ++i) {
        log.emit(i, 0, 0, jr::LogSeverity::Trace);
    }
    EXPECT_EQ(log.produced(), kCapacity);
    EXPECT_EQ(log.dropped(),  kEmits - kCapacity);
}
