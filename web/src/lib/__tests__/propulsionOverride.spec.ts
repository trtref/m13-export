// SPDX-License-Identifier: Apache-2.0
//
// J-R3.7.4 — Vitest unit guard for `composerStageToOverride`.
//
// Locks the composer-side → wire-shape translator. Failures here would
// silently break the contract between Page 1.3's preview math and the
// /api/runs trajectory:
//
//   1. Solid composer choice ⇒ null (legacy bit-exact path).
//   2. Liquid composer choice ⇒ wire-shape `kind: 'liquid'` with the
//      composer's 5 inputs preserved + 10 defaulted fields populated
//      from the same constants the propulsion_preview / propulsion_factory
//      use server-side.
//   3. SL/vac thrust split derived from SL/vac Isp ratio (F = Isp · ṁ · g₀
//      at constant chamber → F_sl/F_vac = Isp_sl/Isp_vac).
//   4. Hybrid composer choice ⇒ wire-shape `kind: 'hybrid'` with the
//      composer's 7 inputs preserved + lean/rich Isp + O/F anchors
//      synthesised by scaling around design.
//   5. Malformed inputs (kind=liquid but liquid undefined) ⇒ null so
//      the run falls back to legacy solid instead of throwing.
//
// The wire shapes here are the same Pydantic models the server's 422
// validator enforces, so a regression here surfaces as a server-side
// rejection rather than silent data loss.
//
// @req SR-PROP-WIRE-001 SR-PROP-WIRE-002 SR-PROP-WIRE-003
import { describe, expect, it } from 'vitest'

import {
  HYBRID_DEFAULTS,
  LIQUID_DEFAULTS,
  SOLID_DEFAULTS,
  type StagePreviewInput,
} from '@/api/propulsionPreview'
import { composerStageToOverride } from '../propulsionOverride'

function solidStage(): StagePreviewInput {
  return {
    name: 'Booster',
    kind: 'solid',
    dry_mass_kg: 50,
    propellant_mass_kg: 200,
    solid: { ...SOLID_DEFAULTS },
  }
}

function liquidStage(): StagePreviewInput {
  return {
    name: 'Sustainer',
    kind: 'liquid',
    dry_mass_kg: 30,
    propellant_mass_kg: 80,
    liquid: { ...LIQUID_DEFAULTS },
  }
}

function hybridStage(): StagePreviewInput {
  return {
    name: 'Kick',
    kind: 'hybrid',
    dry_mass_kg: 20,
    propellant_mass_kg: 60,
    hybrid: { ...HYBRID_DEFAULTS },
  }
}

describe('composerStageToOverride — null cases', () => {
  it('returns null on the solid path (legacy bit-exact)', () => {
    expect(composerStageToOverride(solidStage())).toBeNull()
  })

  it('returns null when the propellant mass is zero', () => {
    const s = liquidStage()
    s.propellant_mass_kg = 0
    expect(composerStageToOverride(s)).toBeNull()
  })

  it('returns null when the propellant mass is negative', () => {
    const s = liquidStage()
    s.propellant_mass_kg = -1
    expect(composerStageToOverride(s)).toBeNull()
  })

  it('returns null when kind=liquid but the liquid payload is missing', () => {
    const s: StagePreviewInput = {
      name: 'broken',
      kind: 'liquid',
      dry_mass_kg: 10,
      propellant_mass_kg: 10,
      // liquid omitted on purpose
    }
    expect(composerStageToOverride(s)).toBeNull()
  })

  it('returns null when kind=hybrid but the hybrid payload is missing', () => {
    const s: StagePreviewInput = {
      name: 'broken',
      kind: 'hybrid',
      dry_mass_kg: 10,
      propellant_mass_kg: 10,
      // hybrid omitted on purpose
    }
    expect(composerStageToOverride(s)).toBeNull()
  })
})

describe('composerStageToOverride — liquid happy path', () => {
  it('preserves the operator-facing inputs verbatim', () => {
    const out = composerStageToOverride(liquidStage())
    expect(out).not.toBeNull()
    expect(out?.kind).toBe('liquid')
    expect(out?.propellant_mass_kg).toBe(80)
    expect(out?.liquid?.name).toBe('Sustainer')
    expect(out?.liquid?.nominal_thrust_vac_N).toBe(LIQUID_DEFAULTS.nominal_thrust_vac_N)
    expect(out?.liquid?.isp_vac_s).toBe(LIQUID_DEFAULTS.isp_vac_s)
    expect(out?.liquid?.isp_sl_s).toBe(LIQUID_DEFAULTS.isp_sl_s)
    expect(out?.liquid?.mixture_ratio).toBe(LIQUID_DEFAULTS.mixture_ratio)
    expect(out?.liquid?.throttle_command).toBe(LIQUID_DEFAULTS.throttle)
  })

  it('derives the SL thrust from the SL/vac Isp ratio', () => {
    const out = composerStageToOverride(liquidStage())
    const expectedSL =
      LIQUID_DEFAULTS.nominal_thrust_vac_N *
      (LIQUID_DEFAULTS.isp_sl_s / LIQUID_DEFAULTS.isp_vac_s)
    expect(out?.liquid?.nominal_thrust_sl_N).toBeCloseTo(expectedSL, 6)
    // And SL must never exceed vac — that's a server-side 422.
    expect(out?.liquid?.nominal_thrust_sl_N).toBeLessThanOrEqual(
      out?.liquid?.nominal_thrust_vac_N ?? 0,
    )
  })

  it('populates the implementation defaults the composer hides', () => {
    const out = composerStageToOverride(liquidStage())
    expect(out?.liquid?.mode).toBe('pressure_fed')
    expect(out?.liquid?.min_throttle).toBe(0.4)
    expect(out?.liquid?.max_throttle).toBe(1.0)
    expect(out?.liquid?.throttle_rate_per_s).toBeGreaterThan(0)
    expect(out?.liquid?.pump_spool_tau_s).toBeGreaterThanOrEqual(0)
    expect(out?.liquid?.nominal_chamber_pressure_Pa).toBeGreaterThan(0)
    expect(out?.liquid?.throat_area_m2).toBeGreaterThan(0)
    expect(out?.liquid?.thrust_coefficient_cf).toBeGreaterThan(1)
  })

  it('honours a custom throttle command', () => {
    const s = liquidStage()
    s.liquid!.throttle = 0.6
    const out = composerStageToOverride(s)
    expect(out?.liquid?.throttle_command).toBe(0.6)
  })
})

// ───────────────────────────────────────────────────────────────────────
// J-R3.7.4-THROTTLE — throttle policy translator
//
// `liquidThrottlePolicyToProfile` is the single point that promotes the
// composer's 3-mode `LiquidThrottlePolicy` to the wire-shape
// `LiquidThrottleProfileRequest`. These tests lock the contract so a
// regression here surfaces in CI rather than as a runtime 422 from
// /api/runs.
//
// @req SR-PROP-THROTTLE-001
// ───────────────────────────────────────────────────────────────────────
describe('liquidThrottlePolicyToProfile — constant mode', () => {
  it('returns null so the wire payload omits throttle_profile', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(liquidThrottlePolicyToProfile({ mode: 'constant' })).toBeNull()
  })

  it('returns null when policy is undefined (legacy bit-exact)', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(liquidThrottlePolicyToProfile(undefined)).toBeNull()
  })

  it('composer with constant policy emits NO throttle_profile field', () => {
    const s = liquidStage()
    s.liquid!.throttle_policy = { mode: 'constant' }
    const out = composerStageToOverride(s)
    expect(out?.liquid?.throttle_profile).toBeUndefined()
  })
})

describe('liquidThrottlePolicyToProfile — linear-ramp mode', () => {
  it('builds a two-anchor linear profile', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    const out = liquidThrottlePolicyToProfile({
      mode: 'linear-ramp',
      start: 0.5,
      end: 1.0,
      ramp_duration_s: 2.0,
    })
    expect(out).not.toBeNull()
    expect(out?.time_s).toEqual([0.0, 2.0])
    expect(out?.throttle).toEqual([0.5, 1.0])
    expect(out?.interp).toBe('linear')
  })

  it('rejects non-finite values', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'linear-ramp', start: NaN, end: 1.0, ramp_duration_s: 1.0,
      }),
    ).toBeNull()
  })

  it('rejects out-of-bounds throttle', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'linear-ramp', start: 0.5, end: 1.5, ramp_duration_s: 1.0,
      }),
    ).toBeNull()
  })

  it('rejects zero / negative duration', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'linear-ramp', start: 0.5, end: 1.0, ramp_duration_s: 0.0,
      }),
    ).toBeNull()
  })

  it('composer with linear-ramp surfaces wire profile', () => {
    const s = liquidStage()
    s.liquid!.throttle_policy = {
      mode: 'linear-ramp', start: 0.4, end: 1.0, ramp_duration_s: 3.0,
    }
    const out = composerStageToOverride(s)
    expect(out?.liquid?.throttle_profile).toBeDefined()
    expect(out?.liquid?.throttle_profile?.time_s).toEqual([0.0, 3.0])
    expect(out?.liquid?.throttle_profile?.throttle).toEqual([0.4, 1.0])
    expect(out?.liquid?.throttle_profile?.interp).toBe('linear')
  })
})

describe('liquidThrottlePolicyToProfile — waypoints mode', () => {
  it('passes a 3-waypoint table verbatim', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    const out = liquidThrottlePolicyToProfile({
      mode: 'waypoints',
      waypoints: [
        { t: 0.0, throttle: 1.0 },
        { t: 2.0, throttle: 0.6 },
        { t: 5.0, throttle: 0.8 },
      ],
      interp: 'zoh',
    })
    expect(out?.time_s).toEqual([0.0, 2.0, 5.0])
    expect(out?.throttle).toEqual([1.0, 0.6, 0.8])
    expect(out?.interp).toBe('zoh')
  })

  it('defaults to zoh when interp omitted', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    const out = liquidThrottlePolicyToProfile({
      mode: 'waypoints',
      waypoints: [
        { t: 0.0, throttle: 1.0 },
        { t: 1.0, throttle: 0.5 },
      ],
    })
    expect(out?.interp).toBe('zoh')
  })

  it('rejects t[0] != 0 (server-side invariant mirror)', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: [
          { t: 0.5, throttle: 1.0 },
          { t: 1.0, throttle: 0.5 },
        ],
        interp: 'zoh',
      }),
    ).toBeNull()
  })

  it('rejects non-monotonic time', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: [
          { t: 0.0, throttle: 1.0 },
          { t: 2.0, throttle: 0.5 },
          { t: 1.0, throttle: 0.8 },
        ],
        interp: 'zoh',
      }),
    ).toBeNull()
  })

  it('drops malformed rows (NaN throttle) before count check', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    const out = liquidThrottlePolicyToProfile({
      mode: 'waypoints',
      waypoints: [
        { t: 0.0, throttle: 1.0 },
        { t: 1.0, throttle: NaN },  // dropped
        { t: 2.0, throttle: 0.5 },
      ],
      interp: 'zoh',
    })
    // Two clean rows survive — accepted.
    expect(out?.time_s).toEqual([0.0, 2.0])
    expect(out?.throttle).toEqual([1.0, 0.5])
  })

  it('rejects when fewer than 2 clean rows remain', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: [
          { t: 0.0, throttle: 1.0 },
          { t: 1.0, throttle: NaN },
        ],
        interp: 'zoh',
      }),
    ).toBeNull()
  })

  it('rejects > 256 waypoints (matches server cap)', async () => {
    const { liquidThrottlePolicyToProfile } = await import('../propulsionOverride')
    const wps = Array.from({ length: 257 }, (_, i) => ({
      t: i, throttle: 1.0,
    }))
    expect(
      liquidThrottlePolicyToProfile({
        mode: 'waypoints',
        waypoints: wps,
        interp: 'zoh',
      }),
    ).toBeNull()
  })
})

describe('composerStageToOverride — hybrid happy path', () => {
  it('preserves the operator-facing inputs verbatim', () => {
    const out = composerStageToOverride(hybridStage())
    expect(out).not.toBeNull()
    expect(out?.kind).toBe('hybrid')
    // Hybrid `propellant_mass_kg` = oxidiser tank mass; the fuel grain
    // mass is derived geometrically server-side.
    expect(out?.propellant_mass_kg).toBe(60)
    expect(out?.hybrid?.name).toBe('Kick')
    expect(out?.hybrid?.grain_outer_radius_m).toBe(
      HYBRID_DEFAULTS.grain_outer_radius_m,
    )
    expect(out?.hybrid?.grain_length_m).toBe(HYBRID_DEFAULTS.grain_length_m)
    expect(out?.hybrid?.initial_port_radius_m).toBe(
      HYBRID_DEFAULTS.initial_port_radius_m,
    )
    expect(out?.hybrid?.regression_a_m_s).toBe(HYBRID_DEFAULTS.regression_a_m_s)
    expect(out?.hybrid?.regression_n).toBe(HYBRID_DEFAULTS.regression_n)
    expect(out?.hybrid?.max_ox_flow_kg_s).toBe(HYBRID_DEFAULTS.max_ox_flow_kg_s)
    expect(out?.hybrid?.of_design).toBe(HYBRID_DEFAULTS.of_design)
    expect(out?.hybrid?.isp_vac_design_s).toBe(HYBRID_DEFAULTS.isp_vac_design_s)
    expect(out?.hybrid?.isp_sl_design_s).toBe(HYBRID_DEFAULTS.isp_sl_design_s)
  })

  it('synthesises lean/rich Isp anchors by scaling around design', () => {
    const out = composerStageToOverride(hybridStage())
    // The composer hides lean/rich Isp; the translator's job is to
    // produce a piecewise-linear Isp(O/F) table the engine can
    // consume. Lean < design and rich > design (in O/F), so the Isp
    // table must satisfy:
    //   isp_lean  ≤ isp_design  ≥ isp_rich
    // (off-design penalty) at both SL and vac.
    expect(out?.hybrid?.isp_sl_lean_s).toBeLessThan(HYBRID_DEFAULTS.isp_sl_design_s)
    expect(out?.hybrid?.isp_sl_rich_s).toBeLessThan(HYBRID_DEFAULTS.isp_sl_design_s)
    expect(out?.hybrid?.isp_vac_lean_s).toBeLessThan(HYBRID_DEFAULTS.isp_vac_design_s)
    expect(out?.hybrid?.isp_vac_rich_s).toBeLessThan(HYBRID_DEFAULTS.isp_vac_design_s)
  })

  it('synthesises lean/rich O/F anchors that bracket the design point', () => {
    const out = composerStageToOverride(hybridStage())
    expect(out?.hybrid?.of_lean).toBeLessThan(HYBRID_DEFAULTS.of_design)
    expect(out?.hybrid?.of_rich).toBeGreaterThan(HYBRID_DEFAULTS.of_design)
    // And lean must stay strictly positive (server rejects 0).
    expect(out?.hybrid?.of_lean).toBeGreaterThan(0)
  })

  it('uses an HTPB-typical fuel density (920 kg/m³)', () => {
    const out = composerStageToOverride(hybridStage())
    expect(out?.hybrid?.fuel_density_kg_m3).toBe(920)
  })

  it('sets the Marxman length exponent to zero (textbook r_dot = a·G_ox^n)', () => {
    const out = composerStageToOverride(hybridStage())
    expect(out?.hybrid?.regression_m).toBe(0)
  })
})

// ─────────────────────────────────────────────────────────────────────
// J-PROP C-UI — air-breathing (turbofan/turbojet deck + ramjet/scramjet
// physics) composer choice ⇒ live-engine override that reaches the run.
// ─────────────────────────────────────────────────────────────────────
describe('composerStageToOverride — air-breathing', () => {
  function deckStage(kind: 'turbofan' | 'turbojet'): StagePreviewInput {
    return {
      name: 'Cruise',
      kind,
      dry_mass_kg: 400,
      propellant_mass_kg: 130, // fuel mass
      [kind]: {
        max_thrust_n: 6220,
        idle_throttle: 0.15,
        throttle: 1.0,
        fuel_mass_kg: 130,
        mach: 0.8,
        altitude_m: 8000,
      },
    } as StagePreviewInput
  }

  function physicsStage(
    kind: 'ramjet' | 'scramjet',
    capture_area_m2: number,
  ): StagePreviewInput {
    const blob = {
      capture_area_m2,
      design_mach: kind === 'ramjet' ? 3.0 : 7.0,
      design_altitude_m: kind === 'ramjet' ? 15000 : 30000,
      throttle: 0.85,
      mach: kind === 'ramjet' ? 3.0 : 7.0,
      altitude_m: kind === 'ramjet' ? 15000 : 30000,
      fuel_mass_kg: 80,
      inlet_half_angle_deg: kind === 'ramjet' ? 12 : 15,
      fuel_heat_of_combustion_J_per_kg: kind === 'ramjet' ? 43e6 : 120e6,
      ...(kind === 'scramjet' ? { minimum_lighting_mach: 4.5 } : {}),
    }
    return {
      name: 'Sustainer',
      kind,
      dry_mass_kg: 600,
      propellant_mass_kg: 80,
      [kind]: blob,
    } as StagePreviewInput
  }

  it.each(['turbofan', 'turbojet'] as const)(
    '%s ⇒ deck override (airbreathing payload) that reaches the run',
    (kind) => {
      const out = composerStageToOverride(deckStage(kind))
      expect(out).not.toBeNull()
      expect(out?.kind).toBe(kind)
      expect(out?.propellant_mass_kg).toBe(130) // fuel mass (air is free)
      expect(out?.airbreathing?.max_thrust_n).toBe(6220)
      expect(out?.airbreathing?.idle_throttle).toBe(0.15)
      // the wrong payloads must be absent (server validator forbids them)
      expect(out?.liquid).toBeUndefined()
      expect(out?.physics).toBeUndefined()
    },
  )

  it.each(['ramjet', 'scramjet'] as const)(
    '%s ⇒ physics override (capture area) that reaches the run',
    (kind) => {
      const out = composerStageToOverride(physicsStage(kind, 0.042))
      expect(out).not.toBeNull()
      expect(out?.kind).toBe(kind)
      expect(out?.physics?.capture_area_m2).toBe(0.042)
      expect(out?.airbreathing).toBeUndefined()
      expect(out?.liquid).toBeUndefined()
    },
  )

  it('returns null when the air-breathing payload is missing (fail-safe)', () => {
    const bad = { name: 'x', kind: 'turbofan', dry_mass_kg: 1, propellant_mass_kg: 5 }
    expect(composerStageToOverride(bad as StagePreviewInput)).toBeNull()
  })
})
