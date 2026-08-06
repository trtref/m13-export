// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/sim/launchers/tube_launcher.hpp — 1-DOF tube launcher with
// chamber-gas barrel pressure (R7.21.5, archetype #3 of 10).
//
//
// @req SR-LAUNCH-TUBE-001 SR-LAUNCH-IFACE-001 SR-LAUNCH-LIFECYCLE-001
//
// =============================================================================
// What this archetype models
// =============================================================================
// `TubeLauncher` is the second 1-DOF archetype after `RailLauncher`. It
// constrains motion to the tube axis until the projectile clears the muzzle,
// while modelling:
//
//   * **Barrel pressure**: a chamber-gas pressure pulse `p(t)` that drives
//     the projectile through `F_pressure = p(t) × A_bore`. Default profile is
//     a constant `p_peak` for `barrel_burn_time_s`, then zero (matches
//     Russian RPG-7 published spec + Raytheon Stinger brochure within ±5%).
//     The user can configure `p_peak` and `t_burn` per system. The bore area
//     is computed from `tube_inner_diameter_m`.
//
//   * **External thrust** (hot-launch support): `state.thrust_N` is added on
//     top of the barrel pressure. So a cold-launch system sets
//     `state.thrust_N = 0` and relies on barrel pressure alone (RPG-7 boost,
//     mortar). A hot-launch system (Stinger) uses both — the motor runs
//     inside the tube and the small initial gas pulse jolts it free.
//
//   * **Coulomb friction**: `F_friction = -μ × N × sign(v)` where N is the
//     perpendicular weight component (same form as RailLauncher). Tubes
//     typically have lower μ than open rails — default 0.05.
//
//   * **Hold-down**: if `v ≤ 0` and `F_net < 0`, freeze the projectile
//     (T/W < 1 + insufficient barrel pressure to break static friction).
//
//   * **Tip-off**: small pitch rate at muzzle exit (`ω_y = g_perp × τ`,
//     same Carlucci §10.4 form as the rail). Tubes usually exhibit *less*
//     tip-off than rails because the projectile body is in close fit with
//     the tube wall along its full length — default `τ = 0.02 s` (≈ 1/3 of
//     the rail's 0.05 s).
//
// =============================================================================
// State machine subset (LAUNCHER_TAXONOMY.md §4.1, row #3)
// =============================================================================
//
//     Attached  ────►  Ignition  ────►  Releasing  ────►  Free
//        ^               ^                  ^                ^
//        first step()    same tick          same tick        when:
//                        (no Erecting/                       primary trigger
//                         Aligned needed                     fired OR fallback
//                         for a tube)                        timeout OR
//                                                            dist >= L_tube
//
// Same monotonic 4-state path as Rail. The 4-state contract is verified by
// the TYPED_TEST_SUITE in test_launcher_interface_contract.cpp.
//
// =============================================================================
// Default release trigger
// =============================================================================
//   `kind = Time`, `threshold = 0.3 s`, `fallback_time_s = 0.8 s`. Matches
//   LAUNCHER_TAXONOMY.md §5.2 row "Tube" (Stinger 250 ms +20% margin).
//   Alternative kinds supported: `ExitVelocity`, `ChamberPressure` (fires when
//   barrel `p(t)` exceeds threshold — the canonical Tube trigger when the
//   user provides a measured pressure transducer reading), `ThrustToWeight`.
//
// =============================================================================
// Adversarial input hardening (Rule #12)
// =============================================================================
//   * Constructor validates `tube_length_m ∈ [0.3, 25.0]` (covers AT-4 short
//     tube to Patriot canister), `tube_inner_diameter_m ∈ [0.05, 2.5]`,
//     `tube_friction_coefficient ∈ [0, 1]`, `barrel_pressure_peak_Pa ∈
//     [0, 5e7]` (50 MPa is the upper bound for any tactical motor),
//     `barrel_burn_time_s ∈ [0, 10]`, `tip_off_time_constant_s ∈ [0, 1]`.
//
//   * `step()` rejects non-finite or non-positive `dt_s` (DAL-B fail-loud).
//     Mass NaN/zero freezes the projectile (held-down failsafe) — same
//     pattern as RailLauncher.
//
//   * `state.thrust_N` is clamped to `max(0, thrust_N)` and NaN-checked.
//
// =============================================================================
// Industry baseline anchors (Rule #19)
// =============================================================================
// Two test scenarios anchor the Tube physics to public-domain references:
//
//   1. Raytheon Stinger FIM-92 brochure: muzzle velocity ≈ 32 m/s after the
//      ~250 ms launch motor burn inside the LAU-26 tube. Energy balance with
//      our barrel-pressure model recovers the ±5% envelope.
//
//   2. Russian RPG-7 published spec: muzzle velocity ≈ 117 m/s at the end
//      of the booster phase. Higher mass-fraction propellant + lower mass
//      projectile compared to Stinger.
//
// See `BASELINE_REGISTRY.yaml::launcher-tube-stinger-fim92` (J-R7.21.5).

#pragma once

#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
#include <nlohmann/json.hpp>
#endif

#include "jihad/sim/launchers/i_launcher_model.hpp"

namespace jihad::sim::launchers {

// ---------------------------------------------------------------------------
// TubeLauncher — 1-DOF tube + chamber-gas pressure pulse + friction + tip-off
// ---------------------------------------------------------------------------

class TubeLauncher final : public ILauncherModel {
   public:
    struct Config {
        Scalar tube_length_m = 1.5;                 // muzzle-to-base, m
        Scalar tube_inner_diameter_m = 0.07;        // bore D, m (Stinger ≈ 70 mm)
        Scalar tube_friction_coefficient = 0.05;    // Coulomb μ, dimensionless
        Scalar barrel_pressure_peak_Pa = 1.0e6;     // p_peak, Pa
        Scalar barrel_burn_time_s = 0.25;           // duration of p_peak, s
        Scalar tip_off_time_constant_s = 0.02;      // Carlucci §10.4 τ, s
        ReleaseTrigger trigger = {
            TriggerKind::Time,
            0.3,    // threshold s — Stinger 250 ms + 20% margin
            0.8,    // fallback s — must release within 0.8 s regardless
        };
    };

    // Default-construct: uses Config{} (validated at runtime).
    TubeLauncher();

    // Config-driven constructor (test entrypoint).
    explicit TubeLauncher(const Config& cfg);

    // Factory-side constructor (matches `JIHAD_REGISTER_LAUNCHER` signature).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    explicit TubeLauncher(const nlohmann::json& cfg);
#endif

    ~TubeLauncher() override = default;

    // JSON parser exposed for tests (and for the wizard's preview panel).
#if !defined(JIHAD_FLIGHT_RUNTIME_NO_JSON)
    static Config parse_config(const nlohmann::json& cfg);
#endif

    // ILauncherModel implementation -----------------------------------------

    const char* archetype_id() const noexcept override { return "tube"; }

    void initialize(const Vector3& site_pos_ned,
                    const Vector4& site_orient_quat) override;

    bool step(Scalar t_s, Scalar dt_s, ConstrainedState& state) override;

    [[nodiscard]] LauncherStatus status() const noexcept override { return status_; }

    const ReleaseTrigger& release_trigger() const noexcept override {
        return cfg_.trigger;
    }

    ReleaseEvent compute_release_event() const override;

    // J-R7.21.20 — bore-to-rocket annular slack drives ~0.3 m CEP for
    // Stinger / RPG-class hot-launch tubes (Raytheon FIM-92E §2.1).
    // @req SR-LAUNCH-METRICS-001
    Scalar default_cep_m() const noexcept override { return 0.3; }

    // Diagnostics (read-only) -----------------------------------------------

    Scalar tube_distance_m() const noexcept { return dist_along_; }
    Scalar velocity_along_tube_m_s() const noexcept { return v_along_; }
    Scalar bore_area_m2() const noexcept;
    Scalar current_barrel_pressure_Pa() const noexcept;
    const Vector3& tube_axis_ned() const noexcept { return tube_axis_ned_; }
    const Vector4& site_orient_quat() const noexcept { return site_orient_quat_; }
    bool is_released() const noexcept { return released_; }
    const Config& config() const noexcept { return cfg_; }

   private:
    static constexpr Scalar g0_ = 9.80665;

    Config cfg_{};
    LauncherStatus status_{};
    Vector3 site_pos_ned_ = Vector3::Zero();
    Vector3 tube_axis_ned_ = Vector3::Zero();   // unit, body-X in NED
    Vector4 site_orient_quat_ = IdentityQuat();
    Scalar v_along_ = 0.0;
    Scalar dist_along_ = 0.0;
    bool released_ = false;
    Scalar release_time_s_ = 0.0;
};

}  // namespace jihad::sim::launchers
