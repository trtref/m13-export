// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/noop/noop_bench.cpp
//
// Reference implementation. Produces a deterministic single-column CSV
// and an empty thresholds metrics.json. Used by the dispatcher CI gate.
//
// @req SR-BEN-001, SR-BEN-002, SR-BEN-004

#include "noop/noop_bench.hpp"

#include <cstdio>
#include <fstream>
#include <vector>

#include "common/bench_csv_writer.hpp"
#include "common/bench_metrics.hpp"

namespace jihad::bench::noop {

bool NoopBench::init() noexcept {
    if (context().output_dir.empty()) return false;
    data_path_    = context().output_dir + "/data.csv";
    metrics_path_ = context().output_dir + "/metrics.json";
    set_progress(0.05f, 0, "init");
    return true;
}

void NoopBench::capture() noexcept {
    CsvWriter w(data_path_, {"tick"}, /*precision=*/17);
    if (!w.ok()) {
        capture_ok_ = false;
        return;
    }
    for (std::size_t i = 0; i < row_count_; ++i) {
        if (abort_requested()) return;
        if (!w.write_row_doubles({static_cast<double>(i)})) {
            capture_ok_ = false;
            w.close();
            return;
        }
        const float frac = 0.05f +
            0.85f * (static_cast<float>(i + 1) /
                     static_cast<float>(row_count_));
        set_progress(frac, static_cast<std::int64_t>(i + 1), "capturing");
    }
    capture_ok_ = w.flush() && w.close();
}

void NoopBench::analyze() noexcept {
    // No thresholds for noop — verdict is purely "did capture succeed".
    std::vector<Threshold> empty;
    std::string body = "{\"bench\":\"noop\",\"verdict\":\"";
    body += capture_ok_ ? "PASS" : "FAIL";
    body += "\",\"row_count\":";
    char num[24];
    std::snprintf(num, sizeof(num), "%zu", row_count_);
    body += num;
    body += ",\"thresholds\":";
    body += thresholds_to_json(empty);
    body += "}\n";

    std::ofstream f(metrics_path_, std::ios::binary | std::ios::trunc);
    if (!f) return;
    f.write(body.data(), static_cast<std::streamsize>(body.size()));
}

Verdict NoopBench::build_verdict() noexcept {
    return capture_ok_ ? Verdict::Pass : Verdict::Fail;
}

}  // namespace jihad::bench::noop
