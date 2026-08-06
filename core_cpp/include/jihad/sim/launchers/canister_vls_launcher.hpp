/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/canister_vls_launcher.hpp — Canister / VLS
// (R7.21.7, archetype #5 of 10).
//
//
// @req SR-LAUNCH-VLS-001 SR-LAUNCH-VLS-002 SR-LAUNCH-IFACE-001
//      SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `CanisterVlsLauncher` is the **first archetype with mode dispatch** — a
// single class implements TWO physically-distinct launch dynamics models
// selected via the `LaunchMode` enum:
//
//   * `LaunchMode::Hot`  — Mk 41 / Mk 57 / Vertikalniy class. Main motor
//                          ignites INSIDE the canister; exhaust is vented
//                          through the canister's plenum + lid. The
//                          missile is held in place by the closed lid
//                          until chamber pressure exceeds the
//                          `lid_blow_pressure_Pa` threshold (~100 kPa).
//                          Once the lid blows, the missile accelerates
//                          through the canister under chamber pressure
//                          forces (same model as `TubeLauncher`) and
//                          exits at the top.
//
//   * `LaunchMode::Cold` — Sylver SAAB / Kalibr UVLS / S-300/S-400 class.
//                          A SMALL eject motor at the canister base pushes
//                          the missile vertically out of the canister at
//                          low velocity (~15-30 m/s). The missile then
//                          coasts in free-fall above the canister; main
//                          motor lights only after the missile reaches a
//                          safe altitude (`main_ignition_altitude_m` =
//                          ~30 m above canister exit).
//
// **Lifecycle dispatch by mode**:
//
//   Hot:   Attached → Ignition (lid sealed → blow → 1-DOF) → Free
//          (no Releasing phase — canister exit is the Ignition → Free
//           transition, same as `TubeLauncher`)
//
//   Cold:  Attached → Ignition (eject phase) → Releasing (free-fall) → Free
//          (structurally same as `SoftLaunchTubeLauncher` but vertical-only)
//
// =============================================================================
// Lid blow-out modeling (Hot mode only)
// =============================================================================
// The lid is the defining feature of hot-launch VLS: it CONFINES the
// chamber pressure long enough to confirm the motor is well-lit, then
// blows off when pressure exceeds a frangible-rupture threshold. In our
// model:
//
//   1. At t=0 the lid is sealed (`lid_blown_ = false`), the rocket is at
//      `dist_along_tube = 0`, and the chamber-pressure forcing function
//      begins immediately.
//   2. The rocket is **held in place** (no motion) until
//      `current_chamber_pressure_Pa() >= cfg.lid_blow_pressure_Pa`.
//   3. Once the threshold is crossed, the lid blows (`lid_blown_ = true`),
//      and the rocket begins to accelerate. From this point the dynamics
//      are identical to `TubeLauncher` (1-DOF + pressure pulse + friction).
//   4. Geometric canister exit (`dist_along_tube >= canister_length_m`)
//      triggers the Ignition → Free transition.
//
// The lid blow-out time is the integral of the pressure rise from t=0 to
// `t_blow` where `p(t_blow) = lid_blow_pressure_Pa`. For a rectangular
// pressure profile starting at p_peak immediately, t_blow = 0 (lid blows
// on the first step). This is a simplification — real motors have a
// ~50-100 ms pressure rise — but the energy integral over the canister
// length is dominated by the steady-state pressure, so the exit-velocity
// envelope is preserved.
//
// =============================================================================
// Default release triggers
// =============================================================================
//   Hot:   `{ChamberPressure, 4.0e5, 3.0}`. Geometric canister exit is the
//          canonical primary; the trigger is a safety overlay that fires
//          if pressure ≥ 4e5 Pa is sustained for the fallback duration.
//          See LAUNCHER_TAXONOMY.md §5.2 row "CanisterVLS hot".
//
//   Cold:  `{ExitVelocity, 25.0, 2.0}`. Geometric `main_ignition_altitude_m`
//          above canister exit is the canonical primary. See §5.2 row
//          "CanisterVLS cold".
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   * Constructor validates ranges per PHYSICAL_ENVELOPE:
//        `canister_length_m ∈ [1.0, 15.0]` (Mk 41 strike = 7.93 m,
//                                            Sylver A70 = 7.0 m,
//                                            Mk 57 stretched = 8.4 m)
//        `canister_inner_diameter_m ∈ [0.3, 1.0]` (Mk 41 = 0.635 m)
//        `chamber_pressure_peak_Pa ∈ [0, 1.0e7]` (10 MPa — hot launch
//                                                  is HIGH pressure)
//        `lid_blow_pressure_Pa ∈ [0, 1.0e7]`
//        `eject_pressure_peak_Pa ∈ [0, 1.0e7]` (cold ≤ 10 MPa)
//        `main_ignition_altitude_m ∈ [0, 200]` (S-300 ≈ 30 m, larger
//                                                 strategic systems ≤ 200)
//        `gravity_m_s2 ∈ (0, 20]`
//
//   * `step()` rejects non-finite or non-positive `dt_s`.
//
// =============================================================================
// Industry baseline anchors (Rule #19)
// =============================================================================
// Hot mode — Mk 41 VLS (USN strike length):
//   - Canister length:    7.93 m (strike-length module)
//   - Canister bore:      0.635 m (25 inches)
//   - Lid blow pressure:  ~100 kPa (frangible rupture disk)
//   - Chamber pressure:   ~4e5 Pa @ exit (0.8 s after ignition)
//   - Citation: NSWCDD-TR-91/162 (Mk 41 VLS Engineering Documentation)
//
// Cold mode — Sylver A70 (DCNS naval VLS, for Aster 30):
//   - Canister length:    7.0 m
//   - Canister bore:      0.55 m
//   - Eject motor exit:   ~25 m/s
//   - Main ignition alt:  ~30 m above canister exit
//   - Citation: SAAB Sylver A70 brochure + DCNS user manual
//
// See `BASELINE_REGISTRY.yaml::launcher-canister-vls-{hot,cold}` (J-R7.21.7).

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

// ---------------------------------------------------------------------------
// LaunchMode — selects hot vs cold dynamics dispatch
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding CanisterVlsLauncher::LaunchMode requires:
//   - canister_vls_launcher.cpp step() dispatch (hot vs cold branch)
//   - test_canister_vls_launcher.cpp + VLS launcher catalog
//   - DAL B reviewer pass (drives canister-eject vs in-tube ignition physics)
// Rationale: 2 modes mirror the canonical VLS launcher pair (Mk 41 Hot
// in-canister main-motor ignition / Sylver Cold eject-motor + free-fall).
// A new value = a new launcher physics regime (e.g. recoilless,
// constant-velocity rail) requiring its own dynamics model.

enum class LaunchMode : uint8_t {
    Hot,    // Mk 41 — main motor in canister + lid blow-out
    Cold,   // Sylver — eject motor + free-fall above canister
};

// ---------------------------------------------------------------------------
// CanisterVlsLauncher — vertical canister with hot/cold mode dispatch
// ---------------------------------------------------------------------------

class CanisterVlsLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Mode selection ------------------------------------------------
        LaunchMode launch_mode = LaunchMode::Hot;

        // -- Shared geometry -----------------------------------------------
        Scalar canister_length_m = 7.93;            // Mk 41 strike-length
        Scalar canister_inner_diameter_m = 0.635;   // Mk 41 (25 inch)
        Scalar tube_friction_coefficient = 0.03;
        Scalar tip_off_time_constant_s = 0.005;     // tight VLS guidance

        // -- Hot-launch parameters -----------------------------------------
        Scalar chamber_pressure_peak_Pa = 4.0e5;    // Mk 41 published
        Scalar chamber_burn_time_s = 0.8;
        Scalar lid_blow_pressure_Pa = 1.0e5;        // frangible rupture

        // -- Cold-launch parameters ----------------------------------------
        Scalar eject_pressure_peak_Pa = 2.0e5;
        Scalar eject_burn_time_s = 0.5;
        Scalar main_ignition_altitude_m = 30.0;     // S-300 / Sylver class
        Scalar gravity_m_s2 = 9.80665;

        // -- Release trigger -----------------------------------------------
        //
        // The default trigger here is **mode-aware** but documented as a
        // safety overlay only — geometric canister exit (Hot) or geometric
        // main ignition altitude (Cold) is the canonical primary release
        // path. The user can override to set custom triggers when their
        // platform's release logic differs (e.g. naval VLS with RSO
        // confirmation = ExternalCommand).
        //
        // Hot default:   {Time, 60.0, 3.0}  — non-preemptive (geometric primary)
        // Cold default:  {Time, 60.0, 2.0}  — non-preemptive (altitude primary)
        //
        // Set by `parse_config` if not specified; constructor leaves these
        // at their `{Time, 60.0, 3.0}` defaults regardless of mode (the
        // distinction matters only for fallback durations).
        ReleaseTrigger trigger = {
            TriggerKind::Time,
            60.0,   // threshold s — non-preemptive
            3.0,    // fallback s — Mk 41 ~0.8 s exit; 3.0 s is escape hatch
        };
    };

    // Default-construct: uses Config{} (validated at runtime).
    CanisterVlsLauncher();

    // Config-driven constructor (test entrypoint).
    explicit CanisterVlsLauncher(const Config& cfg);

    // Factory-side constructor (matches `JIHAD_REGISTER_LAUNCHER` signature).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit CanisterVlsLauncher(const nlohmann::json& cfg);
#endif

    ~CanisterVlsLauncher() override = default;

    // JSON parser exposed for tests (and for the wizard's preview panel).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override { return "canister_vls"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — VLS canister with gimbal mount provides ~0.15 m CEP
    // (Mk-41 / Sylver class — ESSM through Tomahawk TLAM range).
    // @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.15; }

    // Diagnostics (read-only) -----------------------------------------------

    LaunchMode launch_mode() const noexcept { return cfg_.launch_mode; }
    Scalar canister_distance_m() const noexcept { return dist_along_tube_; }
    Scalar velocity_along_canister_m_s() const noexcept { return v_along_tube_; }
    Scalar altitude_above_canister_m() const noexcept {
        return altitude_above_canister_;
    }
    Scalar bore_area_m2() const noexcept;
    Scalar current_chamber_pressure_Pa() const noexcept;
    Scalar current_eject_pressure_Pa() const noexcept;
    bool is_lid_blown() const noexcept { return lid_blown_; }
    bool is_in_canister() const noexcept {
        return status_.phase == LifecyclePhase::Ignition;
    }
    bool is_above_canister() const noexcept {
        return status_.phase == LifecyclePhase::Releasing;
    }
    bool is_released() const noexcept { return released_; }
    const Vector3& canister_axis_ned() const noexcept { return canister_axis_ned_; }
    const Vector4& site_orient_quat() const noexcept { return site_orient_quat_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    Config cfg_{};
    LauncherStatus status_{};
    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector3 canister_axis_ned_ = Vector3::Zero();
    Vector4 site_orient_quat_ = IdentityQuat();

    // Phase-1 state (Ignition / inside canister)
    Scalar v_along_tube_ = 0.0;
    Scalar dist_along_tube_ = 0.0;
    bool lid_blown_ = false;          // Hot mode only

    // Phase-2 state (Releasing / above canister — Cold mode only)
    Vector3 free_fall_pos_ned_ = Vector3::Zero();
    Vector3 free_fall_vel_ned_ = Vector3::Zero();
    Vector3 canister_exit_pos_ned_ = Vector3::Zero();
    Scalar altitude_above_canister_ = 0.0;

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
