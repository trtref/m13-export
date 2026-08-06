// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/fleet/aero_coeffs.hpp — Static aerodynamic coefficients table.
//
// Loaded from ``web/public/data/rocket_models/<id>/aero_coeffs.csv``.
// Each committed file stores a complete (Mach × alpha) grid with three
// coefficient columns:
//   * Cd (or Ca, preferred when both present) — axial / drag coefficient
//   * Cn — normal force coefficient
//   * Cm — pitch moment coefficient about the reference point
//
// Column-name resolution mirrors ``rocket_data_loader.py`` exactly:
//   Mach     ← {Mach, mach, MACH}
//   alpha_deg← {alpha_deg, Alpha, alpha, ALPHA}
//   Cd       ← {Ca, CA, ca, Cd, CD, cd}   (Ca takes precedence)
//   Cn       ← {Cn, CN, cn}
//   Cm       ← {Cm, CM, cm}
//
// The loader expects a *complete* grid — every (Mach, alpha) pair listed
// in the file must appear exactly once. All 19 committed rocket catalogs
// satisfy this property (verified at session start).
//
// @req SR-DSN-FLEET-AERO-001
//   The C++ loader MUST accept every committed aero_coeffs.csv and
//   produce identical Cd/Cn/Cm samples to the Python reference (bit
//   exact at byte-roundtrip — value-exact at IEEE 754 double).
//
// @req SR-DSN-FLEET-AERO-002
//   Loading is deterministic across reloads — same file twice yields
//   ==-equal axes + coefficient arrays.

#pragma once

#include <cstddef>
#include <filesystem>
#include <vector>

namespace jihad::fleet {

/// Aerodynamic coefficient grid for one rocket.
///
/// Layout: rectangular (mach_axis.size() × alpha_axis.size()), stored
/// row-major with Mach as the outer index. Use ``at(i_mach, i_alpha)``
/// to dereference cleanly; interpolation lives in a higher layer.
struct AeroCoeffsTable {
    std::vector<double> mach_axis;       ///< sorted unique Mach numbers
    std::vector<double> alpha_axis_deg;  ///< sorted unique alpha values (deg)
    std::vector<double> cd;              ///< flat row-major (size = M*A)
    std::vector<double> cn;
    std::vector<double> cm;

    std::size_t mach_count()  const { return mach_axis.size(); }
    std::size_t alpha_count() const { return alpha_axis_deg.size(); }
    std::size_t cell_count()  const { return mach_count() * alpha_count(); }

    /// Linear index into ``cd`` / ``cn`` / ``cm`` for grid cell (i,j).
    std::size_t index(std::size_t i_mach, std::size_t i_alpha) const {
        return i_mach * alpha_count() + i_alpha;
    }
    double cd_at(std::size_t i_mach, std::size_t i_alpha) const {
        return cd[index(i_mach, i_alpha)];
    }
    double cn_at(std::size_t i_mach, std::size_t i_alpha) const {
        return cn[index(i_mach, i_alpha)];
    }
    double cm_at(std::size_t i_mach, std::size_t i_alpha) const {
        return cm[index(i_mach, i_alpha)];
    }
};

/// Load + validate one aero_coeffs.csv. Throws ``CsvParseError`` on IO /
/// format issues and ``std::runtime_error`` on:
///   * missing required column (no alias matched)
///   * incomplete grid (some Mach×alpha pair missing or duplicated)
///   * negative Mach values
///   * non-finite numeric cell
AeroCoeffsTable load_aero_coeffs(const std::filesystem::path& path);

}  // namespace jihad::fleet
