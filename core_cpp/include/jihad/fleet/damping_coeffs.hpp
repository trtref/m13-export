// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/fleet/damping_coeffs.hpp — Body damping derivative table loader.
//
// Loaded from ``web/public/data/rocket_models/<id>/damping_coeffs.csv``
// (single-stage) or
// ``web/public/data/rocket_models/<id>/stages/<stage>/damping_coeffs.csv``
// (multi-stage).
//
// Schema variants observed across the committed catalog:
//
//   * 5-col legacy:  Mach, alpha_deg, Cmq, Cnq, Clp
//   * 7-col modern:  Mach, alpha_deg, Cmq, Cnq, Clp, Clnr, Cyr
//
// The 7-col form adds yaw-moment damping (Clnr) and side-force damping
// (Cyr); both are optional — the C++ ``AerodynamicsConfig`` carries
// ``Cnq_default = -5.0`` etc. for the missing entries (legacy fallback
// path mirrors ``aerodynamics.py:781``).
//
// Column-name resolution mirrors ``_load_damping_from_df`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py:697`` exactly. ``find_column``
// lower-cases candidates, so we list only the canonical lower-case form
// here; the actual files mix Mach/mach/MACH freely.
//
//   Mach     ← {mach}
//   alpha_deg← {alpha_deg, alpha}
//   Cmq      ← {cmq}
//   Cnq      ← {cnq}
//   Clp      ← {clp}
//   Clnr     ← {clnr}        (optional)
//   Cyr      ← {cyr}          (optional)
//
// The loader expects a *complete* (Mach × alpha) grid for the required
// triple (Cmq, Cnq, Clp). When Clnr / Cyr columns are present, they
// must also be dense over the same axes; partial coverage is rejected
// (no NaN sentinels in the output).
//
// @req SR-DSN-FLEET-DAMPING-001
//   Loader accepts every committed damping_coeffs.csv with byte-identical
//   keyword resolution to the Python reference.
//
// @req SR-DSN-FLEET-DAMPING-002
//   Loader rejects: missing required columns, negative Mach, incomplete
//   grids, and non-finite cells. Optional Clnr/Cyr must be absent (slot
//   empty) or fully dense (slot populated) — never partial.

#pragma once

#include <cstddef>
#include <filesystem>
#include <optional>
#include <vector>

namespace jihad::fleet {

/// Body damping derivative grid for one rocket (or one stage).
///
/// Layout: rectangular (mach_axis.size() × alpha_axis_deg.size()),
/// stored row-major with Mach as the outer index. Use
/// ``index(i_mach, i_alpha)`` to dereference cleanly; interpolation
/// lives in a higher layer (``AerodynamicsModel``).
struct DampingCoeffsTable {
    std::vector<double> mach_axis;       ///< sorted unique Mach numbers
    std::vector<double> alpha_axis_deg;  ///< sorted unique alpha values (deg)

    // Required pitch / yaw / roll damping coefficients.
    std::vector<double> cmq;             ///< flat row-major (size = M*A)
    std::vector<double> cnq;
    std::vector<double> clp;

    // Optional yaw-moment damping (Clnr) and side-force damping (Cyr).
    // Empty optional ⇒ column was absent in the source CSV ⇒ caller
    // should fall back to the AerodynamicsConfig defaults.
    std::optional<std::vector<double>> clnr_opt;
    std::optional<std::vector<double>> cyr_opt;

    std::size_t mach_count()  const { return mach_axis.size(); }
    std::size_t alpha_count() const { return alpha_axis_deg.size(); }
    std::size_t cell_count()  const { return mach_count() * alpha_count(); }

    /// Linear index into a flat row-major coefficient array.
    std::size_t index(std::size_t i_mach, std::size_t i_alpha) const {
        return i_mach * alpha_count() + i_alpha;
    }

    bool has_clnr() const { return clnr_opt.has_value(); }
    bool has_cyr()  const { return cyr_opt.has_value(); }

    double cmq_at(std::size_t i_mach, std::size_t i_alpha) const {
        return cmq[index(i_mach, i_alpha)];
    }
    double cnq_at(std::size_t i_mach, std::size_t i_alpha) const {
        return cnq[index(i_mach, i_alpha)];
    }
    double clp_at(std::size_t i_mach, std::size_t i_alpha) const {
        return clp[index(i_mach, i_alpha)];
    }
};

/// Load + validate one damping_coeffs.csv. Throws ``CsvParseError`` on
/// IO / format issues and ``std::runtime_error`` on:
///   * missing required column (no alias matched: Mach / alpha / Cmq / Cnq / Clp)
///   * incomplete grid (some Mach×alpha pair missing or duplicated)
///   * negative Mach values
///   * non-finite numeric cell
///   * partial Clnr or Cyr coverage (column present but some cells missing)
DampingCoeffsTable load_damping_coeffs(const std::filesystem::path& path);

}  // namespace jihad::fleet
