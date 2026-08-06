// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/noop/noop_bench.hpp
//
// "Noop" reference bench — exists solely to validate the R5.0
// infrastructure (BenchRunner lifecycle, CsvWriter determinism, Ed25519
// signing path) before any real test is implemented.
//
// Acceptance gate (PENDING_PLAN.md §R5.0):
//   `jihad-bench run --test noop --unit TEST-0001 --out /tmp/noop`
//   produces:
//     - data.csv with one column `tick` and N rows (N=10 by default)
//     - metrics.json with verdict=PASS and an empty thresholds array
//     - Ed25519 detached signature
//
// @req SR-BEN-001, SR-BEN-002, SR-BEN-003, SR-BEN-004

#pragma once

#include <cstddef>
#include <string>
#include <string_view>

#include "common/bench_runner.hpp"

namespace jihad::bench::noop {

class NoopBench : public BenchRunner {
public:
    explicit NoopBench(const BenchContext& ctx, std::size_t row_count = 10) noexcept
        : BenchRunner(ctx), row_count_(row_count) {}

    std::string_view bench_name() const noexcept override { return "noop"; }

    bool init() noexcept override;
    void capture() noexcept override;
    void analyze() noexcept override;
    Verdict build_verdict() noexcept override;

    // Accessors for tests.
    std::size_t row_count() const noexcept { return row_count_; }
    const std::string& data_path() const noexcept { return data_path_; }
    const std::string& metrics_path() const noexcept { return metrics_path_; }

private:
    std::size_t row_count_;
    std::string data_path_;
    std::string metrics_path_;
    bool capture_ok_{false};
};

}  // namespace jihad::bench::noop
