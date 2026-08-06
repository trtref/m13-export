// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/soft_launch_tube_launcher.hpp — Soft-launch tube
// (R7.21.6, archetype #4 of 10).
//
//
// @req SR-LAUNCH-SOFTTUBE-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `SoftLaunchTubeLauncher` is the **only archetype with a non-monotonic
// acceleration profile**. It models tube-launched munitions where the main
// rocket motor does NOT ignite inside the tube — instead a small low-pressure
// eject (cold-launch) motor pops the rocket out at low velocity, the rocket
// then COASTS in free-fall for a few metres, and only then does the main
// motor ignite. This is the canonical Javelin / NLAW / LOSAT / Predator
// SRAW / Spike SR class.
//
// **Three-phase lifecycle** (LAUNCHER_TAXONOMY.md §4.1, row #4):
//
//   Phase 1: Ignition (eject phase, 1-DOF in tube)
//      * Eject motor pressure pulse drives projectile through the tube.
//      * Same dynamics as TubeLauncher but with smaller `eject_pressure_peak`.
//      * Rocket exits tube at ~15-20 m/s for Javelin (1.10 m tube).
//
//   Phase 2: Releasing (free-fall, 3D ballistic)
//      * Eject motor has burned out. Main motor is NOT yet ignited.
//      * Rocket coasts under gravity only. Attitude locked to tube axis.
//      * Operator's safety distance is achieved here (Javelin: 4-5 m forward
//        of the launcher before main motor lights — protects gunner from
//        the much-higher main-motor backblast).
//
//   Phase 3: Free (main motor lights, simulator owns dynamics)
//      * Triggered when distance-after-tube-exit ≥ `main_ignition_distance_m`
//        OR the configured `ReleaseTrigger` fires (ExitVelocity / Time /
//        ThrustToWeight).
//      * Tip-off omega is delivered on the Releasing→Free transition.
//
// =============================================================================
// State machine subset (LAUNCHER_TAXONOMY.md §4.1, row #4)
// =============================================================================
//
//     Attached  ────►  Ignition  ────►  Releasing  ────►  Free
//        ^               ^                  ^                ^
//        first step()    same tick          tube exit:       main ignition
//                                           dist >= L_tube   distance
//                                                            (or trigger
//                                                             fires)
//
// Unlike Tube/Rail (which collapse Ignition → Releasing → Free in one tick),
// SoftLaunchTube spends *real* time in both Ignition AND Releasing — the
// free-fall coast is a meaningful fraction of the Javelin launch sequence
// (~0.4 s for 4.5 m at ~17 m/s, decelerated by gravity).
//
// =============================================================================
// Default release trigger
// =============================================================================
//   `kind = ExitVelocity`, `threshold = 8 m/s`, `fallback_time_s = 1.5 s`.
//   Matches LAUNCHER_TAXONOMY.md §5.2 row "SoftLaunchTube". The 8 m/s gate
//   is a *minimum velocity safety* — the rocket must have enough velocity
//   that the main-motor ignition is not catastrophic for the gunner. The
//   *primary* release condition is geometric (`main_ignition_distance_m`),
//   evaluated independently.
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   * Constructor validates `tube_length_m ∈ [0.3, 5.0]` (small tactical
//     tube), `tube_inner_diameter_m ∈ [0.04, 0.30]`, `eject_pressure_peak_Pa
//     ∈ [0, 1e7]` (eject motors are LOW pressure compared to tube launchers
//     — 10 MPa upper bound), `main_ignition_distance_m ∈ [0, 50]`.
//
//   * Free-fall integrator uses `gravity_m_s2 ∈ (0, 20]` — bracketed so a
//     misconfigured zero or negative gravity cannot leak negative dt physics.
//
//   * `step()` rejects non-finite or non-positive `dt_s` (DAL B fail-loud).
//
// =============================================================================
// Industry baseline anchor (Rule #19)
// =============================================================================
// Javelin FGM-148 / Lockheed Martin Javelin TM 9-1425:
//   - Mass at launch:        12.7 kg (Block 1)
//   - Tube length (CLU):     1.10 m
//   - Tube ID:               0.127 m (127 mm)
//   - Eject motor exit v:    ~17 m/s
//   - Main ignition distance: 4-5 m forward of launcher
//   - Main motor exit v:     publicly cited as "high-altitude profile"
//
// See `BASELINE_REGISTRY.yaml::launcher-soft-tube-javelin` (J-R7.21.6).

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

// ---------------------------------------------------------------------------
// SoftLaunchTubeLauncher — eject motor → free fall → main ignition
// ---------------------------------------------------------------------------

class SoftLaunchTubeLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Eject phase (1-DOF in tube) -----------------------------------
        Scalar tube_length_m = 1.10;                // Javelin CLU
        Scalar tube_inner_diameter_m = 0.127;       // Javelin 127 mm
        Scalar tube_friction_coefficient = 0.05;    // Coulomb μ
        Scalar eject_pressure_peak_Pa = 5.0e5;      // 0.5 MPa low-pressure eject
        Scalar eject_burn_time_s = 0.05;            // very short pulse

        // -- Free-fall phase (3D ballistic) --------------------------------
        Scalar main_ignition_distance_m = 4.5;      // Javelin canonical
        Scalar gravity_m_s2 = 9.80665;              // for free-fall integration

        // -- Tip-off at Free transition ------------------------------------
        Scalar tip_off_time_constant_s = 0.01;      // smaller still — projectile
                                                    // is far from launcher

        // -- Release trigger (safety overlay; primary is geometric) --------
        //
        // The CANONICAL release path for SoftLaunchTube is geometric:
        //   `dist_after_tube_exit ≥ main_ignition_distance_m` (Javelin = 4.5 m)
        //
        // The `ReleaseTrigger` below is a SAFETY OVERLAY — it must NOT
        // preempt the geometric release in the nominal case. Default is
        // `{Time, 60.0, 1.5}`:
        //
        //   * threshold = 60 s — never fires before geometric (geometric
        //     completes within ~0.5 s for Javelin-class systems).
        //   * fallback_time_s = 1.5 s — bounded escape hatch if geometric
        //     fails (e.g. extreme gravity / corrupted dist tracking) so the
        //     simulator never stalls in Releasing forever.
        //
        // The user can override to ExitVelocity / ThrustToWeight if their
        // platform's ignition logic is velocity- or T/W-gated rather than
        // geometric.
        ReleaseTrigger trigger = {
            TriggerKind::Time,
            60.0,   // threshold s — non-preemptive
            1.5,    // fallback s — safety escape hatch
        };
    };

    // Default-construct: uses Config{} (validated at runtime).
    SoftLaunchTubeLauncher();

    // Config-driven constructor (test entrypoint).
    explicit SoftLaunchTubeLauncher(const Config& cfg);

    // Factory-side constructor (matches `JIHAD_REGISTER_LAUNCHER` signature).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit SoftLaunchTubeLauncher(const nlohmann::json& cfg);
#endif

    ~SoftLaunchTubeLauncher() override = default;

    // JSON parser exposed for tests (and for the wizard's preview panel).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override { return "soft_tube"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — Javelin-class soft-launch tubes have tighter bore
    // tolerances (~0.2 m CEP) than hot-launch tubes; counter-mass
    // venting reduces shoulder-launch dispersion further. @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.2; }

    // Diagnostics (read-only) -----------------------------------------------

    Scalar tube_distance_m() const noexcept { return dist_along_tube_; }
    Scalar velocity_along_tube_m_s() const noexcept { return v_along_tube_; }
    Scalar distance_after_tube_exit_m() const noexcept {
        return dist_after_exit_;
    }
    Scalar bore_area_m2() const noexcept;
    Scalar current_eject_pressure_Pa() const noexcept;
    const Vector3& tube_axis_ned() const noexcept { return tube_axis_ned_; }
    const Vector4& site_orient_quat() const noexcept { return site_orient_quat_; }
    bool is_in_eject_phase() const noexcept {
        return status_.phase == LifecyclePhase::Ignition;
    }
    bool is_in_free_fall_phase() const noexcept {
        return status_.phase == LifecyclePhase::Releasing;
    }
    bool is_released() const noexcept { return released_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    Config cfg_{};
    LauncherStatus status_{};
    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector3 tube_axis_ned_ = Vector3::Zero();
    Vector4 site_orient_quat_ = IdentityQuat();

    // Phase-1 state (Ignition / eject)
    Scalar v_along_tube_ = 0.0;
    Scalar dist_along_tube_ = 0.0;

    // Phase-2 state (Releasing / free-fall) — snapshot at tube exit + 3D
    // tracking from then on.
    Vector3 free_fall_pos_ned_ = Vector3::Zero();
    Vector3 free_fall_vel_ned_ = Vector3::Zero();
    Vector3 tube_exit_pos_ned_ = Vector3::Zero();
    Scalar dist_after_exit_ = 0.0;

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
