// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-005

#include <atomic>
#include <thread>
#include <gtest/gtest.h>

#include "embedded/bus/ring_buffer.hpp"

using jihad::bus::RingBuffer;

TEST(RingBuffer, EmptyAtStart)
{
    RingBuffer<int, 8> rb;
    int v = 0;
    EXPECT_TRUE(rb.empty());
    EXPECT_FALSE(rb.pop(v));
}

TEST(RingBuffer, PushAndPop)
{
    RingBuffer<int, 8> rb;
    EXPECT_TRUE(rb.push(1));
    EXPECT_TRUE(rb.push(2));
    EXPECT_TRUE(rb.push(3));
    int v = 0;
    EXPECT_TRUE(rb.pop(v)); EXPECT_EQ(v, 1);
    EXPECT_TRUE(rb.pop(v)); EXPECT_EQ(v, 2);
    EXPECT_TRUE(rb.pop(v)); EXPECT_EQ(v, 3);
    EXPECT_TRUE(rb.empty());
}

TEST(RingBuffer, FullRejectsPush)
{
    RingBuffer<int, 4> rb;   // capacity 4 => holds 3 items max (one slot reserved)
    EXPECT_TRUE(rb.push(1));
    EXPECT_TRUE(rb.push(2));
    EXPECT_TRUE(rb.push(3));
    EXPECT_FALSE(rb.push(4));   // full
    int v;
    EXPECT_TRUE(rb.pop(v));
    EXPECT_TRUE(rb.push(4));    // free slot reopened
}

TEST(RingBuffer, ConcurrentSpsc)
{
    RingBuffer<int, 1024> rb;
    constexpr int N = 100000;
    std::atomic<bool> producer_done {false};
    int pushed = 0;
    int popped = 0;

    std::thread producer([&]{
        for (int i = 0; i < N; ++i) {
            while (!rb.push(i)) std::this_thread::yield();
            ++pushed;
        }
        producer_done.store(true);
    });

    std::thread consumer([&]{
        int v;
        while (popped < N) {
            if (rb.pop(v)) {
                EXPECT_EQ(v, popped);
                ++popped;
            } else if (producer_done.load() && rb.empty()) {
                break;
            }
        }
    });

    producer.join();
    consumer.join();
    EXPECT_EQ(pushed, N);
    EXPECT_EQ(popped, N);
}
