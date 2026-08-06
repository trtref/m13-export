// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/common/bench_metrics.hpp
//
// Statistics helpers shared by every R5 bench:
//   * Percentile (p50, p95, p99, p99.9) computed on a sorted view —
//     no allocation in the hot path; caller owns the buffer.
//   * Threshold table → Verdict translator with name + value + bound.
//   * Deterministic output: same input → same percentile to the bit
//     (sort is stable by key, threshold ordering preserved).
//
// Determinism rules (per PENDING_PLAN.md §R5.0 + .windsurfrules Rule #5):
//   * float64 only; no FMA, no fast-math (enforced at the build level).
//   * std::sort with explicit comparator on doubles to avoid implementation
//     drift between libstdc++ versions on host vs. cross.
//   * Linear interpolation between adjacent samples — same on host
//     (Linux x86-64 / glibc) and Cortex-M7 / newlib.
//
// @req SR-BEN-001, SR-BEN-003

#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <string>
#include <string_view>
#include <vector>

#include "bench_runner.hpp"

namespace jihad::bench {

// ---------------------------------------------------------------------------
// Percentile — caller-owned span, sorted in place if `sort_in_place=true`.
// ---------------------------------------------------------------------------
//
// `samples` MUST be non-empty and finite. Returns NaN if either condition
// is violated.  Use `quantile` ∈ [0, 1].
//
// Linear interpolation between adjacent samples. Equivalent to numpy's
// `np.quantile(..., interpolation='linear')` and to scipy's default —
// the formula is reproduced here so we do not depend on either at the
// target.
double percentile(double* samples, std::size_t n, double quantile,
                  bool sort_in_place = true) noexcept;

// Convenience: percentile over a std::vector (allocates only the vector).
inline double percentile(std::vector<double>& v, double q,
                         bool sort_in_place = true) noexcept {
    return percentile(v.data(), v.size(), q, sort_in_place);
}

// ---------------------------------------------------------------------------
// Mean + standard deviation (population, divisor = N). NaN-safe.
// ---------------------------------------------------------------------------
struct MeanStd {
    double mean{0.0};
    double std{0.0};
    std::size_t n{0};
};

MeanStd mean_std(const double* samples, std::size_t n) noexcept;

inline MeanStd mean_std(const std::vector<double>& v) noexcept {
    return mean_std(v.data(), v.size());
}

// ---------------------------------------------------------------------------
// Threshold check — name + measured + bound + relation → pass/fail.
// ---------------------------------------------------------------------------
enum class Relation : uint8_t {
    LessThan = 0,        // measured <  bound  → pass
    LessThanOrEqual,     // measured <= bound  → pass
    GreaterThan,         // measured >  bound  → pass
    GreaterThanOrEqual,  // measured >= bound  → pass
    InsideInclusive,     // bound[0] <= measured <= bound[1]
};

struct Threshold {
    std::string name;          // e.g. "mpc_p99_ms"
    Relation relation;
    double bound_low;          // primary bound for non-Inside relations
    double bound_high{0.0};    // upper bound for InsideInclusive
    double measured{0.0};      // populated by analyze()
    bool   passed{false};      // populated by check()
    std::string units;         // e.g. "ms", "deg", "g"
};

// Check a single threshold; mutates `t.passed` and returns it.
bool check_threshold(Threshold& t) noexcept;

// Check a list of thresholds; returns true iff every entry passes.
bool check_thresholds(std::vector<Threshold>& ts) noexcept;

// Translate an aggregate threshold result into a Verdict.
inline Verdict thresholds_to_verdict(bool all_passed) noexcept {
    return all_passed ? Verdict::Pass : Verdict::Fail;
}

// ---------------------------------------------------------------------------
// Threshold serialiser — emits a stable JSON-friendly form.
// Caller appends the produced string directly to a metrics.json buffer.
// ---------------------------------------------------------------------------
std::string thresholds_to_json(const std::vector<Threshold>& ts);

// ---------------------------------------------------------------------------
// Stable comparator (NaN treated as +inf so it sinks to the end).
// Used internally by `percentile` to make the sort behaviour identical
// across implementations.
// ---------------------------------------------------------------------------
struct StableLess {
    bool operator()(double a, double b) const noexcept {
        // a < b, with NaN > everything else (sinks to end).
        if (a != a) return false;       // NaN is not less than anything
        if (b != b) return true;        // anything is less than NaN
        return a < b;
    }
};

}  // namespace jihad::bench
