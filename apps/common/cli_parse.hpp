// SPDX-License-Identifier: Apache-2.0
// Shared, fail-loud parsing for host-side runner command lines.
#pragma once

#include <array>
#include <charconv>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <string>
#include <string_view>
#include <system_error>
#include <type_traits>

namespace jihad::apps::cli {

template <typename UInt>
UInt parse_unsigned(std::string_view text,
                    std::string_view option,
                    UInt min_value,
                    UInt max_value)
{
    static_assert(std::is_unsigned_v<UInt>, "UInt must be unsigned");
    if (text.empty()) {
        throw std::invalid_argument(std::string(option) + " requires a value");
    }

    UInt value {};
    const char* const begin = text.data();
    const char* const end   = begin + text.size();
    const auto result = std::from_chars(begin, end, value, 10);
    if (result.ec != std::errc{} || result.ptr != end ||
        value < min_value || value > max_value) {
        throw std::invalid_argument(
            std::string(option) + " must be an integer in [" +
            std::to_string(min_value) + ", " + std::to_string(max_value) +
            "], got '" + std::string(text) + "'");
    }
    return value;
}

inline double parse_finite_double(std::string_view text,
                                  std::string_view option,
                                  double min_exclusive)
{
    if (text.empty()) {
        throw std::invalid_argument(std::string(option) + " requires a value");
    }

    double value = 0.0;
    const char* const begin = text.data();
    const char* const end   = begin + text.size();
    const auto result = std::from_chars(
        begin, end, value, std::chars_format::general);
    if (result.ec != std::errc{} || result.ptr != end ||
        !std::isfinite(value) || value <= min_exclusive) {
        throw std::invalid_argument(
            std::string(option) + " must be finite and > " +
            std::to_string(min_exclusive) + ", got '" +
            std::string(text) + "'");
    }
    return value;
}

inline double parse_finite_scalar(std::string_view text,
                                  std::string_view option)
{
    if (text.empty()) {
        throw std::invalid_argument(std::string(option) + " contains an empty value");
    }

    double value = 0.0;
    const char* const begin = text.data();
    const char* const end   = begin + text.size();
    const auto result = std::from_chars(
        begin, end, value, std::chars_format::general);
    if (result.ec != std::errc{} || result.ptr != end ||
        !std::isfinite(value)) {
        throw std::invalid_argument(
            std::string(option) + " values must be finite numbers, got '" +
            std::string(text) + "'");
    }
    return value;
}

inline std::array<double, 4> parse_four_csv(std::string_view text,
                                            std::string_view option)
{
    std::array<double, 4> values {};
    std::size_t start = 0;
    for (std::size_t i = 0; i < values.size(); ++i) {
        const std::size_t comma = text.find(',', start);
        const bool is_last = (i + 1u == values.size());
        if ((is_last && comma != std::string_view::npos) ||
            (!is_last && comma == std::string_view::npos)) {
            throw std::invalid_argument(
                std::string(option) + " requires exactly four comma-separated values");
        }
        const std::size_t end =
            comma == std::string_view::npos ? text.size() : comma;
        values[i] = parse_finite_scalar(
            text.substr(start, end - start), option);
        start = end + 1u;
    }
    return values;
}

}  // namespace jihad::apps::cli
