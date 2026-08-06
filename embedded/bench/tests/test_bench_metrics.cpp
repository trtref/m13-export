// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// Unit tests for percentile + threshold checks. Match numpy reference.
//
// @req SR-BEN-001, SR-BEN-003

#include <gtest/gtest.h>

#include <cmath>
#include <vector>

#include "common/bench_metrics.hpp"

using jihad::bench::MeanStd;
using jihad::bench::Relation;
using jihad::bench::Threshold;
using jihad::bench::Verdict;

TEST(BenchMetricsPercentile, Median) {
    std::vector<double> v{1, 2, 3, 4, 5};
    EXPECT_DOUBLE_EQ(jihad::bench::percentile(v, 0.5), 3.0);
}

TEST(BenchMetricsPercentile, P99LinearInterp) {
    std::vector<double> v;
    for (int i = 0; i < 1000; ++i) v.push_back(static_cast<double>(i));
    // numpy.quantile(np.arange(1000), 0.99) == 989.01
    EXPECT_NEAR(jihad::bench::percentile(v, 0.99), 989.01, 1e-9);
}

TEST(BenchMetricsPercentile, EdgeCases) {
    EXPECT_TRUE(std::isnan(jihad::bench::percentile(nullptr, 0, 0.5)));

    std::vector<double> single{42.0};
    EXPECT_DOUBLE_EQ(jihad::bench::percentile(single, 0.0), 42.0);
    EXPECT_DOUBLE_EQ(jihad::bench::percentile(single, 1.0), 42.0);

    // Quantile clamping
    std::vector<double> v{0, 1, 2, 3, 4};
    EXPECT_DOUBLE_EQ(jihad::bench::percentile(v, -0.1), 0.0);
    EXPECT_DOUBLE_EQ(jihad::bench::percentile(v, 1.5), 4.0);
}

TEST(BenchMetricsPercentile, NaNSinkAndIgnored) {
    std::vector<double> v{1, std::nan(""), 2, 3, std::nan(""), 4, 5};
    // Finite samples: {1,2,3,4,5} → median 3
    EXPECT_DOUBLE_EQ(jihad::bench::percentile(v, 0.5), 3.0);
}

TEST(BenchMetricsMeanStd, Basic) {
    std::vector<double> v{1, 2, 3, 4, 5};
    MeanStd r = jihad::bench::mean_std(v);
    EXPECT_DOUBLE_EQ(r.mean, 3.0);
    // population std of {1..5} = sqrt(2)
    EXPECT_NEAR(r.std, 1.4142135623730951, 1e-12);
    EXPECT_EQ(r.n, 5u);
}

TEST(BenchMetricsThreshold, LessThan) {
    Threshold t{"mpc_p99_ms", Relation::LessThan, 8.0, 0.0, 7.5, false, "ms"};
    EXPECT_TRUE(jihad::bench::check_threshold(t));
    EXPECT_TRUE(t.passed);

    t.measured = 8.0;
    EXPECT_FALSE(jihad::bench::check_threshold(t));

    t.measured = std::nan("");
    EXPECT_FALSE(jihad::bench::check_threshold(t));
}

TEST(BenchMetricsThreshold, InsideInclusive) {
    Threshold t{"voltage_v", Relation::InsideInclusive, 13.2, 17.4,
                14.0, false, "V"};
    EXPECT_TRUE(jihad::bench::check_threshold(t));

    t.measured = 13.0;
    EXPECT_FALSE(jihad::bench::check_threshold(t));

    t.measured = 17.5;
    EXPECT_FALSE(jihad::bench::check_threshold(t));
}

TEST(BenchMetricsThreshold, AggregateVerdict) {
    std::vector<Threshold> ts{
        {"a", Relation::LessThan, 10, 0, 5, false, "ms"},
        {"b", Relation::GreaterThan, 0, 0, 1, false, ""},
    };
    EXPECT_TRUE(jihad::bench::check_thresholds(ts));
    EXPECT_EQ(jihad::bench::thresholds_to_verdict(true), Verdict::Pass);

    ts[1].measured = -1;
    EXPECT_FALSE(jihad::bench::check_thresholds(ts));
    EXPECT_EQ(jihad::bench::thresholds_to_verdict(false), Verdict::Fail);
}

TEST(BenchMetricsThreshold, JsonRoundtripStable) {
    std::vector<Threshold> ts{
        {"latency_ms", Relation::LessThan, 100, 0, 42.5, true, "ms"},
        {"voltage_v", Relation::InsideInclusive, 13.2, 17.4, 14.0, true, "V"},
    };
    std::string j1 = jihad::bench::thresholds_to_json(ts);
    std::string j2 = jihad::bench::thresholds_to_json(ts);
    EXPECT_EQ(j1, j2) << "thresholds_to_json must be deterministic";

    EXPECT_NE(j1.find("\"name\":\"latency_ms\""), std::string::npos);
    EXPECT_NE(j1.find("\"relation\":\"lt\""), std::string::npos);
    EXPECT_NE(j1.find("\"passed\":true"), std::string::npos);
    EXPECT_NE(j1.find("\"relation\":\"inside\""), std::string::npos);
}
