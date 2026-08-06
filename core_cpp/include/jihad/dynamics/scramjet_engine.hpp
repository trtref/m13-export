/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// CATEGORY: design_only

//
// jihad/dynamics/scramjet_engine.hpp — Supersonic-combustion air-breathing
// engine model (scramjet) for the JIHAD Advanced Propulsion Physics track.
//
// J-R10.2.1 (DAL D, design_only).  Second air-breathing engine class in
// the R10 family — sits next to `ramjet_engine` (R10.1.1, parallel
// session) and consumes the same five R10.0 primitives (inlet diffuser,
// air capture, combustor, variable nozzle, propulsion envelope).  Where
// the ramjet decelerates the captured stream to subsonic conditions and
// burns in Rayleigh-flow mode, the scramjet keeps the combustor inflow
// supersonic (M_chamber ~ 1.5–4) and burns under the Brayton-like
// supersonic-combustion closure (Heiser & Pratt Ch. 7).  This widens the
// useful Mach range from ~ 5 (ignition floor) to ~ 15 (material /
// dissociation ceiling) — the regime that took the NASA X-43A Hyper-X to
// Mach 6.8 (AIAA-2005-3370) and Mach 9.6 (AIAA-2005-3334), the fastest
// jet-powered flight ever achieved.
//
// What this primitive does
// ------------------------
// `compute_scramjet_thrust` walks the full air-breathing flow path —
// envelope check, inlet diffuser, air capture, supersonic combustor,
// convergent-divergent nozzle — and folds in a Mach-dependent
// high-enthalpy efficiency derate that captures the loss of
// stoichiometric combustion margin above M ~ 8 (frozen-flow chemistry,
// fuel-injection-mixing time crunch).  It returns a populated
// `ScramjetEngineResult` with thrust, fuel-based specific impulse, the
// per-component verdicts, and an aggregate engine verdict assigned
// under the documented severity ordering.
//
// `step_scramjet_state` integrates fuel burn and accumulated run time
// using a forward-Euler update; it is intentionally tiny because the
// thermo-fluid model lives in `compute_scramjet_thrust`.  Together they
// form the same compute/step pair as the parallel ramjet primitive,
// which keeps the design-time engine sizing workflow consistent across
// the two air-breather families.
//
// Verdict severity ordering (highest first)
// -----------------------------------------
//
//     OutOfEnvelope  >  OutOfFuel  >  BelowLightingMach  >  Unstart  >
//     Flameout       >  Rich       >  Lean              >
//     HighEnthalpyDerated  >  Nominal  >  Idle
//
// OutOfFuel is *available* in the verdict enum but is not assigned by
// `compute_scramjet_thrust` (which is stateless — it does not see the
// remaining fuel mass).  Higher-level callers that observe
// `state.fuel_remaining_kg == 0` after `step_scramjet_state` set the
// verdict themselves.  The other verdicts are all reachable from this
// primitive alone.
//
// Engineering approximations (documented inline in the .cpp)
// ----------------------------------------------------------
//   * The inlet diffuser primitive applies a terminal normal shock at
//     its exit (designed for ramjet flow paths).  The scramjet still
//     consumes the resulting `pressure_recovery` value as a worst-case
//     estimate, but it deliberately ignores the inlet's `Unstart` verdict
//     (η_d < 0.30): supersonic combustion tolerates much lower diffuser
//     recovery than subsonic combustion, so a "ramjet-Unstart" diffuser
//     is still a healthy scramjet diffuser.
//
//   * Combustor chamber Mach is estimated as
//     `max(1.5, 0.35 · M_freestream)` so the combustor always runs in
//     its `Supersonic` branch.  Real scramjet inlets reduce freestream
//     Mach by a factor ≈ 0.3–0.4 (Heiser & Pratt §7.2); 0.35 is a
//     reasonable single-point centre of that band.
//
//   * Specific impulse is reported using the fuel mass flow only (the
//     air-breathing convention `Isp = F / (ṁ_fuel · g0)`) rather than
//     the nozzle's internal Isp (which divides by ṁ_total).  Hydrogen
//     scramjet flight Isp typically sits in 1500–3500 s, far above any
//     rocket — using fuel-only Isp keeps the figure comparable with
//     the published X-43A / X-51A numbers.
//
//   * High-enthalpy correction is a single-axis Mach-driven scalar that
//     ramps from 1.0 (≤ M 8) down to `high_enthalpy_correction` (≥ M 15).
//     Real losses above M 8 stem from dissociation, vibrational
//     non-equilibrium, finite-rate kinetics, and reduced fuel-injection
//     mixing window — all collapsed into a single multiplier for
//     preliminary sizing.
//
// Categorisation
// --------------
// `design_only` (Rule #6).  This file is part of the R10 design-time
// air-breathing engine sizing toolchain; it is NOT linked into any
// flight binary on current rocket-boost-glide targets.  When dedicated
// scramjet hardware lands, the equivalent flight-side engine class will
// be re-implemented with fixed-point math and HW-validated propulsion
// maps.
//
// Consumer surface (Rule #10)
// ---------------------------
// Expected consumers in the design-time toolchain:
//   * Mission wizard Stage 4 (propulsion sizing) — selectable engine
//     class for hypersonic boost-glide trajectories.
//   * R9 diagnostic engine — replays scramjet operating points to
//     classify failure modes (unstart, flameout, envelope departure,
//     high-enthalpy derate) from flight telemetry.
//
// References
// ----------
//   * Heiser, W. H. & Pratt, D. T., "Hypersonic Airbreathing Propulsion,"
//     AIAA Education Series, 1994.  Chapters 7 (supersonic combustion
//     burner), 8 (scramjet performance and integration).
//   * McClinton, C. R. et al., "X-43A Hyper-X Mach 9.6 Flight Test
//     Results," AIAA-2005-3334, 2005 — propulsion performance at the
//     fastest scramjet flight in history.
//   * Marshall, L. A. et al., "Overview of the X-43A and X-43A First
//     Successful Flight," AIAA-2005-3370, 2005 — Mach 6.8 flight test
//     and reference operating envelope.
//   * Mutzman, R. and Murphy, S., "X-51 Development: A Chief Engineer's
//     Perspective," 17th AIAA International Space Planes and Hypersonic
//     Systems and Technologies Conference, 2011 — Waverider scramjet
//     development notes.
//   * Storch, A. M. et al., "Combustor Operability and Performance
//     Verification for HIFiRE Flight 2," AIAA-2011-2249 (and the
//     ground-test counterpart AIAA-2006-7980) — supersonic combustion
//     pressure-loss and ignition-delay reference data.
//
// @req SR-DSN-SCRAMJET-001
// @req SR-DSN-SCRAMJET-002
// @req SR-DSN-SCRAMJET-003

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
// ScramjetEngineSpec — static engine description, populated once per
// session from a mission YAML (typically derived from an X-43-class
// hydrogen scramjet reference).
//
// `envelope` defaults to `envelope_for_scramjet()` (Mach 5–15, altitude
// 20–80 km, α 8°, β 3°) — X-43A / X-51A flight box.
// ---------------------------------------------------------------------------
struct ScramjetEngineSpec {
    InletGeometry inlet;            ///< Typically TwoShockCone or TwoDimensionalRamp.
    AirCaptureSpec air_capture;
    CombustorSpec combustor;        ///< `mode` should be Supersonic for a true scramjet.
    NozzleGeometry nozzle;
    PropulsionEnvelope envelope;    ///< Default: `envelope_for_scramjet()`.

    /// Design-point freestream Mach [-].  Informational; centre of the
    /// efficient band.  X-43A cruise design ≈ M 7.
    Scalar design_mach = 7.0;

    /// Design-point geometric altitude [m].  Typical scramjet sweet
    /// spot 25–35 km.
    Scalar design_altitude_m = 30000;

    /// Total fuel mass available on board [kg].  Drained by
    /// `step_scramjet_state`.  Must be > 0.
    Scalar fuel_mass_total_kg = 100;

    /// Minimum freestream Mach at which the fuel will ignite reliably
    /// [-].  Below this, the combustor's supersonic-flow ignition delay
    /// exceeds the residence time and combustion blows out
    /// (Heiser & Pratt §7.4).  Must be ≥ 0.
    Scalar minimum_lighting_mach = 4.5;

    /// Multiplicative efficiency penalty applied at Mach > 8 (frozen-flow
    /// chemistry, dissociation, mixing-time crunch).  Falls from 1.0 at
    /// M ≤ 8 down to this floor at M ≥ 15; linear ramp in between.
    /// Must lie in (0, 1].  Default 0.85 ≈ X-43A nominal at M 10.
    Scalar high_enthalpy_correction = 0.85;

    /// Throttle envelope (commanded fuel fraction relative to
    /// stoichiometric).  Must satisfy 0 ≤ throttle_min ≤ throttle_max ≤ 1.
    Scalar throttle_min = 0.0;
    Scalar throttle_max = 1.0;
};

// ---------------------------------------------------------------------------
// ScramjetEngineState — live engine state (fuel + accumulated burn
// time).  Forward-integrated by `step_scramjet_state`.
// ---------------------------------------------------------------------------
struct ScramjetEngineState {
    /// Remaining on-board fuel [kg].  Initial value should be set to
    /// `spec.fuel_mass_total_kg` at startup; `step_scramjet_state`
    /// clamps to ≥ 0 so it can never go negative.
    Scalar fuel_remaining_kg = 100;

    /// Total integrated step time [s].  Monotonically increasing.
    Scalar accumulated_burn_time_s = 0;
};

// ---------------------------------------------------------------------------
// ScramjetEngineInputs — per-call flight condition + commanded throttle.
//
// Typically populated from the 6-DoF state vector + AtmosphereModel:
//   * `mach`                    = ‖V_inertial − V_wind‖ / a(altitude)
//   * `altitude_m`              = geometric altitude
//   * `alpha_rad` / `beta_rad`  = body angles from velocity vector
//   * `ambient_*`               = AtmosphereModel sample
//   * `throttle`                = engine controller command
// ---------------------------------------------------------------------------
struct ScramjetEngineInputs {
    Scalar mach = 0;
    Scalar altitude_m = 0;
    Scalar alpha_rad = 0;
    Scalar beta_rad = 0;
    Scalar ambient_pressure_Pa = 101325;
    Scalar ambient_temperature_K = 288.15;
    Scalar ambient_density_kg_m3 = 1.225;
    Scalar throttle = 0.5;
};

// ---------------------------------------------------------------------------
// ScramjetEngineVerdict — aggregate operating-state classification.
// See the header preamble for the severity ordering used by the
// `compute_scramjet_thrust` cascade.
// ---------------------------------------------------------------------------
// CLOSED-ENUM (Rule #24): adding ScramjetEngineVerdict requires:
//   - scramjet_engine.cpp::compute_scramjet_thrust cascade branch
//   - severity ordering documented in header preamble (cascade depends on it)
//   - test_scramjet_engine.cpp + telemetry consumers
//   - DAL B reviewer pass (drives propulsion-health reporting)
// Rationale: 10 verdicts cover the scramjet operational lattice
// (idle/nominal + 8 failure modes spanning lighting, combustion,
// envelope, fuel, enthalpy). A new value = new failure mode with its
// own severity rank in the cascade.
enum class ScramjetEngineVerdict {
    Idle,                ///< Throttle command at or below `throttle_min` (engine off).
    Nominal,             ///< Healthy supersonic combustion at or near design point.
    BelowLightingMach,   ///< M < `minimum_lighting_mach` — ignition impossible.
    Flameout,            ///< Combustor residence/ignition timing failure.
    Lean,                ///< Equivalence ratio φ < `lean_blowout_ratio` (combustor).
    Rich,                ///< Equivalence ratio φ > `rich_blowout_ratio` (combustor).
    Unstart,             ///< Mach below envelope `mach_min` — supersonic capture lost.
    OutOfFuel,           ///< `state.fuel_remaining_kg == 0` (assigned externally).
    OutOfEnvelope,       ///< Envelope `Outside` or alpha/beta `Flameout`.
    HighEnthalpyDerated, ///< M > 8 and applied_enthalpy_factor < 0.99.
};

// ---------------------------------------------------------------------------
// ScramjetEngineResult — output of `compute_scramjet_thrust`.
//
// Carries the headline performance numbers (thrust, Isp, mass flows,
// exit state), the inlet pressure recovery, the combustor exit
// stagnation temperature, the applied high-enthalpy factor, and the
// per-component verdicts for telemetry / UI annotation.
// ---------------------------------------------------------------------------
struct ScramjetEngineResult {
    /// Net axial thrust [N] after high-enthalpy correction.
    Scalar thrust_N = 0;

    /// Specific impulse Isp [s] computed against the fuel mass flow
    /// (air-breathing convention) and corrected by the high-enthalpy
    /// factor.
    Scalar specific_impulse_s = 0;

    /// Captured air mass flow ṁ_air [kg/s] from `compute_air_capture`.
    Scalar m_dot_air_kg_s = 0;

    /// Commanded fuel mass flow ṁ_fuel [kg/s] (throttle × FAR_stoich · ṁ_air).
    Scalar m_dot_fuel_kg_s = 0;

    /// Inlet diffuser total-pressure recovery η_d = P_t2 / P_t∞ ∈ [0, 1].
    Scalar pressure_recovery = 0;

    /// Combustor exit total temperature T_t4 [K] (= T_t freestream + ΔT_t).
    Scalar T_t4_K = 0;

    /// Nozzle exit-plane Mach [-].
    Scalar exit_mach = 0;

    /// Nozzle exit-plane velocity V_e [m/s] (pre high-enthalpy scaling).
    Scalar exit_velocity_m_s = 0;

    /// High-enthalpy correction factor actually applied to thrust + Isp
    /// [-].  Equals 1.0 at M ≤ 8, drops to `spec.high_enthalpy_correction`
    /// at M ≥ 15 with a linear ramp in between.
    Scalar applied_enthalpy_factor = 1.0;

    /// Aggregate verdict under the severity ordering documented in the
    /// header preamble.
    ScramjetEngineVerdict verdict = ScramjetEngineVerdict::Idle;

    /// Per-component verdicts for diagnostic narration.
    InletDiffuserVerdict inlet_verdict = InletDiffuserVerdict::Subsonic;
    CombustorVerdict combustor_verdict = CombustorVerdict::Nominal;
    NozzleVerdict nozzle_verdict = NozzleVerdict::Choked;
    EnvelopeVerdict envelope_verdict = EnvelopeVerdict::Nominal;
};

// ---------------------------------------------------------------------------
// ScramjetEngineError — invariant violation in spec, inputs, or
// step-state arguments.  Plain `std::runtime_error` subclass — this
// primitive is `design_only`, so the host-side test harness expects
// standard C++ exceptions (no `JIHAD_THROW_OR_TRAP` indirection).
// ---------------------------------------------------------------------------
class ScramjetEngineError : public std::runtime_error {
   public:
    using std::runtime_error::runtime_error;
};

// ---------------------------------------------------------------------------
// validate_scramjet_engine_spec — invariant check on the static spec.
//
// Throws `ScramjetEngineError` on any of:
//   * design_mach <= 0  or not finite
//   * design_altitude_m not finite
//   * fuel_mass_total_kg <= 0
//   * minimum_lighting_mach < 0  or not finite
//   * high_enthalpy_correction not in (0, 1]
//   * throttle_min < 0
//   * throttle_max < throttle_min  or > 1
//
// Also delegates to:
//   * `validate_air_capture_spec(spec.air_capture)`
//   * `validate_combustor_spec(spec.combustor)`
//   * `validate_nozzle_geometry(spec.nozzle)`
//   * `validate_envelope(spec.envelope)`
//
// The inlet geometry is validated lazily by `compute_inlet_diffuser`
// (no standalone validator is exposed in the inlet primitive's API).
// ---------------------------------------------------------------------------
void validate_scramjet_engine_spec(const ScramjetEngineSpec& spec);

// ---------------------------------------------------------------------------
// compute_scramjet_thrust — main entry point.  Stateless w.r.t. the
// engine state struct: thrust depends only on `spec` and the current
// flight condition `inputs`.  Algorithm overview (cited inline in the
// .cpp at each step):
//
//   1. Validate spec + inputs (throws on negative Mach / pressure /
//      temperature, non-finite throttle, etc.).
//   2. Idle short-circuit: throttle ≤ 0 → verdict=Idle, thrust=0.
//   3. Envelope check via `check_envelope`.  Map:
//        Outside or alpha/beta Flameout → ScramjetEngineVerdict::OutOfEnvelope
//        Unstart (Mach below mach_min)  → ScramjetEngineVerdict::Unstart
//      Severe envelope verdicts short-circuit with thrust=0.
//   4. Lighting-Mach gate: M < minimum_lighting_mach → BelowLightingMach,
//      thrust=0.  Wins over envelope Unstart per the priority order.
//   5. Inlet diffuser via `compute_inlet_diffuser`.  Record
//      pressure_recovery and inlet_verdict.  (Inlet "Unstart" verdict
//      is NOT propagated — see header note on scramjet η_d tolerance.)
//   6. Air capture via `compute_air_capture`.  Record m_dot_air.
//   7. Supersonic combustor via `compute_combustion` with
//      `mode = Supersonic` and chamber Mach = max(1.5, 0.35 · M).
//      Map combustor verdict (Flameout / Rich / Lean / Nominal) to the
//      corresponding scramjet verdict.
//   8. Convergent-divergent nozzle via `compute_nozzle`.  Record
//      thrust, exit Mach, exit velocity.
//   9. High-enthalpy correction (single-axis Mach-driven scalar):
//        M ≤ 8                   → factor = 1.0
//        8 < M ≤ 15              → factor = K + (1 − K) · (15 − M) / 7
//        M > 15                  → factor = K
//      where K = `high_enthalpy_correction`.  Multiply both thrust and
//      Isp by this factor; set HighEnthalpyDerated verdict when
//      factor < 0.99 and no higher-severity verdict has been raised.
//  10. Specific impulse computed against fuel mass flow only
//      (air-breathing convention) and corrected by the same factor.
//
// Throws `ScramjetEngineError` only on validation failures; runtime
// computation paths (inlet, air capture, combustor, nozzle) propagate
// their own exception types (`InletDiffuserError`, `AirCaptureError`,
// `CombustorError`, `NozzleError`, `EnvelopeError`) unmodified — they
// all derive from `std::runtime_error`, so a single catch in the
// caller handles every flavour.
// ---------------------------------------------------------------------------
[[nodiscard]] ScramjetEngineResult compute_scramjet_thrust(
    const ScramjetEngineSpec& spec, const ScramjetEngineInputs& inputs);

// ---------------------------------------------------------------------------
// step_scramjet_state — forward-Euler state update.
//
//   new_state.fuel_remaining_kg     = max(0, state.fuel_remaining_kg
//                                           − result.m_dot_fuel_kg_s · dt)
//   new_state.accumulated_burn_time_s = state.accumulated_burn_time_s + dt
//
// Throws `ScramjetEngineError` on a negative `dt_s` or an invalid
// `spec`.  The state update is intentionally trivial so the thermo-fluid
// model remains the sole concern of `compute_scramjet_thrust`.
// ---------------------------------------------------------------------------
ScramjetEngineState step_scramjet_state(
    const ScramjetEngineSpec& spec, const ScramjetEngineState& state,
    const ScramjetEngineResult& result, Scalar dt_s);

}  // namespace jihad::dynamics
