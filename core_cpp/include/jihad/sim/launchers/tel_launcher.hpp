// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/tel_launcher.hpp — Transporter-Erector-Launcher
// (R7.21.9, archetype #7 of 10).
//
//
// @req SR-LAUNCH-TEL-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `TelLauncher` models the Transporter-Erector-Launcher: a wheeled or
// tracked ground vehicle that carries the missile horizontally, erects
// it to vertical (or other launch angle) via a hydraulic ram, and then
// ignites + releases. Industry examples:
//
//   - Russian Iskander 9P78-1 (SS-26 Stone): erect 60-90 s, INS ~10 s
//   - SCUD-B 9P117M Uragan (SS-1c): erect ~120-180 s
//   - Pershing II MGM-31C (US, declassified): erect ~90 s
//   - Topol-M road-mobile TEL (SS-27): erect ~60 s
//   - HIMARS M142 (tactical, smaller scale)
//
// Three architectural firsts for `TelLauncher`:
//
//   1. **First archetype to use ALL 6 lifecycle states**:
//        Attached → Erecting → Aligned → Ignition → Releasing → Free
//      No other archetype uses both Erecting AND Aligned. (Silo skipped
//      Aligned because strategic silos pre-align days in advance; TEL
//      must align in-flight because the vehicle moves to the launch site
//      then deploys.)
//
//   2. **First archetype with time-varying launcher orientation during
//      Erecting**: the hydraulic ram rotates the erector from `start_
//      erection_angle_deg` (typically 0° = horizontal) to `target_
//      erection_angle_deg` (typically 90° = vertical) over `erection_
//      time_s` (60-180 s). The rocket body is locked to the erector
//      throughout this rotation. This makes TEL the canonical use-case
//      for the Launcher-frame transform discussed in LAUNCHER_TAXONOMY
//      §5.4.
//
//   3. **First archetype with INS alignment phase modeled in-line**:
//      after Erecting completes, the launcher enters Aligned and remains
//      stationary for `alignment_time_s` (~10 s) so the INS can settle
//      (gyro biases converge, GPS lock validates). Only after Aligned
//      times out does Ignition begin.
//
// =============================================================================
// Lifecycle (all 6 phases used)
// =============================================================================
//
//   Attached  → set_external_command(true) OR Time trigger → Erecting
//   Erecting  → erection_angle_deg ≥ target → Aligned
//   Aligned   → alignment_time_s elapsed → Ignition
//   Ignition  → chamber_pressure ≥ trigger.threshold (or fallback) →
//               Releasing
//   Releasing → 1-DOF rail traversal, exits rail → Free
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   Constructor PHYSICAL_ENVELOPE bounds:
//     `rail_length_m ∈ [1, 30]`              (HIMARS ~5 m, Iskander ~7 m,
//                                              Pershing II ~9 m)
//     `start_erection_angle_deg ∈ [0, 89]`
//     `target_erection_angle_deg ∈ [(start+1), 90]`
//     `erection_time_s ∈ [10, 600]`          (HIMARS ~30 s, Iskander
//                                              60-90 s, SCUD 120-180 s)
//     `alignment_time_s ∈ [0, 600]`          (INS-class dependent)
//     `tube_friction_coefficient ∈ [0, 1]`
//     `tip_off_time_constant_s ∈ [0, 1]`
//     `chamber_pressure_peak_Pa ∈ [0, 1.0e8]`
//     `chamber_burn_time_s ∈ [0, 60]`
//     `gravity_m_s2 ∈ (0, 20]`
//
// =============================================================================
// Industry baseline anchor (Rule #19)
// =============================================================================
// Iskander 9P78-1 TEL (SS-26 Stone) — public spec (MIL-STD-810G §514.7
// vibration regime + IISS Military Balance 2018 + various open sources):
//   - Rail length:              7.0 m
//   - Erection time:            ~90 s (published — "deploy in 4 minutes
//                                from convoy to ready-to-launch")
//   - INS alignment:            ~10 s
//   - Mass (9M723 missile):     ~3,800 kg
//   - Chamber pressure peak:    5.0e5 Pa
//   - Chamber burn time:        ~3.0 s
//   - Citation: MIL-STD-810G §514.7 + IISS Military Balance 2018 +
//               Carlucci §10.4

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

class TelLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Geometry ------------------------------------------------------
        Scalar rail_length_m = 7.0;             // Iskander baseline
        Scalar tube_friction_coefficient = 0.05;
        Scalar tip_off_time_constant_s = 0.010;

        // -- Erecting phase (hydraulic ram) -------------------------------
        Scalar start_erection_angle_deg = 0.0;   // horizontal
        Scalar target_erection_angle_deg = 90.0; // vertical
        Scalar erection_time_s = 90.0;            // Iskander published

        // -- Aligned phase (INS settling) ---------------------------------
        Scalar alignment_time_s = 10.0;          // INS-class spec

        // -- Ignition phase (main motor on rail) --------------------------
        Scalar chamber_pressure_peak_Pa = 5.0e5;
        Scalar chamber_burn_time_s = 3.0;
        Scalar bore_diameter_m = 0.92;           // Iskander 9M723

        // -- Releasing trigger --------------------------------------------
        Scalar gravity_m_s2 = 9.80665;

        // Default release trigger per LAUNCHER_TAXONOMY §5.2:
        //   ChamberPressure / 5e5 Pa / 5.0 s fallback
        // The ReleaseTrigger fires during the Ignition phase to advance
        // into Releasing (rocket exits the rail). The geometric primary
        // is `rail_length_m` (same pattern as RailLauncher).
        ReleaseTrigger trigger = {
            TriggerKind::ChamberPressure,
            5.0e5,
            5.0,
        };
    };

    TelLauncher();
    explicit TelLauncher(const Config& cfg);
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit TelLauncher(const nlohmann::json& cfg);
#endif

    ~TelLauncher() override = default;

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override { return "tel"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — TEL chassis settling tolerance drives ~1.0 m CEP
    // (Iskander 9P78-1 / SCUD MAZ-543 / HIMARS M142 range).
    // @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 1.0; }

    // External command authority gate ---------------------------------------
    //
    // TEL deployment is operator-authorised, similar to Silo but DAL B
    // (tactical, not strategic). The default trigger is ChamberPressure
    // (the hydraulic ram fires on Time/0 implicitly — Attached → Erecting
    // is automatic when `set_external_command(true)` is set). For
    // automated test scenarios, `set_external_command(true)` is called
    // at t=0 to begin erection immediately.
    void set_external_command(bool go) noexcept;
    bool external_command_received() const noexcept { return external_go_; }

    // Diagnostics (read-only) -----------------------------------------------

    Scalar erection_angle_deg() const noexcept { return erection_angle_deg_; }
    Scalar erection_progress() const noexcept;  // 0..1
    Scalar rail_distance_m() const noexcept { return dist_along_rail_; }
    Scalar velocity_along_rail_m_s() const noexcept { return v_along_rail_; }
    Scalar bore_area_m2() const noexcept;
    Scalar current_chamber_pressure_Pa() const noexcept;
    bool is_erecting() const noexcept {
        return status_.phase == LifecyclePhase::Erecting;
    }
    bool is_aligning() const noexcept {
        return status_.phase == LifecyclePhase::Aligned;
    }
    bool is_ignited() const noexcept {
        return status_.phase == LifecyclePhase::Ignition ||
               status_.phase == LifecyclePhase::Releasing ||
               released_;
    }
    bool is_released() const noexcept { return released_; }
    const Vector3& rail_axis_ned() const noexcept { return rail_axis_ned_; }
    const Vector4& current_body_quat() const noexcept {
        return current_body_quat_;
    }
    const Vector4& site_orient_quat() const noexcept { return site_orient_quat_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    void update_rail_axis();

    Config cfg_{};
    LauncherStatus status_{};
    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector4 site_orient_quat_ = IdentityQuat();
    // The "site_orient_quat" is the GROUND-truck orientation. The rocket
    // body quaternion rotates AWAY from this during Erecting toward
    // vertical, and stays at the erected attitude during Aligned →
    // Ignition → Releasing.
    Vector4 current_body_quat_ = IdentityQuat();

    // Erection state
    bool external_go_ = false;
    Scalar erection_angle_deg_ = 0.0;
    Vector3 rail_axis_ned_ = Vector3::Zero();

    // Rail traversal (Ignition + Releasing)
    Scalar v_along_rail_ = 0.0;
    Scalar dist_along_rail_ = 0.0;

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
