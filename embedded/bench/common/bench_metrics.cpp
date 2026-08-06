// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
// embedded/bench/common/bench_metrics.cpp
//
// Implementation of percentile + mean_std + threshold checks.
//
// Determinism: matches numpy.quantile(..., interpolation='linear') for
// finite input. NaN policy: sinks to end via StableLess; if any sample
// is NaN after sort, the percentile is computed over the finite prefix
// only. If ALL samples are NaN the result is NaN.
//
// @req SR-BEN-001

#include "bench_metrics.hpp"

#include <cmath>
#include <cstdio>
#include <sstream>

namespace jihad::bench {

double percentile(double* samples, std::size_t n, double quantile,
                  bool sort_in_place) noexcept {
    if (samples == nullptr || n == 0) {
        return std::nan("");
    }
    if (quantile < 0.0) quantile = 0.0;
    if (quantile > 1.0) quantile = 1.0;

    if (sort_in_place) {
        std::sort(samples, samples + n, StableLess{});
    }

    // Find the finite prefix (NaNs are at the end after StableLess).
    std::size_t finite_n = n;
    while (finite_n > 0 && std::isnan(samples[finite_n - 1])) {
        --finite_n;
    }
    if (finite_n == 0) return std::nan("");
    if (finite_n == 1) return samples[0];

    // Linear interpolation, matching numpy default.
    const double idx = quantile * static_cast<double>(finite_n - 1);
    const std::size_t lo = static_cast<std::size_t>(idx);
    const std::size_t hi = lo + 1 < finite_n ? lo + 1 : lo;
    const double frac = idx - static_cast<double>(lo);

    return samples[lo] * (1.0 - frac) + samples[hi] * frac;
}

MeanStd mean_std(const double* samples, std::size_t n) noexcept {
    MeanStd r{};
    if (samples == nullptr || n == 0) {
        r.mean = std::nan("");
        r.std  = std::nan("");
        return r;
    }

    double sum = 0.0;
    std::size_t finite_n = 0;
    for (std::size_t i = 0; i < n; ++i) {
        if (std::isnan(samples[i])) continue;
        sum += samples[i];
        ++finite_n;
    }
    if (finite_n == 0) {
        r.mean = std::nan("");
        r.std  = std::nan("");
        return r;
    }
    r.n = finite_n;
    r.mean = sum / static_cast<double>(finite_n);

    // Population std (divisor = N) — deterministic, matches numpy.std default.
    double sq = 0.0;
    for (std::size_t i = 0; i < n; ++i) {
        if (std::isnan(samples[i])) continue;
        const double d = samples[i] - r.mean;
        sq += d * d;
    }
    r.std = std::sqrt(sq / static_cast<double>(finite_n));
    return r;
}

bool check_threshold(Threshold& t) noexcept {
    const double m = t.measured;
    bool ok = false;
    switch (t.relation) {
        case Relation::LessThan:
            ok = (m < t.bound_low);
            break;
        case Relation::LessThanOrEqual:
            ok = (m <= t.bound_low);
            break;
        case Relation::GreaterThan:
            ok = (m > t.bound_low);
            break;
        case Relation::GreaterThanOrEqual:
            ok = (m >= t.bound_low);
            break;
        case Relation::InsideInclusive:
            ok = (m >= t.bound_low) && (m <= t.bound_high);
            break;
    }
    // NaN measured = automatic fail.
    if (std::isnan(m)) ok = false;
    t.passed = ok;
    return ok;
}

bool check_thresholds(std::vector<Threshold>& ts) noexcept {
    bool all_ok = true;
    for (auto& t : ts) {
        if (!check_threshold(t)) all_ok = false;
    }
    return all_ok;
}

namespace {

constexpr const char* relation_to_string(Relation r) noexcept {
    switch (r) {
        case Relation::LessThan:           return "lt";
        case Relation::LessThanOrEqual:    return "le";
        case Relation::GreaterThan:        return "gt";
        case Relation::GreaterThanOrEqual: return "ge";
        case Relation::InsideInclusive:    return "inside";
    }
    return "lt";
}

void escape_json(std::string& out, std::string_view s) {
    out.reserve(out.size() + s.size() + 2);
    out.push_back('"');
    for (char c : s) {
        switch (c) {
            case '\\': out += "\\\\"; break;
            case '"':  out += "\\\""; break;
            case '\n': out += "\\n";  break;
            case '\r': out += "\\r";  break;
            case '\t': out += "\\t";  break;
            default:
                if (static_cast<unsigned char>(c) < 0x20) {
                    char buf[8];
                    std::snprintf(buf, sizeof(buf), "\\u%04x",
                                  static_cast<unsigned>(c));
                    out += buf;
                } else {
                    out.push_back(c);
                }
                break;
        }
    }
    out.push_back('"');
}

void append_double(std::string& out, double v) {
    char buf[32];
    if (std::isnan(v)) {
        out += "null";
    } else if (std::isinf(v)) {
        // JSON has no Infinity literal; emit null with sign-of-overflow.
        out += "null";
    } else {
        // 17 significant digits → round-trip safe for IEEE-754 double.
        std::snprintf(buf, sizeof(buf), "%.17g", v);
        out += buf;
    }
}

}  // namespace

std::string thresholds_to_json(const std::vector<Threshold>& ts) {
    std::string out;
    out.reserve(ts.size() * 96);
    out.push_back('[');
    for (std::size_t i = 0; i < ts.size(); ++i) {
        const auto& t = ts[i];
        if (i > 0) out.push_back(',');
        out += "{\"name\":";
        escape_json(out, t.name);
        out += ",\"relation\":\"";
        out += relation_to_string(t.relation);
        out += "\",\"bound_low\":";
        append_double(out, t.bound_low);
        out += ",\"bound_high\":";
        append_double(out, t.bound_high);
        out += ",\"measured\":";
        append_double(out, t.measured);
        out += ",\"units\":";
        escape_json(out, t.units);
        out += ",\"passed\":";
        out += (t.passed ? "true" : "false");
        out += "}";
    }
    out.push_back(']');
    return out;
}

}  // namespace jihad::bench
