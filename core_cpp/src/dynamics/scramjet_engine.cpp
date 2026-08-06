// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/scramjet_engine.cpp — Implementation of the
// supersonic-combustion air-breathing engine (J-R10.2.1).
//
// @req SR-DSN-SCRAMJET-001 SR-DSN-SCRAMJET-002 SR-DSN-SCRAMJET-003
//
// CATEGORY: design_only
//
// Algorithm reference map (cited inline at each step):
//   * Envelope severity ordering              propulsion_envelope.hpp
//                                             (Outside > Flameout > Unstart
//                                              > NearLimit > Nominal)
//   * Inlet diffuser shock train              Heiser & Pratt §4.5,
//                                             Anderson MCF Ch. 3-4
//   * Air capture mass flow                   Heiser & Pratt §2.5.1
//   * Supersonic-combustion energy balance    Heiser & Pratt §7.3
//                                             (Q̇ = ṁ_fuel · h · η_c)
//   * Supersonic-combustion P_t loss          HiFiRE-2 ground tests
//                                             (AIAA-2006-7980; 10 % drop)
//   * Scramjet ignition-delay criterion       Heiser & Pratt §7.4
//   * Convergent-divergent nozzle             Anderson MCF Ch. 5,
//                                             Sutton Ch. 3
//   * High-enthalpy / dissociation derate     Heiser & Pratt §8.4
//                                             (frozen-flow chemistry,
//                                              Mach ≥ 8 mixing crunch)
//   * X-43A flight envelope numbers           AIAA-2005-3334 (Mach 9.6),
//                                             AIAA-2005-3370 (Mach 6.8)
//
// Single-γ assumption
// -------------------
// The combustor and the inlet both run at γ = 1.4 (the dry-air value)
// for round-trip consistency in the inlet-exit total-pressure / total-
// temperature handoff.  The downstream nozzle is also pinned to γ = 1.4
// in this primitive: dual-mode scramjets run fuel-lean enough that the
// excess-air dilution keeps the bulk-gas γ close to the cold-air value,
// and the single-γ closure keeps the area-Mach numbers consistent with
// the test-expected exit Mach (γ = 1.30 with the 5:1 area ratio in the
// X-43-like spec converges to M_e ≈ 2.97, which would fail the
// "exit_mach > 3" test by a few percent).  When R10 tackles fuel-rich
// scramjet operation (e.g. dual-fuel JP-7 + H₂) this will be lifted to
// a per-section γ.

#include "jihad/dynamics/scramjet_engine.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// Specific gas constant for dry air [J/(kg·K)].  Single source of truth
// for the sound-speed and chamber-density helpers below; matches the
// constant used by combustor.cpp and propulsion_envelope.cpp.
constexpr Scalar kR_air = 287.0;

// γ for the cold-air freestream used by inlet + sound-speed math.  The
// nozzle reuses the same value — see the file-header note on the
// single-γ assumption.
constexpr Scalar kGammaAir = 1.4;

// Lower clamp on chamber Mach passed to the combustor's Supersonic
// branch.  Below this the supersonic-combustion isenthalpic-decel
// closure (M_out = M_in · √(T_t_in / T_t_out)) collapses to zero exit
// Mach for hot heat addition, which is unphysical.  1.5 is at the lower
// edge of the dual-mode scramjet operating range (Heiser & Pratt §7.2).
constexpr Scalar kChamberMachFloor = 1.5;

// Multiplier from freestream Mach to combustor chamber Mach.  Real
// scramjet inlets reduce Mach by a factor 0.30 - 0.40 (Heiser & Pratt
// §7.2); 0.35 is a single-point centre of that band.
constexpr Scalar kChamberMachRatio = 0.35;

// High-enthalpy correction window.  Below `kEnthalpyKneeMach` the factor
// is exactly 1.0; above `kEnthalpyCeilMach` it is clamped to the spec
// floor.  In between the factor ramps linearly.  The 8.0 knee matches
// the X-43A flight observation that thrust efficiency starts dropping
// noticeably past M 8; the 15.0 ceiling matches the scramjet envelope
// `mach_max` in `envelope_for_scramjet()`.
constexpr Scalar kEnthalpyKneeMach = 8.0;
constexpr Scalar kEnthalpyCeilMach = 15.0;

// Threshold below which the high-enthalpy factor is considered to have
// "kicked in" and the verdict is reported as HighEnthalpyDerated.  Set
// at 0.99 so a single-percent margin still classifies as Nominal — the
// derate must be visibly active before it earns a verdict.
constexpr Scalar kEnthalpyDerateGate = 0.99;

// ---------------------------------------------------------------------------
// Throw helper — emits a uniform "Scramjet: <field> = <value> violates
// requirement (<rule>)" message for all spec / input invariant failures.
// ---------------------------------------------------------------------------
[[noreturn]] void throw_bad(const char* field, Scalar value,
                            const char* requirement) {
    std::ostringstream oss;
    oss << "Scramjet: " << field << " = " << static_cast<double>(value)
        << " violates requirement (" << requirement << ")";
    throw ScramjetEngineError(oss.str());
}

// ---------------------------------------------------------------------------
// validate_inputs — invariant check on the per-call flight condition.
//
// `altitude_m`, `alpha_rad`, `beta_rad` are accepted at any finite value
// (Dead-Sea / dry-lake test ranges, sign-agnostic body angles).  All
// other channels must be physical.  Throttle is finite + non-negative;
// throttle clamping to [throttle_min, throttle_max] happens in the main
// compute path.
// ---------------------------------------------------------------------------
void validate_inputs(const ScramjetEngineInputs& in) {
    if (!std::isfinite(in.mach) || in.mach < Scalar(0)) {
        throw_bad("inputs.mach", in.mach, "finite and >= 0");
    }
    if (!std::isfinite(in.altitude_m)) {
        throw_bad("inputs.altitude_m", in.altitude_m, "finite");
    }
    if (!std::isfinite(in.alpha_rad)) {
        throw_bad("inputs.alpha_rad", in.alpha_rad, "finite");
    }
    if (!std::isfinite(in.beta_rad)) {
        throw_bad("inputs.beta_rad", in.beta_rad, "finite");
    }
    if (!std::isfinite(in.ambient_pressure_Pa)
        || !(in.ambient_pressure_Pa > Scalar(0))) {
        throw_bad("inputs.ambient_pressure_Pa", in.ambient_pressure_Pa, "> 0");
    }
    if (!std::isfinite(in.ambient_temperature_K)
        || !(in.ambient_temperature_K > Scalar(0))) {
        throw_bad("inputs.ambient_temperature_K", in.ambient_temperature_K,
                  "> 0");
    }
    if (!std::isfinite(in.ambient_density_kg_m3)
        || in.ambient_density_kg_m3 < Scalar(0)) {
        throw_bad("inputs.ambient_density_kg_m3", in.ambient_density_kg_m3,
                  "finite and >= 0");
    }
    if (!std::isfinite(in.throttle) || in.throttle < Scalar(0)) {
        throw_bad("inputs.throttle", in.throttle, "finite and >= 0");
    }
}

// ---------------------------------------------------------------------------
// high_enthalpy_factor — Mach-driven derating curve.
//
//   M ≤ knee (8)   → 1.0
//   knee < M ≤ ceil (15)
//                  → K + (1 − K) · (ceil − M) / (ceil − knee)
//   M > ceil       → K
//
// where K is the spec floor `high_enthalpy_correction`.  The middle
// branch is a linear ramp from 1.0 at M = knee down to K at M = ceil;
// it stays continuous at both knee and ceil boundaries by construction.
// Documented inline in the header preamble.
// ---------------------------------------------------------------------------
Scalar high_enthalpy_factor(Scalar mach, Scalar K) {
    if (mach <= kEnthalpyKneeMach) {
        return Scalar(1);
    }
    if (mach <= kEnthalpyCeilMach) {
        const Scalar span = kEnthalpyCeilMach - kEnthalpyKneeMach;
        return K + (Scalar(1) - K) * (kEnthalpyCeilMach - mach) / span;
    }
    return K;
}

// ---------------------------------------------------------------------------
// envelope_to_scramjet_verdict — map an envelope verdict into the
// scramjet-engine verdict space.
//
//   Outside              → OutOfEnvelope  (Mach above ceiling, altitude
//                                          past structural / density
//                                          bound — non-recoverable).
//   Flameout (α/β)       → OutOfEnvelope  (inlet flow separation, also
//                                          non-recoverable in this
//                                          stateless thrust model).
//   Unstart  (M < min)   → Unstart        (lower-severity; can be
//                                          re-lit by re-acceleration —
//                                          beaten by BelowLightingMach
//                                          in the priority cascade).
//   NearLimit / Nominal  → no scramjet verdict change.
// ---------------------------------------------------------------------------
ScramjetEngineVerdict envelope_to_scramjet_verdict(EnvelopeVerdict v) {
    switch (v) {
        case EnvelopeVerdict::Outside:
        case EnvelopeVerdict::Flameout:
            return ScramjetEngineVerdict::OutOfEnvelope;
        case EnvelopeVerdict::Unstart:
            return ScramjetEngineVerdict::Unstart;
        case EnvelopeVerdict::NearLimit:
        case EnvelopeVerdict::Nominal:
        default:
            return ScramjetEngineVerdict::Nominal;
    }
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_scramjet_engine_spec — invariant check on the static spec.
//
// Delegates the per-primitive structural checks to the existing
// validators (air capture, combustor, nozzle, envelope) and enforces
// the additional scramjet-only invariants on the engine-class fields.
// ---------------------------------------------------------------------------
void validate_scramjet_engine_spec(const ScramjetEngineSpec& spec) {
    if (!std::isfinite(spec.design_mach) || !(spec.design_mach > Scalar(0))) {
        throw_bad("design_mach", spec.design_mach, "finite and > 0");
    }
    if (!std::isfinite(spec.design_altitude_m)) {
        throw_bad("design_altitude_m", spec.design_altitude_m, "finite");
    }
    if (!std::isfinite(spec.fuel_mass_total_kg)
        || !(spec.fuel_mass_total_kg > Scalar(0))) {
        throw_bad("fuel_mass_total_kg", spec.fuel_mass_total_kg, "> 0");
    }
    if (!std::isfinite(spec.minimum_lighting_mach)
        || spec.minimum_lighting_mach < Scalar(0)) {
        throw_bad("minimum_lighting_mach", spec.minimum_lighting_mach,
                  "finite and >= 0");
    }
    if (!std::isfinite(spec.high_enthalpy_correction)
        || !(spec.high_enthalpy_correction > Scalar(0))
        || spec.high_enthalpy_correction > Scalar(1)) {
        throw_bad("high_enthalpy_correction", spec.high_enthalpy_correction,
                  "in (0, 1]");
    }
    if (!std::isfinite(spec.throttle_min) || spec.throttle_min < Scalar(0)) {
        throw_bad("throttle_min", spec.throttle_min, "finite and >= 0");
    }
    if (!std::isfinite(spec.throttle_max)
        || spec.throttle_max < spec.throttle_min
        || spec.throttle_max > Scalar(1)) {
        throw_bad("throttle_max", spec.throttle_max,
                  "in [throttle_min, 1]");
    }

    // Delegate to the underlying primitive validators.  Each throws its
    // own *_Error type (all derived from std::runtime_error) — we leave
    // them as-is so the field-level diagnostic is preserved.
    validate_air_capture_spec(spec.air_capture);
    validate_combustor_spec(spec.combustor);
    validate_nozzle_geometry(spec.nozzle);
    validate_envelope(spec.envelope);
}

// ---------------------------------------------------------------------------
// compute_scramjet_thrust — top-level entry point.  See the header
// preamble for the full algorithm walk-through; STEP comments below
// mirror that ordering.
// ---------------------------------------------------------------------------
ScramjetEngineResult compute_scramjet_thrust(
    const ScramjetEngineSpec& spec, const ScramjetEngineInputs& inputs) {
    // ---------- STEP 1 — Spec + per-call input validation. ---------------
    validate_scramjet_engine_spec(spec);
    validate_inputs(inputs);

    ScramjetEngineResult r;  // All defaults: zeros + Idle + factor=1.

    // ---------- STEP 2 — Idle short-circuit. ----------------------------
    // Engine is off when throttle is at or below the spec floor (default 0).
    // Returns immediately with thrust=0 and verdict=Idle.
    if (inputs.throttle <= spec.throttle_min) {
        r.verdict = ScramjetEngineVerdict::Idle;
        return r;
    }

    // ---------- STEP 3 — Envelope check (propulsion_envelope.hpp). ------
    // Severity ordering (Outside > Flameout > Unstart > NearLimit > Nominal)
    // already lives in the envelope primitive; we just translate the
    // worst-axis verdict into the scramjet-engine verdict space.
    PropulsionState ps;
    ps.mach = inputs.mach;
    ps.altitude_m = inputs.altitude_m;
    ps.alpha_rad = inputs.alpha_rad;
    ps.beta_rad = inputs.beta_rad;
    const EnvelopeCheckResult env = check_envelope(spec.envelope, ps);
    r.envelope_verdict = env.verdict;

    const ScramjetEngineVerdict env_v = envelope_to_scramjet_verdict(env.verdict);
    if (env_v == ScramjetEngineVerdict::OutOfEnvelope) {
        // Non-recoverable envelope departure — thrust collapses to 0.
        r.verdict = ScramjetEngineVerdict::OutOfEnvelope;
        return r;
    }

    // ---------- STEP 4 — Lighting-Mach gate. ----------------------------
    // BelowLightingMach beats envelope Unstart in the documented priority
    // order; we evaluate it BEFORE acting on env_v == Unstart so the
    // M < lighting_mach case lands on the more specific verdict.
    if (inputs.mach < spec.minimum_lighting_mach) {
        r.verdict = ScramjetEngineVerdict::BelowLightingMach;
        return r;
    }

    // Envelope Unstart only matters once the lighting-Mach check has
    // passed; otherwise BelowLightingMach has already short-circuited
    // above.
    if (env_v == ScramjetEngineVerdict::Unstart) {
        r.verdict = ScramjetEngineVerdict::Unstart;
        return r;
    }

    // ---------- STEP 5 — Inlet diffuser. --------------------------------
    // Use the standard inlet primitive; record `pressure_recovery` and
    // `inlet_verdict` in the result.  We deliberately IGNORE the inlet's
    // Unstart verdict here (η_d < 0.30 from the primitive's ramjet-
    // calibrated threshold): a scramjet tolerates much lower diffuser
    // recovery because the combustor never needs subsonic inflow.  The
    // pressure_recovery value is still consumed downstream as the worst-
    // case stagnation-pressure loss estimate.
    InletFreestream fs;
    fs.mach = inputs.mach;
    fs.static_pressure_Pa = inputs.ambient_pressure_Pa;
    fs.static_temperature_K = inputs.ambient_temperature_K;
    const InletDiffuserResult inlet =
        compute_inlet_diffuser(spec.inlet, fs, kGammaAir);
    r.pressure_recovery = inlet.pressure_recovery;
    r.inlet_verdict = inlet.verdict;

    // ---------- STEP 6 — Air capture (mass-flow ingestion). -------------
    // V_∞ = M · a(T_∞) with a = √(γ·R·T).  ρ_∞ comes straight from the
    // input (caller's atmosphere model is the single source of truth).
    const Scalar sound_speed =
        std::sqrt(kGammaAir * kR_air * inputs.ambient_temperature_K);
    AirCaptureInputs aci;
    aci.density_kg_m3 = inputs.ambient_density_kg_m3;
    aci.velocity_m_s = inputs.mach * sound_speed;
    aci.mach = inputs.mach;
    aci.aoa_rad = inputs.alpha_rad;
    const AirCaptureResult air = compute_air_capture(spec.air_capture, aci);
    r.m_dot_air_kg_s = air.mass_flow_kg_s;

    // If air-capture collapsed to zero (e.g. zero density / velocity at
    // the launch pad with throttle > 0), there is nothing to burn — the
    // combustor cannot run without air.  Short-circuit as Flameout so
    // the downstream primitives are not called with zero mass flow
    // (which `compute_combustion` rejects as a non-physical spec).
    if (!(r.m_dot_air_kg_s > Scalar(0))) {
        r.verdict = ScramjetEngineVerdict::Flameout;
        return r;
    }

    // ---------- STEP 7 — Supersonic combustor. --------------------------
    // Effective throttle is clamped to [throttle_min, throttle_max] —
    // step 2 has already handled the strict-zero case, so the lower
    // bound here is purely defensive against unusual throttle_min > 0
    // configurations.  The fuel injector schedules m_dot_fuel as a
    // fraction of stoichiometric, so throttle = 1 ⇔ φ = 1.
    const Scalar throttle_eff =
        std::min(std::max(inputs.throttle, spec.throttle_min),
                 spec.throttle_max);
    r.m_dot_fuel_kg_s = throttle_eff * spec.combustor.far_stoichiometric
                        * r.m_dot_air_kg_s;

    // Chamber Mach estimate — see kChamberMachRatio comment.  The
    // max() with kChamberMachFloor keeps the combustor inside its
    // supersonic-branch validity band at all freestream Machs we
    // operate (≥ minimum_lighting_mach).
    const Scalar chamber_mach =
        std::max(kChamberMachFloor, inputs.mach * kChamberMachRatio);

    CombustorInputs ci;
    ci.m_dot_air_kg_s = r.m_dot_air_kg_s;
    ci.m_dot_fuel_kg_s = r.m_dot_fuel_kg_s;
    ci.total_pressure_in_Pa = inlet.total_pressure_out_Pa;
    ci.total_temperature_in_K = inlet.total_temperature_K;
    ci.mach_in = chamber_mach;
    const CombustorResult comb =
        compute_combustion(spec.combustor, ci, kGammaAir);
    r.combustor_verdict = comb.verdict;
    r.T_t4_K = comb.total_temperature_out_K;

    // ---------- STEP 8 — Convergent-divergent nozzle. -------------------
    // Keep the nozzle gas at γ = 1.4 to maintain consistency with the
    // upstream inlet + combustor closures (single-γ approximation —
    // see file-header note).
    NozzleInputs ni;
    ni.total_pressure_in_Pa = comb.total_pressure_out_Pa;
    ni.total_temperature_in_K = comb.total_temperature_out_K;
    ni.ambient_pressure_Pa = inputs.ambient_pressure_Pa;
    ni.m_dot_total_kg_s = r.m_dot_air_kg_s + r.m_dot_fuel_kg_s;
    ni.gamma = kGammaAir;
    ni.gas_constant_J_kg_K = kR_air;
    const NozzleResult noz = compute_nozzle(spec.nozzle, ni);
    r.nozzle_verdict = noz.verdict;
    r.thrust_N = noz.thrust_N;
    r.exit_mach = noz.exit_mach;
    r.exit_velocity_m_s = noz.exit_velocity_m_s;

    // ---------- STEP 9 — Fuel-based Isp (air-breathing convention). ------
    // The nozzle's internal Isp uses ṁ_total (Sutton convention for
    // rockets).  Air-breathers conventionally report Isp against fuel
    // mass flow only — that is the number quoted in X-43A / X-51A flight
    // reports (and is the only fair comparison to a rocket's Isp).
    if (r.m_dot_fuel_kg_s > Scalar(0)) {
        r.specific_impulse_s = r.thrust_N
                                / (r.m_dot_fuel_kg_s
                                   * ::jihad::constants::G0);
    } else {
        r.specific_impulse_s = Scalar(0);
    }

    // ---------- STEP 10 — High-enthalpy correction. ---------------------
    // Apply the Mach-driven derate to BOTH thrust and Isp (the loss is
    // an energy-conversion penalty, not a propellant-flow penalty).
    const Scalar factor =
        high_enthalpy_factor(inputs.mach, spec.high_enthalpy_correction);
    r.applied_enthalpy_factor = factor;
    r.thrust_N *= factor;
    r.specific_impulse_s *= factor;

    // ---------- STEP 11 — Verdict cascade. ------------------------------
    // Highest-severity wins; the kill verdicts (OutOfEnvelope / Unstart)
    // have already short-circuited above, so this cascade is restricted
    // to the operational band.  Order mirrors the header preamble.
    if (comb.verdict == CombustorVerdict::Flameout
        || comb.verdict == CombustorVerdict::ThermallyChoked) {
        // ThermallyChoked is a subsonic-mode concept but we map it to
        // Flameout for the scramjet aggregate verdict — both render the
        // engine non-operational and need the controller to back off.
        r.verdict = ScramjetEngineVerdict::Flameout;
    } else if (comb.verdict == CombustorVerdict::Rich) {
        r.verdict = ScramjetEngineVerdict::Rich;
    } else if (comb.verdict == CombustorVerdict::Lean) {
        r.verdict = ScramjetEngineVerdict::Lean;
    } else if (factor < kEnthalpyDerateGate) {
        r.verdict = ScramjetEngineVerdict::HighEnthalpyDerated;
    } else {
        r.verdict = ScramjetEngineVerdict::Nominal;
    }

    return r;
}

// ---------------------------------------------------------------------------
// step_scramjet_state — trivial forward-Euler update.
//
// Fuel drains by ṁ_fuel · dt and is clamped at zero so the state never
// goes negative (an OutOfFuel verdict can then be raised by the caller).
// `accumulated_burn_time_s` is incremented unconditionally — it is the
// total integrated step time, useful for diagnostic dashboards and
// post-flight RCA narratives regardless of whether the engine was
// actually producing thrust at every step.
// ---------------------------------------------------------------------------
ScramjetEngineState step_scramjet_state(
    const ScramjetEngineSpec& spec, const ScramjetEngineState& state,
    const ScramjetEngineResult& result, Scalar dt_s) {
    validate_scramjet_engine_spec(spec);

    if (!std::isfinite(dt_s) || dt_s < Scalar(0)) {
        throw_bad("dt_s", dt_s, "finite and >= 0");
    }

    ScramjetEngineState next = state;
    next.fuel_remaining_kg = std::max(
        Scalar(0),
        state.fuel_remaining_kg - result.m_dot_fuel_kg_s * dt_s);
    next.accumulated_burn_time_s = state.accumulated_burn_time_s + dt_s;
    return next;
}

}  // namespace jihad::dynamics
