// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/tower_launcher.hpp — Launch Tower
// (R7.21.10, archetype #8 of 10).
//
//
// @req SR-LAUNCH-TOWER-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `TowerLauncher` models the vertical launch tower / mount: a fixed
// structure that holds a multi-engine rocket vertically on the pad,
// allows engines to ignite + build chamber pressure while the rocket
// is held down by hydraulic clamps, then releases the clamps once
// thrust-to-weight crosses 1.0 (or whatever threshold is configured).
// Industry examples:
//
//   - SpaceX Falcon 9: 9 Merlin 1D engines, 7700 kN combined, T/W ~1.3
//   - SpaceX Starship Super Heavy: 33 Raptor 2 engines, 75 MN combined
//   - NASA Saturn V: 5 F-1 engines, 33,400 kN combined, T/W ~1.13
//   - NASA SLS: 4 RS-25 + 2 SRB, ~39 MN combined, T/W ~1.5
//   - ULA Atlas V: 1-3 RD-180 + 0-5 SRBs, configurable
//   - JAXA H3 / Ariane 6: gimballed liquid + SRBs
//
// **Second DAL-A launcher in the registry** (after Silo). Strategic /
// crewed / high-energy launch operations require hardware interlocks
// per Rule #2:
//   - LCC (Launch Control Centre) GO order — operator command
//   - RSO (Range Safety Officer) clear authorization
//   - Manned ground crews evacuated to safe distance
//   - Pad sirens cleared
//   - Pad and range release interlocks satisfied
//
// Three architectural firsts for `TowerLauncher`:
//
//   1. **First archetype with multi-engine count**: `num_engines`
//      parameter (1-33) drives the chamber-pressure summation. Total
//      effective thrust at time t = num_engines × p_per_engine(t) ×
//      bore_area_m2. Models Falcon 9's 9-engine + Starship's 33-engine
//      hot-fire dynamics.
//
//   2. **First archetype with combined trigger (AND logic)**: release
//      requires BOTH `chamber_pressure ≥ threshold` AND `T/W ≥
//      t_w_release_threshold`. The default threshold is T/W = 1.2
//      (Falcon 9 published spec) — anything below this fails the
//      hold-down release.
//
//   3. **First archetype with swing-arm tip-off contribution**: during
//      Releasing, the hydraulic swing-arms retract at `swing_arm_
//      retraction_rate_deg_per_s`, contributing an additional ω moment
//      proportional to the eccentric arm contact-point offset. This
//      is the second-order tip-off contribution that aerospace user
//      guides (SpaceX §3.2, Saturn V Apollo manuals) document.
//
// **Lifecycle (5 of 6 phases used)**:
//
//   Attached  → set_external_command(true) → Aligned
//   Aligned   → pre_ignition_align_time_s elapsed → Ignition
//   Ignition  → chamber_pressure ≥ threshold AND T/W ≥ tw_threshold →
//               Releasing
//   Releasing → dist_above_pad ≥ tower_height_m → Free
//
//   (`Erecting` is skipped — the rocket is already vertical when
//    rolled out to the pad; no rotation needed.)
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   Constructor PHYSICAL_ENVELOPE bounds:
//     `num_engines ∈ [1, 33]`              (Starship Super Heavy max)
//     `tower_height_m ∈ [10, 200]`         (Falcon 9 = ~70 m,
//                                            Saturn V = ~110 m)
//     `bore_diameter_m ∈ [0.1, 3.0]`       (per engine, Raptor =
//                                            1.3 m, F-1 = 1.4 m)
//     `chamber_pressure_per_engine_peak_Pa ∈ [1.0e6, 3.0e7]`
//                                           (Merlin = ~9.7 MPa, Raptor
//                                            = ~30 MPa)
//     `chamber_burn_time_s ∈ [0, 600]`     (first-stage burn ~150 s)
//     `pre_ignition_align_time_s ∈ [0, 600]`
//     `swing_arm_retraction_time_s ∈ [0, 30]` (Saturn V ~10 s)
//     `t_w_release_threshold ∈ [0.5, 5.0]`  (Falcon 9 = 1.3,
//                                             Saturn V = 1.13)
//     `tip_off_time_constant_s ∈ [0, 1]`
//     `gravity_m_s2 ∈ (0, 20]`
//
// =============================================================================
// Industry baseline anchor (Rule #19)
// =============================================================================
// SpaceX Falcon 9 — user guide §3.2 (public release, 2020):
//   - Tower height:               ~70 m
//   - Number of engines:          9 Merlin 1D (sea-level)
//   - Per-engine thrust:          ~854 kN (~9.7 MPa × 0.0880 m²)
//   - Combined thrust at release: ~7700 kN
//   - Liftoff mass (F9 v1.2):     ~549,000 kg
//   - T/W at liftoff:             ~1.43
//   - Tip-off ω at release:       ≤ 0.5 °/s = 0.00873 rad/s (spec)
//   - Pre-ignition checks:        ~3 s (T-3 s to T-0)
//   - Hold-down release time:     ~0.6 s after engine start (T+3.0 s
//                                   from engine start)
//   - Citation: SpaceX Falcon 9 user guide rev 5 §3.2 (Aug 2020);
//     ULA Atlas V vehicle reference §4 (2020); Saturn V Apollo
//     program flight manuals (NASA TM-X-58197 §3.4).

#pragma once

#include <cstddef>

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

class TowerLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Geometry ------------------------------------------------------
        Scalar tower_height_m = 70.0;            // Falcon 9 baseline
        Scalar bore_diameter_m = 0.335;          // Merlin nozzle exit
        Scalar tip_off_time_constant_s = 0.020;

        // -- Multi-engine -------------------------------------------------
        int num_engines = 9;                     // Falcon 9 baseline

        // -- Aligned phase (pre-ignition checks) --------------------------
        Scalar pre_ignition_align_time_s = 3.0;  // T-3 s to T-0

        // -- Ignition phase (engines + hold-down) -------------------------
        Scalar chamber_pressure_per_engine_peak_Pa = 9.7e6;  // Merlin 1D
        Scalar chamber_burn_time_s = 150.0;       // Falcon 9 stage 1
        Scalar t_w_release_threshold = 1.2;       // Falcon 9 ~1.3

        // -- Releasing phase (hold-down + swing-arm) ----------------------
        Scalar swing_arm_retraction_time_s = 0.6;  // Falcon 9 ~0.6 s
        Scalar swing_arm_eccentric_offset_m = 0.05;  // tip-off second
                                                       // order moment arm

        // -- Releasing trigger --------------------------------------------
        Scalar gravity_m_s2 = 9.80665;

        // Default release trigger per LAUNCHER_TAXONOMY §5.2:
        //   ChamberPressure / 6.0e5 Pa / 7.0 s fallback. The trigger
        //   evaluates AFTER the T/W >= t_w_release_threshold check —
        //   tower requires BOTH conditions to advance Ignition → Releasing.
        ReleaseTrigger trigger = {
            TriggerKind::ChamberPressure,
            6.0e5,
            7.0,
        };
    };

    TowerLauncher();
    explicit TowerLauncher(const Config& cfg);
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit TowerLauncher(const nlohmann::json& cfg);
#endif

    ~TowerLauncher() override = default;

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override { return "tower"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — Falcon-9 / Saturn-V class rigid hold-down drives
    // tight ~0.05 m CEP (SpaceX user guide §3.2 published 0.5 deg/s
    // tip-off → < 5 cm CEP at rail-clear). @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.05; }

    // LCC authority gate ----------------------------------------------------
    //
    // The LCC (Launch Control Centre) calls `set_external_command(true)` to
    // authorize the tower to begin Aligned. Reuses the Silo/TEL pattern:
    // callable only in Attached, no-op once Aligned has started (cannot
    // abort once countdown has crossed T-0 alignment).
    void set_external_command(bool go) noexcept;
    bool external_command_received() const noexcept { return external_go_; }

    // Diagnostics (read-only) -----------------------------------------------

    int num_engines() const noexcept { return cfg_.num_engines; }
    Scalar combined_chamber_pressure_Pa() const noexcept;
    Scalar total_thrust_N() const noexcept;
    Scalar current_t_w_ratio(Scalar mass_kg) const noexcept;
    Scalar dist_above_pad_m() const noexcept { return dist_above_pad_; }
    Scalar velocity_vertical_m_s() const noexcept { return v_vertical_; }
    Scalar bore_area_m2() const noexcept;
    Scalar swing_arm_retraction_progress() const noexcept;  // 0..1
    bool hold_down_clamps_engaged() const noexcept {
        return status_.phase == LifecyclePhase::Attached ||
               status_.phase == LifecyclePhase::Aligned ||
               status_.phase == LifecyclePhase::Ignition;
    }
    bool is_aligning() const noexcept {
        return status_.phase == LifecyclePhase::Aligned;
    }
    bool is_ignited() const noexcept {
        return status_.phase == LifecyclePhase::Ignition ||
               status_.phase == LifecyclePhase::Releasing ||
               released_;
    }
    bool is_above_tower() const noexcept { return released_; }
    bool is_released() const noexcept { return released_; }
    const Vector3& tower_axis_ned() const noexcept { return tower_axis_ned_; }
    const Vector4& site_orient_quat() const noexcept { return site_orient_quat_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    Config cfg_{};
    LauncherStatus status_{};
    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector4 site_orient_quat_ = IdentityQuat();
    Vector3 tower_axis_ned_ = Vector3::Zero();

    bool external_go_ = false;

    // Ignition + Releasing dynamics
    Scalar v_vertical_ = 0.0;
    Scalar dist_above_pad_ = 0.0;

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
    Scalar ignition_start_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
