// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// embedded/fc_stub/tests/test_command_ack_emitter.cpp — GTest suite
// for the host-side stub Flight Computer (J-R5.12.12).
//
// Coverage: happy path, NACK injection, ExecFail injection, multiple
// commands, transport sink FIFO ordering, timestamp monotonicity.
//
// @req SR-CMD-008

#include "jihad/fc_stub/command_ack_emitter.hpp"

#include <gtest/gtest.h>

#include <memory>
#include <thread>
#include <vector>

using namespace jihad::fc_stub;

namespace {

constexpr std::int64_t kT0 = 1'700'000'000'000'000LL;  // ns since epoch

std::shared_ptr<MemoryTransportSink> make_sink() {
    return std::make_shared<MemoryTransportSink>();
}

}  // namespace

// ---------------------------------------------------------------------------
// Happy path — 3 frames per command, correct order, correct kinds.
// ---------------------------------------------------------------------------
TEST(FcStubAckEmitter, HappyPathEmitsThreeFrames) {
    auto sink = make_sink();
    FcStubAckEmitter emitter(sink);

    std::size_t n = emitter.process(/*seq_id=*/42, /*host_clock_ns=*/kT0);
    EXPECT_EQ(n, 3u);
    EXPECT_EQ(sink->size(), 3u);
    EXPECT_EQ(emitter.frames_emitted(), 3u);

    auto f1 = sink->pop();
    auto f2 = sink->pop();
    auto f3 = sink->pop();
    ASSERT_TRUE(f1 && f2 && f3);

    EXPECT_EQ(f1->kind, AckKind::Ack);
    EXPECT_EQ(f2->kind, AckKind::ExecStart);
    EXPECT_EQ(f3->kind, AckKind::ExecDone);

    EXPECT_EQ(f1->seq_id, 42u);
    EXPECT_EQ(f2->seq_id, 42u);
    EXPECT_EQ(f3->seq_id, 42u);

    // Timestamps strictly increasing.
    EXPECT_LT(f1->timestamp_ns, f2->timestamp_ns);
    EXPECT_LT(f2->timestamp_ns, f3->timestamp_ns);

    // Each frame timestamp = kT0 + cumulative configured latency.
    auto cfg = emitter.config();
    EXPECT_EQ(f1->timestamp_ns, kT0 + cfg.ack_latency.count());
    EXPECT_EQ(f2->timestamp_ns,
              kT0 + cfg.ack_latency.count() + cfg.exec_start_latency.count());
    EXPECT_EQ(f3->timestamp_ns,
              kT0 + cfg.ack_latency.count() + cfg.exec_start_latency.count()
                  + cfg.exec_done_latency.count());
}

// ---------------------------------------------------------------------------
// NACK injection — one-shot, only emits a Nack frame, then resets.
// ---------------------------------------------------------------------------
TEST(FcStubAckEmitter, NackInjectionIsOneShot) {
    auto sink = make_sink();
    FcStubConfig cfg;
    cfg.next_nack_reason = "thrust_command_out_of_range";
    FcStubAckEmitter emitter(sink, cfg);

    std::size_t n = emitter.process(/*seq_id=*/1, /*host_clock_ns=*/kT0);
    EXPECT_EQ(n, 1u);
    EXPECT_EQ(sink->size(), 1u);

    auto f = sink->pop();
    ASSERT_TRUE(f);
    EXPECT_EQ(f->kind, AckKind::Nack);
    EXPECT_EQ(f->seq_id, 1u);
    EXPECT_EQ(f->reason, "thrust_command_out_of_range");

    // Latch cleared — next command is happy path again.
    EXPECT_FALSE(emitter.config().next_nack_reason.has_value());
    std::size_t n2 = emitter.process(/*seq_id=*/2, /*host_clock_ns=*/kT0);
    EXPECT_EQ(n2, 3u);
    EXPECT_EQ(sink->size(), 3u);
}

// ---------------------------------------------------------------------------
// ExecFail injection — happy Ack + ExecStart, then ExecFail (not ExecDone).
// ---------------------------------------------------------------------------
TEST(FcStubAckEmitter, ExecFailInjectionEmitsAckExecStartExecFail) {
    auto sink = make_sink();
    FcStubConfig cfg;
    cfg.next_exec_fail_reason = "sensor_health_degraded_mid_burn";
    FcStubAckEmitter emitter(sink, cfg);

    std::size_t n = emitter.process(/*seq_id=*/7, /*host_clock_ns=*/kT0);
    EXPECT_EQ(n, 3u);
    EXPECT_EQ(sink->size(), 3u);

    auto f1 = sink->pop();
    auto f2 = sink->pop();
    auto f3 = sink->pop();
    ASSERT_TRUE(f1 && f2 && f3);

    EXPECT_EQ(f1->kind, AckKind::Ack);
    EXPECT_EQ(f2->kind, AckKind::ExecStart);
    EXPECT_EQ(f3->kind, AckKind::ExecFail);
    EXPECT_EQ(f3->reason, "sensor_health_degraded_mid_burn");

    // Latch cleared.
    EXPECT_FALSE(emitter.config().next_exec_fail_reason.has_value());
}

// ---------------------------------------------------------------------------
// Multiple commands — frames preserve FIFO ordering per command.
// ---------------------------------------------------------------------------
TEST(FcStubAckEmitter, MultipleCommandsPreserveOrder) {
    auto sink = make_sink();
    FcStubAckEmitter emitter(sink);

    emitter.process(/*seq_id=*/100, /*host_clock_ns=*/kT0);
    emitter.process(/*seq_id=*/101, /*host_clock_ns=*/kT0 + 1'000'000'000);

    EXPECT_EQ(sink->size(), 6u);
    EXPECT_EQ(emitter.frames_emitted(), 6u);

    std::vector<CommandAckFrame> frames;
    while (auto f = sink->pop()) {
        frames.push_back(*f);
    }
    ASSERT_EQ(frames.size(), 6u);

    // First 3 frames belong to seq_id=100, next 3 to seq_id=101.
    EXPECT_EQ(frames[0].seq_id, 100u);
    EXPECT_EQ(frames[1].seq_id, 100u);
    EXPECT_EQ(frames[2].seq_id, 100u);
    EXPECT_EQ(frames[3].seq_id, 101u);
    EXPECT_EQ(frames[4].seq_id, 101u);
    EXPECT_EQ(frames[5].seq_id, 101u);

    // Kinds in order: Ack, ExecStart, ExecDone, Ack, ExecStart, ExecDone.
    EXPECT_EQ(frames[0].kind, AckKind::Ack);
    EXPECT_EQ(frames[1].kind, AckKind::ExecStart);
    EXPECT_EQ(frames[2].kind, AckKind::ExecDone);
    EXPECT_EQ(frames[3].kind, AckKind::Ack);
    EXPECT_EQ(frames[4].kind, AckKind::ExecStart);
    EXPECT_EQ(frames[5].kind, AckKind::ExecDone);

    // Frame 4 (seq 101 Ack) timestamp > frame 3 (seq 100 ExecDone)
    // because the host clock advanced by 1 s between commands.
    EXPECT_GT(frames[3].timestamp_ns, frames[2].timestamp_ns);
}

// ---------------------------------------------------------------------------
// Custom latency config — frames respect overridden timings.
// ---------------------------------------------------------------------------
TEST(FcStubAckEmitter, CustomLatencyConfigPropagates) {
    auto sink = make_sink();
    FcStubConfig cfg;
    cfg.ack_latency        = std::chrono::milliseconds(1);
    cfg.exec_start_latency = std::chrono::milliseconds(2);
    cfg.exec_done_latency  = std::chrono::milliseconds(3);
    FcStubAckEmitter emitter(sink, cfg);

    emitter.process(/*seq_id=*/9, /*host_clock_ns=*/0);

    auto f1 = sink->pop();
    auto f2 = sink->pop();
    auto f3 = sink->pop();
    ASSERT_TRUE(f1 && f2 && f3);

    EXPECT_EQ(f1->timestamp_ns, 1'000'000LL);
    EXPECT_EQ(f2->timestamp_ns, 1'000'000LL + 2'000'000LL);
    EXPECT_EQ(f3->timestamp_ns, 1'000'000LL + 2'000'000LL + 3'000'000LL);
}

// ---------------------------------------------------------------------------
// Empty sink pop is safe.
// ---------------------------------------------------------------------------
TEST(MemoryTransportSink, PopEmptyReturnsNullopt) {
    MemoryTransportSink sink;
    EXPECT_FALSE(sink.pop().has_value());
    EXPECT_EQ(sink.size(), 0u);
}

// ---------------------------------------------------------------------------
// Sink is thread-safe — multiple producers don't corrupt the deque.
// ---------------------------------------------------------------------------
TEST(MemoryTransportSink, ConcurrentSendsAreSerialized) {
    auto sink = std::make_shared<MemoryTransportSink>();
    constexpr int kNThreads = 4;
    constexpr int kPerThread = 100;

    std::vector<std::thread> threads;
    for (int t = 0; t < kNThreads; ++t) {
        threads.emplace_back([sink, t] {
            for (int i = 0; i < kPerThread; ++i) {
                CommandAckFrame f;
                f.seq_id = static_cast<std::uint64_t>(t * 1000 + i);
                f.kind = AckKind::Ack;
                f.timestamp_ns = static_cast<std::int64_t>(i);
                sink->send(f);
            }
        });
    }
    for (auto& th : threads) {
        th.join();
    }

    EXPECT_EQ(sink->size(),
              static_cast<std::size_t>(kNThreads * kPerThread));
}

// ---------------------------------------------------------------------------
// NACK injection then ExecFail injection — both latches independent.
// ---------------------------------------------------------------------------
TEST(FcStubAckEmitter, LatchesAreIndependentAcrossCommands) {
    auto sink = make_sink();
    FcStubAckEmitter emitter(sink);

    // Command 1 — NACK injection.
    emitter.config().next_nack_reason = "test_nack";
    emitter.process(/*seq_id=*/1, /*host_clock_ns=*/kT0);
    EXPECT_EQ(sink->size(), 1u);
    sink->pop();  // drop the nack

    // Command 2 — happy path.
    emitter.process(/*seq_id=*/2, /*host_clock_ns=*/kT0);
    EXPECT_EQ(sink->size(), 3u);
    while (sink->pop()) {}

    // Command 3 — ExecFail injection.
    emitter.config().next_exec_fail_reason = "test_fail";
    emitter.process(/*seq_id=*/3, /*host_clock_ns=*/kT0);
    EXPECT_EQ(sink->size(), 3u);
    sink->pop();
    sink->pop();
    auto f3 = sink->pop();
    ASSERT_TRUE(f3);
    EXPECT_EQ(f3->kind, AckKind::ExecFail);
    EXPECT_EQ(f3->reason, "test_fail");

    EXPECT_EQ(emitter.frames_emitted(), 1u + 3u + 3u);
}
