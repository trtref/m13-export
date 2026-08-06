// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/roll_aero_coeffs.cpp — Implementation of
// ``load_roll_aero_coeffs``. See header for design rationale.
//
// @req SR-DSN-FLEET-ROLLAERO-001 @req SR-DSN-FLEET-ROLLAERO-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/roll_aero_coeffs.hpp"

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

const std::vector<std::string> kMachKeys     = {"mach"};
const std::vector<std::string> kAlphaKeys    = {"alpha_deg", "alpha"};
const std::vector<std::string> kDefRollKeys  = {"def_roll", "delta_roll",
                                                 "def_roll_deg"};
const std::vector<std::string> kCllBodyKeys  = {"cll_body"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "roll_aero_coeffs(" << path.string() << "): " << msg;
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

RollAeroCoeffsTable load_roll_aero_coeffs(const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Reject Imperial-unit
    // headers (lbf / psi / fps / slug / …) BEFORE any row parsing so a
    // `Cll_body (per_psi)` column cannot reach the runtime. Mirrors the
    // Python `_csv_envelope.detect_imperial_units` (Rule #14 parity).
    csv_envelope::detect_imperial_units(table.headers, path);

    const std::size_t mach_col   = require_col(table, kMachKeys,    path, "Mach");
    const std::size_t alpha_col  = require_col(table, kAlphaKeys,   path, "alpha_deg");
    const std::size_t roll_col   = require_col(table, kDefRollKeys, path, "def_roll");
    const std::size_t cll_col    =
        require_col(table, kCllBodyKeys, path, "Cll_body");

    // --- Pass 1: collect unique sorted axes ---------------------------------
    //
    // J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate. The legacy
    // `isfinite + m < 0` half-check is replaced with the full envelope
    // helpers from `csv_envelope.hpp`, which also enforce the upper bound.
    // This is what catches a live `Mach=111`-style catalog typo — the
    // inaugural bug class closed by this gate (`11.0` mis-typed as `111.0`).
    std::unordered_map<std::string, double> mach_seen;
    std::unordered_map<std::string, double> alpha_seen;
    std::unordered_map<std::string, double> roll_seen;
    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t row_no = r + 2;  // header at line 1 (after BOM strip)
        const double m = csv_envelope::require_mach(row[mach_col], path, row_no);
        const double a = csv_envelope::require_alpha_deg(row[alpha_col], path, row_no);
        const double rr = csv_envelope::require_deflection_deg(
            "def_roll", row[roll_col], path, row_no);
        mach_seen.emplace(axis_key(m),  m);
        alpha_seen.emplace(axis_key(a), a);
        roll_seen.emplace(axis_key(rr), rr);
    }

    RollAeroCoeffsTable out;
    out.mach_axis.reserve(mach_seen.size());
    out.alpha_axis_deg.reserve(alpha_seen.size());
    out.def_roll_axis_deg.reserve(roll_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : alpha_seen) out.alpha_axis_deg.push_back(kv.second);
    for (const auto& kv : roll_seen)  out.def_roll_axis_deg.push_back(kv.second);
    std::sort(out.mach_axis.begin(),         out.mach_axis.end());
    std::sort(out.alpha_axis_deg.begin(),    out.alpha_axis_deg.end());
    std::sort(out.def_roll_axis_deg.begin(), out.def_roll_axis_deg.end());

    // --- Pass 2: fill 3D array ----------------------------------------------
    std::unordered_map<std::string, std::size_t> mach_idx;
    std::unordered_map<std::string, std::size_t> alpha_idx;
    std::unordered_map<std::string, std::size_t> roll_idx;
    for (std::size_t i = 0; i < out.mach_axis.size(); ++i) {
        mach_idx[axis_key(out.mach_axis[i])] = i;
    }
    for (std::size_t j = 0; j < out.alpha_axis_deg.size(); ++j) {
        alpha_idx[axis_key(out.alpha_axis_deg[j])] = j;
    }
    for (std::size_t k = 0; k < out.def_roll_axis_deg.size(); ++k) {
        roll_idx[axis_key(out.def_roll_axis_deg[k])] = k;
    }

    const std::size_t M = out.mach_count();
    const std::size_t A = out.alpha_count();
    const std::size_t R = out.def_roll_count();
    const double sentinel = std::numeric_limits<double>::quiet_NaN();
    out.cll.assign(M * A * R, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t j = alpha_idx[axis_key(row[alpha_col])];
        const std::size_t k = roll_idx[axis_key(row[roll_col])];
        const std::size_t flat = out.index(i, j, k);
        if (!std::isnan(out.cll[flat])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", alpha=" << row[alpha_col]
                << ", def_roll=" << row[roll_col]
                << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        const double v = csv_envelope::require_cll(row[cll_col], path, r + 2);
        out.cll[flat] = v;
    }

    // --- Pass 3: dense-grid check -------------------------------------------
    for (std::size_t f = 0; f < out.cll.size(); ++f) {
        if (std::isnan(out.cll[f])) {
            const std::size_t i   = f / (A * R);
            const std::size_t rem = f % (A * R);
            const std::size_t j   = rem / R;
            const std::size_t k   = rem % R;
            std::ostringstream oss;
            oss << "incomplete grid — missing cell (Mach="
                << out.mach_axis[i] << ", alpha="
                << out.alpha_axis_deg[j] << ", def_roll="
                << out.def_roll_axis_deg[k] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

}  // namespace jihad::fleet
