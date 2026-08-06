// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/fleet/ca_3d_coeffs.hpp — 3D axial-force (CA) table loader for the
// motor-on / motor-off pair.
//
// Loaded from
//   ``web/public/data/rocket_models/<id>/ca_3d_coeffs_motor_on.csv``
//   ``web/public/data/rocket_models/<id>/ca_3d_coeffs_motor_off.csv``
// (single-stage), or
//   ``web/public/data/rocket_models/<id>/stages/<stage>/ca_3d_coeffs_motor_on.csv``
//   ``web/public/data/rocket_models/<id>/stages/<stage>/ca_3d_coeffs_motor_off.csv``
// (multi-stage).
//
// Both files share a single 3D schema:
//
//   Mach, alpha_deg, Reynolds, Ca
//
// Reynolds is technically optional in the Python loader (legacy 2D
// fallback) but every committed rocket ships the 3D form. The loader
// detects both: presence of the Reynolds column → 3D; absence → 2D
// Mach × alpha → CA.
//
// Column-name resolution mirrors ``_load_ca_3d_from_df`` and
// ``_load_ca_3d_motor_pair`` in
// ``6DOF_v4_pure/dynamics/aerodynamics.py:827, 877`` exactly.
//
//   Mach     ← {mach}
//   alpha_deg← {alpha_deg, alpha}
//   Reynolds ← {reynolds, re}             (optional → 3D vs 2D)
//   Ca       ← {ca, ca_motor_on, ca_motor_off}
//
// The companion helper ``load_ca_3d_pair(rocket_dir)`` loads both
// motor_on + motor_off files together and returns a `Ca3dPair` so the
// factory can wire the motor-state-aware CA lookup in
// `AerodynamicsModel::AeroTables.ca` with `ca_has_reynolds=true`.
//
// @req SR-DSN-FLEET-CA3D-001
//   Loader accepts every committed ca_3d_coeffs_motor_*.csv with byte-
//   identical keyword resolution to the Python reference.
//
// @req SR-DSN-FLEET-CA3D-002
//   Loader rejects: missing Mach/alpha/Ca columns, negative Mach,
//   incomplete grids, and non-finite cells. Reynolds axis is optional.

#pragma once

#include <cstddef>
#include <filesystem>
#include <vector>

namespace jihad::fleet {

/// 3D (Mach × alpha × Reynolds) axial-force coefficient grid for one
/// rocket / stage / motor state.
///
/// Layout: row-major; Mach varies slowest, Reynolds varies fastest.
/// When ``has_reynolds == false`` the table is 2D (size = M*A) and the
/// ``reynolds_axis`` vector is empty.
struct Ca3dCoeffsTable {
    bool has_reynolds = false;

    std::vector<double> mach_axis;          ///< sorted unique Mach numbers
    std::vector<double> alpha_axis_deg;     ///< sorted unique alpha values (deg)
    std::vector<double> reynolds_axis;      ///< sorted; empty when 2D
    std::vector<double> ca;                 ///< flat row-major (M*A or M*A*R)

    std::size_t mach_count()     const { return mach_axis.size(); }
    std::size_t alpha_count()    const { return alpha_axis_deg.size(); }
    std::size_t reynolds_count() const { return reynolds_axis.size(); }
    std::size_t cell_count()     const {
        return has_reynolds
            ? mach_count() * alpha_count() * reynolds_count()
            : mach_count() * alpha_count();
    }

    /// Linear index for the 2D layout. Caller must verify ``!has_reynolds``.
    std::size_t index_2d(std::size_t i_mach, std::size_t j_alpha) const {
        return i_mach * alpha_count() + j_alpha;
    }

    /// Linear index for the 3D layout. Caller must verify ``has_reynolds``.
    std::size_t index_3d(std::size_t i_mach,
                         std::size_t j_alpha,
                         std::size_t k_re) const {
        return (i_mach * alpha_count() + j_alpha) * reynolds_count() + k_re;
    }
};

/// Pair of CA tables that share the same axes — used by the rocket
/// simulator factory to wire motor-state-aware axial drag.
struct Ca3dPair {
    Ca3dCoeffsTable motor_on;
    Ca3dCoeffsTable motor_off;
};

/// Load + validate one ca_3d_coeffs_motor_*.csv. Throws ``CsvParseError``
/// on IO / format issues and ``std::runtime_error`` on:
///   * missing required column (Mach / alpha / Ca)
///   * incomplete grid (some axis tuple missing or duplicated)
///   * negative Mach values
///   * non-finite numeric cell
Ca3dCoeffsTable load_ca_3d_coeffs(const std::filesystem::path& path);

/// Load both motor_on + motor_off files from the same rocket
/// directory. Either path missing → ``std::runtime_error``. The two
/// tables need not share identical axes (Python loads them
/// independently); callers that require axis-equality must check.
Ca3dPair load_ca_3d_pair(const std::filesystem::path& rocket_dir);

}  // namespace jihad::fleet
