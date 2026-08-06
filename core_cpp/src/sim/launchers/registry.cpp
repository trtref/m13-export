// SPDX-License-Identifier: Apache-2.0
//
// jihad/sim/launchers/registry.cpp — Launcher registry singleton (R7.21).
//
// CATEGORY: design_only
//
// @req SR-LAUNCH-REG-001

#include "jihad/sim/launchers/registry.hpp"

namespace jihad::sim::launchers {

LauncherRegistry& launcher_registry() {
    // Magic statics give us thread-safe, lazy-initialised singleton.
    static LauncherRegistry instance;  // allow-nondeterminism: magic-static plugin registry — thread-safe lazy init, populated by static JIHAD_REGISTER_LAUNCHER, holds no numerical run-state (mirrors gnc::*_registry()).
    return instance;
}

// `force_link_launcher_registrations()` is intentionally **defined in
// `launcher_registrations.cpp`** (not here). Defining it in the same TU as
// the `JIHAD_REGISTER_LAUNCHER` invocations is what defeats dead-stripping
// — calling the symbol forces the linker to keep that TU and along with
// it the static-init registration objects. Mirrors the
// `force_link_algorithm_registrations()` placement in
// `core_cpp/src/gnc/algorithm_registrations.cpp`.

}  // namespace jihad::sim::launchers
