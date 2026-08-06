// SPDX-License-Identifier: Apache-2.0
//
// launcher_test_helpers.hpp — shared attitude-quaternion helpers for the
// launcher TYPED tests (R7.21).
//
// Rule #23 (Reusability) root-cause fix: `VerticalQuat()` and
// `LevelNorthQuat()` were copy-pasted per test file. The J-R7.21.20a
// property + reproducibility follow-up tests were then appended to several
// launcher test files calling `VerticalQuat()` / `LevelNorthQuat()` even
// though those files only defined differently-named local helpers
// (`VerticalUpQuat`, `LevelTruckQuat`, or none) — so silo / tower / tel /
// canister_vls / aircraft_pylon / aircraft_rail never compiled. This header
// is the single source of truth so a future launcher test cannot drift the
// same way.
//
// CATEGORY: design_only (test fixture)

#pragma once

#include <cmath>

#include "jihad/common/types.hpp"

namespace jihad::test {

// Body-X aligned with NED-X (level, pointing north): identity quaternion.
inline jihad::Vector4 LevelNorthQuat() {
    return jihad::Vector4(1.0, 0.0, 0.0, 0.0);
}

// Body-X aligned with NED -Z (straight up): pitch-up 90° about NED-Y.
// Body→NED quaternion, scalar-first [w,x,y,z]: q = [cos45°, 0, sin45°, 0].
// R(q) maps body-X to (0, 0, -1) in NED (+Z is down).
inline jihad::Vector4 VerticalQuat() {
    const double s = std::sqrt(0.5);  // cos(45°) = sin(45°) = √2/2
    return jihad::Vector4(s, 0.0, s, 0.0);
}

}  // namespace jihad::test
