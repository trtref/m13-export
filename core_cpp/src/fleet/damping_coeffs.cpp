// SPDX-License-Identifier: Apache-2.0
// jihad/fleet/damping_coeffs.cpp — Implementation of ``load_damping_coeffs``.
// See header for design rationale.
//
// @req SR-DSN-FLEET-DAMPING-001 @req SR-DSN-FLEET-DAMPING-002
//
// CATEGORY: flight_optional

#include "jihad/common/no_exceptions.hpp"
#include "jihad/fleet/damping_coeffs.hpp"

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

// Alias lists are byte-identical to ``_load_damping_from_df`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py:697``. ``find_column`` lower-
// cases candidates so we list only the canonical lower-case form here.
const std::vector<std::string> kMachKeys  = {"mach"};
const std::vector<std::string> kAlphaKeys = {"alpha_deg", "alpha"};
const std::vector<std::string> kCmqKeys   = {"cmq"};
const std::vector<std::string> kCnqKeys   = {"cnq"};
const std::vector<std::string> kClpKeys   = {"clp"};
const std::vector<std::string> kClnrKeys  = {"clnr"};
const std::vector<std::string> kCyrKeys   = {"cyr"};

[[noreturn]] void fail(const std::filesystem::path& path,
                       const std::string& msg) {
    std::ostringstream oss;
    oss << "damping_coeffs(" << path.string() << "): " << msg;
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
// Mirrors the ``axis_key`` helper in ``aero_coeffs.cpp`` exactly so
// every fleet loader collapses ``Mach=0.10`` and ``Mach=0.10000000001``
// to the same axis bucket. 12 significant digits keeps fleet table
// precision (synthetic generators emit at most 6 digits past the
// decimal) while avoiding spurious FP inequality.
std::string axis_key(double v) {
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%.12g", v);
    return std::string(buf);
}

}  // namespace

DampingCoeffsTable load_damping_coeffs(const std::filesystem::path& path) {
    const CsvTable table = read_csv(path);

    // J-R-CSV-ENV (2026-06-03) — Rule #32 entry-gate. Imperial-unit
    // rejection before any data parsing (Rule #14 cross-lang parity).
    csv_envelope::detect_imperial_units(table.headers, path);

    // --- Column resolution ---------------------------------------------------
    const std::size_t mach_col  = require_col(table, kMachKeys,  path, "Mach");
    const std::size_t alpha_col = require_col(table, kAlphaKeys, path, "alpha_deg");
    const std::size_t cmq_col   = require_col(table, kCmqKeys,   path, "Cmq");
    const std::size_t cnq_col   = require_col(table, kCnqKeys,   path, "Cnq");
    const std::size_t clp_col   = require_col(table, kClpKeys,   path, "Clp");

    // Optional columns: Clnr / Cyr. ``npos`` means "absent in source".
    const std::size_t clnr_col = find_column(table, kClnrKeys);
    const std::size_t cyr_col  = find_column(table, kCyrKeys);
    const bool has_clnr = (clnr_col != std::string::npos);
    const bool has_cyr  = (cyr_col  != std::string::npos);

    // --- Pass 1: collect unique sorted axes ---------------------------------
    //
    // J-R-CSV-ENV (2026-06-03) — Rule #32 cell-gate. Full envelope checks
    // replace the legacy `isfinite + m < 0` half-check; mirrors the Python
    // `_csv_envelope.require_mach / require_alpha_deg` (Rule #14 parity).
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

    DampingCoeffsTable out;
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
    out.cmq.assign(M * A, sentinel);
    out.cnq.assign(M * A, sentinel);
    out.clp.assign(M * A, sentinel);

    std::vector<double> clnr_buf, cyr_buf;
    if (has_clnr) clnr_buf.assign(M * A, sentinel);
    if (has_cyr)  cyr_buf.assign (M * A, sentinel);

    for (std::size_t r = 0; r < table.rows.size(); ++r) {
        const auto& row = table.rows[r];
        const std::size_t i = mach_idx[axis_key(row[mach_col])];
        const std::size_t j = alpha_idx[axis_key(row[alpha_col])];
        const std::size_t k = out.index(i, j);
        if (!std::isnan(out.cmq[k])) {
            std::ostringstream oss;
            oss << "duplicate (Mach=" << row[mach_col]
                << ", alpha=" << row[alpha_col] << ") at row " << (r + 1);
            fail(path, oss.str());
        }
        // J-R-CSV-ENV — Rule #32 cell-gate on the damping derivatives.
        // Envelope [-200, +200] is intentionally wide (observed values
        // sit in [-56, +6]); the gate's job is catching unit / typo
        // errors, not constraining post-stall physics.
        const double cmq = csv_envelope::require_damping("Cmq", row[cmq_col], path, r + 2);
        const double cnq = csv_envelope::require_damping("Cnq", row[cnq_col], path, r + 2);
        const double clp = csv_envelope::require_damping("Clp", row[clp_col], path, r + 2);
        out.cmq[k] = cmq;
        out.cnq[k] = cnq;
        out.clp[k] = clp;

        if (has_clnr) {
            clnr_buf[k] = csv_envelope::require_damping(
                "Clnr", row[clnr_col], path, r + 2);
        }
        if (has_cyr) {
            cyr_buf[k] = csv_envelope::require_damping(
                "Cyr", row[cyr_col], path, r + 2);
        }
    }

    // --- Pass 3: ensure the grid is dense -----------------------------------
    auto check_dense = [&](const std::vector<double>& buf, const char* label) {
        for (std::size_t k = 0; k < buf.size(); ++k) {
            if (std::isnan(buf[k])) {
                const std::size_t i = k / A;
                const std::size_t j = k % A;
                std::ostringstream oss;
                oss << "incomplete grid (" << label
                    << ") — missing cell (Mach="
                    << out.mach_axis[i] << ", alpha="
                    << out.alpha_axis_deg[j] << ")";
                fail(path, oss.str());
            }
        }
    };
    check_dense(out.cmq, "Cmq");
    check_dense(out.cnq, "Cnq");
    check_dense(out.clp, "Clp");
    if (has_clnr) {
        check_dense(clnr_buf, "Clnr");
        out.clnr_opt = std::move(clnr_buf);
    }
    if (has_cyr) {
        check_dense(cyr_buf, "Cyr");
        out.cyr_opt = std::move(cyr_buf);
    }

    return out;
}

}  // namespace jihad::fleet
