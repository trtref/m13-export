/**
 * J-R3.7.4 — Composer-side ↔ wire-side propulsion translator.
 *
 * The Page 1.3 `PropulsionComposerPane` captures a small per-stage
 * spec aimed at the ΔV preview endpoint (`/api/propulsion/preview`):
 * a handful of operator-facing knobs (`nominal_thrust_vac_N`,
 * `isp_vac_s`, `throttle`, …). The simulator's `/api/runs` endpoint
 * accepts a much fuller spec — every `LiquidEngine` / `HybridEngine`
 * config field — because the same C++ class drives the offline
 * pre-bake (`propulsion_factory.simulate_{liquid,hybrid}_burn`).
 *
 * This module is the single point where the composer's user-facing
 * subset gets promoted to the wire spec. The defaults are sourced
 * from the same constants the server uses in
 * `py_glue/m13_py/server/propulsion_preview.py` so the composer's
 * preview numbers and the run-time burn telemetry agree by
 * construction (within the integration step's ULP budget).
 *
 * Edge cases:
 *   * `kind === 'solid'` → returns `null` (the run falls through to
 *     the preset's legacy solid CSV thrust curve, bit-exact).
 *   * Mis-typed payload (`kind === 'liquid'` but `liquid` undefined)
 *     → returns `null` to fail safe; the run uses the legacy path.
 *
 * J-R3.7.4-THROTTLE extension:
 *   * When the composer's `throttle_policy.mode === 'constant'`, the
 *     emitted wire payload has NO `throttle_profile` field — every
 *     downstream pre-bake stays bit-exact-equivalent to the original
 *     J-R3.7.4 scalar path.
 *   * `'linear-ramp'` and `'waypoints'` modes synthesise a
 *     `LiquidThrottleProfileRequest`. The server samples that profile
 *     per pre-bake tick, so the engine's slew limiter + min_throttle
 *     cutoff are still authoritative.
 *
 * @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-WIRE-003 SR-PROP-THROTTLE-001
 */
import type {
  LiquidThrottlePolicy,
  StagePreviewInput,
} from '@/api/propulsionPreview'
import type {
  LiquidThrottleProfileRequest,
  PropulsionOverrideRequest,
} from '@/api/sim'

// ── Server-side defaults (mirrors propulsion_preview.py + factory) ─────────
//
// The composer doesn't expose chamber / throat / Cf / spool — those
// are implementation knobs for the real engine class. We fix them at
// representative tactical / sounding-rocket values so the preview's
// derived burn rate is plausible. If a future composer release wants
// to expose these too, just drop the field into `StagePreviewInput`
// and stop pulling the default here.
const LIQUID_DEFAULTS = {
  mode: 'pressure_fed' as const,
  min_throttle: 0.40,
  max_throttle: 1.00,
  throttle_rate_per_s: 5.0,
  pump_spool_tau_s: 0.0,
  nominal_chamber_pressure_Pa: 2.0e6,
  throat_area_m2: 5.0e-4,
  thrust_coefficient_cf: 1.55,
}

const HYBRID_DEFAULTS = {
  // HTPB / paraffin fuel densities sit in 920–1100 kg/m³; 920 is the
  // conservative HTPB anchor used by the propulsion_factory.
  fuel_density_kg_m3: 920.0,
  // Marxman regression_m: oxidiser mass-flux exponent on the port-
  // length term. Zero ⇒ pure r_dot = a·G_ox^n (the textbook form).
  regression_m: 0.0,
}

/**
 * J-R3.7.4-THROTTLE — Translate the composer's operator-facing
 * `LiquidThrottlePolicy` into the wire-shape
 * `LiquidThrottleProfileRequest`. Returns `null` for `'constant'`
 * mode (the wire payload should omit the field, keeping the legacy
 * scalar `throttle_command` path bit-exact).
 *
 * Validation here mirrors the server's
 * `LiquidThrottleProfile._check_profile_invariants`: any policy that
 * would fail server-side validation returns `null` instead, so the
 * UI never submits a known-bad payload that would 422.
 *
 * @req SR-PROP-THROTTLE-001
 */
export function liquidThrottlePolicyToProfile(
  policy: LiquidThrottlePolicy | undefined,
): LiquidThrottleProfileRequest | null {
  if (!policy || policy.mode === 'constant') return null

  if (policy.mode === 'linear-ramp') {
    const { start, end, ramp_duration_s } = policy
    if (![start, end, ramp_duration_s].every(Number.isFinite)) return null
    if (start < 0 || start > 1 || end < 0 || end > 1) return null
    if (ramp_duration_s <= 0) return null
    // Two-anchor profile: (t=0, start) → (t=ramp_duration_s, end).
    // With `interp='linear'` the engine sees a smooth ramp; after the
    // last waypoint the sampler clamps at `end` so the burn holds
    // there until depletion.
    return {
      time_s: [0.0, ramp_duration_s],
      throttle: [start, end],
      interp: 'linear',
    }
  }

  // 'waypoints' mode
  const wps = policy.waypoints
  if (!Array.isArray(wps) || wps.length < 2 || wps.length > 256) return null
  // Filter out any malformed rows the operator may have left blank
  // (UI editors love to keep "in-progress" empty rows).
  const clean = wps.filter(
    (w) =>
      Number.isFinite(w.t) &&
      Number.isFinite(w.throttle) &&
      w.throttle >= 0 &&
      w.throttle <= 1,
  )
  if (clean.length < 2) return null
  // Enforce server's `time_s[0] === 0` and strict monotonicity.
  if (clean[0].t !== 0) return null
  for (let i = 1; i < clean.length; ++i) {
    if (clean[i].t <= clean[i - 1].t) return null
  }
  return {
    time_s: clean.map((w) => w.t),
    throttle: clean.map((w) => w.throttle),
    interp: policy.interp ?? 'zoh',
  }
}

/**
 * Build a wire-shape `PropulsionOverrideRequest` from the composer's
 * `StagePreviewInput`. Returns `null` for the legacy-solid path or
 * for malformed inputs.
 */
export function composerStageToOverride(
  s: StagePreviewInput,
): PropulsionOverrideRequest | null {
  if (s.kind === 'solid') return null
  if (!Number.isFinite(s.propellant_mass_kg) || s.propellant_mass_kg <= 0) {
    return null
  }

  if (s.kind === 'liquid' && s.liquid) {
    const l = s.liquid
    // Recover the SL thrust from the spec's SL/vac Isp ratio. With
    // constant chamber conditions, F ∝ Isp · g₀, so
    //   F_sl / F_vac = Isp_sl / Isp_vac
    // This keeps the composer's two-input UX honest about altitude
    // correction (the server then derives nozzle_exit_area =
    //   (F_vac - F_sl) / P_SL and runs the engine at SL ambient for
    // the bake).
    const ispRatio = l.isp_vac_s > 0 ? l.isp_sl_s / l.isp_vac_s : 1.0
    const nominal_thrust_sl_N = l.nominal_thrust_vac_N * ispRatio
    // J-R3.7.4-THROTTLE — synthesise the wire profile if the operator
    // picked anything other than `constant`. `null` here keeps the
    // emitted DTO field absent, preserving the bit-exact legacy path.
    const throttle_profile = liquidThrottlePolicyToProfile(l.throttle_policy)
    return {
      kind: 'liquid',
      propellant_mass_kg: s.propellant_mass_kg,
      liquid: {
        name: s.name,
        mode: LIQUID_DEFAULTS.mode,
        nominal_thrust_sl_N,
        nominal_thrust_vac_N: l.nominal_thrust_vac_N,
        isp_sl_s: l.isp_sl_s,
        isp_vac_s: l.isp_vac_s,
        min_throttle: LIQUID_DEFAULTS.min_throttle,
        max_throttle: LIQUID_DEFAULTS.max_throttle,
        throttle_rate_per_s: LIQUID_DEFAULTS.throttle_rate_per_s,
        pump_spool_tau_s: LIQUID_DEFAULTS.pump_spool_tau_s,
        mixture_ratio: l.mixture_ratio,
        nominal_chamber_pressure_Pa: LIQUID_DEFAULTS.nominal_chamber_pressure_Pa,
        throat_area_m2: LIQUID_DEFAULTS.throat_area_m2,
        thrust_coefficient_cf: LIQUID_DEFAULTS.thrust_coefficient_cf,
        throttle_command: l.throttle,
        ...(throttle_profile !== null ? { throttle_profile } : {}),
      },
    }
  }

  // J-PROP C-UI — air-breathing performance deck (turbofan / turbojet) →
  // live AirBreathingDeckEngine via the deck override (no pre-bake).
  if ((s.kind === 'turbofan' || s.kind === 'turbojet') && (s.turbofan || s.turbojet)) {
    const d = s.kind === 'turbofan' ? s.turbofan! : s.turbojet!
    return {
      kind: s.kind,
      propellant_mass_kg: s.propellant_mass_kg, // fuel mass (air is free)
      airbreathing: {
        name: s.name,
        max_thrust_n: d.max_thrust_n,
        idle_throttle: d.idle_throttle,
        ram_max: 2.5,
      },
    }
  }

  // J-PROP.A.4 — physics ramjet / scramjet → live Ramjet/ScramjetEngineSource
  // via the physics override (reference Meteor / X-43 geometry; capture area
  // is the inlet-sizing knob the composer already captures).
  if ((s.kind === 'ramjet' || s.kind === 'scramjet') && (s.ramjet || s.scramjet)) {
    const p = s.kind === 'ramjet' ? s.ramjet! : s.scramjet!
    return {
      kind: s.kind,
      propellant_mass_kg: s.propellant_mass_kg,
      physics: { name: s.name, capture_area_m2: p.capture_area_m2 },
    }
  }

  if (s.kind === 'hybrid' && s.hybrid) {
    const h = s.hybrid
    // The composer captures the design O/F + design Isp at both SL
    // and vac. The HybridEngine's piecewise-linear Isp(O/F) table
    // needs lean/rich anchors too. We synthesise them by scaling
    // around design: 90 % of design Isp at half-O/F (lean) and 95 %
    // at 1.5× design (rich). This is intentionally conservative —
    // operators can lock the design point and the engine's nominal
    // mixture ratio stays as advertised.
    const isp_sl_lean_s = h.isp_sl_design_s * 0.90
    const isp_sl_rich_s = h.isp_sl_design_s * 0.95
    const isp_vac_lean_s = h.isp_vac_design_s * 0.90
    const isp_vac_rich_s = h.isp_vac_design_s * 0.95
    const of_lean = Math.max(0.1, h.of_design * 0.5)
    const of_rich = h.of_design * 1.5
    return {
      kind: 'hybrid',
      // For hybrids, `propellant_mass_kg` is the oxidizer-tank mass
      // (the fuel grain mass is derived geometrically from the grain
      // dimensions). The composer surfaces this directly.
      propellant_mass_kg: s.propellant_mass_kg,
      hybrid: {
        name: s.name,
        fuel_density_kg_m3: HYBRID_DEFAULTS.fuel_density_kg_m3,
        grain_outer_radius_m: h.grain_outer_radius_m,
        grain_length_m: h.grain_length_m,
        initial_port_radius_m: h.initial_port_radius_m,
        regression_a_m_s: h.regression_a_m_s,
        regression_n: h.regression_n,
        regression_m: HYBRID_DEFAULTS.regression_m,
        isp_sl_lean_s,
        isp_sl_design_s: h.isp_sl_design_s,
        isp_sl_rich_s,
        isp_vac_lean_s,
        isp_vac_design_s: h.isp_vac_design_s,
        isp_vac_rich_s,
        of_lean,
        of_design: h.of_design,
        of_rich,
        max_ox_flow_kg_s: h.max_ox_flow_kg_s,
      },
    }
  }

  return null
}
