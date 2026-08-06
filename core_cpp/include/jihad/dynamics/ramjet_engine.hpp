/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/ramjet_engine.hpp — Subsonic-combustion ramjet engine
// primitive for the JIHAD Advanced Propulsion Physics track.
//
// J-R10.1.1 (DAL D, design_only).  First air-breathing engine on the
// R10 stack: composes the five R10.0 foundation primitives
//
//     InletDiffuser  →  AirCapture  →  Combustor  →  VariableNozzle
//                                  ↑
//                          OperatingEnvelope checker (gate)
//
// into a single throttle-driven thrust + Isp model with explicit fuel
// bookkeeping.  Reference rocket is the MBDA Meteor BVRAAM (200 km
// effective range, ramjet sustainer, subsonic-combustion regime
// nominally Mach 2-5).
//
// Pipeline (one call to compute_ramjet_thrust)
// --------------------------------------------
//   1. validate_ramjet_engine_spec(spec)              — fail-fast on bad config
//   2. clamp throttle to [throttle_min, throttle_max]
//   3. check_envelope                                 — gate before any solver
//        Outside  / Flameout  → engine.OutOfEnvelope
//        Unstart              → engine.Unstart
//   4. early-return Idle when throttle ≈ 0
//   5. compute_inlet_diffuser  → η_d, P_t2, T_t, M_throat (chamber inlet)
//   6. compute_air_capture     → ṁ_air (off-design η = baseline · η_α · η_M)
//   7. ṁ_fuel = throttle · FAR_stoich · ṁ_air
//   8. compute_combustion      → η_c, T_t4, P_t4, M_4 (Rayleigh or scramjet)
//   9. compute_nozzle          → V_e, P_e, F (Sutton Eq. 3-29)
//  10. fuel-specific Isp = F / (ṁ_fuel · g0)          — ramjet convention
//  11. verdict cascade
//        Idle  <  Nominal / Lean / Rich  <  Flameout / Unstart  <  OutOfEnvelope
//
// step_ramjet_state is a side-effect-free fuel-bookkeeping routine that
// returns a new RamjetEngineState advanced by dt_s seconds; the caller is
// responsible for invoking compute_ramjet_thrust first to obtain the
// instantaneous fuel-flow rate.  Decoupling thrust evaluation from state
// advance keeps the function pure and lets the runner sub-step at any
// integrator order (Forward-Euler, RK4, …) without rewriting the engine.
//
// Isp convention
// --------------
// For air-breathing engines the conventional figure of merit is
// fuel-specific impulse Isp = F / (ṁ_fuel · g0) — typically 1000-2000 s
// for a kerosene ramjet at design point (cf. Meteor public references).
// This is NOT the total-mass-flow Isp returned by VariableNozzle, which
// is the rocket-style F / (ṁ_total · g0) and would be ≈ 150 s here.
// The diagnostic nozzle Mach / velocity fields expose the underlying
// rocket-style nozzle solution for downstream consumers that need it.
//
// Categorisation
// --------------
// `design_only` (Rule #6).  This primitive is part of the R10 design-time
// air-breathing toolchain; it is NOT linked into any flight binary on
// current targets.  When dedicated ramjet hardware lands, the equivalent
// flight-side primitive will be re-implemented under `flight_essential`
// with HW-validated maps and fixed-point math.
//
// Consumer surface (Rule #10)
// ---------------------------
// Downstream of this primitive sit the multi-stage propulsion stack
// (mission wizard Stage 4/5) and the R9 post-flight RCA narrator.  The
// per-call diagnostic verdicts (inlet / combustor / nozzle / envelope)
// give the narrator enough context to author a human-readable failure
// story.
//
// References
// ----------
//   * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion,"
//     AIAA Education Series, 1994.  Ch. 5 (variable-geometry nozzles for
//     ramjet propulsion) and Ch. 6 (subsonic-combustion ramjet burner).
//   * Anderson, J. D., "Modern Compressible Flow: With Historical
//     Perspective," 3rd ed., McGraw-Hill, 2003.  Ch. 5 (quasi-1D nozzle
//     flow) — speed-of-sound, isentropic stagnation, choking criteria.
//   * MBDA UK / Saab / Roxel public papers and press kits on the Meteor
//     BVRAAM throttleable ducted-rocket / ramjet sustainer.  Used as
//     engineering-reference geometry only — no classified data.
//
// @req SR-DSN-RAMJET-001
// @req SR-DSN-RAMJET-002
// @req SR-DSN-RAMJET-003

#pragma once

#include "jihad/common/types.hpp"
#include "jihad/dynamics/air_capture.hpp"
#include "jihad/dynamics/combustor.hpp"
#include "jihad/dynamics/inlet_diffuser.hpp"
#include "jihad/dynamics/propulsion_envelope.hpp"
#include "jihad/dynamics/variable_nozzle.hpp"

#include <stdexcept>

namespace jihad::dynamics {

// ---------------------------------------------------------------------------
// RamjetEngineSpec — static configuration for one ramjet instance.
//
// Composes the five R10.0 primitive specs plus engine-level design
// metadata (peak-efficiency Mach / altitude, fuel-tank capacity,
// throttle authority range).  Validated by `validate_ramjet_engine_spec`.
// ---------------------------------------------------------------------------
struct RamjetEngineSpec {
    /// Inlet topology + geometry (2-shock cone for Meteor-class, Pitot for
    /// low-Mach demos).  Forwarded to `compute_inlet_diffuser`.
    InletGeometry inlet;

    /// Air-capture spec (capture area + AoA / Mach off-design model).
    /// Forwarded to `compute_air_capture`.  Typically uses the same
    /// `capture_area_m2` value as `inlet.capture_area_m2`.
    AirCaptureSpec air_capture;

    /// Combustor spec (subsonic / supersonic mode, fuel heating value,
    /// stoichiometric FAR, blow-out ratios).  Forwarded to
    /// `compute_combustion`.  For a classical Meteor-class ramjet use
    /// `CombustorMode::Subsonic` and kerosene defaults (43 MJ/kg,
    /// FAR_stoich = 0.0683).
    CombustorSpec combustor;

    /// Nozzle geometry (fixed CD or variable-throat) + expansion
    /// efficiency.  Forwarded to `compute_nozzle`.
    NozzleGeometry nozzle;

    /// Operating envelope on (Mach, altitude, α, β) — typically
    /// `envelope_for_ramjet()` (Mach 2-5, alt 0-30 km, α ≤ 15°, β ≤ 5°)
    /// but accepts any populated `PropulsionEnvelope`.
    PropulsionEnvelope envelope;

    /// Design Mach number for peak efficiency [-].  Informational +
    /// validated > 0.  Typically equal to `inlet.design_mach` and
    /// `air_capture.mach_design`.
    Scalar design_mach = 3.0;

    /// Design altitude for peak efficiency [m].  Informational +
    /// validated ≥ 0.  Used by upstream consumers (mission wizard) for
    /// trajectory sizing; not consumed by `compute_ramjet_thrust`.
    Scalar design_altitude_m = 15000;

    /// Initial / nominal fuel-tank capacity [kg].  Must be > 0; the
    /// per-call state tracks remaining fuel from this baseline.
    Scalar fuel_mass_total_kg = 100;

    /// Lower throttle authority [-].  Must be ≥ 0; commands below this
    /// value are clamped up (typically `throttle_min = 0` permits Idle).
    Scalar throttle_min = 0.0;

    /// Upper throttle authority [-].  Must be > `throttle_min`.  Default
    /// 1.0 (stoichiometric ceiling); values > 1 permit fuel-rich
    /// operation (Meteor / SR-71 J58 bleed regimes).
    Scalar throttle_max = 1.0;
};

// ---------------------------------------------------------------------------
// RamjetEngineState — per-instance dynamic state (fuel + integrated time).
//
// The engine itself is otherwise stateless: every call to
// `compute_ramjet_thrust` reads only the spec + per-call inputs.  Fuel
// bookkeeping lives here so the caller can advance state at any
// integrator order without leaking into the thrust solver.
// ---------------------------------------------------------------------------
struct RamjetEngineState {
    /// Remaining fuel in the tank [kg].  Initialised by the caller from
    /// `spec.fuel_mass_total_kg`; decremented by `step_ramjet_state`.
    Scalar fuel_remaining_kg = 100;

    /// Accumulated burn time since engine ignition [s].  Monotonically
    /// non-decreasing — incremented by `step_ramjet_state` regardless of
    /// fuel state (the wall-clock continues even after OutOfFuel).
    Scalar accumulated_burn_time_s = 0;
};

// ---------------------------------------------------------------------------
// RamjetEngineInputs — per-call freestream + commanded state.
//
// Typically populated from the 6-DoF integrator + atmosphere model +
// throttle command from the engine controller.
// ---------------------------------------------------------------------------
struct RamjetEngineInputs {
    /// Freestream Mach number [-].  Must be ≥ 0.
    Scalar mach = 0;

    /// Geometric altitude above the WGS-84 ellipsoid [m].  Used by the
    /// envelope checker; the atmosphere fields below are passed
    /// independently to keep this primitive decoupled from any specific
    /// atmosphere model.
    Scalar altitude_m = 0;

    /// Body angle-of-attack [rad].  Sign-agnostic in the envelope and
    /// air-capture checks (|α| only).
    Scalar alpha_rad = 0;

    /// Body side-slip [rad].  Sign-agnostic in the envelope check.
    Scalar beta_rad = 0;

    /// Freestream static pressure P_∞ [Pa].  Must be > 0.  Standard
    /// 1976 ISA at sea level = 101 325 Pa.
    Scalar ambient_pressure_Pa = 101325;

    /// Freestream static temperature T_∞ [K].  Must be > 0.  Standard
    /// 1976 ISA at sea level = 288.15 K.
    Scalar ambient_temperature_K = 288.15;

    /// Freestream static density ρ_∞ [kg/m³].  Must be ≥ 0.  Standard
    /// 1976 ISA at sea level = 1.225 kg/m³.
    Scalar ambient_density_kg_m3 = 1.225;

    /// Throttle command [-].  Clamped internally to
    /// [`spec.throttle_min`, `spec.throttle_max`].  0 ≡ Idle (no fuel
    /// flow, no thrust), 1 ≡ stoichiometric, values > 1 permit
    /// fuel-rich operation.
    Scalar throttle = 0.5;
};

// ---------------------------------------------------------------------------
// RamjetEngineVerdict — qualitative end-to-end operating-state
// classification, computed AFTER the full pipeline runs.  Severity
// roughly: Idle/Nominal/Lean/Rich are "operating", Unstart/Flameout
// are "transient failure", OutOfFuel/OutOfEnvelope are "hard fault".
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding RamjetEngineVerdict requires:
//   - ramjet_engine.cpp end-to-end pipeline classification branch
//   - test_ramjet_engine.cpp + telemetry consumers + qualification policy
//   - DAL B reviewer pass (drives propulsion-health reporting)
// Rationale: 7 verdicts cover the ramjet operational lattice (idle/
// nominal + Lean/Rich + Unstart/Flameout + hard faults OutOfFuel /
// OutOfEnvelope). Each maps to a distinct physical regime + recovery
// strategy. A new value = new failure mode requiring SR + recovery.
enum class RamjetEngineVerdict {
    Idle,             ///< throttle ≈ 0 — short-circuit before solvers run.
    Nominal,          ///< Pipeline ran end-to-end, no diagnostic flagged.
    Lean,             ///< Combustor reported Lean (φ < φ_lean) — thrust
                      ///<  reduced but non-zero.
    Rich,             ///< Combustor reported Rich (φ > φ_rich) — thrust
                      ///<  collapsed by the rich-quench efficiency model.
    Unstart,          ///< Inlet η_d < 0.30 OR envelope Mach below ramjet
                      ///<  ignition threshold.
    Flameout,         ///< Combustor extinguished (τ < τ_min or scramjet
                      ///<  ignition delay overrun).
    OutOfFuel,        ///< Fuel-tank dry — set externally by
                      ///<  `step_ramjet_state` callers when they detect
                      ///<  fuel_remaining_kg ≤ 0.
    OutOfEnvelope,    ///< Envelope returned Outside (Mach / altitude
                      ///<  ceiling) or Flameout (α / β past limit).
};

// ---------------------------------------------------------------------------
// RamjetEngineResult — populated output of `compute_ramjet_thrust`.
//
// `thrust_N`, `specific_impulse_s`, and the mass-flow fields are the
// primary control / sizing outputs.  The `*_verdict` fields are
// diagnostics exposing the per-stage internal classification so callers
// (R9 RCA narrator, mission-wizard previews) can author detailed
// failure stories without re-running the pipeline.
// ---------------------------------------------------------------------------
struct RamjetEngineResult {
    /// Gross thrust F [N] from the nozzle (Sutton & Biblarz Eq. 3-29),
    /// already including the pressure-area term (P_e − P_amb)·A_e.
    /// Forced to 0 in any failure verdict (Unstart / Flameout /
    /// OutOfEnvelope / Idle).
    Scalar thrust_N = 0;

    /// Fuel-specific impulse Isp_fuel = F / (ṁ_fuel · g0) [s].  This is
    /// the conventional ramjet figure of merit (typically 1000-2000 s
    /// for kerosene at design point); the rocket-style total-mass-flow
    /// Isp returned by `compute_nozzle` is intentionally NOT used here
    /// (it would be ≈ 150 s, which is meaningless for an air-breather).
    /// Set to 0 when ṁ_fuel = 0.
    Scalar specific_impulse_s = 0;

    /// Air mass flow ingested by the inlet ṁ_air [kg/s].  Output of
    /// `compute_air_capture` (= ρ_∞·V_∞·A_capture·η_capture).
    Scalar m_dot_air_kg_s = 0;

    /// Fuel mass flow commanded by the throttle ṁ_fuel [kg/s] =
    /// throttle · FAR_stoich · ṁ_air.  May exceed stoichiometric when
    /// `throttle_max > 1`.
    Scalar m_dot_fuel_kg_s = 0;

    /// Inlet total-pressure recovery η_d ∈ [0, 1].  Passed through from
    /// `compute_inlet_diffuser`.  ≈ 0.7-0.85 at design Mach for a
    /// 2-shock cone (better than Pitot's ≈ 0.33 at Mach 3).
    Scalar pressure_recovery = 0;

    /// Combustor-exit total temperature T_t4 [K] — output of
    /// `compute_combustion`, includes the heat-release rise above the
    /// inlet-exit total temperature.  Typical kerosene ramjet at
    /// stoich ≈ 2500 K.
    Scalar T_t4_K = 0;

    /// Nozzle-exit Mach number [-] (supersonic root in choked regime,
    /// subsonic in unchoked).  Passed through from `compute_nozzle`.
    Scalar exit_mach = 0;

    /// Nozzle-exit velocity V_e [m/s] (with expansion-efficiency loss
    /// applied in the choked regime).  Passed through from
    /// `compute_nozzle`.  Typical kerosene ramjet ≈ 1500-1800 m/s at
    /// design point.
    Scalar exit_velocity_m_s = 0;

    /// Top-level engine verdict — see `RamjetEngineVerdict` for the
    /// cascade rules.
    RamjetEngineVerdict verdict = RamjetEngineVerdict::Idle;

    // -- Per-stage diagnostics (always populated when the pipeline runs
    //    past the corresponding stage; default values when short-circuited
    //    earlier in the cascade).
    InletDiffuserVerdict inlet_verdict = InletDiffuserVerdict::Subsonic;
    CombustorVerdict combustor_verdict = CombustorVerdict::Nominal;
    NozzleVerdict nozzle_verdict = NozzleVerdict::Choked;
    EnvelopeVerdict envelope_verdict = EnvelopeVerdict::Nominal;
};

// ---------------------------------------------------------------------------
// RamjetEngineError — invariant violation in the engine spec or per-call
// inputs.  Thrown directly (no `JIHAD_THROW_OR_TRAP` indirection — this
// primitive is design_only, host tests expect standard C++ exceptions).
// ---------------------------------------------------------------------------
class RamjetEngineError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_ramjet_engine_spec — fail-fast invariant check on the static
// configuration.  Delegates to each primitive's own validator
// (`validate_air_capture_spec`, `validate_combustor_spec`,
// `validate_nozzle_geometry`, `validate_envelope`) and then checks the
// engine-level fields:
//
//   * design_mach > 0
//   * design_altitude_m ≥ 0
//   * fuel_mass_total_kg > 0
//   * throttle_min ≥ 0
//   * throttle_max > throttle_min   (must define a non-empty authority band)
//
// Throws `RamjetEngineError` on any violation; the message names the
// offending field for direct user feedback.
// ---------------------------------------------------------------------------
void validate_ramjet_engine_spec(const RamjetEngineSpec& spec);

// ---------------------------------------------------------------------------
// compute_ramjet_thrust — pure function returning a populated
// `RamjetEngineResult`.  Does NOT advance fuel state; the caller is
// responsible for invoking `step_ramjet_state` afterwards with the
// integrator's dt and this result.
//
// Throws `RamjetEngineError` (or one of the per-primitive errors —
// `InletDiffuserError`, `AirCaptureError`, `CombustorError`,
// `NozzleError`, `EnvelopeError`) on bad inputs.
// ---------------------------------------------------------------------------
[[nodiscard]] RamjetEngineResult compute_ramjet_thrust(
    const RamjetEngineSpec& spec, const RamjetEngineInputs& inputs);

// ---------------------------------------------------------------------------
// step_ramjet_state — pure state-advance routine.
//
//   new_fuel       = max(0, state.fuel_remaining_kg − result.m_dot_fuel_kg_s · dt_s)
//   new_burn_time  = state.accumulated_burn_time_s + dt_s
//
// dt_s = 0 is permitted (returns `state` unchanged, modulo any latent
// floating-point niceties — i.e. it really is the identity).  Negative
// dt_s is rejected with `RamjetEngineError` (the runner must not run
// the engine backwards in time).
// ---------------------------------------------------------------------------
RamjetEngineState step_ramjet_state(
    const RamjetEngineSpec& spec, const RamjetEngineState& state,
    const RamjetEngineResult& result, Scalar dt_s);

}  // namespace jihad::dynamics
