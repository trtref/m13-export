// SPDX-License-Identifier: Apache-2.0
// test_rt_clock_seqlock.cpp — Phase 7 unit tests for clock + Seqlock.
// @req SR-TIM-001 @req SR-TIM-002

#include <gtest/gtest.h>

#include <atomic>
#include <functional>
#include <thread>

#include "jihad/rt/clock.hpp"
#include "jihad/rt/seqlock.hpp"
#include "jihad/rt/shared_state.hpp"

using namespace jihad::rt;

// ---------------------------------------------------------------------------
// Clock
// ---------------------------------------------------------------------------
TEST(RtClock, Monotonic_NeverDecreases) {
    auto& clk = steady_clock();
    Timestamp_us prev = clk.now_us();
    for (int i = 0; i < 100'000; ++i) {
        Timestamp_us now = clk.now_us();
        ASSERT_GE(now, prev);
        prev = now;
    }
}

TEST(RtClock, Resolution_AtMost1us) {
    EXPECT_LE(steady_clock().resolution_ns(), 1000u);
}

TEST(RtClock, SleepUntil_LandsAfterDeadline) {
    auto& clk = steady_clock();
    Timestamp_us t0       = clk.now_us();
    Timestamp_us deadline = t0 + 1000;     // +1 ms
    EXPECT_TRUE(clk.sleep_until(deadline));
    Timestamp_us t1 = clk.now_us();
    EXPECT_GE(t1, deadline);
    // Generous upper bound — CI may exhibit large jitter.
    EXPECT_LT(t1 - deadline, 5'000u);
}

TEST(RtClock, FromHzHelper) {
    EXPECT_EQ(from_hz(1000), 1000u);   // 1 kHz → 1 ms
    EXPECT_EQ(from_hz(200),  5000u);   // 200 Hz → 5 ms
    EXPECT_EQ(from_hz(50),   20'000u); // 50 Hz → 20 ms
    EXPECT_EQ(from_hz(0),    0u);
}

// ---------------------------------------------------------------------------
// Seqlock — single-threaded
// ---------------------------------------------------------------------------
struct PodPayload {
    uint64_t seq;
    double   x[4];
};

TEST(RtSeqlock, RoundTrip) {
    Seqlock<PodPayload> lock;
    PodPayload in {42, {1.0, 2.0, 3.0, 4.0}};
    lock.store(in);

    PodPayload out{};
    EXPECT_TRUE(lock.load(out));
    EXPECT_EQ(out.seq, 42u);
    EXPECT_DOUBLE_EQ(out.x[0], 1.0);
    EXPECT_DOUBLE_EQ(out.x[3], 4.0);
}

TEST(RtSeqlock, VersionAdvances) {
    Seqlock<PodPayload> lock;
    PodPayload p {};
    EXPECT_EQ(lock.version(), 0u);
    lock.store(p);
    EXPECT_EQ(lock.version(), 2u);
    lock.store(p);
    EXPECT_EQ(lock.version(), 4u);
}

TEST(RtSeqlock, ConcurrentReadersGetConsistentSnapshot) {
    Seqlock<PodPayload> lock;
    PodPayload initial {0, {0.0, 1.0, 2.0, 3.0}};
    lock.store(initial);

    constexpr size_t kPublications = 200'000;
    std::atomic<bool>   start       {false};
    std::atomic<bool>   writer_done {false};
    std::atomic<size_t> ready       {0};
    std::atomic<size_t> writer_runs {0};
    std::atomic<size_t> ok_r1       {0};
    std::atomic<size_t> ok_r2       {0};
    std::atomic<size_t> bad         {0};

    std::thread writer([&] {
        ready.fetch_add(1, std::memory_order_release);
        while (!start.load(std::memory_order_acquire)) {
            std::this_thread::yield();
        }
        PodPayload p {};
        for (size_t i = 1; i <= kPublications; ++i) {
            p.seq = i;
            for (size_t k = 0; k < 4; ++k) {
                p.x[k] = static_cast<double>(i + k);
            }
            lock.store(p);
            writer_runs.fetch_add(1, std::memory_order_relaxed);
            if ((i & 0xFFu) == 0u) std::this_thread::yield();
        }
        writer_done.store(true, std::memory_order_release);
    });

    auto reader_fn = [&](std::atomic<size_t>& ok) {
        ready.fetch_add(1, std::memory_order_release);
        while (!start.load(std::memory_order_acquire)) {
            std::this_thread::yield();
        }
        PodPayload p {};
        while (!writer_done.load(std::memory_order_acquire)) {
            if (lock.load(p)) {
                // Consistency check — every field of the same record encodes
                // the same `i` in `seq` and `seq+k` in x[k].
                bool consistent = true;
                for (size_t k = 0; k < 4; ++k) {
                    if (p.x[k] != static_cast<double>(p.seq + k)) {
                        consistent = false;
                        break;
                    }
                }
                (consistent ? ok : bad).fetch_add(1);
            }
        }

        // A reader may be descheduled for the complete writer burst under
        // TSan or a loaded CI host.  Take one final stable snapshot so this
        // test proves the consistency contract without turning scheduler
        // throughput into a correctness requirement.
        if (lock.load(p)) {
            bool consistent = true;
            for (size_t k = 0; k < 4; ++k) {
                if (p.x[k] != static_cast<double>(p.seq + k)) {
                    consistent = false;
                    break;
                }
            }
            (consistent ? ok : bad).fetch_add(1);
        }
    };

    std::thread r1(reader_fn, std::ref(ok_r1));
    std::thread r2(reader_fn, std::ref(ok_r2));

    while (ready.load(std::memory_order_acquire) != 3u) {
        std::this_thread::yield();
    }
    start.store(true, std::memory_order_release);
    writer.join(); r1.join(); r2.join();

    EXPECT_EQ(writer_runs.load(), kPublications);
    EXPECT_GT(ok_r1.load(), 0u);
    EXPECT_GT(ok_r2.load(), 0u);
    EXPECT_EQ(bad.load(), 0u);
}

// ---------------------------------------------------------------------------
// SharedState (Publisher / Reader)
// ---------------------------------------------------------------------------
TEST(RtSharedState, PublisherReader_RoundTrip) {
    Publisher<PodPayload> pub;
    Reader<PodPayload>    rd = pub.make_reader();

    EXPECT_EQ(rd.version(), 0u);

    PodPayload in {7, {0.5, 1.5, 2.5, 3.5}};
    pub.publish(in);

    PodPayload out {};
    ASSERT_TRUE(rd.read(out));
    EXPECT_EQ(out.seq, 7u);
    EXPECT_DOUBLE_EQ(out.x[2], 2.5);
    EXPECT_EQ(rd.version(), 2u);
    EXPECT_EQ(rd.read_failures(), 0u);
}
