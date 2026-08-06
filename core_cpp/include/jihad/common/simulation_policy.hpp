// SPDX-License-Identifier: Apache-2.0
#pragma once

namespace jihad::simulation_policy {

/// System-owned default integration step for simulation paths.
///
/// This is a run policy, not vehicle-catalog physics. Callers may still pass
/// an explicit step when a named algorithm or qualification case requires it.
inline constexpr double kDefaultDtS = 0.01;

}  // namespace jihad::simulation_policy
