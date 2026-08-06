// SPDX-License-Identifier: Apache-2.0
// @req SR-FAULT-INJECTOR-ENV-001
// CATEGORY: design_only
//
// jihad/sim/fault_injection/environment_faults/i_environment_fault_injector.hpp
//
// Phase 10 sub-interface for Category-I Environment faults — the
// SEVENTH sub-interface family after Phase 1 sensor (A.*), Phase 2
// actuator (B.*), Phase 3 engine (C.*), Phase 5 separation (D.*),
// Phase 7 comms (F.*), Phase 8 power (G.*), and Phase 9 FCS (H.*) —
// per Rule #24 open-closed.
//
// Phase 10 scope (4 fault types):
//
//   * I.1 wind_gust         (J-FAULT.10.1) — Sudden wind step at
//     `t_start_s` lasting `duration_s` (typical 3-10 s). Adds an
//     `Vector3 gust_velocity_ned_mps` perturbation (N + E + D, NED
//     frame with D = down + positive) to the simulator's wind input.
//     The aero code reads the perturbed wind via the manager's
//     `wind_perturbation_ned(t, out)` accessor + the wider sweep
//     wires it into `AerodynamicsModel`'s wind hook (deferred to
//     MOCK_DEBT::env-fault-wind-gust-aero-wire-pending).
//
//   * I.2 thermal_layer     (J-FAULT.10.2) — Sudden density step at
//     `transition_altitude_m` (typical 5000 m — tropopause shoulder).
//     Below the threshold: nominal density. Above: density multiplied
//     by `density_multiplier` (typical 0.7-1.3 to simulate temperature
//     inversion). Models a thermal inversion or sudden mesospheric
//     density step the air-data system encounters mid-flight. Wider
//     sweep wires the multiplier into `AtmosphereModel::density_kg_m3`
//     (deferred to MOCK_DEBT::env-fault-thermal-layer-atmo-wire-pending).
//
//   * I.3 emi_interference  (J-FAULT.10.3) — Broadband EMI noise
//     floor on a chosen sensor channel for a window. Operator picks
//     a sensor via the `SensorChannel` enum (Imu/Gps/Mag/Baro/Pitot/All).
//     Magnitude captured by `noise_floor_dB` (typical 20-80 dB
//     increase above the channel's nominal noise). Today: a flag
//     the downstream sensor read paths consume via the manager's
//     `is_sensor_jammed(t, channel)` accessor. Wider sweep modulates
//     the actual sensor model's noise σ (deferred to MOCK_DEBT::
//     env-fault-emi-sensor-noise-wire-pending).
//
//   * I.4 solar_flare       (J-FAULT.10.4) — Sustained event (typical
//     60-300 s duration) that elevates the global single-event-upset
//     rate. Combination effect: bumps GPS rejection probability AND
//     mag interference AND ECC error rate simultaneously. Severity
//     ∈ [0.0, 1.0] (normalised X-class scale). Today: flag + severity
//     accessor (`is_solar_event_active(t)`, `current_storm_severity()`).
//     Wider sweep wires the severity into the GPS skip probability +
//     mag covariance + ECC counter (deferred to MOCK_DEBT::
//     env-fault-solar-flare-sensor-wire-pending).
//
// UNLIKE the other 6 sub-interfaces
// ─────────────────────────────────
//
//   * Sensor / actuator / engine / FCS injectors mutate ONE concrete
//     model (ImuModel / ActuatorModel / IPropulsionSource /
//     SimSnapshot). Environment faults target the **Simulator's
//     atmospheric + sensor STATE** at a higher abstraction — the host
//     simulator does not own a fluid mesh or an EMI emitter, so the
//     injectors model the **observable behaviour** at the simulator
//     level (a gust vector additive to wind, a density multiplier
//     above an altitude threshold, a "channel jammed" flag, a
//     "solar storm severity" scalar).
//
//   * Like comms, no single per-injector `apply()` signature fits
//     all 4 dispatch styles. We follow the comms + FCS precedent
//     (distinct named methods, default no-op virtuals — Rule #28
//     Liskov non-pure) so each concrete injector overrides only the
//     method that matches its mechanism:
//
//       - `apply_wind_perturbation(t, out_delta_ned)` → I.1
//         (vector-output, additive — writes the gust vector into
//         the caller-owned out-parameter when active)
//       - `apply_density_perturbation(t, altitude_m, out_multiplier)`
//         → I.2 (scalar-output, force — writes the density multiplier
//         when in the time window AND above the altitude threshold)
//       - `apply_window(t)` → I.3 + I.4 (window-membership predicate;
//         returns true when the fault is currently active. The
//         per-channel / per-severity routing is exposed via concrete
//         accessors on the derived class)
//
// HONEST SCOPE NOTE (Rule #36):
//   * NONE of these injectors mutates the actual atmospheric model
//     or sensor noise pipelines TODAY — they expose state via
//     accessors. The wider sweep (wiring the gust vector into the
//     aero wind input + the density multiplier into the atmosphere
//     density lookup + the EMI flag into the sensor models' noise
//     σ + the solar severity into the GPS skip probability + mag
//     covariance + ECC counter) is tracked in MOCK_DEBT.
//   * NO RNG anywhere in the 4 environment injectors — every
//     perturbation is a closed-form time-keyed function (window
//     membership, additive gust vector, scalar threshold step,
//     severity scalar). The manager's `seed()` returns 0 as the
//     documented "no RNG used" marker. Deterministic by design.
//
// Rule compliance
// ───────────────
//
//   * Rule #6  — `design_only` header; never compiled into flight
//     binary (the embedded atmosphere model + sensor noise paths
//     stay entirely in `core_cpp/src/dynamics/` and
//     `core_cpp/src/sim/sensor_models/`).
//   * Rule #12 — every override `isfinite()`-guards the time + the
//     caller-owned out-parameter (where applicable) before mutating.
//   * Rule #13 — overrides return false on misconfiguration /
//     pre-window calls; defensive clamps documented inline. The
//     Pydantic boundary at `_FaultWindGust` / `_FaultThermalLayer` /
//     `_FaultEmiInterference` / `_FaultSolarFlare` validators is the
//     primary gate; C++ defensive clamps in the concrete injector
//     ctors are belt-and-suspenders, NOT silent fallback.
//   * Rule #20 — deterministic given inputs. NO RNG in ANY
//     environment injector — each is a closed-form time-keyed
//     function. See `seed()` on the manager for the documented
//     zero-RNG contract.
//   * Rule #25 — every Scalar carries a unit suffix (`_s`, `_mps`,
//     `_m`, `_dB`, `_multiplier`).
//   * Rule #28 — default no-op virtual for every dispatch method
//     (Liskov non-pure interface — derived classes override only
//     when they need the dispatch).
//   * Rule #30 — every override MUST be a no-op when
//     `!is_active(t_now_s)`. The vector-output + scalar-output
//     overrides MUST leave their out-parameter UNTOUCHED when
//     inactive so the caller's accumulator pattern works cleanly.
//   * Rule #35 — concept names only (`wind_gust`, `thermal_layer`,
//     `emi_interference`, `solar_flare`); no author-named identifiers.

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/sim/fault_injection/i_fault_injector.hpp"

namespace jihad::sim::fault_injection::environment_faults {

class IEnvironmentFaultInjector : public IFaultInjector {
public:
    /// I.1 wind-gust dispatch. Override in injectors whose mechanism
    /// is "add a NED-frame velocity perturbation to the wind input".
    /// Writes the gust vector into `out_delta_ned` (additive — the
    /// caller accumulates onto whatever other wind sources are in
    /// play) when armed and returns true; leaves `out_delta_ned`
    /// UNTOUCHED and returns false when inactive.
    ///
    /// NED convention: (north_m_s, east_m_s, down_m_s). A
    /// `gust_down_mps` of +5 means a 5 m/s downdraft; -5 means a
    /// 5 m/s updraft.
    ///
    /// Default: no-op (returns false, does not touch
    /// `out_delta_ned`). Concrete I.1 injector overrides.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    [[nodiscard]] virtual bool apply_wind_perturbation(
        Scalar t_now_s, jihad::Vector3& out_delta_ned) noexcept {
        (void)t_now_s;
        (void)out_delta_ned;
        return false;
    }

    /// I.2 thermal-layer dispatch. Override in injectors whose
    /// mechanism is "above a transition altitude, multiply the
    /// nominal density by a chosen multiplier". Writes the
    /// multiplier into `out_density_multiplier` when in the time
    /// window AND `altitude_m >= transition_altitude_m`, returns
    /// true; leaves `out_density_multiplier` UNTOUCHED and returns
    /// false otherwise (the caller then uses the nominal density).
    ///
    /// Convention: `out_density_multiplier = 1.0` means nominal.
    /// `0.85` = 15% density drop (typical warm-layer inversion);
    /// `1.20` = 20% density rise (cold-layer compression).
    ///
    /// Default: no-op (returns false, does not touch
    /// `out_density_multiplier`). Concrete I.2 injector overrides.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` OR when
    /// `altitude_m < transition_altitude_m` (Rule #30).
    [[nodiscard]] virtual bool apply_density_perturbation(
        Scalar t_now_s, Scalar altitude_m,
        Scalar& out_density_multiplier) noexcept {
        (void)t_now_s;
        (void)altitude_m;
        (void)out_density_multiplier;
        return false;
    }

    /// I.3 / I.4 window-membership dispatch. Override in injectors
    /// whose mechanism is "the fault is currently active during the
    /// `[t_start_s, t_end_s]` window". Returns true when the fault
    /// is currently active for this tick, false otherwise.
    ///
    /// Used by:
    ///   * I.3 emi_interference — sensor channel(s) are jammed
    ///   * I.4 solar_flare       — solar storm is active
    ///
    /// The concrete derived class exposes channel / severity
    /// routing via its own const accessors
    /// (`is_sensor_jammed(t, channel)`, `current_storm_severity()`,
    /// `is_solar_event_active(t)`).
    ///
    /// Default: no-op (false). Concrete window injectors override.
    ///
    /// MUST be a no-op when `!is_active(t_now_s)` (Rule #30).
    [[nodiscard]] virtual bool apply_window(Scalar t_now_s) noexcept {
        (void)t_now_s;
        return false;
    }

    /// Environment fault category — sub-interface owns the override
    /// so concrete derived classes inherit the right tag without
    /// each overriding individually. Maps to
    /// `FaultCategory::Environment` = 'I' per the canonical taxonomy
    /// (`FAULT_TAXONOMY.yaml` + `i_fault_injector.hpp` enum).
    [[nodiscard]] FaultCategory category() const noexcept override {
        return FaultCategory::Environment;
    }
};

}  // namespace jihad::sim::fault_injection::environment_faults
