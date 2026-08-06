/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: flight_optional

// jihad/dynamics/cold_gas_rcs.hpp — R3.6.5 Cold-Gas RCS model.
//
// Purpose
// -------
// Reaction-control system using a high-pressure inert gas (typically N2 or
// He) bled through small thrusters.  The model is intentionally simple:
// pressure-driven thrust + ideal-gas tank depletion + per-thruster
// minimum impulse bit for valve dynamics.
//
// Physics
// -------
// 1. **Thrust per active thruster** — F_thr(P) = F0 · (P / P0), clamped to
//    zero when pressure drops below the configured shutoff.  P0 is the
//    nominal regulator setpoint (≈ tank charge pressure in blowdown
//    systems).  Real flight regulators are more complex; this model is a
//    first-order BLOWDOWN approximation used in design-time sizing and
//    Stage-4 envelope checks (Sutton ch. 18).
//
// 2. **Body-frame net force** — sum of the per-thruster body-frame thrust
//    vectors.  Each thruster has a fixed direction unit vector and a
//    fixed body-frame moment arm (from CG to nozzle).
//
// 3. **Tank depletion** — Ideal-gas blowdown:
//        dM/dt  = -F · g0_inv / Isp                     (per active thruster)
//        dP/dt  = -P · (dM/M) · γ                       (adiabatic)
//    γ = 1 for isothermal (engineering rule of thumb at long thrust pulses);
//    γ = 1.4 for fast-pulse adiabatic.  We expose γ as a config knob.
//
// 4. **Minimum impulse bit (MIB)** — A duty-cycle limit: a thruster cannot
//    produce a net impulse smaller than `impulse_bit_Ns` per command pulse
//    because of valve open/close transient losses.  The model rounds the
//    requested `dt` so a thruster fires for at least `dt_min_s` if it
//    fires at all; below that it is forced OFF.
//
// State (`RcsState`)
// ------------------
// * tank pressure (Pa)
// * tank temperature (K)
// * remaining propellant mass (kg)
// * cumulative impulse delivered (Ns)
// * total thruster firings (counter)
//
// References
// ----------
// * Sutton & Biblarz, "Rocket Propulsion Elements" 9th ed., ch. 18.
// * NASA TM-2003-211998 — small-thruster design notes.
// * V. Brand, "ACS Sizing for Tactical Missiles" (1986).
//
// Determinism
// -----------
// * No internal RNG.  All state evolution is from explicit `step` calls
//   with caller-supplied dt and command vector.
// * No transcendentals on the hot path beyond `pow` (exposed as a single
//   call — flag-controlled by `-ffp-contract=off`).
//
// @req SR-RCS-001, SR-RCS-002, SR-RCS-003, SR-RCS-004

#pragma once

#include "jihad/common/types.hpp"

#include <Eigen/Dense>

#include <string>
#include <vector>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// Per-thruster static spec
// ---------------------------------------------------------------------------
struct RcsThrusterSpec {
    std::string name;                            // diagnostic only

    // Body-frame thrust direction (unit vector).  Positive thrust pushes
    // the rocket along this direction (i.e., the gas leaves the opposite
    // way).  Need not be exactly unit; the model normalises.
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> direction_body =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::UnitX();

    // Body-frame moment arm from CG to nozzle exit (m).  Used for moment
    // computation: tau_body = arm × F_body.
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> position_body =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();

    // Nominal thrust at regulator setpoint pressure (N).
    Scalar nominal_thrust_N = 1.0;

    // Specific impulse in seconds.
    Scalar specific_impulse_s = 70.0;            // typical N2 cold-gas

    // Minimum continuous-fire pulse-width (s).  Below this duration the
    // thruster cannot meaningfully ignite; the model forces it OFF.
    Scalar min_pulse_width_s = 0.020;            // 20 ms typical

    // Minimum impulse bit (Ns) for diagnostic margin checks; not used in
    // the integration path itself but reported via `RcsState`.
    Scalar impulse_bit_Ns = 0.05;
};

// ---------------------------------------------------------------------------
// Tank + regulator config
// ---------------------------------------------------------------------------
struct RcsConfig {
    // Tank geometry / charge state
    Scalar tank_volume_m3        = 0.0030;        // 3 L
    Scalar tank_temperature_K    = 293.15;        // ambient
    Scalar regulator_pressure_Pa = 2.0e6;         // 2 MPa setpoint
    Scalar shutoff_pressure_Pa   = 0.5e6;         // 0.5 MPa min usable

    // Adiabatic exponent for blowdown thermo.  γ=1.0 → isothermal,
    // γ=1.4 → adiabatic (cold-gas N2).
    Scalar gamma_adiabatic = 1.0;

    // Acceleration of gravity (m/s²) used only for Isp → mass-flow.
    static constexpr Scalar G0 = 9.80665;
};

// ---------------------------------------------------------------------------
// State exposed to callers (read-only for them).  Mutated by `step()`.
// ---------------------------------------------------------------------------
struct RcsState {
    Scalar tank_pressure_Pa     = 0.0;
    Scalar tank_temperature_K   = 0.0;
    Scalar propellant_mass_kg   = 0.0;
    Scalar cumulative_impulse_Ns = 0.0;

    // Last-step diagnostics
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> last_force_body_N =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();
    Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign> last_moment_body_Nm =
        Eigen::Matrix<Scalar, 3, 1, Eigen::DontAlign>::Zero();
    Scalar last_thrust_total_N = 0.0;
    Scalar last_mass_flow_kg_s = 0.0;
    std::vector<bool> last_active;               // size == thrusters

    // Counters
    std::vector<std::uint64_t> firing_counts;    // per-thruster
};

// ---------------------------------------------------------------------------
// Verdicts
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding RcsVerdict requires:
//   - cold_gas_rcs.cpp::rcs_verdict_label() switch + pressure-band branch
//   - test_cold_gas_rcs.cpp + RCS thrust availability consumer
//   - DAL B reviewer pass (drives RCS-availability reporting)
// Rationale: 3 verdicts cover the standard pressurised-gas tank health
// lattice (Nominal > 80% regulator, Warning shutoff↔80%, Depleted below
// shutoff). A new value = new tank-health stage requiring physics.
enum class RcsVerdict {
    Nominal,        // pressure > regulator * 0.8
    Warning,        // pressure between shutoff and regulator * 0.8
    Depleted,       // pressure below shutoff (no thrust possible)
};

const char* rcs_verdict_label(RcsVerdict v) noexcept;

// ---------------------------------------------------------------------------
// Cold-gas RCS model
// ---------------------------------------------------------------------------
class ColdGasRcsModel {
   public:
    ColdGasRcsModel(std::vector<RcsThrusterSpec> thrusters,
                    RcsConfig config = {});

    // Initialise tank to fully charged state given a starting propellant
    // mass.  Throws std::invalid_argument when mass <= 0.
    void initialize(Scalar initial_propellant_mass_kg);

    // Single forward-Euler step.
    //   command:  per-thruster open/close booleans (size must match n_thrusters)
    //   dt:        seconds (must be > 0; typically 1ms..50ms)
    // Returns a const-reference to the updated state for chaining.
    const RcsState& step(const std::vector<bool>& command, Scalar dt);

    // Verdict on present pressure relative to regulator/shutoff.
    RcsVerdict pressure_verdict() const noexcept;

    // ----- J-FAULT.2.4 (Phase 2 sub-session 6+7) — RCS fault hooks ----
    //
    // B.6 stuck open + B.7 failed off live in ``design_only`` injectors
    // that drive these flight_optional primitives. Pattern mirrors
    // ``ActuatorModel::jam_fin`` / ``release_fin`` (B.1/B.2) and
    // ``TvcModel::jam_at`` / ``release_jam`` (B.4): the injector is the
    // trigger, the model primitive is the mechanism (Rule #23 reuse).
    //
    // The fault state lives on the model (not on the injector) so:
    //   * The injector stays lean (just decides WHEN to fault).
    //   * The model owns the per-thruster mask + the step() override
    //     logic — single source of truth for per-tick behaviour
    //     (Rule #23 — no duplicated dispatch).
    //   * ``reset_fault_state()`` between Monte Carlo trials guarantees
    //     fault state does NOT leak across trials (Rule #20 trial
    //     independence — same contract as ActuatorModel::release_fin
    //     called from ActuatorFaultManager::reset).
    //
    // Bounds: ``thruster_idx`` ∈ ``[0, n_thrusters)``; out-of-range is a
    // ``noexcept`` no-op (the injector path is the legitimate caller and
    // the Pydantic boundary already validates idx ∈ [0, 15] +
    // n_thrusters check via Simulator::has_rcs_model — defensive only).
    //
    // @req SR-FAULT-INJECTOR-ACTUATOR-001

    /// Force thruster ``idx`` to fire continuously at ``force_N`` regardless
    /// of incoming commands. Idempotent — calling again with a different
    /// ``force_N`` updates the stuck force level. The override force is the
    /// operator's signature for the fault (NOT the regulator-curve thrust):
    /// in a real failure mode the stuck-open valve bleeds whatever the
    /// regulator provides, but the resulting body force depends on the
    /// faulty valve hardware, so the operator authors it explicitly. The
    /// propellant tank still depletes at the corresponding mass flow rate
    /// (computed from the override force + the thruster's Isp). Bounds-
    /// checked but ``noexcept``: invalid ``idx`` is silently a no-op
    /// (Pydantic boundary already validated upstream — Rule #13 fail-loud
    /// at the Python edge, defensive silent here).
    void stick_open(int idx, Scalar force_N) noexcept;

    /// Clear the stuck-open override on thruster ``idx`` so commands
    /// drive it again. Idempotent (no-op if the thruster was not stuck).
    /// Bounds-checked but ``noexcept`` (same rationale as ``stick_open``).
    void release_stuck_open(int idx) noexcept;

    /// True iff thruster ``idx`` is currently stuck open. Returns false
    /// for out-of-range ``idx`` (no exception — defensive).
    [[nodiscard]] bool is_stuck_open(int idx) const noexcept;

    /// Stuck-open force (N) for thruster ``idx``; returns 0 if not stuck
    /// or out-of-range. Used by tests + telemetry — the per-tick step()
    /// path reads the mask directly.
    [[nodiscard]] Scalar stuck_open_force_N(int idx) const noexcept;

    /// Force thruster ``idx`` to ignore commands (always OFF). Mirrors
    /// ``stick_open`` semantically but for the opposite failure mode:
    /// a stuck-closed valve, a frozen solenoid, a blown driver. No
    /// thrust, no propellant flow — the thruster is effectively dead
    /// until ``clear_failed_off`` is called. Idempotent.
    void set_failed_off(int idx, bool on) noexcept;

    /// Clear the failed-off override on thruster ``idx``. Equivalent to
    /// ``set_failed_off(idx, false)`` — idempotent + bounds-checked.
    void clear_failed_off(int idx) noexcept;

    /// True iff thruster ``idx`` is currently failed-off. Returns false
    /// for out-of-range ``idx``.
    [[nodiscard]] bool is_failed_off(int idx) const noexcept;

    /// Clear EVERY fault override (stuck-open + failed-off) on EVERY
    /// thruster. Called from ``ActuatorFaultManager::reset()`` between
    /// Monte Carlo trials so the next trial starts byte-exact pre-fault
    /// (Rule #20 trial independence). Does NOT touch the tank state /
    /// propellant mass / pressure — that's the operator's responsibility
    /// via ``initialize(...)`` if they want a fresh tank too.
    void reset_fault_state() noexcept;

    // Read-only masks for diagnostics + tests. Same shape as
    // ``ActuatorModel::fin_jammed_mask`` / ``fin_jam_angles``.
    const std::vector<bool>& stuck_open_mask() const noexcept {
        return stuck_open_active_;
    }
    const std::vector<Scalar>& stuck_open_forces_N() const noexcept {
        return stuck_open_forces_;
    }
    const std::vector<bool>& failed_off_mask() const noexcept {
        return failed_off_mask_;
    }

    // ---- Pure helpers (testable in isolation) -------------------------

    // Thrust at a given chamber pressure with regulator setpoint scaling.
    static Scalar thrust_at_pressure(Scalar nominal_thrust_N,
                                     Scalar pressure_Pa,
                                     Scalar reference_pressure_Pa) noexcept;

    // Mass-flow from thrust + Isp.  m_dot = F / (Isp · g0).
    static Scalar mass_flow_from_thrust(Scalar thrust_N,
                                        Scalar isp_s) noexcept;

    // Adiabatic pressure drop from a fractional mass loss:
    //   P_new = P_old · (m_new / m_old) ^ γ
    static Scalar pressure_after_blowdown(Scalar p_old_Pa,
                                          Scalar m_old_kg,
                                          Scalar m_new_kg,
                                          Scalar gamma) noexcept;

    // ---- Accessors ----------------------------------------------------
    const RcsState& state()        const noexcept { return state_; }
    const RcsConfig& config()      const noexcept { return config_; }
    const std::vector<RcsThrusterSpec>& thrusters() const noexcept {
        return thrusters_;
    }
    std::size_t n_thrusters()      const noexcept { return thrusters_.size(); }

   private:
    std::vector<RcsThrusterSpec> thrusters_;
    RcsConfig config_;
    RcsState state_;
    bool initialized_ = false;

    // J-FAULT.2.4 — per-thruster fault overrides. Parallel vectors keep
    // the hot path branch-free (no std::optional<Scalar> deref per tick).
    // ``stuck_open_active_[i] == true`` ⇒ use ``stuck_open_forces_[i]``
    // as the effective per-thruster thrust regardless of command. Sized
    // to match ``thrusters_`` at construction (NOT lazy-grown — Rule #26
    // bounded execution, no allocation on the per-tick hot path).
    std::vector<bool>   stuck_open_active_;
    std::vector<Scalar> stuck_open_forces_;
    std::vector<bool>   failed_off_mask_;
};

}  // namespace jihad::dynamics
