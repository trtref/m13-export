// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/aircraft_pylon_launcher.hpp — Aircraft pylon
// (drop-class) launcher (R7.21.11, archetype #9 of 10).
//
//
// @req SR-LAUNCH-PYLON-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `AircraftPylonLauncher` models the carriage-aircraft pylon drop-class
// release: the missile/bomb hangs vertically below a wing/fuselage
// hardpoint, the pilot commands release, an ejector cartridge fires a
// pyrotechnic gas charge through small pistons that push the store DOWN
// in the carrier body frame at ~1.2-1.8 m/s (MIL-STD-8591 §5.4), the
// store coasts in the carrier wake for a short safe-separation interval
// (~0.5 s), then the main motor lights and the simulator owns dynamics.
// Industry examples:
//
//   - AIM-120 AMRAAM from F-15/F-16/F-18 (BRU-32 pylon)
//   - AGM-86 ALCM / AGM-158 JASSM from B-52 / B-1
//   - Hellfire AGM-114 from AH-64 Apache (rail or pylon variant)
//   - Mk 82 / Mk 84 GP bombs from any tactical jet
//   - Tomahawk BGM-109 from B-52 (CSRL pylon)
//
// **First AIR-launched archetype** in the registry. Three architectural
// firsts:
//
//   1. **First archetype with non-zero initial velocity**: the rocket
//      inherits the carrier's velocity at t=0. The Config carries
//      `carrier_velocity_m_s` magnitude + `carrier_heading_deg` +
//      `carrier_pitch_deg`, and `initialize()` populates `vel_ned`
//      accordingly. This is the analytical inverse of the static
//      launchers (Rail/Tube/etc.) which all start at v=0.
//
//   2. **First archetype with carrier-frame ejector impulse**: the
//      ejector cartridge fires a pyrotechnic charge that pushes the
//      store DOWN in the carrier body frame (carrier +Z axis). When
//      the carrier is in level flight, this maps to NED +Z (toward
//      ground). When the carrier is banked or pitched, the ejector
//      vector rotates with it.
//
//   3. **First archetype with carrier-orientation inheritance**: the
//      rocket body quaternion at t=0 is the carrier attitude
//      (heading + pitch + bank), with optional release offsets
//      (release_pitch_offset_deg + release_heading_offset_deg) for
//      cant on the pylon.
//
// **Lifecycle (4 of 6 phases used)**:
//
//   Attached  → set_external_command(true) OR Time trigger → Ignition
//   Ignition  → ejector_burn_time_s elapsed → Releasing
//                (during Ignition, ejector cartridge applies
//                 constant +Z body-frame acceleration)
//   Releasing → coast_time_s elapsed → Free
//                (during Releasing, store coasts in 3D ballistic
//                 free-fall under gravity; carrier continues forward
//                 in its own frame)
//
//   (`Erecting` and `Aligned` are skipped — the rocket is already in
//    flight orientation; INS is aligned to the carrier in-flight before
//    weapon release.)
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   Constructor PHYSICAL_ENVELOPE bounds:
//     `carrier_velocity_m_s ∈ [0, 1000]`       (0 = hovering, 1000 ~
//                                                Mach 2.9 sea-level)
//     `carrier_heading_deg ∈ [-180, 360]`      (any compass heading)
//     `carrier_pitch_deg ∈ [-90, 90]`          (any climb/dive)
//     `carrier_bank_deg ∈ [-180, 180]`         (any roll)
//     `ejector_velocity_m_s ∈ [0, 20]`         (MIL-STD-8591: 4-6 ft/s
//                                                = 1.22-1.83 m/s)
//     `ejector_burn_time_s ∈ [0, 1]`           (~35 ms = 0.035 s typical)
//     `coast_time_s ∈ [0, 10]`                 (safe-separation interval)
//     `release_pitch_offset_deg ∈ [-30, 30]`   (pylon cant offset)
//     `release_heading_offset_deg ∈ [-30, 30]`
//     `gravity_m_s2 ∈ (0, 20]`
//
// =============================================================================
// Industry baseline anchor (Rule #19)
// =============================================================================
// MIL-STD-8591 (Department of Defense Design Criteria Standard,
// Airborne Stores, Suspension Equipment and Aircraft-Store Interface)
// §5.4 + AIAA 2014-1066 (Computational analysis of F-18 weapon
// separation, 2014):
//   - Carrier speed (typical strike envelope):  150-300 m/s
//   - Carrier altitude:                          1,000-15,000 m AGL
//   - Ejector velocity:                          4-6 ft/s = 1.22-1.83 m/s
//   - Ejector burn time:                         ~35 ms = 0.035 s
//   - Safe-separation coast time:                ~0.5 s before motor
//                                                  ignition
//   - Drop-velocity envelope:                    carrier-vel + ejector
//                                                  (±10% per AIAA 2014-1066)

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

class AircraftPylonLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Carrier kinematics at t=0 ------------------------------------
        Scalar carrier_velocity_m_s = 250.0;      // typical strike speed
        Scalar carrier_heading_deg = 0.0;
        Scalar carrier_pitch_deg = 0.0;
        Scalar carrier_bank_deg = 0.0;

        // -- Pylon cant offsets (rocket attitude vs carrier attitude) -----
        Scalar release_pitch_offset_deg = 0.0;
        Scalar release_heading_offset_deg = 0.0;

        // -- Ejector cartridge --------------------------------------------
        Scalar ejector_velocity_m_s = 1.5;        // MIL-STD-8591 mid-range
        Scalar ejector_burn_time_s = 0.035;       // ~35 ms typical

        // -- Coast (safe-separation) --------------------------------------
        Scalar coast_time_s = 0.5;                // ~0.5 s before motor

        // -- Common ------------------------------------------------------
        Scalar gravity_m_s2 = 9.80665;
        Scalar tip_off_time_constant_s = 0.005;   // tactical-grade

        // -- Release trigger ---------------------------------------------
        //
        // Default per LAUNCHER_TAXONOMY §5.2: Time / 0.5s / 1.5s fallback.
        // The Time trigger fires Attached → Ignition. The other
        // transitions (Ignition → Releasing → Free) are timer-driven by
        // `ejector_burn_time_s` and `coast_time_s` respectively.
        ReleaseTrigger trigger = {
            TriggerKind::Time,
            0.0,        // immediate authority (pilot weapon release)
            1.5,        // fallback s
        };
    };

    AircraftPylonLauncher();
    explicit AircraftPylonLauncher(const Config& cfg);
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit AircraftPylonLauncher(const nlohmann::json& cfg);
#endif

    ~AircraftPylonLauncher() override = default;

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override {
        return "aircraft_pylon";
    }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — pylon ejector dispersion ~0.15 m CEP at separation
    // (MIL-STD-8591 §5.4 + AIAA 2014-1066 F-18 weapon separation).
    // @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.15; }

    // Pilot weapon release authority gate -----------------------------------
    //
    // The pilot calls `set_external_command(true)` to authorize the pylon
    // to fire the ejector cartridge. Reuses the Silo/TEL/Tower pattern:
    // callable only in Attached, no-op once Ignition has started (cannot
    // abort once ejector cartridge has fired — same as real systems).
    void set_external_command(bool go) noexcept;
    bool external_command_received() const noexcept { return external_go_; }

    // Diagnostics (read-only) -----------------------------------------------

    const Vector3& carrier_vel_ned() const noexcept { return carrier_vel_ned_; }
    const Vector3& ejector_axis_body_z_ned() const noexcept {
        return ejector_axis_body_z_ned_;
    }
    const Vector4& rocket_quat() const noexcept { return rocket_quat_; }
    Scalar ejector_progress() const noexcept;            // 0..1
    Scalar coast_progress() const noexcept;              // 0..1
    Scalar separation_distance_m() const noexcept;       // |pos - carrier|
    bool ejector_firing() const noexcept {
        return status_.phase == LifecyclePhase::Ignition;
    }
    bool coasting() const noexcept {
        return status_.phase == LifecyclePhase::Releasing;
    }
    bool is_released() const noexcept { return released_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    Config cfg_{};
    LauncherStatus status_{};

    Vector3 site_pos_ned_ = Vector3::Zero();    // carrier position at t=0
    Vector4 site_orient_quat_ = IdentityQuat(); // (unused — see rocket_quat_)

    // Computed in initialize() from the Config angles:
    Vector3 carrier_vel_ned_ = Vector3::Zero();          // direction × magnitude
    Vector3 ejector_axis_body_z_ned_ = Vector3::Zero();  // carrier +Z in NED
    Vector4 rocket_quat_ = IdentityQuat();               // body quat w/ offsets

    bool external_go_ = false;

    // Store kinematic state (3D position + velocity in NED).
    Vector3 store_pos_ned_ = Vector3::Zero();
    Vector3 store_vel_ned_ = Vector3::Zero();

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
