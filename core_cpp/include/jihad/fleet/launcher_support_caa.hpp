// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_essential

// jihad/fleet/launcher_support_caa.hpp — Optional launcher-support axial
// coefficient table loader.
//
// Catalog schema:
//
//   Mach,Reynolds_per_m,CAA
//
// The Reynolds coordinate is rho*V/mu [1/m].  It intentionally carries no
// vehicle reference length because recovered source decks may author that
// reduced coordinate directly.  The table is aerodynamic catalog data:
// AerodynamicsModel owns interpolation; launchers receive only the evaluated
// coefficient at the current boundary.

#pragma once

#include <cstddef>
#include <filesystem>
#include <vector>

namespace jihad::fleet {

/// Dense 2-D CAA(Mach, Reynolds_per_m) grid.
///
/// Layout is row-major [Mach][Reynolds]; Reynolds varies fastest.
struct LauncherSupportCaaTable {
    std::vector<double> mach_axis;
    std::vector<double> reynolds_axis_per_m;
    std::vector<double> caa;

    std::size_t mach_count() const noexcept { return mach_axis.size(); }
    std::size_t reynolds_count() const noexcept {
        return reynolds_axis_per_m.size();
    }
    std::size_t cell_count() const noexcept {
        return mach_count() * reynolds_count();
    }
    std::size_t index(
        std::size_t mach_index,
        std::size_t reynolds_index) const noexcept {
        return mach_index * reynolds_count() + reynolds_index;
    }
};

/// Load and validate an optional launcher-support CAA CSV.
///
/// Throws on missing columns, duplicate/incomplete grid cells, non-finite or
/// out-of-envelope axes, negative CAA, and IO/CSV errors.
LauncherSupportCaaTable load_launcher_support_caa(
    const std::filesystem::path& path);

}  // namespace jihad::fleet
