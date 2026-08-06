// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// @req SR-HAL-005

#include <atomic>
#include <gtest/gtest.h>

#include "embedded/bus/message_bus.hpp"

using jihad::bus::MessageBus;

struct TempEvent { double celsius; };
struct PingEvent { int seq; };

TEST(MessageBus, SubscribePublish)
{
    MessageBus bus;
    int hits = 0;
    bus.subscribe<TempEvent>([&](const TempEvent& e) {
        EXPECT_DOUBLE_EQ(e.celsius, 25.5);
        ++hits;
    });
    bus.publish(TempEvent{25.5});
    bus.publish(TempEvent{25.5});
    EXPECT_EQ(hits, 2);
}

TEST(MessageBus, MultipleHandlers)
{
    MessageBus bus;
    int a = 0, b = 0;
    bus.subscribe<PingEvent>([&](const PingEvent& e) { a += e.seq; });
    bus.subscribe<PingEvent>([&](const PingEvent& e) { b += e.seq; });
    bus.publish(PingEvent{1});
    bus.publish(PingEvent{2});
    EXPECT_EQ(a, 3);
    EXPECT_EQ(b, 3);
}

TEST(MessageBus, Unsubscribe)
{
    MessageBus bus;
    int hits = 0;
    auto id = bus.subscribe<PingEvent>([&](const PingEvent&) { ++hits; });
    bus.publish(PingEvent{1});
    bus.unsubscribe<PingEvent>(id);
    bus.publish(PingEvent{2});
    EXPECT_EQ(hits, 1);
}

TEST(MessageBus, DistinctTypeRouting)
{
    MessageBus bus;
    int t = 0, p = 0;
    bus.subscribe<TempEvent>([&](const TempEvent&) { ++t; });
    bus.subscribe<PingEvent>([&](const PingEvent&) { ++p; });
    bus.publish(TempEvent{0});
    bus.publish(PingEvent{0});
    EXPECT_EQ(t, 1);
    EXPECT_EQ(p, 1);
}
