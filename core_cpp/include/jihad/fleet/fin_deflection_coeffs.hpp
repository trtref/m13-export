// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/fleet/fin_deflection_coeffs.hpp — Fin control effectiveness loader.
//
// Loaded from
// ``web/public/data/rocket_models/<id>/fin_deflection_coeffs.csv``
// (single-stage) or
// ``web/public/data/rocket_models/<id>/stages/<stage>/fin_deflection_coeffs.csv``
// (multi-stage). Supplies the CN_delta and CM_delta tables that
// ``AerodynamicsModel`` consumes via ``AeroTables.cn_delta`` /
// ``AeroTables.cm_delta`` (set ``fin_effectiveness_3d=true`` for the
// 3D variant).
//
// ---------------------------------------------------------------------------
// Two supported formats — auto-detected from the column names
// ---------------------------------------------------------------------------
//
//   2D — Mach × delta:
//     Mach, <delta_alias>, <Cn_alias>, <Cm_alias>
//
//   3D — Mach × alpha × delta:
//     Mach, alpha_deg, <delta_alias>, <Cn_alias>, <Cm_alias>
//
// Detection rule mirrors ``_load_fin_deflection_coeffs_from_df`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py:968`` exactly, with one
// degenerate-axis collapse extension that the Python loader does not
// (yet) implement:
//
//   1. Find a delta column from {delta_deg, def_deg, def_pitch, delta}.
//   2. Find an alpha column 'alpha_deg'.
//   3. If both → 3D table. Then if the resulting ``alpha_axis_deg``
//      contains exactly one value (degenerate axis), collapse to 2D
//      (Mach × delta) — the underlying flat array layout is already
//      byte-identical so no data is synthesised or discarded. This
//      lets legacy tables with alpha_deg pinned at 0
//      load without rejection. @req SR-DSN-FLEET-FINDEF-DEGEN-001.
//      If delta only → 2D Mach × delta.
//      If alpha only (no delta) → REJECT — this is the per-radian
//      derivative form, which produces incorrect control forces. The
//      Python loader raises AeroDataError; the C++ loader raises
//      std::runtime_error with the same explanation.
//      If neither → REJECT (no usable axis).
//
// ---------------------------------------------------------------------------
// Column-name aliases (case-insensitive — ``find_column`` lower-cases first)
// ---------------------------------------------------------------------------
//   Mach       ← {mach}
//   alpha_deg  ← {alpha_deg, alpha}
//   delta      ← {delta_deg, def_deg, def_pitch, delta}
//   CN_delta   ← {cn_delta, cnd, cn_d}
//   CM_delta   ← {cm_delta, cmd, cm_d}
//
// Extra fleet-specific columns (e.g. Cl_d roll-from-pitch, CH_d hinge
// moment) are ignored at this layer — only the CN/CM pair feeds the
// flight-path AerodynamicsModel today.
//
// @req SR-DSN-FLEET-FINDEF-001
//   Loader accepts every committed dense-grid fin_deflection_coeffs.csv
//   in 2D or 3D form, with byte-identical keyword resolution to the
//   Python reference.
//
// @req SR-DSN-FLEET-FINDEF-002
//   Loader rejects: missing required columns, alpha-only files (no
//   delta column), negative Mach, incomplete grids, and non-finite
//   cells. Output struct sizes are dense (M*D for 2D, M*A*D for 3D).

#pragma once

#include <cstddef>
#include <filesystem>
#include <vector>

namespace jihad::fleet {

/// Fin control-effectiveness grid for one rocket (or one stage).
///
/// Layout depends on ``is_3d``:
///   * 2D: cn_delta / cm_delta have size  M * D  (row-major Mach × delta).
///   * 3D: cn_delta / cm_delta have size  M * A * D
///         (row-major Mach × alpha × delta;
///          alpha varies fastest within each Mach block,
///          delta varies fastest within each alpha block).
///
/// ``alpha_axis_deg`` is empty when ``is_3d == false``.
struct FinDeflectionCoeffsTable {
    bool is_3d = false;

    std::vector<double> mach_axis;          ///< sorted unique Mach numbers
    std::vector<double> alpha_axis_deg;     ///< 3D only — empty for 2D
    std::vector<double> delta_axis_deg;     ///< sorted unique delta values

    std::vector<double> cn_delta;           ///< CN_delta (or Cnd alias) flat row-major
    std::vector<double> cm_delta;           ///< CM_delta (or Cmd alias) flat row-major

    std::size_t mach_count()  const { return mach_axis.size(); }
    std::size_t alpha_count() const { return alpha_axis_deg.size(); }
    std::size_t delta_count() const { return delta_axis_deg.size(); }
    std::size_t cell_count()  const {
        return is_3d ? (mach_count() * alpha_count() * delta_count())
                     : (mach_count() * delta_count());
    }

    /// Linear index for the 2D layout. Caller must verify ``!is_3d``.
    std::size_t index_2d(std::size_t i_mach, std::size_t k_delta) const {
        return i_mach * delta_count() + k_delta;
    }

    /// Linear index for the 3D layout. Caller must verify ``is_3d``.
    std::size_t index_3d(std::size_t i_mach,
                         std::size_t j_alpha,
                         std::size_t k_delta) const {
        return (i_mach * alpha_count() + j_alpha) * delta_count() + k_delta;
    }
};

/// Load + validate one fin_deflection_coeffs.csv. Throws ``CsvParseError``
/// on IO / format issues and ``std::runtime_error`` on:
///   * missing required column (Mach / Cn-alias / Cm-alias / a delta-alias)
///   * alpha-only format (Mach×alpha with no delta column — unsupported
///     per-radian-derivative form, matches Python rejection)
///   * incomplete grid (some axis tuple missing or duplicated)
///   * negative Mach values
///   * non-finite numeric cell
FinDeflectionCoeffsTable load_fin_deflection_coeffs(
    const std::filesystem::path& path);

}  // namespace jihad::fleet
