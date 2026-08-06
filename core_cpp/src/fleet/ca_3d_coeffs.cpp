// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/ca_3d_coeffs.cpp — Implementation of ``load_ca_3d_coeffs``
// + ``load_ca_3d_pair``. See header for design rationale.
//
// @req SR-DSN-FLEET-CA3D-001 @req SR-DSN-FLEET-CA3D-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/ca_3d_coeffs.hpp"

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
const std::vector<std::string> kReynoldsKeys = {"reynolds", "re"};
const std::vector<std::string> kCaKeys       = {"ca", "ca_motor_on",
                                                 "ca_motor_off"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "ca_3d_coeffs(" << path.string() << "): " << msg;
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

// 2D loader (Mach × alpha → CA). Used when no Reynolds column is
// present in the CSV — falls back to the legacy 2D table form per
// ``aerodynamics.py:843``.
//
// J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate. Full envelope replaces
// the legacy `isfinite + m < 0` half-check (Rule #14 parity with
// `_csv_envelope.require_mach / require_alpha_deg`).
Ca3dCoeffsTable load_2d(const CsvTable& table,
                        const std::filesystem::path& path,
                        std::size_t mach_col,
                        std::size_t alpha_col,
                        std::size_t ca_col) {
    std::unordered_map<std::string, double> mach_seen;
    std::unordered_map<std::string, double> alpha_seen;
    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t row_no = r + 2;
        const double m = csv_envelope::require_mach(row[mach_col], path, row_no);
        const double a = csv_envelope::require_alpha_deg(row[alpha_col], path, row_no);
        mach_seen.emplace(axis_key(m),  m);
        alpha_seen.emplace(axis_key(a), a);
    }

    Ca3dCoeffsTable out;
    out.has_reynolds = false;
    out.mach_axis.reserve(mach_seen.size());
    out.alpha_axis_deg.reserve(alpha_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : alpha_seen) out.alpha_axis_deg.push_back(kv.second);
    std::sort(out.mach_axis.begin(),       out.mach_axis.end());
    std::sort(out.alpha_axis_deg.begin(),  out.alpha_axis_deg.end());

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
    out.ca.assign(M * A, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t j = alpha_idx[axis_key(row[alpha_col])];
        const std::size_t flat = out.index_2d(i, j);
        if (!std::isnan(out.ca[flat])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", alpha=" << row[alpha_col] << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        const double v = csv_envelope::require_cd_ca("CA", row[ca_col], path, r + 2);
        out.ca[flat] = v;
    }

    for (std::size_t f = 0; f < out.ca.size(); ++f) {
        if (std::isnan(out.ca[f])) {
            const std::size_t i = f / A;
            const std::size_t j = f % A;
            std::ostringstream oss;
            oss << "incomplete 2D grid — missing cell (Mach="
                << out.mach_axis[i] << ", alpha="
                << out.alpha_axis_deg[j] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

// 3D loader (Mach × alpha × Reynolds → CA). Canonical path used by
// every committed rocket ca_3d_coeffs_motor_*.csv at session 1B start.
//
// J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate. Full envelope replaces
// the legacy half-check on Mach + adds Reynolds + CA bounds.
Ca3dCoeffsTable load_3d(const CsvTable& table,
                        const std::filesystem::path& path,
                        std::size_t mach_col,
                        std::size_t alpha_col,
                        std::size_t re_col,
                        std::size_t ca_col) {
    std::unordered_map<std::string, double> mach_seen;
    std::unordered_map<std::string, double> alpha_seen;
    std::unordered_map<std::string, double> re_seen;
    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t row_no = r + 2;
        const double m  = csv_envelope::require_mach(row[mach_col], path, row_no);
        const double a  = csv_envelope::require_alpha_deg(row[alpha_col], path, row_no);
        const double re = csv_envelope::require_reynolds(row[re_col], path, row_no);
        mach_seen.emplace(axis_key(m),   m);
        alpha_seen.emplace(axis_key(a),  a);
        re_seen.emplace(axis_key(re),   re);
    }

    Ca3dCoeffsTable out;
    out.has_reynolds = true;
    out.mach_axis.reserve(mach_seen.size());
    out.alpha_axis_deg.reserve(alpha_seen.size());
    out.reynolds_axis.reserve(re_seen.size());
    for (const auto& kv : mach_seen)  out.mach_axis.push_back(kv.second);
    for (const auto& kv : alpha_seen) out.alpha_axis_deg.push_back(kv.second);
    for (const auto& kv : re_seen)    out.reynolds_axis.push_back(kv.second);
    std::sort(out.mach_axis.begin(),       out.mach_axis.end());
    std::sort(out.alpha_axis_deg.begin(),  out.alpha_axis_deg.end());
    std::sort(out.reynolds_axis.begin(),   out.reynolds_axis.end());

    std::unordered_map<std::string, std::size_t> mach_idx;
    std::unordered_map<std::string, std::size_t> alpha_idx;
    std::unordered_map<std::string, std::size_t> re_idx;
    for (std::size_t i = 0; i < out.mach_axis.size(); ++i) {
        mach_idx[axis_key(out.mach_axis[i])] = i;
    }
    for (std::size_t j = 0; j < out.alpha_axis_deg.size(); ++j) {
        alpha_idx[axis_key(out.alpha_axis_deg[j])] = j;
    }
    for (std::size_t k = 0; k < out.reynolds_axis.size(); ++k) {
        re_idx[axis_key(out.reynolds_axis[k])] = k;
    }

    const std::size_t M = out.mach_count();
    const std::size_t A = out.alpha_count();
    const std::size_t R = out.reynolds_count();
    const double sentinel = std::numeric_limits<double>::quiet_NaN();
    out.ca.assign(M * A * R, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t j = alpha_idx[axis_key(row[alpha_col])];
        const std::size_t k = re_idx[axis_key(row[re_col])];
        const std::size_t flat = out.index_3d(i, j, k);
        if (!std::isnan(out.ca[flat])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", alpha=" << row[alpha_col]
                << ", Re=" << row[re_col]
                << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        const double v = csv_envelope::require_cd_ca("CA", row[ca_col], path, r + 2);
        out.ca[flat] = v;
    }

    for (std::size_t f = 0; f < out.ca.size(); ++f) {
        if (std::isnan(out.ca[f])) {
            const std::size_t i = f / (A * R);
            const std::size_t rem = f % (A * R);
            const std::size_t j = rem / R;
            const std::size_t k = rem % R;
            std::ostringstream oss;
            oss << "incomplete 3D grid — missing cell (Mach="
                << out.mach_axis[i] << ", alpha="
                << out.alpha_axis_deg[j] << ", Re="
                << out.reynolds_axis[k] << ")";
            fail(path, oss.str());
        }
    }
    return out;
}

}  // namespace

Ca3dCoeffsTable load_ca_3d_coeffs(const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Imperial-unit
    // rejection (Rule #14 parity).
    csv_envelope::detect_imperial_units(table.headers, path);

    const std::size_t mach_col  = require_col(table, kMachKeys,  path, "Mach");
    const std::size_t alpha_col = require_col(table, kAlphaKeys, path, "alpha_deg");
    const std::size_t ca_col    = require_col(table, kCaKeys,    path, "Ca");

    const std::size_t re_col = find_column(table, kReynoldsKeys);
    if (re_col != std::string::npos) {
        return load_3d(table, path, mach_col, alpha_col, re_col, ca_col);
    }
    return load_2d(table, path, mach_col, alpha_col, ca_col);
}

Ca3dPair load_ca_3d_pair(const std::filesystem::path& rocket_dir) {
    const auto on_path  = rocket_dir / "ca_3d_coeffs_motor_on.csv";
    const auto off_path = rocket_dir / "ca_3d_coeffs_motor_off.csv";
    Ca3dPair out;
    out.motor_on  = load_ca_3d_coeffs(on_path);
    out.motor_off = load_ca_3d_coeffs(off_path);
    return out;
}

}  // namespace jihad::fleet
