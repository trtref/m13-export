// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/thrust_curve.cpp — Implementation of ``load_thrust_curve``.
// See header for design rationale.
//
// @req SR-DSN-FLEET-THRUST-001 @req SR-DSN-FLEET-THRUST-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/thrust_curve.hpp"

#include <cmath>
#include <sstream>
#include <stdexcept>

#include "jihad/fleet/csv_envelope.hpp"
#include "jihad/fleet/csv_table.hpp"

namespace jihad::fleet {

namespace {

// Keyword sets are byte-identical to ``rocket_data_loader.py``:
//   col_lower in ['time', 't', 'time_s', 'time(s)']
//   col_lower in ['thrust', 'thrust_n', 'thrust(n)', 'f']
//   col_lower in ['mass_flow', 'mdot', 'mass_flow_kg_s', 'mdot(kg/s)']
const std::vector<std::string> kTimeKeys = {
    "time", "t", "time_s", "time(s)"};
const std::vector<std::string> kThrustKeys = {
    "thrust", "thrust_n", "thrust(n)", "f"};
const std::vector<std::string> kMdotKeys = {
    "mass_flow", "mdot", "mass_flow_kg_s", "mdot(kg/s)"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "thrust_curve(" << path.string() << "): " << msg;
    JIHAD_THROW_OR_TRAP(std::runtime_error(oss.str()));
}

}  // namespace

ThrustCurveTable load_thrust_curve(const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Imperial-unit
    // rejection BEFORE any data parsing. Catches `Thrust (lbf)` /
    // `mass_flow (lb/s)` / `time (s)` doesn't trigger the heuristic
    // (kept SI). Rule #14 parity with Python `_csv_envelope`.
    csv_envelope::detect_imperial_units(table.headers, path);

    // --- Column resolution (keyword → positional fallback) ----------------
    std::size_t time_col   = find_column(table, kTimeKeys);
    std::size_t thrust_col = find_column(table, kThrustKeys);
    std::size_t mdot_col   = find_column(table, kMdotKeys);

    if (time_col == std::string::npos || thrust_col == std::string::npos) {
        // Positional fallback (matches Python).
        if (table.col_count() < 2) {
            fail(path, "expected at least time + thrust columns");
        }
        time_col = 0;
        thrust_col = 1;
        if (table.col_count() >= 3 && mdot_col == std::string::npos) {
            mdot_col = 2;
        }
    }

    ThrustCurveTable out;
    out.time_s.reserve(table.row_count());
    out.thrust_n.reserve(table.row_count());
    if (mdot_col != std::string::npos) {
        out.mass_flow_kg_s.reserve(table.row_count());
    }

    // J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate combines the legacy
    // `isfinite + non-negative` check with the upper envelope bound
    // (time ≤ 3600, thrust ≤ 50 MN, mdot ≤ 20,000 kg/s). The diagnostic
    // names the field + envelope + row so the operator can locate the
    // offending source row. Rule #14 parity with Python.
    for (std::size_t i = 0; i < table.rows.size(); ++i) {
        const auto& row = table.rows[i];
        const std::size_t row_no = i + 2;  // header at line 1 (after BOM)
        const double t = csv_envelope::require_time_s(row[time_col], path, row_no);
        const double f = csv_envelope::require_thrust_n(row[thrust_col], path, row_no);
        out.time_s.push_back(t);
        out.thrust_n.push_back(f);
        if (mdot_col != std::string::npos) {
            const double m = csv_envelope::require_mdot_kg_s(
                row[mdot_col], path, row_no);
            out.mass_flow_kg_s.push_back(m);
        }
    }

    // --- Validation (preserved beyond the per-cell envelope checks) -------
    if (out.time_s.size() < 2) {
        fail(path, "must have at least 2 samples, got " +
                    std::to_string(out.time_s.size()));
    }
    for (std::size_t i = 1; i < out.time_s.size(); ++i) {
        if (out.time_s[i] <= out.time_s[i - 1]) {
            std::ostringstream oss;
            oss << "time must be strictly increasing: "
                << "time[" << i << "]=" << out.time_s[i]
                << " <= time[" << (i - 1) << "]=" << out.time_s[i - 1];
            fail(path, oss.str());
        }
    }
    return out;
}

}  // namespace jihad::fleet
