// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

#include "jihad/fleet/launcher_support_caa.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <string>
#include <unordered_map>
#include <vector>

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/csv_envelope.hpp"
#include "jihad/fleet/csv_table.hpp"

namespace jihad::fleet {

namespace {

[[noreturn]] void fail(
    const std::filesystem::path& path,
    const std::string& message) {
    std::ostringstream stream;
    stream << "launcher_support_caa(" << path.string() << "): " << message;
    JIHAD_THROW_OR_TRAP(std::runtime_error(stream.str()));
}

std::size_t require_column(
    const CsvTable& table,
    const std::vector<std::string>& names,
    const std::filesystem::path& path,
    const char* label) {
    const std::size_t index = find_column(table, names);
    if (index == std::string::npos) {
        fail(path, std::string("missing required column '") + label + "'");
    }
    return index;
}

std::string axis_key(double value) {
    char buffer[32];
    std::snprintf(buffer, sizeof(buffer), "%.12g", value);
    return std::string(buffer);
}

}  // namespace

LauncherSupportCaaTable load_launcher_support_caa(
    const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);
    csv_envelope::detect_imperial_units(table.headers, path);

    const std::size_t mach_column =
        require_column(table, {"mach"}, path, "Mach");
    const std::size_t reynolds_column =
        require_column(
            table, {"reynolds_per_m"}, path, "Reynolds_per_m");
    const std::size_t caa_column =
        require_column(table, {"caa"}, path, "CAA");

    std::unordered_map<std::string, double> mach_values;
    std::unordered_map<std::string, double> reynolds_values;
    for (std::size_t row_index = 0; row_index < table.rows.size();
         ++row_index) {
        const auto& row = table.rows[row_index];
        const std::size_t source_line = row_index + 2;
        const double mach = csv_envelope::require_mach(
            row[mach_column], path, source_line);
        const double reynolds = csv_envelope::require_reynolds(
            row[reynolds_column], path, source_line);
        mach_values.emplace(axis_key(mach), mach);
        reynolds_values.emplace(axis_key(reynolds), reynolds);
    }

    LauncherSupportCaaTable result;
    result.mach_axis.reserve(mach_values.size());
    result.reynolds_axis_per_m.reserve(reynolds_values.size());
    for (const auto& [_, value] : mach_values) {
        result.mach_axis.push_back(value);
    }
    for (const auto& [_, value] : reynolds_values) {
        result.reynolds_axis_per_m.push_back(value);
    }
    std::sort(result.mach_axis.begin(), result.mach_axis.end());
    std::sort(
        result.reynolds_axis_per_m.begin(),
        result.reynolds_axis_per_m.end());
    if (result.mach_count() < 2 || result.reynolds_count() < 2) {
        fail(path, "table requires at least 2 Mach x 2 Reynolds cells");
    }

    std::unordered_map<std::string, std::size_t> mach_index;
    std::unordered_map<std::string, std::size_t> reynolds_index;
    for (std::size_t index = 0; index < result.mach_count(); ++index) {
        mach_index.emplace(axis_key(result.mach_axis[index]), index);
    }
    for (std::size_t index = 0; index < result.reynolds_count(); ++index) {
        reynolds_index.emplace(
            axis_key(result.reynolds_axis_per_m[index]), index);
    }

    result.caa.assign(
        result.cell_count(),
        std::numeric_limits<double>::quiet_NaN());
    for (std::size_t row_index = 0; row_index < table.rows.size();
         ++row_index) {
        const auto& row = table.rows[row_index];
        const std::size_t source_line = row_index + 2;
        const std::size_t mach =
            mach_index.at(axis_key(row[mach_column]));
        const std::size_t reynolds =
            reynolds_index.at(axis_key(row[reynolds_column]));
        const std::size_t flat = result.index(mach, reynolds);
        if (!std::isnan(result.caa[flat])) {
            fail(
                path,
                "duplicate (Mach, Reynolds_per_m) cell at row " +
                    std::to_string(source_line));
        }
        const double caa = csv_envelope::require_cd_ca(
            "CAA", row[caa_column], path, source_line);
        if (caa < 0.0) {
            fail(
                path,
                "CAA must be non-negative at row " +
                    std::to_string(source_line));
        }
        result.caa[flat] = caa;
    }

    for (std::size_t flat = 0; flat < result.caa.size(); ++flat) {
        if (std::isnan(result.caa[flat])) {
            const std::size_t mach = flat / result.reynolds_count();
            const std::size_t reynolds = flat % result.reynolds_count();
            std::ostringstream message;
            message << "incomplete grid — missing cell (Mach="
                    << result.mach_axis[mach]
                    << ", Reynolds_per_m="
                    << result.reynolds_axis_per_m[reynolds] << ")";
            fail(path, message.str());
        }
    }
    return result;
}

}  // namespace jihad::fleet
