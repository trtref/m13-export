// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Smoke test for NoopBench — the R5.0 acceptance gate fixture.
//
// @req SR-BEN-001, SR-BEN-002, SR-BEN-004

#include <gtest/gtest.h>

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <string>

#include "noop/noop_bench.hpp"

using jihad::bench::BenchContext;
using jihad::bench::Verdict;
using jihad::bench::noop::NoopBench;

namespace {

std::string read_all(const std::string& path) {
    std::ifstream f(path, std::ios::binary);
    std::stringstream ss;
    ss << f.rdbuf();
    return ss.str();
}

BenchContext make_ctx(const std::string& outdir) {
    BenchContext c;
    c.run_id            = "TR-1";
    c.unit_serial       = "TEST-0001";
    c.firmware_hash     = "deadbeef";
    c.toolchain_version = "test";
    c.output_dir        = outdir;
    c.timestamp_ms      = 1715200000000;
    return c;
}

}  // namespace

TEST(NoopBench, ProducesCsvAndMetrics) {
    char tmpl[] = "/tmp/jihad_noop_XXXXXX";
    char* dir = mkdtemp(tmpl);
    ASSERT_NE(dir, nullptr);

    NoopBench bench(make_ctx(dir), 7);
    EXPECT_EQ(bench.run(), Verdict::Pass);

    std::string csv = read_all(bench.data_path());
    EXPECT_NE(csv.find("tick\n"), std::string::npos);
    EXPECT_NE(csv.find("0\n"), std::string::npos);
    EXPECT_NE(csv.find("6\n"), std::string::npos);
    // 7 rows + header = 8 newlines.
    std::size_t newlines = 0;
    for (char c : csv) if (c == '\n') ++newlines;
    EXPECT_EQ(newlines, 8u);

    std::string metrics = read_all(bench.metrics_path());
    EXPECT_NE(metrics.find("\"verdict\":\"PASS\""), std::string::npos);
    EXPECT_NE(metrics.find("\"row_count\":7"), std::string::npos);
    EXPECT_NE(metrics.find("\"thresholds\":[]"), std::string::npos);
}

TEST(NoopBench, DeterministicCsvBytes) {
    char tmpl1[] = "/tmp/jihad_noop_d1_XXXXXX";
    char tmpl2[] = "/tmp/jihad_noop_d2_XXXXXX";
    char* d1 = mkdtemp(tmpl1);
    char* d2 = mkdtemp(tmpl2);
    ASSERT_NE(d1, nullptr);
    ASSERT_NE(d2, nullptr);

    NoopBench a(make_ctx(d1), 25);
    NoopBench b(make_ctx(d2), 25);

    EXPECT_EQ(a.run(), Verdict::Pass);
    EXPECT_EQ(b.run(), Verdict::Pass);

    EXPECT_EQ(read_all(a.data_path()), read_all(b.data_path()))
        << "noop bench data.csv must be byte-identical across invocations";
}
