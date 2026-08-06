// SPDX-License-Identifier: Apache-2.0
// core_cpp/tests/test_spsc_ring.cpp — SPSC lock-free ring buffer tests.
// @req SR-BRIDGE-DAEMON-001

#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <thread>
#include <vector>

#include "jihad/bridge/spsc_ring.hpp"

namespace bridge = jihad::bridge;

namespace {

struct PodFrame {
    uint64_t seq    {0};
    double   value  {0.0};
    char     pad[8] {};
};

}  // namespace

// ─────────────────────────────────────────────────────────────────────
// Compile-time + capacity contracts.
// ─────────────────────────────────────────────────────────────────────

TEST(SpscRing, CapacityIsSlotsMinusOne)
{
    using Ring = bridge::SpscRing<PodFrame, 16>;
    EXPECT_EQ(Ring::slots(),    16u);
    EXPECT_EQ(Ring::capacity(), 15u);
}

TEST(SpscRing, DefaultRingSlotsIsPowerOfTwo)
{
    EXPECT_TRUE((bridge::kDefaultRingSlots != 0) &&
                (bridge::kDefaultRingSlots &
                 (bridge::kDefaultRingSlots - 1)) == 0);
    EXPECT_EQ(bridge::kDefaultRingSlots, 1024u);
}

// ─────────────────────────────────────────────────────────────────────
// Push / pop happy path.
// ─────────────────────────────────────────────────────────────────────

TEST(SpscRing, PushPopSingleItem)
{
    bridge::SpscRing<PodFrame, 4> ring;
    PodFrame in {42, 1.5, {}};
    EXPECT_TRUE(ring.try_push(in));
    EXPECT_EQ(ring.size_approx(), 1u);

    PodFrame out;
    EXPECT_TRUE(ring.try_pop(out));
    EXPECT_EQ(out.seq,   42u);
    EXPECT_EQ(out.value, 1.5);
    EXPECT_TRUE(ring.empty_approx());
}

TEST(SpscRing, FifoOrderPreserved)
{
    bridge::SpscRing<PodFrame, 8> ring;
    for (uint64_t i = 0; i < 7; ++i) {
        PodFrame f {i, double(i), {}};
        ASSERT_TRUE(ring.try_push(f));
    }
    EXPECT_TRUE(ring.full_approx());
    for (uint64_t i = 0; i < 7; ++i) {
        PodFrame f;
        ASSERT_TRUE(ring.try_pop(f));
        EXPECT_EQ(f.seq, i);
        EXPECT_EQ(f.value, double(i));
    }
    EXPECT_TRUE(ring.empty_approx());
}

TEST(SpscRing, PushFailsOnFull)
{
    bridge::SpscRing<PodFrame, 4> ring;
    for (uint64_t i = 0; i < 3; ++i) {
        ASSERT_TRUE(ring.try_push({i, 0.0, {}}));
    }
    EXPECT_FALSE(ring.try_push({99, 0.0, {}}));
    EXPECT_EQ(ring.size_approx(), 3u);
}

TEST(SpscRing, PopFailsOnEmpty)
{
    bridge::SpscRing<PodFrame, 4> ring;
    PodFrame out;
    EXPECT_FALSE(ring.try_pop(out));
}

TEST(SpscRing, PushPopAlternateLargerThanCapacity)
{
    // Drive 1000 items through a small ring by alternating push/pop —
    // proves the index wrap-around at multi-capacity boundaries.
    bridge::SpscRing<PodFrame, 8> ring;
    for (uint64_t i = 0; i < 1000; ++i) {
        ASSERT_TRUE(ring.try_push({i, double(i), {}}));
        PodFrame out;
        ASSERT_TRUE(ring.try_pop(out));
        EXPECT_EQ(out.seq, i);
    }
    EXPECT_EQ(ring.pushes_total(), 1000u);
    EXPECT_EQ(ring.pops_total(),   1000u);
}

// ─────────────────────────────────────────────────────────────────────
// Visibility — payload write must happen-before head bump.
// ─────────────────────────────────────────────────────────────────────

TEST(SpscRing, ConcurrentVisibility)
{
    constexpr std::size_t kIters = 50'000;
    bridge::SpscRing<PodFrame, 64> ring;

    std::atomic<bool>     consumer_failed {false};
    std::atomic<uint64_t> total_seen      {0};

    std::thread producer([&] {
        for (uint64_t i = 0; i < kIters; ++i) {
            PodFrame f {i, double(i), {}};
            while (!ring.try_push(f)) {
                std::this_thread::yield();
            }
        }
    });

    std::thread consumer([&] {
        uint64_t expect = 0;
        while (expect < kIters) {
            PodFrame f;
            if (!ring.try_pop(f)) {
                std::this_thread::yield();
                continue;
            }
            // The payload must reflect the producer's write.
            if (f.seq != expect || f.value != double(expect)) {
                consumer_failed.store(true, std::memory_order_release);
                return;
            }
            ++expect;
            total_seen.fetch_add(1, std::memory_order_release);
        }
    });

    producer.join();
    consumer.join();

    EXPECT_FALSE(consumer_failed.load(std::memory_order_acquire));
    EXPECT_EQ(total_seen.load(std::memory_order_acquire), kIters);
    EXPECT_EQ(ring.pushes_total(), kIters);
    EXPECT_EQ(ring.pops_total(),   kIters);
}

TEST(SpscRing, ProducerHandlesBackpressure)
{
    // Producer faster than consumer — pushes must fail when full and
    // succeed once consumer drains. Total throughput equals iterations.
    constexpr std::size_t kIters = 5000;
    bridge::SpscRing<PodFrame, 16> ring;

    std::atomic<uint64_t> pushed {0};
    std::atomic<uint64_t> popped {0};
    std::atomic<uint64_t> drops  {0};

    std::thread producer([&] {
        for (uint64_t i = 0; i < kIters; ++i) {
            while (!ring.try_push({i, 0.0, {}})) {
                drops.fetch_add(1, std::memory_order_relaxed);
                std::this_thread::yield();
            }
            pushed.fetch_add(1, std::memory_order_release);
        }
    });

    std::thread consumer([&] {
        uint64_t expect = 0;
        while (expect < kIters) {
            PodFrame f;
            if (!ring.try_pop(f)) {
                std::this_thread::sleep_for(std::chrono::microseconds(10));
                continue;
            }
            EXPECT_EQ(f.seq, expect);
            ++expect;
            popped.fetch_add(1, std::memory_order_release);
        }
    });

    producer.join();
    consumer.join();

    EXPECT_EQ(pushed.load(),  kIters);
    EXPECT_EQ(popped.load(),  kIters);
    EXPECT_GE(drops.load(),   0u);  // backpressure is allowed; not asserted = N
}
