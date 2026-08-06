// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only
//
// Small, strict reader for frozen scalar baselines with the shape
//
//     metric,value,units
//
// Shared by controller-reference tests so a committed CSV is the value source
// exercised by the test (Rule #19), rather than a decorative file beside
// duplicated literals in C++.

#pragma once

#include <cmath>
#include <fstream>
#include <stdexcept>
#include <string>
#include <unordered_map>

#ifndef JIHAD_BASELINE_DIR
#define JIHAD_BASELINE_DIR "core_cpp/tests/baselines"
#endif

namespace jihad::test {

struct ScalarBaselineValue {
    double value = 0.0;
    std::string units;
};

using ScalarBaseline = std::unordered_map<std::string, ScalarBaselineValue>;

inline std::string trim_baseline_cell(std::string cell) {
    const std::string whitespace = " \t\r\n";
    const auto first = cell.find_first_not_of(whitespace);
    if (first == std::string::npos) return {};
    const auto last = cell.find_last_not_of(whitespace);
    return cell.substr(first, last - first + 1);
}

inline ScalarBaseline load_scalar_baseline(const std::string& relative_path) {
    const std::string path = std::string(JIHAD_BASELINE_DIR) + "/" + relative_path;
    std::ifstream input(path);
    if (!input.is_open()) {
        throw std::runtime_error("cannot open frozen scalar baseline: " + path);
    }

    ScalarBaseline rows;
    std::string line;
    bool saw_header = false;
    std::size_t line_number = 0;
    while (std::getline(input, line)) {
        ++line_number;
        if (line.empty() || line.front() == '#') continue;
        if (!saw_header) {
            if (trim_baseline_cell(line) != "metric,value,units") {
                throw std::runtime_error(
                    "scalar baseline has invalid header at " + path + ":" +
                    std::to_string(line_number));
            }
            saw_header = true;
            continue;
        }

        const auto first_comma = line.find(',');
        const auto second_comma =
            first_comma == std::string::npos
                ? std::string::npos
                : line.find(',', first_comma + 1);
        if (first_comma == std::string::npos || second_comma == std::string::npos ||
            line.find(',', second_comma + 1) != std::string::npos) {
            throw std::runtime_error(
                "scalar baseline row must have exactly 3 columns at " + path +
                ":" + std::to_string(line_number));
        }

        const std::string metric = trim_baseline_cell(line.substr(0, first_comma));
        const std::string value_text = trim_baseline_cell(
            line.substr(first_comma + 1, second_comma - first_comma - 1));
        const std::string units = trim_baseline_cell(line.substr(second_comma + 1));
        if (metric.empty() || value_text.empty() || units.empty()) {
            throw std::runtime_error(
                "scalar baseline row contains an empty cell at " + path + ":" +
                std::to_string(line_number));
        }

        std::size_t parsed = 0;
        double value = 0.0;
        try {
            value = std::stod(value_text, &parsed);
        } catch (const std::exception&) {
            throw std::runtime_error(
                "scalar baseline contains a non-numeric value at " + path + ":" +
                std::to_string(line_number));
        }
        if (parsed != value_text.size() || !std::isfinite(value)) {
            throw std::runtime_error(
                "scalar baseline contains an invalid finite value at " + path + ":" +
                std::to_string(line_number));
        }
        if (!rows.emplace(metric, ScalarBaselineValue{value, units}).second) {
            throw std::runtime_error(
                "scalar baseline contains duplicate metric '" + metric + "' at " +
                path + ":" + std::to_string(line_number));
        }
    }

    if (!saw_header || rows.empty()) {
        throw std::runtime_error("scalar baseline is empty or missing header: " + path);
    }
    return rows;
}

inline const ScalarBaselineValue& require_baseline_metric(
    const ScalarBaseline& baseline, const std::string& metric) {
    const auto it = baseline.find(metric);
    if (it == baseline.end()) {
        throw std::runtime_error("frozen scalar baseline is missing metric: " + metric);
    }
    return it->second;
}

}  // namespace jihad::test
