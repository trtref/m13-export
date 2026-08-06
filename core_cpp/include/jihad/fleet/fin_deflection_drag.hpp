// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/fleet/fin_deflection_drag.hpp — Fin deflection drag table loader.
//
// Loaded from
// ``web/public/data/rocket_models/<id>/fin_deflection_drag.csv``
// (single-stage) or
// ``web/public/data/rocket_models/<id>/stages/<stage>/fin_deflection_drag.csv``
// (multi-stage). Supplies the Cd_delta table that ``AerodynamicsModel``
// consumes via ``AeroTables.cd_delta`` for per-fin drag from deflection.
//
// Schema (committed catalog ships exactly two header variants):
//
//   Mach, delta_deg, Cd_delta            (6 rockets — canonical)
//   Mach, def_deg,   Cd_delta            (2 rockets — def_deg alias)
//
// Only ~8 of the 25 fleet rockets ship this CSV; the remainder rely on
// fin drag computed from the Cd-axis sweep in aero_coeffs.csv. The
// loader is therefore optional in the factory — its absence is not a
// flight-blocker.
//
// Column-name resolution mirrors ``_load_fin_drag_from_df`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py:791`` exactly. ``find_column``
// lower-cases candidates so we list canonical lower-case forms here.
//
//   Mach     ← {mach}
//   delta    ← {delta_deg, def_deg, delta}
//   Cd_delta ← {cd_delta, cd_d}
//
// @req SR-DSN-FLEET-FINDRAG-001
//   Loader accepts every committed fin_deflection_drag.csv with byte-
//   identical keyword resolution to the Python reference.
//
// @req SR-DSN-FLEET-FINDRAG-002
//   Loader rejects: missing required columns, negative Mach, incomplete
//   grids, and non-finite cells. Deterministic across reloads.

#pragma once

#include <cstddef>
#include <filesystem>
#include <vector>

namespace jihad::fleet {

/// Per-fin drag-from-deflection grid for one rocket (or one stage).
///
/// 2D layout: cd_delta has size M * D, row-major with Mach as the
/// outer index. Use ``index(i_mach, k_delta)`` to dereference;
/// interpolation lives in a higher layer (``AerodynamicsModel``).
struct FinDeflectionDragTable {
    std::vector<double> mach_axis;       ///< sorted unique Mach numbers
    std::vector<double> delta_axis_deg;  ///< sorted unique delta values (deg)
    std::vector<double> cd_delta;        ///< flat row-major (size = M*D)

    std::size_t mach_count()  const { return mach_axis.size(); }
    std::size_t delta_count() const { return delta_axis_deg.size(); }
    std::size_t cell_count()  const { return mach_count() * delta_count(); }

    std::size_t index(std::size_t i_mach, std::size_t k_delta) const {
        return i_mach * delta_count() + k_delta;
    }

    double cd_delta_at(std::size_t i_mach, std::size_t k_delta) const {
        return cd_delta[index(i_mach, k_delta)];
    }
};

/// Load + validate one fin_deflection_drag.csv. Throws ``CsvParseError``
/// on IO / format issues and ``std::runtime_error`` on:
///   * missing required column (Mach / delta-alias / Cd_delta-alias)
///   * incomplete grid (some Mach×delta cell missing or duplicated)
///   * negative Mach values
///   * non-finite numeric cell
FinDeflectionDragTable load_fin_deflection_drag(
    const std::filesystem::path& path);

}  // namespace jihad::fleet
