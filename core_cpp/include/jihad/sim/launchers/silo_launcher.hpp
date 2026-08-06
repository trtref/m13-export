// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/silo_launcher.hpp — Strategic / nuclear silo
// (R7.21.8, archetype #6 of 10).
//
//
// @req SR-LAUNCH-SILO-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `SiloLauncher` models the strategic / nuclear-class cold-launch silo:
// Russian R-36 (SS-18 Satan), Sarmat (RS-28), Topol-M silo variant,
// Minuteman III. The defining features that distinguish silo from
// CanisterVLS cold launch:
//
//   * **Silo lid (massive)**: the lid is 5-10 ton concrete + steel,
//     blown off by separate explosive bolts BEFORE main ignition. We
//     model this with the `Erecting` lifecycle phase — the rocket sits
//     stationary while the lid opens over `silo_lid_open_duration_s`.
//
//   * **Eject piston (cold gas)**: instead of an eject motor, silos use
//     a piston driven by a pressurized gas generator (or steam). We
//     model this with the same 1-DOF + chamber-pressure forcing
//     function as `CanisterVlsLauncher` cold mode.
//
//   * **Higher exit velocity**: ~30 m/s (vs Sylver's ~25 m/s) due to
//     longer silo + stronger eject piston.
//
//   * **DAL A**: this is the FIRST DAL-A launcher in the registry.
//     Strategic-class platforms require hardware interlocks (per Rule
//     #2). The simulation model alone cannot be a flight asset; the
//     `applicable_phases` field signals consumers that real deployment
//     needs a separate authority gate (RSO + safe-arm device + range
//     safety officer). For SIM purposes only, we still implement the
//     full lifecycle.
//
//   * **`ExternalCommand` as canonical primary trigger**: SiloLauncher
//     is the FIRST archetype where `TriggerKind::ExternalCommand` is
//     the **default**. The launcher will not transition Attached →
//     Erecting without an explicit `set_external_command(true)` call
//     (modelling the RSO / launch authority GO order). All other
//     archetypes default to physical triggers (Time / ChamberPressure
//     / ExitVelocity); silo is unique here.
//
// **Lifecycle (5 of 6 phases used)**:
//
//   Attached  → set_external_command(true) → Erecting
//   Erecting  → lid_fully_open (after silo_lid_open_duration_s) → Ignition
//   Ignition  → exit_silo (dist_along_silo ≥ silo_depth_m) → Releasing
//   Releasing → main_ignition_altitude_m reached → Free
//
//   (`Aligned` is skipped — silos use pre-flight INS alignment days
//    in advance; no in-flight settling phase.)
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   Constructor PHYSICAL_ENVELOPE bounds:
//     `silo_depth_m ∈ [10, 50]`           (R-36 ~32 m, Minuteman III ~24 m)
//     `silo_inner_diameter_m ∈ [1, 5]`    (R-36 ~3 m, Minuteman III ~1.8 m)
//     `silo_lid_open_duration_s ∈ [0, 30]` (R-36 ~2.5 s pyro)
//     `eject_pressure_peak_Pa ∈ [0, 1.0e7]`  (cold-gas envelope)
//     `eject_burn_time_s ∈ [0, 10]`
//     `main_ignition_altitude_m ∈ [10, 200]` (R-36 ~30 m)
//     `gravity_m_s2 ∈ (0, 20]`
//     `tip_off_time_constant_s ∈ [0, 1]`
//
// =============================================================================
// Industry baseline anchor (Rule #19)
// =============================================================================
// Russian R-36 (SS-18 Satan) — START-II Annex public envelope:
//   - Silo depth:               32 m
//   - Silo inner diameter:      3.0 m
//   - Silo lid open duration:   2.5 s (pyrotechnic bolt + hydraulic)
//   - Cold-gas piston pressure: 1.5e6 Pa peak
//   - Eject burn time:          1.0 s
//   - Mass (R-36M2 SS-18):      211,000 kg
//   - Eject exit velocity:      ~30 m/s at silo top
//   - Main ignition altitude:   ~30 m above silo top
//   - Citation: START-II Annex §III.B (cold launch envelope) +
//                Carlucci §10.4 (silo dynamics) + Sutton §10.6 (cold
//                launch propellant systems)

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

class SiloLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Geometry ------------------------------------------------------
        Scalar silo_depth_m = 32.0;             // R-36 baseline
        Scalar silo_inner_diameter_m = 3.0;     // R-36 baseline
        Scalar tube_friction_coefficient = 0.02;  // smoother than tactical
        Scalar tip_off_time_constant_s = 0.003;   // tightest of all archetypes

        // -- Erecting phase (silo lid open) -------------------------------
        Scalar silo_lid_open_duration_s = 2.5;  // R-36 published

        // -- Ignition phase (cold-gas eject piston) -----------------------
        Scalar eject_pressure_peak_Pa = 1.5e6;  // cold-gas piston
        Scalar eject_burn_time_s = 1.0;

        // -- Releasing phase (free-fall above silo) -----------------------
        Scalar main_ignition_altitude_m = 30.0;
        Scalar gravity_m_s2 = 9.80665;

        // -- Release trigger ----------------------------------------------
        //
        // SiloLauncher is the FIRST archetype where ExternalCommand is
        // the default trigger kind. The launcher will not leave Attached
        // until `set_external_command(true)` is called (the RSO / launch
        // authority GO order). The fallback time is the auto-abort
        // window if the operator forgets the command — set well above
        // the full silo→main-ignition timeline (~10 s) but below any
        // sane real-world delay (10.0 s default).
        ReleaseTrigger trigger = {
            TriggerKind::ExternalCommand,
            0.0,      // threshold unused for ExternalCommand
            10.0,     // fallback s — auto-abort if no GO order
        };
    };

    SiloLauncher();
    explicit SiloLauncher(const Config& cfg);
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit SiloLauncher(const nlohmann::json& cfg);
#endif

    ~SiloLauncher() override = default;

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override { return "silo"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — silo cold-launch wobble + lid clearance drives ~0.4 m
    // CEP (R-36 / Minuteman published envelope, START-II annex).
    // @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.4; }

    // External command authority gate ---------------------------------------
    //
    // The RSO / launch authority calls `set_external_command(true)` to
    // authorize the silo to begin Erecting. This is NOT a hardware
    // interlock (those live in the embedded firmware per Rule #2) — it
    // is the simulation-side gate that mirrors the canonical control
    // path. Calling with false retracts the GO order; if the rocket has
    // already left Attached, the call is a no-op (cannot abort once
    // erecting started — same as real systems).
    void set_external_command(bool go) noexcept;
    bool external_command_received() const noexcept { return external_go_; }

    // Diagnostics (read-only) -----------------------------------------------

    Scalar silo_distance_m() const noexcept { return dist_along_silo_; }
    Scalar velocity_along_silo_m_s() const noexcept { return v_along_silo_; }
    Scalar altitude_above_silo_m() const noexcept {
        return altitude_above_silo_;
    }
    Scalar bore_area_m2() const noexcept;
    Scalar current_eject_pressure_Pa() const noexcept;
    Scalar lid_open_progress() const noexcept;  // 0..1
    bool is_lid_open() const noexcept { return lid_open_progress() >= 1.0; }
    bool is_erecting() const noexcept {
        return status_.phase == LifecyclePhase::Erecting;
    }
    bool is_in_silo() const noexcept {
        return status_.phase == LifecyclePhase::Ignition;
    }
    bool is_above_silo() const noexcept {
        return status_.phase == LifecyclePhase::Releasing;
    }
    bool is_released() const noexcept { return released_; }
    const Vector3& silo_axis_ned() const noexcept { return silo_axis_ned_; }
    const Vector4& site_orient_quat() const noexcept { return site_orient_quat_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    Config cfg_{};
    LauncherStatus status_{};
    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector3 silo_axis_ned_ = Vector3::Zero();
    Vector4 site_orient_quat_ = IdentityQuat();

    // External authority
    bool external_go_ = false;

    // Phase-1 (Ignition / inside silo)
    Scalar v_along_silo_ = 0.0;
    Scalar dist_along_silo_ = 0.0;

    // Phase-2 (Releasing / above silo)
    Vector3 free_fall_pos_ned_ = Vector3::Zero();
    Vector3 free_fall_vel_ned_ = Vector3::Zero();
    Vector3 silo_top_pos_ned_ = Vector3::Zero();
    Scalar altitude_above_silo_ = 0.0;

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
