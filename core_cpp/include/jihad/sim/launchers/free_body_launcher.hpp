// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/free_body_launcher.hpp — Degenerate identity launcher.
//
//
// @req SR-LAUNCH-FREEBODY-001
//
// =============================================================================
// What this is
// =============================================================================
// `FreeBodyLauncher` is the degenerate identity case of `ILauncherModel`:
// the rocket goes straight from `Attached` to `Free` with **zero tip-off
// omega**, **zero exit velocity error**, and **no constraint** during any
// `step()` call (because step() is never invoked — `is_attached` is false
// from t=0).
//
// Why it exists:
//
//   1. **Bit-exact backwards compatibility**: every fleet golden trajectory
//      under `data/golden/fleet_v2/` was generated with the legacy
//      `Simulator::initialize` pipeline that has no launcher. Wiring
//      `FreeBodyLauncher` as the default keeps every existing CSV
//      hash-stable — the launcher subsystem ships green from day one.
//
//   2. **Test scaffolding**: the TYPED_TEST_SUITE in
//      `test_launcher_interface_contract.cpp` needs a concrete derived class
//      to instantiate; FreeBody is the smallest possible one.
//
//   3. **Explicit "no launcher" choice**: when a user wants the legacy
//      behaviour (e.g. for fleet golden replay, parity sweeps, regression
//      runs), `launcher_type=free_body` is the canonical declaration —
//      better than a hidden `nullptr` default.
//
// =============================================================================
// Lifecycle subset
// =============================================================================
// FreeBody visits only `Attached` → `Free` (transition fires on the first
// `step()` call, instantly). All intermediate phases (Erecting / Aligned /
// Ignition / Releasing) are skipped in zero ticks per LAUNCHER_TAXONOMY.md §4.1.
//
// =============================================================================
// References
// =============================================================================
//   - SR-LAUNCH-FREEBODY-001 (DAL D, sim) — `docs/system/SRS.yaml`.
//   - LAUNCHER_TAXONOMY.md §3 (archetype #1) + §4.1 (lifecycle subset).
//   - LAUNCH_PLATFORM_PLAN.md §3 (`free_body` row).

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

class FreeBodyLauncher final : public ILauncherModel {
   public:
    // Default constructor — no config required.
    FreeBodyLauncher() = default;

    // Config-driven constructor (matches the factory signature in the
    // registry). The cfg is ignored — FreeBody has no tunable params.
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit FreeBodyLauncher(const nlohmann::json& /*cfg*/) {}
#endif

    // -- ILauncherModel ----------------------------------------------------

    const char* archetype_id() const noexcept override { return "free_body"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return trigger_;
    }

    ReleaseEvent compute_release_event() const override;

   private:
    LauncherStatus status_{
        /* phase            */ LifecyclePhase::Attached,
        /* t_phase_start_s  */ 0.0,
        /* t_in_phase_s     */ 0.0,
        /* is_attached      */ true,
        /* is_releasing     */ false,
    };
    ReleaseTrigger trigger_{TriggerKind::Time, 0.0, 0.0};
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
