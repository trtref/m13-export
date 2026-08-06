// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/registry.hpp — Launcher pluginization registry (R7.21).
//
//
// @req SR-LAUNCH-REG-001
//
// =============================================================================
// What this file is
// =============================================================================
// Mirrors the `jihad::gnc::AlgorithmRegistry<Base>` template from
// `core_cpp/include/jihad/gnc/registry.hpp`. Re-using the same pattern keeps
// the discovery + factory + metadata flow uniform across guidance, control,
// navigation, allocation — and now launchers.
//
//   - The template + metadata struct + DAL/availability enums are imported
//     from `jihad::gnc` (single source of truth — no duplication).
//   - `launcher_registry()` returns the singleton instance specialised for
//     `ILauncherModel`.
//   - `JIHAD_REGISTER_LAUNCHER(Class, "id", .display_name=..., .dal=..., ...)`
//     is the static-init macro every archetype uses.
//   - `force_link_launcher_registrations()` is the symbol the pybind11 module
//     calls to defeat dead-stripping under `-Wl,--gc-sections`.
//
// Pattern reference: `core_cpp/include/jihad/gnc/registry.hpp` lines 232-274
// for `JIHAD_REGISTER_GUIDANCE` + `JIHAD_REGISTER_CONTROL` + `JIHAD_REGISTER_NAV`
// + `JIHAD_REGISTER_ALLOC`. The launcher macro below is structurally identical.
//
// =============================================================================
// Authority + cross-references
// =============================================================================
//   - Master plan: `LAUNCH_PLATFORM_PLAN.md` §7.2 (Registry).
//   - Taxonomy:    `docs/system/LAUNCHER_TAXONOMY.md` §3 (10 archetypes).
//   - Rules:       AGENTS.md §1 Rules #10 (Consumer-Reach) + #24 (Extensibility).
//   - SRs:         `docs/system/SRS.yaml` SR-LAUNCH-REG-001.

#pragma once

#include "jihad/gnc/registry.hpp"
#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

// ---------------------------------------------------------------------------
// Type aliases — re-export gnc::registry pieces under the launcher namespace
// ---------------------------------------------------------------------------
//
// Using the gnc primitives keeps the launcher subsystem aligned with the
// rest of the algorithm registry surface (DAL / availability / metadata are
// concepts shared across every algorithm class in JIHAD).

using ::jihad::gnc::AlgorithmMetadata;
using ::jihad::gnc::AvailabilityStatus;
using ::jihad::gnc::availability_str;
using ::jihad::gnc::DalLevel;
using ::jihad::gnc::dal_level_str;

using LauncherRegistry = ::jihad::gnc::AlgorithmRegistry<ILauncherModel>;

// ---------------------------------------------------------------------------
// Singleton accessor
// ---------------------------------------------------------------------------

LauncherRegistry& launcher_registry();

// Force-link this TU so the static-init registrations (in
// `launcher_registrations.cpp`) are not dead-stripped.
void force_link_launcher_registrations();

// ---------------------------------------------------------------------------
// Auto-registration macro
// ---------------------------------------------------------------------------
//
// Usage:
//   JIHAD_REGISTER_LAUNCHER(FreeBodyLauncher, "free_body",
//       .display_name = "Free body",
//       .description = "Degenerate identity launcher — instant 6-DOF.",
//       .reference = "LAUNCHER_TAXONOMY.md §3",
//       .dal = ::jihad::gnc::DalLevel::D,
//       .availability = ::jihad::gnc::AvailabilityStatus::Available,
//       .required_capabilities = {},
//       .applicable_phases = {},
//       .param_schema = nlohmann::json::object());
//
// The factory wraps `Class(cfg)` so config-driven derived classes can read
// per-archetype params (rail length, tube diameter, eject velocity, ...).
// `FreeBodyLauncher` ignores cfg; later archetypes will parse it.

	#define JIHAD_REGISTER_LAUNCHER(Class, id_str, ...)                        \
	    static const bool JIHAD_REG_UID_(_jihad_reg_l_) = [] {                 \
	        JIHAD_REG_DIAG_PUSH_                                                 \
	        JIHAD_REG_DIAG_IGNORE_DESIGNATORS_                                   \
	        JIHAD_REG_DIAG_IGNORE_MISSING_INITIALIZERS_                          \
	        ::jihad::sim::launchers::AlgorithmMetadata meta{                     \
	            .id = id_str, __VA_ARGS__};                                      \
	        JIHAD_REG_DIAG_POP_                                                  \
	        meta.id = id_str;                                                    \
	        ::jihad::sim::launchers::launcher_registry().register_algorithm(    \
	            id_str, meta,                                                    \
            [](const nlohmann::json& cfg) -> std::unique_ptr<                \
                ::jihad::sim::launchers::ILauncherModel> {                   \
                return std::make_unique<Class>(cfg);                          \
            });                                                               \
        return true;                                                          \
    }()

}  // namespace jihad::sim::launchers
