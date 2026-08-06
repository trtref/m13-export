// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/aero_coeffs.cpp — Implementation of ``load_aero_coeffs``.
// See header for design rationale.
//
// @req SR-DSN-FLEET-AERO-001 @req SR-DSN-FLEET-AERO-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/aero_coeffs.hpp"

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

// Alias lists are byte-identical to ``required_columns['aero_coeffs']``
// in rocket_data_loader.py. ``find_column`` lower-cases candidates so
// we list only the canonical lower-case form here.
const std::vector<std::string> kMachKeys     = {"mach"};
const std::vector<std::string> kAlphaKeys    = {"alpha_deg", "alpha"};
// Ca takes precedence over Cd when both surface in the same file.
const std::vector<std::string> kCaPreferred  = {"ca"};
const std::vector<std::string> kCdFallback   = {"cd"};
const std::vector<std::string> kCnKeys       = {"cn"};
const std::vector<std::string> kCmKeys       = {"cm"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "aero_coeffs(" << path.string() << "): " << msg;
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

// Quantise a double to a short string for axis-uniqueness deduplication.
// 12 significant digits keeps fleet table precision (synthetic generators
// emit at most 6 digits past the decimal) while avoiding spurious FP
// inequality of nominally-equal Mach / alpha values.
std::string axis_key(double v) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%.12g", v);
    return std::string(buf);
}

}  // namespace

AeroCoeffsTable load_aero_coeffs(const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Imperial-unit
    // rejection before any data parsing (Rule #14 cross-lang parity
    // with Python `_csv_envelope.detect_imperial_units`).
    csv_envelope::detect_imperial_units(table.headers, path);

    // --- Column resolution ---------------------------------------------------
    const std::size_t mach_col  = require_col(table, kMachKeys,  path, "Mach");
    const std::size_t alpha_col = require_col(table, kAlphaKeys, path, "alpha_deg");

    // Cd column: prefer Ca, then Cd. ``find_column`` returns npos if no match;
    // we attempt Ca first to mirror the Python "Ca preferred" rule.
    std::size_t cd_col = find_column(table, kCaPreferred);
    const bool cd_is_ca = (cd_col != std::string::npos);
    if (cd_col == std::string::npos) {
        cd_col = require_col(table, kCdFallback, path, "Cd/Ca");
    }
    const std::size_t cn_col = require_col(table, kCnKeys, path, "Cn");
    const std::size_t cm_col = require_col(table, kCmKeys, path, "Cm");

    // --- Pass 1: collect unique sorted axes ---------------------------------
    //
    // J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate (Rule #14 mirror of
    // Python `_csv_envelope.require_mach / require_alpha_deg`). Full
    // envelope replaces the legacy `isfinite + m < 0` half-check.
    std::unordered_map<std::string, double> mach_seen;
    std::unordered_map<std::string, double> alpha_seen;
    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t row_no = r + 2;  // header at line 1 (after BOM strip)
        const double m = csv_envelope::require_mach(row[mach_col], path, row_no);
        const double a = csv_envelope::require_alpha_deg(row[alpha_col], path, row_no);
        mach_seen.emplace(axis_key(m), m);
        alpha_seen.emplace(axis_key(a), a);
    }

    AeroCoeffsTable out;
    out.mach_axis.reserve(mach_seen.size());
    out.alpha_axis_deg.reserve(alpha_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : alpha_seen) out.alpha_axis_deg.push_back(kv.second);
    std::sort(out.mach_axis.begin(),       out.mach_axis.end());
    std::sort(out.alpha_axis_deg.begin(),  out.alpha_axis_deg.end());

    // --- Pass 2: build axis-index lookup + fill 2D arrays -------------------
    std::unordered_map<std::string, std::size_t> mach_idx;
    std::unordered_map<std::string, std::size_t> alpha_idx;
    for (std::size_t i = 0; i < out.mach_axis.size(); ++i) {
        mach_idx[axis_key(out.mach_axis[i])] = i;
    }
    for (std::size_t j = 0; j < out.alpha_axis_deg.size(); ++j) {
        alpha_idx[axis_key(out.alpha_axis_deg[j])] = j;
    }

    const std::size_t M = out.mach_count();
    const std::size_t A = out.alpha_count();
    const double sentinel = std::numeric_limits<double>::quiet_NaN();
    out.cd.assign(M * A, sentinel);
    out.cn.assign(M * A, sentinel);
    out.cm.assign(M * A, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t j = alpha_idx[axis_key(row[alpha_col])];
        const std::size_t k = out.index(i, j);
        if (!std::isnan(out.cd[k])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", alpha=" << row[alpha_col] << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        // J-R-CSV-ENV — Rule #32 cell-gate on the aero coefficients.
        // Cd/Ca share an envelope (`require_cd_ca`); Cn and Cm have wider
        // envelopes to allow high-alpha post-stall + tail-far rocket
        // physics (observed Cm peaks at ±94 in `aim120_amraam_lite`).
        const std::string_view cd_name = cd_is_ca ? "CA" : "Cd";
        const double cd = csv_envelope::require_cd_ca(cd_name, row[cd_col], path, r + 2);
        const double cn = csv_envelope::require_cn(row[cn_col], path, r + 2);
        const double cm = csv_envelope::require_cm(row[cm_col], path, r + 2);
        out.cd[k] = cd;
        out.cn[k] = cn;
        out.cm[k] = cm;
    }

    // --- Pass 3: ensure the grid is dense -----------------------------------
    for (std::size_t k = 0; k < out.cd.size(); ++k) {
        if (std::isnan(out.cd[k])) {
            const std::size_t i = k / A;
            const std::size_t j = k % A;
            std::ostringstream oss;
            oss << "incomplete grid — missing cell (Mach="
                << out.mach_axis[i] << ", alpha="
                << out.alpha_axis_deg[j] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

}  // namespace jihad::fleet
