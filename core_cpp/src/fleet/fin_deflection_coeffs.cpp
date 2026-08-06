// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/fin_deflection_coeffs.cpp — Implementation of
// ``load_fin_deflection_coeffs``. See header for design rationale.
//
// @req SR-DSN-FLEET-FINDEF-001 @req SR-DSN-FLEET-FINDEF-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/fin_deflection_coeffs.hpp"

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

// Alias lists are byte-identical to ``_load_fin_deflection_coeffs_*``
// in ``6DOF_v4_pure/dynamics/aerodynamics.py:968``. ``find_column``
// lower-cases candidates; we list canonical lower-case forms.
const std::vector<std::string> kMachKeys  = {"mach"};
const std::vector<std::string> kAlphaKeys = {"alpha_deg", "alpha"};
const std::vector<std::string> kDeltaKeys = {"delta_deg", "def_deg",
                                             "def_pitch", "delta"};
const std::vector<std::string> kCnKeys    = {"cn_delta", "cnd", "cn_d"};
const std::vector<std::string> kCmKeys    = {"cm_delta", "cmd", "cm_d"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "fin_deflection_coeffs(" << path.string() << "): " << msg;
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

// 2D loader (Mach × delta). Mirrors ``_load_fin_deflection_coeffs_mach_delta``.
FinDeflectionCoeffsTable load_2d(const CsvTable& table,
                                 const std::filesystem::path& path,
                                 std::size_t mach_col,
                                 std::size_t delta_col,
                                 std::size_t cn_col,
                                 std::size_t cm_col) {
    // --- Pass 1: collect unique sorted axes --------------------------------
    //
    // J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate. Full envelope replaces
    // the legacy `isfinite + m < 0` half-check (Rule #14 parity with the
    // Python `_csv_envelope.require_mach / require_deflection_deg`).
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

    FinDeflectionCoeffsTable out;
    out.is_3d = false;
    out.mach_axis.reserve(mach_seen.size());
    out.delta_axis_deg.reserve(delta_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : delta_seen) out.delta_axis_deg.push_back(kv.second);
    std::sort(out.mach_axis.begin(),       out.mach_axis.end());
    std::sort(out.delta_axis_deg.begin(),  out.delta_axis_deg.end());

    // --- Pass 2: fill 2D arrays --------------------------------------------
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
    out.cn_delta.assign(M * D, sentinel);
    out.cm_delta.assign(M * D, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t k = delta_idx[axis_key(row[delta_col])];
        const std::size_t flat = out.index_2d(i, k);
        if (!std::isnan(out.cn_delta[flat])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", delta=" << row[delta_col] << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        // J-R-CSV-ENV — Rule #32 cell-gate on the fin effectiveness pair.
        const double cn = csv_envelope::require_fin_eff("Cn_delta", row[cn_col], path, r + 2);
        const double cm = csv_envelope::require_fin_eff("Cm_delta", row[cm_col], path, r + 2);
        out.cn_delta[flat] = cn;
        out.cm_delta[flat] = cm;
    }

    // --- Pass 3: ensure the grid is dense ----------------------------------
    for (std::size_t f = 0; f < out.cn_delta.size(); ++f) {
        if (std::isnan(out.cn_delta[f])) {
            const std::size_t i = f / D;
            const std::size_t k = f % D;
            std::ostringstream oss;
            oss << "incomplete 2D grid — missing cell (Mach="
                << out.mach_axis[i] << ", delta="
                << out.delta_axis_deg[k] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

// 3D loader (Mach × alpha × delta). Mirrors ``_load_fin_deflection_coeffs_3d``.
//
// J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate. Full envelope replaces
// the legacy half-check (Rule #14 parity).
FinDeflectionCoeffsTable load_3d(const CsvTable& table,
                                 const std::filesystem::path& path,
                                 std::size_t mach_col,
                                 std::size_t alpha_col,
                                 std::size_t delta_col,
                                 std::size_t cn_col,
                                 std::size_t cm_col) {
    std::unordered_map<std::string, double> mach_seen;
    std::unordered_map<std::string, double> alpha_seen;
    std::unordered_map<std::string, double> delta_seen;
    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t row_no = r + 2;
        const double m = csv_envelope::require_mach(row[mach_col], path, row_no);
        const double a = csv_envelope::require_alpha_deg(row[alpha_col], path, row_no);
        const double d = csv_envelope::require_deflection_deg(
            "delta_deg", row[delta_col], path, row_no);
        mach_seen.emplace(axis_key(m),  m);
        alpha_seen.emplace(axis_key(a), a);
        delta_seen.emplace(axis_key(d), d);
    }

    FinDeflectionCoeffsTable out;
    out.is_3d = true;
    out.mach_axis.reserve(mach_seen.size());
    out.alpha_axis_deg.reserve(alpha_seen.size());
    out.delta_axis_deg.reserve(delta_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : alpha_seen) out.alpha_axis_deg.push_back(kv.second);
    for (const auto& kv : delta_seen) out.delta_axis_deg.push_back(kv.second);
    std::sort(out.mach_axis.begin(),      out.mach_axis.end());
    std::sort(out.alpha_axis_deg.begin(), out.alpha_axis_deg.end());
    std::sort(out.delta_axis_deg.begin(), out.delta_axis_deg.end());

    std::unordered_map<std::string, std::size_t> mach_idx;
    std::unordered_map<std::string, std::size_t> alpha_idx;
    std::unordered_map<std::string, std::size_t> delta_idx;
    for (std::size_t i = 0; i < out.mach_axis.size(); ++i) {
        mach_idx[axis_key(out.mach_axis[i])] = i;
    }
    for (std::size_t j = 0; j < out.alpha_axis_deg.size(); ++j) {
        alpha_idx[axis_key(out.alpha_axis_deg[j])] = j;
    }
    for (std::size_t k = 0; k < out.delta_axis_deg.size(); ++k) {
        delta_idx[axis_key(out.delta_axis_deg[k])] = k;
    }

    const std::size_t M = out.mach_count();
    const std::size_t A = out.alpha_count();
    const std::size_t D = out.delta_count();
    const double sentinel = std::numeric_limits<double>::quiet_NaN();
    out.cn_delta.assign(M * A * D, sentinel);
    out.cm_delta.assign(M * A * D, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t j = alpha_idx[axis_key(row[alpha_col])];
        const std::size_t k = delta_idx[axis_key(row[delta_col])];
        const std::size_t flat = out.index_3d(i, j, k);
        if (!std::isnan(out.cn_delta[flat])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", alpha=" << row[alpha_col]
                << ", delta=" << row[delta_col]
                << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        // J-R-CSV-ENV — Rule #32 cell-gate on the 3D fin effectiveness pair.
        const double cn = csv_envelope::require_fin_eff("Cn_delta", row[cn_col], path, r + 2);
        const double cm = csv_envelope::require_fin_eff("Cm_delta", row[cm_col], path, r + 2);
        out.cn_delta[flat] = cn;
        out.cm_delta[flat] = cm;
    }

    for (std::size_t f = 0; f < out.cn_delta.size(); ++f) {
        if (std::isnan(out.cn_delta[f])) {
            const std::size_t i = f / (A * D);
            const std::size_t r = f % (A * D);
            const std::size_t j = r / D;
            const std::size_t k = r % D;
            std::ostringstream oss;
            oss << "incomplete 3D grid — missing cell (Mach="
                << out.mach_axis[i] << ", alpha="
                << out.alpha_axis_deg[j] << ", delta="
                << out.delta_axis_deg[k] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

}  // namespace

FinDeflectionCoeffsTable load_fin_deflection_coeffs(
    const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Imperial-unit
    // rejection BEFORE column resolution / data parsing.
    csv_envelope::detect_imperial_units(table.headers, path);

    // Required: Mach + Cn pair + Cm pair. (alpha or delta — at least
    // one must be present; the format determines which loader runs.)
    const std::size_t mach_col = require_col(table, kMachKeys, path, "Mach");
    const std::size_t cn_col   = require_col(table, kCnKeys,   path, "Cn_delta/Cnd");
    const std::size_t cm_col   = require_col(table, kCmKeys,   path, "Cm_delta/Cmd");

    // Optional: delta-axis column (any of {delta_deg, def_deg, def_pitch, delta}).
    const std::size_t delta_col = find_column(table, kDeltaKeys);
    const bool has_delta = (delta_col != std::string::npos);

    // Optional: alpha-axis column.
    const std::size_t alpha_col = find_column(table, kAlphaKeys);
    const bool has_alpha = (alpha_col != std::string::npos);

    // Format dispatch — mirrors Python detection logic exactly.
    if (has_delta && has_alpha) {
        FinDeflectionCoeffsTable out =
            load_3d(table, path, mach_col, alpha_col, delta_col, cn_col, cm_col);

        // Degenerate-alpha-axis collapse — when the CSV is technically 3D
        // (Mach, alpha, delta) but every row has the same alpha value, the
        // table is physics-equivalent to a 2D Mach × delta lookup at that
        // alpha. Collapsing avoids the BoundedGridInterpolator rejection
        // (it requires ≥ 2 distinct values per axis) without any data
        // synthesis: the existing flat array layout
        //   index_3d(i,0,k) = (i * 1 + 0) * D + k = i * D + k = index_2d(i,k)
        // is already byte-identical to the 2D layout, so no reshape is
        // needed. Used by legacy expanded CSVs that pin
        // alpha_deg = 0 across all 70 rows.
        if (out.alpha_axis_deg.size() == 1) {
            out.is_3d = false;
            out.alpha_axis_deg.clear();
        }
        return out;
    }
    if (has_delta) {
        return load_2d(table, path, mach_col, delta_col, cn_col, cm_col);
    }
    if (has_alpha) {
        // Mach × alpha (per-radian derivative) form is unsupported —
        // matches Python AeroDataError at aerodynamics.py:984.
        fail(path,
             "fin_deflection_coeffs.csv has Mach×alpha format "
             "(per-radian derivatives) but no delta column. "
             "This format is not supported. Provide one of:\n"
             "  - 3D: Mach, alpha_deg, delta_deg, CN_delta, CM_delta\n"
             "  - 2D: Mach, delta_deg, CN_delta, CM_delta");
    }
    fail(path,
         "fin_deflection_coeffs.csv must have either 'delta_deg' "
         "(or alias) or 'alpha_deg' column");
}

}  // namespace jihad::fleet
