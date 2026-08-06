/*
 *   Copyright (c) 2026
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
//
// Vitest unit tests for `composers/draftToDesignSpec.ts`.
//
// These tests lock in the J-R7.7.5.8 wiring fixes:
//
//   * F1 — canard geometry from `stage.canardGeom` MUST flow into
//     `DesignSpec.has_canard` + `fins_canard` (was: hardcoded false).
//   * F2 — propulsion from `stage.propulsion` MUST flow into
//     `thrust_max_N` + `burn_time_s` (was: hardcoded T/W = 3.0).
//
// Plus the converses (no canardGeom → has_canard = false; no propulsion
// → heuristic fallback) and edge cases (degenerate inputs, missing
// stages, wrong fin location, etc.).
//
// @req SR-UX-045 SR-DSN-CANARD-WIRE-001 SR-DSN-PROP-WIRE-001
import { describe, expect, it } from 'vitest'
import {
  vehicleDraftToDesignSpec,
  canardGeomToFinSet,
  extractPropulsionFromStage,
  liftoffMassFromDraft,
  liftoffPropulsionStage,
} from '../draftToDesignSpec'
import { realizedSolidBurnTimeS } from '@/lib/realizedSolidBurnTime'
import { freshVehicleDraft } from '@/types/vehicle'
import type {
  CanardGeomSpec,
  MassPropertiesSpec,
  StageSpec,
  VehicleDraft,
} from '@/types/vehicle'
import type { StagePreviewInput } from '@/api/propulsionPreview'

// Standard gravity used in the adapter — keep in sync with the const
// inside `draftToDesignSpec.ts`.
const G0 = 9.80665

// ─────────────────────────────────────────────────────────────────────
// Fixtures
// ─────────────────────────────────────────────────────────────────────

function freshStage(overrides: Partial<StageSpec> = {}): StageSpec {
  return {
    index: 1,
    name: 'Booster',
    finConfig: 'X',
    finCount: 4,
    finLocation: 'tail',
    canardGeom: null,
    propulsion: null,
    ...overrides,
  }
}

function freshDraftWithFrame(): VehicleDraft {
  const d = freshVehicleDraft()
  d.name = 'Qabthah1-like'
  d.frame = {
    length_m: 1.094,
    diameter_m: 0.13,
    finenessRatio: 1.094 / 0.13,
    wallThicknessMm: 2.0,
  }
  d.stages = [freshStage()]
  return d
}

const SAMPLE_CANARD: CanardGeomSpec = {
  root_chord_m: 0.06,
  tip_chord_m: 0.03,
  span_m: 0.08, // semi-span
  sweep_deg: 25,
  thickness_m: 0.004,
  position_from_tail_m: 0.85, // canard mounted forward
}

const SAMPLE_MASS: MassPropertiesSpec = {
  wet: { mass_kg: 22.5, cg_x_m: 0.6, inertia_kgm2: [0.5, 1.5, 1.5] },
  dry: { mass_kg: 11.8, cg_x_m: 0.55, inertia_kgm2: [0.4, 1.3, 1.3] },
}

const SAMPLE_SOLID_PROP: StagePreviewInput = {
  name: 'Booster',
  kind: 'solid',
  dry_mass_kg: 11.8,
  propellant_mass_kg: 10.7,
  solid: { nominal_thrust_N: 4500, isp_s: 240, burn_time_s: 5.5 },
}

const SAMPLE_LIQUID_PROP: StagePreviewInput = {
  name: 'Sustainer',
  kind: 'liquid',
  dry_mass_kg: 11.8,
  propellant_mass_kg: 10.7,
  liquid: {
    nominal_thrust_vac_N: 6000,
    isp_vac_s: 300,
    isp_sl_s: 270,
    mixture_ratio: 2.5,
    throttle: 1.0,
    throttle_policy: { mode: 'constant' },
  },
}

// ─────────────────────────────────────────────────────────────────────
// Base contract — null return on incomplete drafts
// ─────────────────────────────────────────────────────────────────────

describe('vehicleDraftToDesignSpec — base contract', () => {
  it('returns null when no frame has been entered', () => {
    const d = freshVehicleDraft()
    expect(vehicleDraftToDesignSpec(d)).toBeNull()
  })

  it('returns null when length_m is zero', () => {
    const d = freshDraftWithFrame()
    d.frame!.length_m = 0
    expect(vehicleDraftToDesignSpec(d)).toBeNull()
  })

  it('returns null when diameter_m is zero', () => {
    const d = freshDraftWithFrame()
    d.frame!.diameter_m = 0
    expect(vehicleDraftToDesignSpec(d)).toBeNull()
  })

  it('produces a complete DesignSpec when frame is valid', () => {
    const spec = vehicleDraftToDesignSpec(freshDraftWithFrame())
    expect(spec).not.toBeNull()
    expect(spec!.nose.length_m).toBeGreaterThan(0)
    expect(spec!.body.length_m).toBeGreaterThan(0)
    expect(spec!.body.diameter_m).toBe(0.13)
    expect(spec!.mass_dry_kg).toBeGreaterThan(0)
    expect(spec!.thrust_max_N).toBeGreaterThan(0)
    expect(spec!.burn_time_s).toBeGreaterThan(0)
  })

  it('total length (nose + body) matches the frame length', () => {
    const d = freshDraftWithFrame()
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.nose.length_m + spec.body.length_m).toBeCloseTo(
      d.frame!.length_m,
      6,
    )
  })
})

// ─────────────────────────────────────────────────────────────────────
// F1 — canard geometry wiring
// ─────────────────────────────────────────────────────────────────────

describe('F1 — canard geometry wiring', () => {
  it('leaves has_canard=false when finLocation is tail-only', () => {
    const d = freshDraftWithFrame()
    d.stages[0]!.finLocation = 'tail'
    d.stages[0]!.canardGeom = SAMPLE_CANARD
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.has_canard).toBe(false)
    expect(spec.fins_canard.count).toBe(0)
  })

  it('fails closed when canard topology has no canard geometry', () => {
    const d = freshDraftWithFrame()
    d.stages[0]!.finLocation = 'canard'
    d.stages[0]!.canardGeom = null
    expect(vehicleDraftToDesignSpec(d)).toBeNull()
  })

  it('forwards canard geometry verbatim when finLocation=canard', () => {
    const d = freshDraftWithFrame()
    d.stages[0]!.finLocation = 'canard'
    d.stages[0]!.canardGeom = SAMPLE_CANARD
    d.stages[0]!.finCount = 4
    const spec = vehicleDraftToDesignSpec(d)!

    expect(spec.has_canard).toBe(true)
    expect(spec.fins_tail.count).toBe(0)
    expect(spec.fins_canard.count).toBe(4)
    expect(spec.fins_canard.root_chord_m).toBe(SAMPLE_CANARD.root_chord_m)
    expect(spec.fins_canard.tip_chord_m).toBe(SAMPLE_CANARD.tip_chord_m)
    expect(spec.fins_canard.semi_span_m).toBe(SAMPLE_CANARD.span_m)
  })

  it('forwards canard geometry verbatim when finLocation=both', () => {
    const d = freshDraftWithFrame()
    d.stages[0]!.finLocation = 'both'
    d.stages[0]!.canardGeom = SAMPLE_CANARD
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.has_canard).toBe(true)
    expect(spec.fins_tail.count).toBe(4)
    expect(spec.fins_canard.semi_span_m).toBe(SAMPLE_CANARD.span_m)
  })

  it('emits exactly the physical fin sets named by finLocation', () => {
    for (const [finLocation, tailCount, canardCount] of [
      ['tail', 4, 0],
      ['canard', 0, 4],
      ['both', 4, 4],
    ] as const) {
      const d = freshDraftWithFrame()
      d.stages[0]!.finLocation = finLocation
      d.stages[0]!.canardGeom = finLocation === 'tail' ? null : SAMPLE_CANARD
      const spec = vehicleDraftToDesignSpec(d)!
      expect(spec.fins_tail.count, `${finLocation} tail count`).toBe(tailCount)
      expect(spec.fins_canard.count, `${finLocation} canard count`).toBe(
        canardCount,
      )
    }
  })

  it('positions canard from nose tip (total_length − position_from_tail)', () => {
    const d = freshDraftWithFrame() // length_m = 1.094
    d.stages[0]!.finLocation = 'canard'
    d.stages[0]!.canardGeom = SAMPLE_CANARD // position_from_tail_m = 0.85
    const spec = vehicleDraftToDesignSpec(d)!
    // Expected: 1.094 − 0.85 = 0.244 from nose tip.
    expect(spec.fins_canard.position_from_nose_m).toBeCloseTo(0.244, 6)
  })

  it('projects sweep_deg onto sweep_length_m via span × tan(sweep)', () => {
    const d = freshDraftWithFrame()
    d.stages[0]!.finLocation = 'canard'
    d.stages[0]!.canardGeom = SAMPLE_CANARD // sweep_deg = 25, span = 0.08
    const spec = vehicleDraftToDesignSpec(d)!
    const expected = 0.08 * Math.tan((25 * Math.PI) / 180)
    expect(spec.fins_canard.sweep_length_m).toBeCloseTo(expected, 6)
  })

  it('caps extreme sweep angles to avoid pathological tangents', () => {
    const wildCanard: CanardGeomSpec = {
      ...SAMPLE_CANARD,
      sweep_deg: 89, // tan(89°) ≈ 57 — would blow up otherwise
    }
    const fin = canardGeomToFinSet(wildCanard, 4, 1.0)
    // 80° cap → tan(80°) ≈ 5.67; sweep_length = 0.08 × 5.67 ≈ 0.453
    expect(fin.sweep_length_m).toBeLessThan(0.5)
    expect(Number.isFinite(fin.sweep_length_m)).toBe(true)
  })

  it('clamps negative dimensions to zero', () => {
    const negCanard: CanardGeomSpec = {
      ...SAMPLE_CANARD,
      root_chord_m: -0.1,
      tip_chord_m: -0.05,
      span_m: -0.02,
    }
    const fin = canardGeomToFinSet(negCanard, 4, 1.0)
    expect(fin.root_chord_m).toBe(0)
    expect(fin.tip_chord_m).toBe(0)
    expect(fin.semi_span_m).toBe(0)
  })
})

// ─────────────────────────────────────────────────────────────────────
// F2 — propulsion wiring
// ─────────────────────────────────────────────────────────────────────

describe('F2 — propulsion wiring', () => {
  it('uses T/W=3 fallback when no propulsion is set', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.stages[0]!.propulsion = null
    const spec = vehicleDraftToDesignSpec(d)!
    // mass_wet × G0 × 3 = 22.5 × 9.80665 × 3 ≈ 661.95 N
    expect(spec.thrust_max_N).toBeCloseTo(22.5 * G0 * 3.0, 3)
  })

  it('honours solid propulsion thrust + burn time verbatim', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.stages[0]!.propulsion = SAMPLE_SOLID_PROP
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.thrust_max_N).toBe(4500)
    expect(spec.burn_time_s).toBe(5.5)
  })

  it('derives liquid burn time from m_prop / m_dot (Isp × g0)', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.stages[0]!.propulsion = SAMPLE_LIQUID_PROP
    const spec = vehicleDraftToDesignSpec(d)!
    // m_prop = 22.5 − 11.8 = 10.7 kg
    // m_dot = 6000 / (300 × 9.80665) ≈ 2.040 kg/s
    // burn  = 10.7 / 2.040 ≈ 5.245 s
    expect(spec.thrust_max_N).toBe(6000)
    expect(spec.burn_time_s).toBeCloseTo(10.7 / (6000 / (300 * G0)), 4)
  })

  it('falls back to heuristic when solid propulsion has zero thrust', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.stages[0]!.propulsion = {
      ...SAMPLE_SOLID_PROP,
      solid: { nominal_thrust_N: 0, isp_s: 240, burn_time_s: 5 },
    }
    const spec = vehicleDraftToDesignSpec(d)!
    // Falls back to T/W=3 heuristic instead of using thrust=0.
    expect(spec.thrust_max_N).toBeGreaterThan(0)
    expect(spec.thrust_max_N).toBeCloseTo(22.5 * G0 * 3.0, 3)
  })

  it('falls back to heuristic for ramjet / scramjet (condition-dependent)', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.stages[0]!.propulsion = {
      name: 'Ramjet',
      kind: 'ramjet',
      dry_mass_kg: 11.8,
      propellant_mass_kg: 10.7,
    }
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.thrust_max_N).toBeCloseTo(22.5 * G0 * 3.0, 3)
  })

  it('extractPropulsionFromStage returns null for empty input', () => {
    expect(extractPropulsionFromStage(null, 10)).toBeNull()
    expect(extractPropulsionFromStage(undefined, 10)).toBeNull()
  })

  it('extractPropulsionFromStage handles each kind exhaustively', () => {
    expect(extractPropulsionFromStage(SAMPLE_SOLID_PROP, 10.7)).toEqual({
      thrust_N: 4500,
      burn_time_s: 5.5,
    })

    const liq = extractPropulsionFromStage(SAMPLE_LIQUID_PROP, 10.7)!
    expect(liq.thrust_N).toBe(6000)
    expect(liq.burn_time_s).toBeGreaterThan(0)

    const hybrid: StagePreviewInput = {
      name: 'Hybrid',
      kind: 'hybrid',
      dry_mass_kg: 11.8,
      propellant_mass_kg: 10.7,
      hybrid: {
        isp_vac_design_s: 280,
        isp_sl_design_s: 240,
        of_design: 2.0,
        regression_a_m_s: 1.5e-4,
        regression_n: 0.5,
        initial_port_radius_m: 0.05,
        grain_outer_radius_m: 0.15,
        grain_length_m: 1.0,
        max_ox_flow_kg_s: 0.5,
      },
    }
    const h = extractPropulsionFromStage(hybrid, 10.7)
    expect(h).not.toBeNull()
    expect(h!.thrust_N).toBeGreaterThan(0)
    expect(h!.burn_time_s).toBeGreaterThan(0)
  })

  it('returns null for liquid when propellant mass is missing', () => {
    expect(extractPropulsionFromStage(SAMPLE_LIQUID_PROP, 0)).toBeNull()
  })

  // ── J-R7.7.5.12 — Propellant-consistency clip on solid burn_time ──
  //
  // The composer lets the operator type any (thrust, Isp, burn_time)
  // triple. When the triple is inconsistent with the available
  // propellant mass (thrust × burn > Isp × g₀ × m_prop), the wizard's
  // C++ ballistic estimator faithfully integrates the inflated
  // impulse and produces a non-physical V_burnout. The adapter must
  // clip burn_time to the realized value to keep the WASM inputs
  // physical.
  //
  // @req SR-UX-PROPULSION-CLIP-001
  describe('extractPropulsionFromStage — solid propellant clip (J-R7.7.5.12)', () => {
    it('clips burn_time when operator exceeds propellant budget (Qabthah1 anchor)', () => {
      // Qabthah1-anchored regression: thrust=5000, Isp=248, burn=39,
      // m_prop=1.63. Realized burn = 1.63 / (5000/(248·g₀)) ≈ 0.794 s.
      const prop: StagePreviewInput = {
        name: 'Booster',
        kind: 'solid',
        dry_mass_kg: 11.11,
        propellant_mass_kg: 1.63,
        solid: { nominal_thrust_N: 5000, isp_s: 248, burn_time_s: 39 },
      }
      const out = extractPropulsionFromStage(prop, 1.63)!
      expect(out.thrust_N).toBe(5000)
      // Realized burn = m_prop · Isp · g₀ / thrust  (rocket equation symmetry).
      const expectedBurn = 1.63 / (5000 / (248 * G0))
      expect(out.burn_time_s).toBeCloseTo(expectedBurn, 6)
      expect(out.burn_time_s).toBeLessThan(1.0)
      expect(out.burn_time_s).toBeLessThan(39)
    })

    it('returns operator burn_time verbatim when within propellant budget', () => {
      // Consistent triple: thrust × burn ≤ Isp × g₀ × m_prop.
      // 4500 × 5.5 = 24,750 < 240 × 9.81 × 10.7 = 25,201.  No clip.
      expect(extractPropulsionFromStage(SAMPLE_SOLID_PROP, 10.7)).toEqual({
        thrust_N: 4500,
        burn_time_s: 5.5,
      })
    })

    it('falls back to operator burn_time when Isp = 0 (cannot compute ṁ)', () => {
      const prop: StagePreviewInput = {
        name: 'Booster',
        kind: 'solid',
        dry_mass_kg: 11.11,
        propellant_mass_kg: 1.63,
        solid: { nominal_thrust_N: 5000, isp_s: 0, burn_time_s: 39 },
      }
      const out = extractPropulsionFromStage(prop, 1.63)
      expect(out).toEqual({ thrust_N: 5000, burn_time_s: 39 })
    })

    it('falls back to operator burn_time when propellant mass = 0', () => {
      const out = extractPropulsionFromStage(SAMPLE_SOLID_PROP, 0)
      expect(out).toEqual({ thrust_N: 4500, burn_time_s: 5.5 })
    })

    it('Tsiolkovsky parity: clipped impulse equals Isp·g₀·m_prop', () => {
      // Physical correctness check: after clip, thrust × burn = Isp · g₀ · m_prop
      // (the propellant's full impulse budget, no more).
      const prop: StagePreviewInput = {
        name: 'Booster',
        kind: 'solid',
        dry_mass_kg: 11.11,
        propellant_mass_kg: 1.63,
        solid: { nominal_thrust_N: 5000, isp_s: 248, burn_time_s: 39 },
      }
      const out = extractPropulsionFromStage(prop, 1.63)!
      const realizedImpulse = out.thrust_N * out.burn_time_s
      const budget = 248 * G0 * 1.63
      expect(realizedImpulse).toBeCloseTo(budget, 6)
    })
  })
})

// ─────────────────────────────────────────────────────────────────────
// Backwards-compat — pre-J-R7.7.5.8 default flow still works
// ─────────────────────────────────────────────────────────────────────

describe('backwards compatibility — bare frame still produces a usable spec', () => {
  it('emits sensible defaults when stages / mass / propulsion are all empty', () => {
    const d = freshDraftWithFrame()
    // Strip away every operator input except the frame.
    d.stages = []
    d.massProperties = null
    const spec = vehicleDraftToDesignSpec(d)!

    expect(spec.has_canard).toBe(false)
    expect(spec.fins_tail.count).toBe(4)
    expect(spec.mass_dry_kg).toBeGreaterThan(0)
    expect(spec.thrust_max_N).toBeGreaterThan(0)
    expect(spec.burn_time_s).toBeGreaterThanOrEqual(1.0)
  })

  it('uses the liftoff stage geometry when the wizard has multiple stages', () => {
    const d = freshDraftWithFrame()
    d.stages = [
      freshStage({
        index: 1,
        name: 'Booster',
        finLocation: 'canard',
        canardGeom: SAMPLE_CANARD,
        finCount: 6,
      }),
      freshStage({
        index: 2,
        name: 'Sustainer',
        finLocation: 'tail',
        finCount: 3,
      }),
    ]
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.has_canard).toBe(true)
    expect(spec.fins_canard.count).toBe(6)
    expect(spec.fins_tail.count).toBe(0)
  })
})

// ─────────────────────────────────────────────────────────────────────
// J-R7.10.5 — Payload-mass wiring (F12 closure)
//
// The wizard's `PropulsionComposerPane` lets the operator type a
// payload mass (warhead / cargo) separate from the rocket's own
// dry / wet timeline. Pre-J-R7.10.5 this field was a local-only
// number that vanished on reload and was ignored by the
// design-feedback adapter, so the WASM `DesignSpec.mass_dry_kg` saw
// only the rocket's bare stack — producing T/W = 40, max-g = 42.6,
// and range = 4.4 km for a Qabthah1-class ATGM with a 158 kg
// payload that physically pulls T/W = 3.03, max-g ≈ 3, and range
// ≈ 0.04 km. F12 fault class.
//
// J-R7.PAYLOAD-REVERT (2026-06-28): payload_mass_kg is now METADATA
// ONLY. mass_dry_kg already includes the warhead (catalog convention),
// so payload_mass_kg is always sent as 0 to the C++ DesignSpec. The
// operator's mass_dry_kg (Page 1.6) must include the warhead.
//
// @req SR-DSN-PAYLOAD-WIRE-001 SR-RULE-15-ROOT-CAUSE-001
// ─────────────────────────────────────────────────────────────────────

describe('F12 — payload-mass wiring (J-R7.10.5)', () => {
  it('defaults payloadMassKg to null on a fresh draft', () => {
    const d = freshVehicleDraft()
    expect(d.payloadMassKg).toBeNull()
  })

  // J-R7.PAYLOAD-REVERT — payload_mass_kg is METADATA ONLY (always 0).
  // mass_dry_kg already includes the warhead; adding payload on top
  // would double-count it. These tests verify the TS adapter always
  // sends payload_mass_kg = 0 regardless of the draft value.

  it('reports payload_mass_kg = 0 and mass_dry_kg = vehicle dry when payloadMassKg is null', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.payloadMassKg = null
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.mass_dry_kg).toBeCloseTo(SAMPLE_MASS.dry.mass_kg, 6)
    expect(spec.payload_mass_kg).toBe(0)
  })

  it('reports payload_mass_kg = 0 when payloadMassKg is 0', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.payloadMassKg = 0
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.mass_dry_kg).toBeCloseTo(SAMPLE_MASS.dry.mass_kg, 6)
    expect(spec.payload_mass_kg).toBe(0)
  })

  it('payload_mass_kg is always 0 regardless of draft.payloadMassKg (metadata only)', () => {
    // payload_mass_kg is metadata only — mass_dry already includes the
    // warhead. The TS adapter always sends 0 to avoid double-counting.
    const d = freshDraftWithFrame()
    d.massProperties = {
      wet: { mass_kg: 12.74, cg_x_m: 0.6, inertia_kgm2: [0.5, 1.5, 1.5] },
      dry: { mass_kg: 11.11, cg_x_m: 0.55, inertia_kgm2: [0.4, 1.3, 1.3] },
    }
    d.payloadMassKg = 158
    const spec = vehicleDraftToDesignSpec(d)!
    // mass_dry_kg is the vehicle dry mass (warhead included).
    expect(spec.mass_dry_kg).toBeCloseTo(11.11, 6)
    // payload_mass_kg is always 0 (metadata only, not summed).
    expect(spec.payload_mass_kg).toBe(0)
    // Propellant stays untouched.
    expect(spec.mass_propellant_kg).toBeCloseTo(12.74 - 11.11, 6)
    // The C++ total_mass_kg(spec, 1.0) will see 11.11 + 0 + 1.63 = 12.74.
    const totalLiftoff =
      spec.mass_dry_kg + spec.payload_mass_kg + spec.mass_propellant_kg
    expect(totalLiftoff).toBeCloseTo(12.74, 4)
  })

  it('keeps mass_propellant_kg independent of payload', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.payloadMassKg = 50
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.mass_propellant_kg).toBeCloseTo(
      SAMPLE_MASS.wet.mass_kg - SAMPLE_MASS.dry.mass_kg,
      6,
    )
    // payload is metadata only; always 0.
    expect(spec.payload_mass_kg).toBe(0)
    expect(spec.mass_dry_kg).toBeCloseTo(SAMPLE_MASS.dry.mass_kg, 6)
  })

  it('clamps negative payload to zero (defensive)', () => {
    const d = freshDraftWithFrame()
    d.massProperties = SAMPLE_MASS
    d.payloadMassKg = -10
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.mass_dry_kg).toBeCloseTo(SAMPLE_MASS.dry.mass_kg, 6)
    expect(spec.payload_mass_kg).toBe(0)
  })

  it('payload_mass_kg = 0 even without massProperties (frame heuristic path)', () => {
    // Frame-only heuristic path: vehicle_dry from frame volume, payload
    // is metadata only (always 0). Guards the catalog-clone path.
    const d = freshDraftWithFrame()
    d.massProperties = null
    d.payloadMassKg = 25
    const spec = vehicleDraftToDesignSpec(d)!
    // Frame-volume heuristic: max(1.0, L × d × 300) = max(1, 1.094 × 0.13 × 300) ≈ 42.67 kg
    const heuristicVehicleDry = Math.max(1.0, 1.094 * 0.13 * 300)
    expect(spec.mass_dry_kg).toBeCloseTo(heuristicVehicleDry, 3)
    expect(spec.payload_mass_kg).toBe(0)
  })

  it('Qabthah1 anchor — mass_dry includes warhead, payload = 0', () => {
    // End-to-end physics anchor: mass_dry includes the warhead.
    // The operator sets mass_dry = 170 kg (12 structure + 158 warhead).
    // payload_mass_kg = 0 (metadata only). total_mass_kg(spec, 1.0) =
    // 170 + 0 + 4 = 174 → T/W = 5000/(174·g₀) ≈ 2.93.
    const d = freshDraftWithFrame()
    d.massProperties = {
      wet: { mass_kg: 174.0, cg_x_m: 0.6, inertia_kgm2: [0.5, 1.5, 1.5] },
      dry: { mass_kg: 170.0, cg_x_m: 0.55, inertia_kgm2: [0.4, 1.3, 1.3] },
    }
    d.payloadMassKg = 158 // ignored — metadata only
    d.stages[0]!.propulsion = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 170.0,
      propellant_mass_kg: 4.0,
      solid: { nominal_thrust_N: 5000, isp_s: 248, burn_time_s: 6 },
    }
    const spec = vehicleDraftToDesignSpec(d)!
    // Mass contract (mass_dry includes warhead, payload = 0):
    expect(spec.mass_dry_kg).toBeCloseTo(170.0, 4)
    expect(spec.payload_mass_kg).toBe(0)
    expect(spec.mass_propellant_kg).toBeCloseTo(4.0, 4)
    // Total at liftoff (what total_mass_kg(spec, 1.0) returns in WASM):
    const total =
      spec.mass_dry_kg + spec.payload_mass_kg + spec.mass_propellant_kg
    expect(total).toBeCloseTo(174.0, 4)
    // Implied T/W (what the WASM T/W estimator returns):
    const tw = spec.thrust_max_N / (total * G0)
    expect(tw).toBeGreaterThan(2.5)
    expect(tw).toBeLessThan(3.5)
  })
})

// ─────────────────────────────────────────────────────────────────────
// GAP-26 — multi-stage liftoff propulsion wiring
// ─────────────────────────────────────────────────────────────────────

describe('GAP-26 — multi-stage liftoff propulsion wiring', () => {
  const boosterProp: StagePreviewInput = {
    name: 'Booster',
    kind: 'solid',
    dry_mass_kg: 100,
    propellant_mass_kg: 200,
    solid: { nominal_thrust_N: 20_000, isp_s: 250, burn_time_s: 30 },
  }
  const sustainerProp: StagePreviewInput = {
    name: 'Sustainer',
    kind: 'solid',
    dry_mass_kg: 50,
    propellant_mass_kg: 30,
    solid: { nominal_thrust_N: 5_200, isp_s: 250, burn_time_s: 15 },
  }

  function twoStageDraft(): VehicleDraft {
    const d = freshDraftWithFrame()
    d.stages = [
      freshStage({
        index: 1,
        name: 'Booster',
        propulsion: boosterProp,
        finCount: 4,
      }),
      freshStage({
        index: 2,
        name: 'Sustainer',
        propulsion: sustainerProp,
        finCount: 3,
      }),
    ]
    return d
  }

  it('liftoffPropulsionStage picks the first powered stage', () => {
    const d = twoStageDraft()
    expect(liftoffPropulsionStage(d)?.name).toBe('Booster')
  })

  it('liftoffMassFromDraft sums stack wet/dry across stages', () => {
    const anchors = liftoffMassFromDraft(twoStageDraft())
    expect(anchors.wetKg).toBeCloseTo(380, 6)
    expect(anchors.dryKg).toBeCloseTo(150, 6)
    expect(anchors.boosterPropKg).toBeCloseTo(200, 6)
  })

  it('liftoffMassFromDraft uses the intact record for configuration snapshots', () => {
    const d = twoStageDraft()
    d.stageMassSemantics = 'configuration_snapshots'
    d.stages[0]!.propulsion = {
      ...boosterProp,
      dry_mass_kg: 204.64245,
      propellant_mass_kg: 416.748,
    }
    d.stages[1]!.propulsion = {
      ...sustainerProp,
      kind: 'coast',
      dry_mass_kg: 107.745184,
      propellant_mass_kg: 0,
    }

    const anchors = liftoffMassFromDraft(d)

    // Raj v4 M_char(): record zero is already the intact 621.39045 kg
    // vehicle. Adding the 107.745184 kg post-separation record is forbidden.
    expect(anchors.wetKg).toBeCloseTo(621.39045, 9)
    expect(anchors.dryKg).toBeCloseTo(204.64245, 9)
    expect(anchors.boosterPropKg).toBeCloseTo(416.748, 9)
  })

  it('uses booster thrust + burn, not sustainer/catalog motor', () => {
    const spec = vehicleDraftToDesignSpec(twoStageDraft())!
    expect(spec.thrust_max_N).toBe(20_000)
    // Propellant-consistency clip (J-R7.7.5.12) caps burn to m_prop / ṁ.
    expect(spec.burn_time_s).toBeCloseTo(24.516625, 3)
    const tw = spec.thrust_max_N / ((100 + 200 + 50 + 30) * G0)
    expect(tw).toBeGreaterThan(5)
    expect(tw).toBeLessThan(6)
  })

  it('booster thrust edits recompute immediately (not frozen on sustainer)', () => {
    const d = twoStageDraft()
    d.stages[0]!.propulsion = {
      ...boosterProp,
      solid: { ...boosterProp.solid!, nominal_thrust_N: 30_000 },
    }
    const spec = vehicleDraftToDesignSpec(d)!
    expect(spec.thrust_max_N).toBe(30_000)
    const tw = spec.thrust_max_N / (380 * G0)
    expect(tw).toBeCloseTo(30_000 / (380 * G0), 3)
  })

  it('fin geometry follows the liftoff stage, not the terminal stage', () => {
    const spec = vehicleDraftToDesignSpec(twoStageDraft())!
    expect(spec.fins_tail.count).toBe(4)
  })
})

// ─────────────────────────────────────────────────────────────────────
// GAP-25 — composer preview burn matches constraint-badge burn
// ─────────────────────────────────────────────────────────────────────

describe('GAP-25 — physics-limited burn parity (composer vs constraint badge)', () => {
  it('two-stage: badge shows liftoff realized burn (~29 s), not sustainer requested (30 s)', () => {
    const boosterProp: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 100,
      propellant_mass_kg: 118.3,
      solid: { nominal_thrust_N: 10_000, isp_s: 250, burn_time_s: 30 },
    }
    const sustainerProp: StagePreviewInput = {
      name: 'Sustainer',
      kind: 'solid',
      dry_mass_kg: 50,
      propellant_mass_kg: 30,
      solid: { nominal_thrust_N: 5_000, isp_s: 250, burn_time_s: 30 },
    }
    const d = freshDraftWithFrame()
    d.stages = [
      freshStage({
        index: 1,
        name: 'Booster',
        propulsion: boosterProp,
        finCount: 4,
      }),
      freshStage({
        index: 2,
        name: 'Sustainer',
        propulsion: sustainerProp,
        finCount: 3,
      }),
    ]

    const previewBurn = realizedSolidBurnTimeS(10_000, 250, 30, 118.3)
    const spec = vehicleDraftToDesignSpec(d)!

    expect(previewBurn).toBeCloseTo(29.0, 1)
    expect(spec.burn_time_s).toBeCloseTo(previewBurn, 6)
    expect(spec.burn_time_s).toBeLessThan(30)
  })

  it('single-stage: extractPropulsionFromStage matches Python clip helper', () => {
    const prop: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 100,
      propellant_mass_kg: 118.3,
      solid: { nominal_thrust_N: 10_000, isp_s: 250, burn_time_s: 30 },
    }
    const pyParity = realizedSolidBurnTimeS(10_000, 250, 30, 118.3)
    const tsOut = extractPropulsionFromStage(prop, 118.3)!
    expect(tsOut.burn_time_s).toBeCloseTo(pyParity, 12)
    expect(tsOut.burn_time_s).toBeCloseTo(29.0, 1)
  })
})
