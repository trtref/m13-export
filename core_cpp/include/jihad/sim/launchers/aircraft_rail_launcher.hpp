// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/aircraft_rail_launcher.hpp — Aircraft rail
// (powered) launcher (R7.21.12, archetype #10 of 10 — LAST).
//
//
// @req SR-LAUNCH-AIRCRAFT-RAIL-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `AircraftRailLauncher` models the carriage-aircraft rail-launched
// release: the missile sits on a short rail (typ 0.5-1.0 m) under a
// wing/fuselage hardpoint, the pilot commands release, the main motor
// ignites with the rocket still on the rail, the rocket accelerates
// along the rail under thrust, and exits at ~15 m/s (relative to the
// carrier) after which the simulator owns 6-DOF dynamics. Industry
// examples:
//
//   - AIM-9 Sidewinder from F-16/F-15 LAU-7 launcher
//   - AIM-132 ASRAAM from Typhoon
//   - R-73 Vympel from MiG-29/Su-27
//   - AGM-65 Maverick from A-10
//   - Hellfire AGM-114 rail-launched variant from AH-64 Apache
//
// **LAST archetype** (#10 of 10) — closes the 10-archetype launcher
// taxonomy. Architectural insight: AircraftRailLauncher is the
// **synthesis** of two prior patterns:
//
//   - `AircraftPylonLauncher` (carrier-velocity inheritance +
//     carrier-orientation inheritance at t=0)
//   - `RailLauncher` (1-DOF rail traversal with chamber-pressure
//     thrust + Coulomb friction + tip-off τ)
//
// The key difference from `AircraftPylonLauncher` is that the main
// motor ignites WHILE the rocket is still on the rail (vs Pylon's
// gravity drop + ejector + coast + main motor light). The key
// difference from `RailLauncher` is the non-zero initial velocity
// (carrier-inherited) and the carrier-frame rail axis.
//
// **Lifecycle (4 of 6 phases used)**:
//
//   Attached  → set_external_command(true) OR Time trigger → Ignition
//   Ignition  → exit_velocity ≥ trigger.threshold OR rail exit →
//               Releasing
//                (during Ignition, main motor produces thrust along
//                 the rail axis; rocket accelerates from carrier-
//                 inherited velocity)
//   Releasing → single tick to Free (rail exit is essentially
//               instantaneous for tactical missiles)
//
//   (`Erecting`, `Aligned` skipped — same rationale as Pylon: rocket
//    is in flight orientation, INS aligned in-flight.)
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   Constructor PHYSICAL_ENVELOPE bounds:
//     `carrier_velocity_m_s ∈ [0, 1000]`       (shared with Pylon)
//     `carrier_heading_deg ∈ [-180, 360]`
//     `carrier_pitch_deg ∈ [-90, 90]`
//     `carrier_bank_deg ∈ [-180, 180]`
//     `release_pitch_offset_deg ∈ [-30, 30]`
//     `release_heading_offset_deg ∈ [-30, 30]`
//     `rail_length_m ∈ [0.3, 5.0]`             (LAU-7 ~1 m typical)
//     `bore_diameter_m ∈ [0.05, 0.5]`          (AIM-9 = 0.127 m,
//                                                AGM-65 = 0.305 m)
//     `chamber_pressure_peak_Pa ∈ [1.0e6, 5.0e7]`
//                                              (tactical motor regime)
//     `chamber_burn_time_s ∈ [0, 30]`          (boost phase only)
//     `tube_friction_coefficient ∈ [0, 1]`
//     `tip_off_time_constant_s ∈ [0, 1]`
//     `gravity_m_s2 ∈ (0, 20]`
//
// =============================================================================
// Industry baseline anchor (Rule #19)
// =============================================================================
// NAVAIR Launcher LAU-7 manual + AIM-9 Sidewinder published spec from
// F-16 strike envelope:
//   - Rail length:                     ~1.0 m (LAU-7 published)
//   - Carrier velocity:                150-300 m/s (typical strike
//                                       envelope)
//   - AIM-9 mass:                      ~85 kg (AIM-9M)
//   - Motor chamber pressure peak:     ~1.0e7 Pa = 10 MPa (boost)
//   - Nozzle/bore exit diameter:       0.127 m
//   - Bore area:                       π · (0.127)² / 4 ≈ 0.0127 m²
//   - Thrust at peak:                  ~1.0e7 × 0.0127 ≈ 1.27e5 N
//   - Acceleration:                    ~1.27e5 / 85 ≈ 1500 m/s²
//   - Exit time:                       sqrt(2 · 1 / 1500) ≈ 0.037 s
//   - Exit velocity (rel. carrier):    ~15 m/s (NAVAIR published)
//   - Citation: NAVAIR 01-AIM9 Launcher Manual + AIM-9M-9 missile
//     fact sheet (publicly released, 1995); R-73 Air-to-Air Missile
//     System (Almaz-Antey product sheet, public release).

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

class AircraftRailLauncher final : public ILauncherModel {
   public:
    struct Config {
        // -- Carrier kinematics at t=0 ------------------------------------
        Scalar carrier_velocity_m_s = 250.0;
        Scalar carrier_heading_deg = 0.0;
        Scalar carrier_pitch_deg = 0.0;
        Scalar carrier_bank_deg = 0.0;

        // -- Rail cant offsets (rocket attitude vs carrier attitude) -----
        Scalar release_pitch_offset_deg = 0.0;
        Scalar release_heading_offset_deg = 0.0;

        // -- Rail geometry + dynamics -------------------------------------
        Scalar rail_length_m = 1.0;                  // LAU-7 baseline
        Scalar bore_diameter_m = 0.127;              // AIM-9 baseline
        Scalar tube_friction_coefficient = 0.03;     // ball-bearing slick
        Scalar tip_off_time_constant_s = 0.005;      // tactical-grade

        // -- Main motor on rail -------------------------------------------
        Scalar chamber_pressure_peak_Pa = 1.0e7;     // boost-phase
        Scalar chamber_burn_time_s = 3.0;            // tactical boost

        // -- Common ------------------------------------------------------
        Scalar gravity_m_s2 = 9.80665;

        // -- Release trigger ---------------------------------------------
        //
        // Default per LAUNCHER_TAXONOMY §5.2: ExitVelocity / 15.0 m/s /
        // 1.0 s fallback. The trigger fires Ignition → Releasing when
        // the along-rail velocity (relative to carrier) reaches the
        // threshold OR the rail is fully traversed (geometric primary).
        ReleaseTrigger trigger = {
            TriggerKind::ExitVelocity,
            15.0,
            1.0,
        };
    };

    AircraftRailLauncher();
    explicit AircraftRailLauncher(const Config& cfg);
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit AircraftRailLauncher(const nlohmann::json& cfg);
#endif

    ~AircraftRailLauncher() override = default;

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override {
        return "aircraft_rail";
    }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — rail-constrained AIM-9 / R-73 / ASRAAM tighter ~0.08 m
    // CEP than pylon-drop (NAVAIR LAU-7 manual + AIAA published exit).
    // @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.08; }

    // Pilot weapon release authority gate -----------------------------------
    void set_external_command(bool go) noexcept;
    bool external_command_received() const noexcept { return external_go_; }

    // Diagnostics (read-only) -----------------------------------------------

    const Vector3& carrier_vel_ned() const noexcept { return carrier_vel_ned_; }
    const Vector3& rail_axis_ned() const noexcept { return rail_axis_ned_; }
    const Vector4& rocket_quat() const noexcept { return rocket_quat_; }
    Scalar rail_distance_m() const noexcept { return dist_along_rail_; }
    Scalar velocity_along_rail_m_s() const noexcept { return v_along_rail_; }
    Scalar exit_velocity_rel_carrier_m_s() const noexcept {
        return v_along_rail_;  // by construction, this IS the relative v
    }
    Scalar bore_area_m2() const noexcept;
    Scalar current_chamber_pressure_Pa() const noexcept;
    bool is_ignited() const noexcept {
        return status_.phase == LifecyclePhase::Ignition ||
               status_.phase == LifecyclePhase::Releasing ||
               released_;
    }
    bool is_released() const noexcept { return released_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    Config cfg_{};
    LauncherStatus status_{};

    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector4 site_orient_quat_ = IdentityQuat();

    // Computed in initialize():
    Vector3 carrier_vel_ned_ = Vector3::Zero();
    Vector3 rail_axis_ned_ = Vector3::Zero();     // carrier +X forward in NED
    Vector4 rocket_quat_ = IdentityQuat();

    bool external_go_ = false;

    // Along-rail dynamics — `v_along_rail_` is the velocity component
    // along the rail axis RELATIVE to the carrier. Total store velocity
    // in NED = carrier_vel_ned + v_along_rail × rail_axis.
    Scalar v_along_rail_ = 0.0;
    Scalar dist_along_rail_ = 0.0;

    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
