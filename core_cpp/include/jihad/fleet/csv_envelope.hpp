// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// core_cpp/include/jihad/fleet/csv_envelope.hpp
//
// Centralised physical-envelope bounds + isfinite + Imperial-unit
// guards for every catalog-imported CSV consumed by the C++ fleet
// loaders. Mirrors py_glue/m13_py/server/_csv_envelope.py (Rule #14
// cross-lang parity) — every numeric constant + Imperial token here
// MUST match the Python side. Parity is locked by
// `py_glue/tests/test_csv_envelope_parity.py`.
//
// Consumers (Rule #23 — single source of truth across the 6 fleet
// CSV loaders + the Python ones the parity test cross-checks):
//   * core_cpp/src/fleet/aero_coeffs.cpp::load_aero_coeffs
//   * core_cpp/src/fleet/damping_coeffs.cpp::load_damping_coeffs
//   * core_cpp/src/fleet/roll_aero_coeffs.cpp::load_roll_aero_coeffs
//   * core_cpp/src/fleet/ca_3d_coeffs.cpp::load_ca_3d_coeffs
//   * core_cpp/src/fleet/fin_deflection_coeffs.cpp::load_fin_deflection_coeffs
//   * core_cpp/src/fleet/fin_deflection_drag.cpp::load_fin_deflection_drag
//   * core_cpp/src/fleet/thrust_curve.cpp::load_thrust_curve
//
// Rule #32 (Physical Envelope Validation) + Rule #13 (Fail-Loud) +
// Rule #14 (cross-lang schema parity) closure for the C++ side of the
// CSV-import attack surface. Pre-J-R-CSV-ENV the C++ fleet loaders
// only carried isfinite + `m < 0` half-checks (no upper bound on
// Mach, no physical bounds on coefficients, no Imperial-unit guard).
// Combined with the Python parser fixes in `_csv_envelope.py`, this
// closes the entry-time validation gap on every CSV consumed by the
// runtime.
//
// CATEGORY: flight_optional  (used by fleet catalog loaders; flight
// path consumes the parsed tables, not this file directly)
//
// @req SR-DSN-CSV-ENVELOPE-001 Rule #32 + Rule #13 + Rule #14

#pragma once

#include <algorithm>
#include <array>
#include <cctype>
#include <cmath>
#include <filesystem>
#include <sstream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include "jihad/common/no_exceptions.hpp"

namespace jihad::fleet::csv_envelope {

// ---------------------------------------------------------------------------
// Bound constants — `constexpr` so they participate in compile-time checks
// and so the Rule #14 parity test can compare exact numeric literals
// against the Python `_csv_envelope.py` module. The Python side carries
// identical numeric values; a divergence breaks the parity test.
// ---------------------------------------------------------------------------

// Axes (independent variables that grid the lookup tables).
inline constexpr double kMachMin = 0.0;
inline constexpr double kMachMax = 25.0;

inline constexpr double kAlphaDegMin = -180.0;
inline constexpr double kAlphaDegMax = 180.0;

inline constexpr double kDeflectionDegMin = -45.0;
inline constexpr double kDeflectionDegMax = 45.0;

inline constexpr double kReynoldsMin = 1.0e2;
inline constexpr double kReynoldsMax = 1.0e10;

// Aerodynamic coefficients (dimensionless).
inline constexpr double kCnMin = -50.0;
inline constexpr double kCnMax =  50.0;

inline constexpr double kCmMin = -150.0;
inline constexpr double kCmMax =  150.0;

inline constexpr double kCdCaMin =  -2.0;
inline constexpr double kCdCaMax =  10.0;

inline constexpr double kCllMin = -20.0;
inline constexpr double kCllMax =  20.0;

// Damping derivatives (per-rad, dimensionless).
inline constexpr double kDampingMin = -200.0;
inline constexpr double kDampingMax =  200.0;

// Fin / hinge / body effectiveness coefficients (per-rad-ish, dimensionless).
inline constexpr double kFinEffMin = -50.0;
inline constexpr double kFinEffMax =  50.0;

// Thrust curve fields (SI).
inline constexpr double kTimeSMin = 0.0;
inline constexpr double kTimeSMax = 3600.0;

inline constexpr double kThrustNMin = 0.0;
inline constexpr double kThrustNMax = 50.0e6;

inline constexpr double kMdotKgSMin = 0.0;
inline constexpr double kMdotKgSMax = 20000.0;


// ---------------------------------------------------------------------------
// Imperial-unit detection — header substrings that mark a non-SI input.
//
// Mirrors `_csv_envelope._IMPERIAL_TOKENS` exactly. Imperial-unit CSVs
// MUST be rejected at the load boundary: every consumer downstream
// (Simulator, controllers, allocators) assumes SI. Silently accepting
// `Thrust (lbf)` and using the raw number as Newtons produces a 4.448×
// error invisible to every downstream test (Mars Climate Orbiter class).
// ---------------------------------------------------------------------------

namespace detail {

inline std::string normalise(std::string_view raw) {
    std::string s(raw);
    // Strip leading whitespace + UTF-8 BOM.
    while (!s.empty() && (s.front() == ' ' || s.front() == '\t' ||
                          s.front() == '\r' || s.front() == '\n')) {
        s.erase(s.begin());
    }
    if (s.size() >= 3 &&
        static_cast<unsigned char>(s[0]) == 0xEF &&
        static_cast<unsigned char>(s[1]) == 0xBB &&
        static_cast<unsigned char>(s[2]) == 0xBF) {
        s.erase(0, 3);
    }
    while (!s.empty() && (s.back() == ' ' || s.back() == '\t' ||
                          s.back() == '\r' || s.back() == '\n')) {
        s.pop_back();
    }
    std::transform(s.begin(), s.end(), s.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return s;
}

// Bracketed / paren tokens — substring match.
inline constexpr std::array<std::string_view, 5> kBracketedTokens = {
    "(lb)", "[lb]", "(in)", "[in]",
    "(ft)",  // bracketed [ft] folded into the substring check too — see loop.
};

// Bare-word tokens — match as a whole word after splitting on separators.
inline constexpr std::array<std::string_view, 12> kBareWordTokens = {
    "lbf", "lbs", "lb-s", "psi", "psf", "slug",
    "btu", "hp", "mph", "knot", "fpm", "fps",
};

}  // namespace detail

[[nodiscard]] inline bool detect_imperial_token(std::string_view header,
                                                std::string& out_token) {
    const std::string norm = detail::normalise(header);
    // Bracketed substring match.
    for (auto tok : detail::kBracketedTokens) {
        if (norm.find(tok) != std::string::npos) {
            out_token = std::string(tok);
            return true;
        }
    }
    // Also catch `[ft]` as substring (the only bracketed form not in the
    // array above — kept here to keep `kBracketedTokens` short).
    if (norm.find("[ft]") != std::string::npos) {
        out_token = "[ft]";
        return true;
    }
    // Bare-word: split on common separators + check word boundary.
    std::string sep = norm;
    for (char& c : sep) {
        if (c == '(' || c == ')' || c == '[' || c == ']' ||
            c == '/' || c == '-' || c == '_' || c == ',') {
            c = ' ';
        }
    }
    std::istringstream iss(sep);
    std::string word;
    while (iss >> word) {
        for (auto tok : detail::kBareWordTokens) {
            if (word == tok) {
                out_token = std::string(tok);
                return true;
            }
        }
    }
    return false;
}

inline void detect_imperial_units(
    const std::vector<std::string>& headers,
    const std::filesystem::path& path)
{
    for (const auto& h : headers) {
        if (h.empty()) continue;
        std::string token;
        if (detect_imperial_token(h, token)) {
            std::ostringstream oss;
            oss << path.string()
                << ": Imperial-unit header '" << h << "' rejected"
                << " (token '" << token << "'). JIHAD CSV imports are SI"
                << " only (N, m, kg, s, deg). Convert at the source —"
                << " see docs/system/CSV_IMPORT_CONTRACT.md.";
            JIHAD_THROW_OR_TRAP(std::runtime_error(oss.str()));
        }
    }
}


// ---------------------------------------------------------------------------
// Per-cell validators — one entry-point per quantity. Each throws on
// failure with a fail-loud message that locates the offending row + column
// + value + envelope. Returns the value unchanged on success so callers
// can use it as a wrapper around the row[col] read.
// ---------------------------------------------------------------------------

inline double require_finite_in_range(std::string_view name,
                                      double value,
                                      const std::filesystem::path& path,
                                      std::size_t row_no,
                                      double lo,
                                      double hi)
{
    if (!std::isfinite(value)) {
        std::ostringstream oss;
        oss << path.string() << ":row " << row_no
            << ": non-finite " << name << "=" << value
            << " (NaN/Inf not allowed in catalog imports;"
            << " fix the source CSV).";
        JIHAD_THROW_OR_TRAP(std::runtime_error(oss.str()));
    }
    if (value < lo || value > hi) {
        std::ostringstream oss;
        oss << path.string() << ":row " << row_no
            << ": " << name << "=" << value
            << " out of envelope [" << lo << ", " << hi << "]."
            << " JIHAD physical-envelope rejection — see"
            << " docs/system/PHYSICAL_ENVELOPE.yaml::csv-import-" << name << ".";
        JIHAD_THROW_OR_TRAP(std::runtime_error(oss.str()));
    }
    return value;
}

// Convenience wrappers — one per known column family.
inline double require_mach(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("Mach", v, p, r, kMachMin, kMachMax);
}
inline double require_alpha_deg(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("alpha_deg", v, p, r, kAlphaDegMin, kAlphaDegMax);
}
inline double require_deflection_deg(std::string_view name, double v,
                                     const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range(name, v, p, r, kDeflectionDegMin, kDeflectionDegMax);
}
inline double require_reynolds(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("Reynolds", v, p, r, kReynoldsMin, kReynoldsMax);
}
inline double require_cn(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("Cn", v, p, r, kCnMin, kCnMax);
}
inline double require_cm(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("Cm", v, p, r, kCmMin, kCmMax);
}
inline double require_cd_ca(std::string_view name, double v,
                            const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range(name, v, p, r, kCdCaMin, kCdCaMax);
}
inline double require_cll(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("Cll", v, p, r, kCllMin, kCllMax);
}
inline double require_damping(std::string_view name, double v,
                              const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range(name, v, p, r, kDampingMin, kDampingMax);
}
inline double require_fin_eff(std::string_view name, double v,
                              const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range(name, v, p, r, kFinEffMin, kFinEffMax);
}
inline double require_time_s(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("time_s", v, p, r, kTimeSMin, kTimeSMax);
}
inline double require_thrust_n(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("thrust_N", v, p, r, kThrustNMin, kThrustNMax);
}
inline double require_mdot_kg_s(double v, const std::filesystem::path& p, std::size_t r) {
    return require_finite_in_range("mdot_kg_s", v, p, r, kMdotKgSMin, kMdotKgSMax);
}

}  // namespace jihad::fleet::csv_envelope
