// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/fleet/roll_aero_coeffs.hpp — Body-axis roll-moment coefficient loader
// (Cll_body vs Mach, alpha, fin roll deflection).
//
// Loaded from
// ``web/public/data/rocket_models/<id>/roll_aero_coeffs.csv``
// (single-stage) or
// ``web/public/data/rocket_models/<id>/stages/<stage>/roll_aero_coeffs.csv``
// (multi-stage). Supplies the Cll_body(Mach, alpha, def_roll) table that
// ``AerodynamicsModel`` consumes via ``AeroTables.cll_roll`` for the
// roll-moment-from-fin-deflection contribution. Cll_body is the one accepted
// meaning: the final physical body-axis coefficient. Source-specific
// intermediates must be converted before this loader is called.
//
// Schema variants observed across the committed catalog (column order
// differs between rocket families; the loader resolves by name, not
// position):
//
//   Mach, alpha_deg, def_roll, Cll_body
//   Mach, delta_roll, alpha_deg, Cll_body
//
// Column-name resolution mirrors ``_load_roll_aero_coeffs_from_df`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py`` exactly:
//
//   Mach     ← {mach}
//   alpha_deg← {alpha_deg, alpha}
//   def_roll ← {def_roll, delta_roll, def_roll_deg}
//   Cll_body ← {cll_body}
//
// @req SR-DSN-FLEET-ROLLAERO-001
//   Loader accepts every committed roll_aero_coeffs.csv with byte-
//   identical keyword resolution to the Python reference.
//
// @req SR-DSN-FLEET-ROLLAERO-002
//   Loader rejects: missing required columns, negative Mach,
//   incomplete grids, and non-finite cells. Deterministic reloads.

#pragma once

#include <cstddef>
#include <filesystem>
#include <vector>

namespace jihad::fleet {

/// 3D (Mach × alpha × def_roll) roll-moment coefficient grid for one
/// rocket / stage.
///
/// Layout: row-major. Mach varies slowest; def_roll varies fastest.
struct RollAeroCoeffsTable {
    std::vector<double> mach_axis;          ///< sorted unique Mach numbers
    std::vector<double> alpha_axis_deg;     ///< sorted unique alpha values (deg)
    std::vector<double> def_roll_axis_deg;  ///< sorted unique fin-roll deflections (deg)
    std::vector<double> cll;                ///< flat row-major (M*A*R)

    std::size_t mach_count()      const { return mach_axis.size(); }
    std::size_t alpha_count()     const { return alpha_axis_deg.size(); }
    std::size_t def_roll_count()  const { return def_roll_axis_deg.size(); }
    std::size_t cell_count()      const {
        return mach_count() * alpha_count() * def_roll_count();
    }

    std::size_t index(std::size_t i_mach,
                      std::size_t j_alpha,
                      std::size_t k_roll) const {
        return (i_mach * alpha_count() + j_alpha) * def_roll_count() + k_roll;
    }
};

/// Load + validate one roll_aero_coeffs.csv. Throws ``CsvParseError``
/// on IO / format issues and ``std::runtime_error`` on:
///   * missing required column (Mach / alpha / def_roll-alias / Cll_body)
///   * incomplete grid (some axis tuple missing or duplicated)
///   * negative Mach values
///   * non-finite numeric cell
RollAeroCoeffsTable load_roll_aero_coeffs(const std::filesystem::path& path);

}  // namespace jihad::fleet
