// SPDX-License-Identifier: Apache-2.0
//
// jihad/dynamics/ramjet_engine.cpp — Implementation of the subsonic-
// combustion ramjet engine primitive (J-R10.1.1).
//
// @req SR-DSN-RAMJET-001 SR-DSN-RAMJET-002 SR-DSN-RAMJET-003
//
// CATEGORY: design_only
//
// Pipeline summary (cited inline at each step)
// --------------------------------------------
//   * Envelope gate (Mach / altitude / α / β)        Heiser & Pratt §11.3
//   * Inlet pressure recovery η_d, P_t2, T_t, M_in   Anderson MCF Ch. 5
//                                                    (via compute_inlet_diffuser)
//   * Air-capture mass flow ṁ_air                    Heiser & Pratt §2.5
//                                                    (via compute_air_capture)
//   * Throttle → fuel flow ṁ_fuel = ϑ · FAR · ṁ_air  ramjet control convention
//   * Combustion T_t4, P_t4, M_4 (Rayleigh subsonic) Anderson Eqs. 3.83/3.85
//                                                    (via compute_combustion)
//   * Nozzle thrust F, exit V_e (Sutton Eq. 3-29)    via compute_nozzle
//   * Fuel-specific Isp = F / (ṁ_fuel · g0)          ramjet convention
//                                                    (Meteor public papers)
//
// Reference rocket (engineering only — no classified data)
// --------------------------------------------------------
// The MBDA Meteor BVRAAM is the public reference for the geometry
// scale used in tests (capture area ≈ 150 cm², throat area ≈ 120 cm²)
// and for the Isp / thrust class targets (~ 1500 s fuel-specific Isp
// at design Mach 3, multi-kN thrust class).  No proprietary numbers
// are encoded in code.

#include "jihad/dynamics/ramjet_engine.hpp"

#include <algorithm>
#include <cmath>
#include <sstream>

namespace jihad::dynamics {

namespace {

// ---------------------------------------------------------------------------
// Fundamental constants — kept anonymous so they cannot leak into the
// public ABI.  All values are SI; the cold-air γ = 1.4 and R = 287 J/(kg·K)
// drive the freestream speed-of-sound calculation, while the hot-gas
// values γ = 1.30 and R = 287 (combustion products ≈ air) drive the
// nozzle.  These match the recommendations in the variable_nozzle and
// combustor primitives (see their .hpp comments).
// ---------------------------------------------------------------------------
constexpr Scalar kGammaAir = 1.4;
constexpr Scalar kRAir = 287.0;
constexpr Scalar kGammaHotGas = 1.30;
constexpr Scalar kRHotGas = 287.0;
constexpr Scalar kG0 = 9.80665;

// Throttle below this magnitude is treated as Idle; below the precision
// of any realistic controller and well above floating-point noise.
constexpr Scalar kIdleThrottleEpsilon = 1.0e-9;

// ---------------------------------------------------------------------------
// Throw helper — uniform "RamjetEngine: <field> = <value> violates
// requirement (<rule>)" message format across the validator and the
// per-call input checks.
// ---------------------------------------------------------------------------
[[noreturn]] void throw_bad(const char* field, Scalar value,
                            const char* requirement) {
    std::ostringstream oss;
    oss << "RamjetEngine: " << field << " = "
        << static_cast<double>(value)
        << " violates requirement (" << requirement << ")";
    throw RamjetEngineError(oss.str());
}

// ---------------------------------------------------------------------------
// Speed of sound in the freestream  a = √(γ R T)  with cold-air γ = 1.4
// and R = 287 J/(kg·K).  Used to convert Mach number to true airspeed
// for the air-capture mass-flow calculation (ṁ_air = ρ V A η).
// ---------------------------------------------------------------------------
Scalar speed_of_sound(Scalar T_K) {
    return std::sqrt(kGammaAir * kRAir * T_K);
}

}  // namespace

// ---------------------------------------------------------------------------
// validate_ramjet_engine_spec — delegate to each primitive validator
// and then enforce the engine-level invariants.  The primitive validators
// own their own field-name vocabulary; the throttle / fuel checks at the
// end use the "RamjetEngine:" prefix to disambiguate.
// ---------------------------------------------------------------------------
void validate_ramjet_engine_spec(const RamjetEngineSpec& spec) {
    // Defer to the primitive-level validators.  Each throws its own
    // exception type with its own field-name prefix; we let those
    // bubble up unmodified so the caller can identify the offending
    // sub-spec from the exception class.  The inlet diffuser has no
    // standalone validator (validation runs inside compute_inlet_diffuser
    // at call time), so we cannot fail-fast on bad inlet geometry here —
    // the first compute_ramjet_thrust call will surface any defects.
    validate_air_capture_spec(spec.air_capture);
    validate_combustor_spec(spec.combustor);
    validate_nozzle_geometry(spec.nozzle);
    validate_envelope(spec.envelope);

    if (!std::isfinite(spec.design_mach) || !(spec.design_mach > Scalar(0))) {
        throw_bad("design_mach", spec.design_mach, "> 0");
    }
    if (!std::isfinite(spec.design_altitude_m)
        || spec.design_altitude_m < Scalar(0)) {
        throw_bad("design_altitude_m", spec.design_altitude_m, ">= 0");
    }
    if (!std::isfinite(spec.fuel_mass_total_kg)
        || !(spec.fuel_mass_total_kg > Scalar(0))) {
        throw_bad("fuel_mass_total_kg", spec.fuel_mass_total_kg,
                  "> 0 (tank capacity)");
    }
    if (!std::isfinite(spec.throttle_min) || spec.throttle_min < Scalar(0)) {
        throw_bad("throttle_min", spec.throttle_min, ">= 0");
    }
    if (!std::isfinite(spec.throttle_max)
        || !(spec.throttle_max > spec.throttle_min)) {
        throw_bad("throttle_max", spec.throttle_max,
                  "> throttle_min (authority band must be non-empty)");
    }
}

// ---------------------------------------------------------------------------
// compute_ramjet_thrust — main pipeline.  See the .hpp header for the
// ten-step contract; each step is annotated inline below.
// ---------------------------------------------------------------------------
RamjetEngineResult compute_ramjet_thrust(
    const RamjetEngineSpec& spec, const RamjetEngineInputs& inputs) {
    // ---------- STEP 1 — Spec + per-call input validation. ---------------
    validate_ramjet_engine_spec(spec);

    if (!std::isfinite(inputs.mach) || inputs.mach < Scalar(0)) {
        throw_bad("inputs.mach", inputs.mach, ">= 0");
    }
    if (!std::isfinite(inputs.ambient_pressure_Pa)
        || !(inputs.ambient_pressure_Pa > Scalar(0))) {
        throw_bad("inputs.ambient_pressure_Pa", inputs.ambient_pressure_Pa,
                  "> 0");
    }
    if (!std::isfinite(inputs.ambient_temperature_K)
        || !(inputs.ambient_temperature_K > Scalar(0))) {
        throw_bad("inputs.ambient_temperature_K",
                  inputs.ambient_temperature_K, "> 0");
    }
    if (!std::isfinite(inputs.ambient_density_kg_m3)
        || inputs.ambient_density_kg_m3 < Scalar(0)) {
        throw_bad("inputs.ambient_density_kg_m3",
                  inputs.ambient_density_kg_m3, ">= 0");
    }
    if (!std::isfinite(inputs.throttle)) {
        throw_bad("inputs.throttle", inputs.throttle,
                  "finite (NaN/Inf rejected)");
    }
    if (!std::isfinite(inputs.alpha_rad) || !std::isfinite(inputs.beta_rad)) {
        throw_bad("inputs.alpha/beta_rad", Scalar(0),
                  "finite (NaN/Inf rejected)");
    }
    if (!std::isfinite(inputs.altitude_m)) {
        throw_bad("inputs.altitude_m", inputs.altitude_m,
                  "finite (NaN/Inf rejected)");
    }

    RamjetEngineResult r;

    // ---------- STEP 2 — Throttle clamp to authority band. ----------------
    // The throttle command coming from the controller may overshoot the
    // engine's authority (rate-limiter glitch, manual overrides); we
    // clamp here BEFORE the envelope check so the Idle short-circuit
    // works on the realised throttle, not the raw command.
    const Scalar throttle = std::clamp(inputs.throttle, spec.throttle_min,
                                       spec.throttle_max);

    // ---------- STEP 3 — Envelope gate. ----------------------------------
    // Severity ordering inside check_envelope is
    //   Outside > Flameout > Unstart > NearLimit > Nominal
    // (see propulsion_envelope.cpp).  We map those into the engine
    // verdict space as:
    //   Outside / Flameout   → RamjetEngineVerdict::OutOfEnvelope
    //                          (non-recoverable departure of the operating
    //                          box, or AoA / β past flow-separation limit —
    //                          the latter is an envelope-level "flameout"
    //                          distinct from a combustor-level flameout)
    //   Unstart              → RamjetEngineVerdict::Unstart
    //                          (Mach below ramjet ignition threshold)
    // NearLimit / Nominal continue into the rest of the pipeline.
    PropulsionState pstate;
    pstate.mach = inputs.mach;
    pstate.altitude_m = inputs.altitude_m;
    pstate.alpha_rad = inputs.alpha_rad;
    pstate.beta_rad = inputs.beta_rad;
    const auto env_result = check_envelope(spec.envelope, pstate);
    r.envelope_verdict = env_result.verdict;

    if (env_result.verdict == EnvelopeVerdict::Outside
        || env_result.verdict == EnvelopeVerdict::Flameout) {
        r.verdict = RamjetEngineVerdict::OutOfEnvelope;
        return r;
    }
    if (env_result.verdict == EnvelopeVerdict::Unstart) {
        r.verdict = RamjetEngineVerdict::Unstart;
        return r;
    }

    // ---------- STEP 4 — Idle short-circuit. -----------------------------
    // throttle ≈ 0 means "no fuel command" — we skip all downstream
    // solvers (inlet, capture, combustor, nozzle) and report zero thrust
    // with the Idle verdict.  Without the short-circuit the nozzle would
    // still produce a tiny "cold thrust" from the ingested air, which
    // would falsely suggest the engine is producing meaningful work.
    if (throttle <= kIdleThrottleEpsilon) {
        r.verdict = RamjetEngineVerdict::Idle;
        return r;
    }

    // ---------- STEP 5 — Inlet diffuser. ---------------------------------
    // Produces η_d, P_t2, T_t, and the (subsonic) chamber-inlet Mach
    // M_throat used as the combustor's M_in.  Anderson MCF Ch. 5 for the
    // shock-train algebra (Pitot / cone / wedge variants live inside
    // compute_inlet_diffuser).
    InletFreestream fs;
    fs.mach = inputs.mach;
    fs.static_pressure_Pa = inputs.ambient_pressure_Pa;
    fs.static_temperature_K = inputs.ambient_temperature_K;
    const auto inlet_result = compute_inlet_diffuser(spec.inlet, fs);
    r.inlet_verdict = inlet_result.verdict;
    r.pressure_recovery = inlet_result.pressure_recovery;

    // Inlet-level Unstart wins over any envelope-NearLimit warning —
    // a η_d < 0.30 inlet cannot ingest enough air to support combustion
    // even when the envelope still classifies the state as Nominal
    // (rare: requires a geometry / Mach combination that the envelope
    // alone cannot detect).
    if (inlet_result.verdict == InletDiffuserVerdict::Unstart) {
        r.verdict = RamjetEngineVerdict::Unstart;
        return r;
    }

    // ---------- STEP 6 — Air-capture mass flow. --------------------------
    // ṁ_air = ρ_∞ · V_∞ · A_capture · η_capture(α, M)
    // V_∞ from cold-air speed-of-sound: V = M · √(γ R T) with γ = 1.4.
    const Scalar V_freestream =
        inputs.mach * speed_of_sound(inputs.ambient_temperature_K);
    AirCaptureInputs ac_in;
    ac_in.density_kg_m3 = inputs.ambient_density_kg_m3;
    ac_in.velocity_m_s = V_freestream;
    ac_in.mach = inputs.mach;
    ac_in.aoa_rad = inputs.alpha_rad;
    const auto air = compute_air_capture(spec.air_capture, ac_in);
    r.m_dot_air_kg_s = air.mass_flow_kg_s;

    // Pathological corner: zero captured air (vacuum density, separated
    // inlet at α ≥ α_critical with zero collapse factor).  Without air
    // there is no combustion possible; promote to Flameout.
    if (!(r.m_dot_air_kg_s > Scalar(0))) {
        r.verdict = RamjetEngineVerdict::Flameout;
        return r;
    }

    // ---------- STEP 7 — Throttle → fuel mass flow. ----------------------
    // Standard ramjet control convention: throttle ≡ equivalence ratio φ
    //   ṁ_fuel = φ · FAR_stoich · ṁ_air
    // Allows compact fuel-air scheduling: throttle = 1 ⇒ stoichiometric;
    // throttle > 1 ⇒ fuel-rich (Meteor / SR-71 J58 bleed regimes).
    r.m_dot_fuel_kg_s = throttle * spec.combustor.far_stoichiometric
                                  * r.m_dot_air_kg_s;

    // ---------- STEP 8 — Combustor. --------------------------------------
    // Subsonic mode (typical ramjet): Rayleigh-flow heat addition with
    // T_t4, P_t4, M_4 (Anderson Eqs. 3.83 / 3.85).  Supersonic mode
    // (scramjet, not used by this primitive in normal config): Brayton-
    // like supersonic combustion.
    CombustorInputs c_in;
    c_in.m_dot_air_kg_s = r.m_dot_air_kg_s;
    c_in.m_dot_fuel_kg_s = r.m_dot_fuel_kg_s;
    c_in.total_pressure_in_Pa = inlet_result.total_pressure_out_Pa;
    c_in.total_temperature_in_K = inlet_result.total_temperature_K;
    c_in.mach_in = inlet_result.mach_at_throat;
    const auto comb = compute_combustion(spec.combustor, c_in);
    r.combustor_verdict = comb.verdict;
    r.T_t4_K = comb.total_temperature_out_K;

    // Combustor-level Flameout is fatal — no thrust possible without
    // combustion.  Return zero-thrust result with the diagnostic
    // populated so the R9 narrator can identify the failure mode.
    if (comb.verdict == CombustorVerdict::Flameout) {
        r.verdict = RamjetEngineVerdict::Flameout;
        return r;
    }

    // ---------- STEP 9 — Nozzle. -----------------------------------------
    // Hot-gas R / γ (≈ air R, γ = 1.30) feed the choked-CD solver.  The
    // m_dot_total fed in here is the conservation closure (air + fuel) —
    // the nozzle uses it for the momentum-thrust term in Sutton Eq. 3-29.
    NozzleInputs n_in;
    n_in.total_pressure_in_Pa = comb.total_pressure_out_Pa;
    n_in.total_temperature_in_K = comb.total_temperature_out_K;
    n_in.ambient_pressure_Pa = inputs.ambient_pressure_Pa;
    n_in.m_dot_total_kg_s = r.m_dot_air_kg_s + r.m_dot_fuel_kg_s;
    n_in.throat_area_command_m2 = Scalar(0);  // use geometry default
    n_in.gas_constant_J_kg_K = kRHotGas;
    n_in.gamma = kGammaHotGas;
    const auto noz = compute_nozzle(spec.nozzle, n_in);
    r.nozzle_verdict = noz.verdict;
    r.exit_mach = noz.exit_mach;
    r.exit_velocity_m_s = noz.exit_velocity_m_s;
    r.thrust_N = noz.thrust_N;

    // ---------- STEP 10 — Fuel-specific Isp (air-breather convention). ----
    // For rockets the conventional Isp is F / (ṁ_total · g0) — that is
    // what compute_nozzle returns.  For air-breathers the conventional
    // figure of merit is F / (ṁ_fuel · g0) because the air mass is
    // "free" (ingested from the atmosphere, not carried in a tank).
    // We compute the fuel-specific form here and expose it as the
    // engine's `specific_impulse_s`; the rocket-style value remains
    // accessible to callers that want it via noz.specific_impulse_s
    // (not re-exported on the engine result struct).
    if (r.m_dot_fuel_kg_s > Scalar(0)) {
        r.specific_impulse_s = r.thrust_N / (r.m_dot_fuel_kg_s * kG0);
    } else {
        r.specific_impulse_s = Scalar(0);
    }

    // ---------- STEP 11 — Engine-level verdict cascade. -------------------
    // Severity order (most actionable first):
    //   Flameout > Lean > Rich > Nominal
    // Idle / Unstart / OutOfEnvelope are already handled in earlier
    // short-circuit returns.  OutOfFuel is a state-level verdict — set
    // externally by callers of step_ramjet_state when fuel_remaining_kg
    // drops to zero; it cannot be derived from a single thrust call.
    // The combustor's ThermallyChoked verdict is intentionally NOT
    // mapped to a top-level engine fault: a Rayleigh-choked combustor
    // still produces thrust (heat is released, M_out clamps to 1), and
    // the design-point Meteor-class geometry sits naturally in that
    // regime at peak throttle.  ThermallyChoked is exposed via the
    // diagnostic combustor_verdict field for callers that need it.
    if (comb.verdict == CombustorVerdict::Lean) {
        r.verdict = RamjetEngineVerdict::Lean;
    } else if (comb.verdict == CombustorVerdict::Rich) {
        r.verdict = RamjetEngineVerdict::Rich;
    } else {
        r.verdict = RamjetEngineVerdict::Nominal;
    }

    return r;
}

// ---------------------------------------------------------------------------
// step_ramjet_state — pure fuel + burn-time advance.  Independent of the
// rest of the pipeline (the result struct already encapsulates the
// instantaneous fuel-flow rate) so the runner can sub-step at any
// integrator order without re-entering the thrust solver.
//
// The spec parameter is accepted for symmetry with `compute_ramjet_thrust`
// and to allow future extensions (e.g. tank-mass-fraction logging) that
// need static configuration; the current implementation only references
// it to confirm the spec validates (cheap sanity check that catches the
// "stale state advanced against a never-validated spec" footgun).
// ---------------------------------------------------------------------------
RamjetEngineState step_ramjet_state(
    const RamjetEngineSpec& spec, const RamjetEngineState& state,
    const RamjetEngineResult& result, Scalar dt_s) {
    if (!std::isfinite(dt_s) || dt_s < Scalar(0)) {
        throw_bad("dt_s", dt_s,
                  ">= 0 (runner must not step backwards in time)");
    }

    // Cheap defensive check — the spec must validate cleanly, otherwise
    // any fuel-mass accounting based on it is meaningless.  Throws
    // RamjetEngineError (or a per-primitive subclass) on a bad spec.
    validate_ramjet_engine_spec(spec);

    RamjetEngineState next;
    // Fuel burned this step = ṁ_fuel · dt.  Clamped to [0, ∞) at the
    // floor: a tank that is already dry stays dry (no negative-fuel
    // accounting, no implicit "re-filling" through floating-point noise).
    const Scalar fuel_burned = result.m_dot_fuel_kg_s * dt_s;
    next.fuel_remaining_kg =
        std::max(Scalar(0), state.fuel_remaining_kg - fuel_burned);
    next.accumulated_burn_time_s = state.accumulated_burn_time_s + dt_s;
    return next;
}

}  // namespace jihad::dynamics
