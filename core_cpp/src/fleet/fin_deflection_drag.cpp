// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/fin_deflection_drag.cpp — Implementation of
// ``load_fin_deflection_drag``. See header for design rationale.
//
// @req SR-DSN-FLEET-FINDRAG-001 @req SR-DSN-FLEET-FINDRAG-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/fin_deflection_drag.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <sstream>
#include <stdexcept>
#include <unordered_map>

#include "jihad/fleet/csv_envelope.hpp"
#include "jihad/fleet/csv_table.hpp"

namespace jihad::fleet {

namespace {

const std::vector<std::string> kMachKeys  = {"mach"};
const std::vector<std::string> kDeltaKeys = {"delta_deg", "def_deg", "delta"};
const std::vector<std::string> kCdKeys    = {"cd_delta", "cd_d"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "fin_deflection_drag(" << path.string() << "): " << msg;
    JIHAD_THROW_OR_TRAP(std::runtime_error(oss.str()));
}

std::size_t require_col(const CsvTable& t,
                        const std::vector<std::string>& keys,
                        const std::filesystem::path& path,
                        const std::string& label) {
    const auto idx = find_column(t, keys);
    if (idx == std::string::npos) {
        std::string allowed;
        for (size_t i = 0; i < keys.size(); ++i) {
            if (i) allowed += ", ";
            allowed += keys[i];
        }
        fail(path, "missing required column '" + label +
                    "' (looked for: {" + allowed + "})");
    }
    return idx;
}

std::string axis_key(double v) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%.12g", v);
    return std::string(buf);
}

}  // namespace

FinDeflectionDragTable load_fin_deflection_drag(
    const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate.
    csv_envelope::detect_imperial_units(table.headers, path);

    const std::size_t mach_col  = require_col(table, kMachKeys,  path, "Mach");
    const std::size_t delta_col = require_col(table, kDeltaKeys, path, "delta_deg");
    const std::size_t cd_col    = require_col(table, kCdKeys,    path, "Cd_delta");

    // --- Pass 1: collect unique sorted axes ---------------------------------
    //
    // J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate replaces the legacy
    // half-check.
    std::unordered_map<std::string, double> mach_seen;
    std::unordered_map<std::string, double> delta_seen;
    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t row_no = r + 2;
        const double m = csv_envelope::require_mach(row[mach_col], path, row_no);
        const double d = csv_envelope::require_deflection_deg(
            "delta_deg", row[delta_col], path, row_no);
        mach_seen.emplace(axis_key(m), m);
        delta_seen.emplace(axis_key(d), d);
    }

    FinDeflectionDragTable out;
    out.mach_axis.reserve(mach_seen.size());
    out.delta_axis_deg.reserve(delta_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : delta_seen) out.delta_axis_deg.push_back(kv.second);
    std::sort(out.mach_axis.begin(),       out.mach_axis.end());
    std::sort(out.delta_axis_deg.begin(),  out.delta_axis_deg.end());

    // --- Pass 2: fill 2D array ----------------------------------------------
    std::unordered_map<std::string, std::size_t> mach_idx;
    std::unordered_map<std::string, std::size_t> delta_idx;
    for (std::size_t i = 0; i < out.mach_axis.size(); ++i) {
        mach_idx[axis_key(out.mach_axis[i])] = i;
    }
    for (std::size_t k = 0; k < out.delta_axis_deg.size(); ++k) {
        delta_idx[axis_key(out.delta_axis_deg[k])] = k;
    }

    const std::size_t M = out.mach_count();
    const std::size_t D = out.delta_count();
    const double sentinel = std::numeric_limits<double>::quiet_NaN();
    out.cd_delta.assign(M * D, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t k = delta_idx[axis_key(row[delta_col])];
        const std::size_t flat = out.index(i, k);
        if (!std::isnan(out.cd_delta[flat])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", delta=" << row[delta_col] << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        // J-R-CSV-ENV — Rule #32 cell-gate on Cd_delta. The envelope
        // helper combines isfinite + the [-2, +10] CdCa range (observed
        // catalog peak is +1.17 — `fin_deflection_drag.csv::Cd_delta`).
        const double v = csv_envelope::require_cd_ca(
            "Cd_delta", row[cd_col], path, r + 2);
        out.cd_delta[flat] = v;
    }

    // --- Pass 3: dense-grid check -------------------------------------------
    for (std::size_t f = 0; f < out.cd_delta.size(); ++f) {
        if (std::isnan(out.cd_delta[f])) {
            const std::size_t i = f / D;
            const std::size_t k = f % D;
            std::ostringstream oss;
            oss << "incomplete grid — missing cell (Mach="
                << out.mach_axis[i] << ", delta="
                << out.delta_axis_deg[k] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

}  // namespace jihad::fleet
