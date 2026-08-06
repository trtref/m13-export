// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Unit tests for BenchRunner state machine.
//
// @req SR-BEN-004

#include <gtest/gtest.h>

#include <chrono>
#include <thread>

#include "common/bench_runner.hpp"
#include "noop/noop_bench.hpp"

using jihad::bench::BenchContext;
using jihad::bench::BenchProgress;
using jihad::bench::BenchState;
using jihad::bench::Verdict;
using jihad::bench::noop::NoopBench;

namespace {

BenchContext make_ctx(const std::string& outdir, const std::string& run_id = "T-1") {
    BenchContext c;
    c.run_id            = run_id;
    c.unit_serial       = "TEST-0001";
    c.firmware_hash     = "deadbeef";
    c.toolchain_version = "test";
    c.output_dir        = outdir;
    c.timestamp_ms      = 0;
    return c;
}

}  // namespace

TEST(BenchRunnerLifecycle, IdleToDone) {
    char tmpl[] = "/tmp/jihad_bench_runner_XXXXXX";
    char* dir = mkdtemp(tmpl);
    ASSERT_NE(dir, nullptr);

    NoopBench bench(make_ctx(dir), 5);
    EXPECT_EQ(bench.state(), BenchState::Idle);

    Verdict v = bench.run();
    EXPECT_EQ(v, Verdict::Pass);
    EXPECT_EQ(bench.state(), BenchState::Done);
    EXPECT_EQ(bench.verdict(), Verdict::Pass);
}

TEST(BenchRunnerLifecycle, DoubleRunRejected) {
    char tmpl[] = "/tmp/jihad_bench_double_XXXXXX";
    char* dir = mkdtemp(tmpl);
    ASSERT_NE(dir, nullptr);

    NoopBench bench(make_ctx(dir), 3);
    EXPECT_EQ(bench.run(), Verdict::Pass);
    // Second call must be rejected — state already Done.
    EXPECT_EQ(bench.run(), Verdict::Abort);
}

TEST(BenchRunnerLifecycle, AbortBeforeStart) {
    char tmpl[] = "/tmp/jihad_bench_abort_XXXXXX";
    char* dir = mkdtemp(tmpl);
    ASSERT_NE(dir, nullptr);

    NoopBench bench(make_ctx(dir), 5);
    bench.request_abort();
    EXPECT_EQ(bench.run(), Verdict::Abort);
    EXPECT_EQ(bench.state(), BenchState::Aborted);
}

TEST(BenchRunnerLifecycle, ProgressMonotonic) {
    char tmpl[] = "/tmp/jihad_bench_prog_XXXXXX";
    char* dir = mkdtemp(tmpl);
    ASSERT_NE(dir, nullptr);

    NoopBench bench(make_ctx(dir), 100);

    // Run on background thread, sample progress.
    std::thread t([&] { bench.run(); });

    BenchProgress prev;
    bench.snapshot_progress(prev);
    while (bench.state() != BenchState::Done) {
        BenchProgress now;
        bench.snapshot_progress(now);
        EXPECT_GE(now.fraction, prev.fraction);
        prev = now;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    t.join();

    BenchProgress final;
    bench.snapshot_progress(final);
    EXPECT_FLOAT_EQ(final.fraction, 1.0f);
    EXPECT_EQ(final.state, BenchState::Done);
}
