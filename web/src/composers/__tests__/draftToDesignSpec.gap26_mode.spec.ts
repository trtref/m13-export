// SPDX-License-Identifier: Apache-2.0
//
// GAP-26 (mode-aware) — the design-constraint badges (T/W, max-g, burn)
// MUST track the same thrust source the ΔV composer shows, for EVERY
// propulsion mode — not just the manual scalar.
//
// Founding bug: raising a multi-stage booster's thrust via the operator
// thrust TABLE (or an uploaded CSV) moved the ΔV composer instantly, but
// the badges froze on the stale/catalog `solid.nominal_thrust_N`. The
// values matched neither the old nor the new thrust (they were pinned to
// the catalog scalar). Converting to a single stage "fixed" it only
// because fresh single-stage authoring lands in MANUAL mode, where the
// badge already read the edited scalar.
//
// Root cause: `extractPropulsionFromStage` read only the manual scalar,
// ignoring `propulsion_mode` / `operator_thrust_curve` / dual-thrust —
// while the backend `preview_propulsion` (the ΔV source) is mode-aware.
//
// @req SR-UX-045 SR-DSN-PROP-WIRE-001
import { describe, expect, it } from 'vitest'
import {
  vehicleDraftToDesignSpec,
  extractPropulsionFromStage,
} from '../draftToDesignSpec'
import { integrateOperatorThrustCurve } from '@/lib/operatorThrustCurve'
import { freshVehicleDraft } from '@/types/vehicle'
import type { StageSpec, VehicleDraft } from '@/types/vehicle'
import type { StagePreviewInput } from '@/api/propulsionPreview'

const G0 = 9.80665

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

function draftWithFrame(): VehicleDraft {
  const d = freshVehicleDraft()
  d.frame = {
    length_m: 3.0,
    diameter_m: 0.2,
    finenessRatio: 15,
    wallThicknessMm: 2.0,
  }
  return d
}

// A booster authored via the operator thrust TABLE: the impulse-avg of the
// table is ~20 kN, but the stale manual scalar is still the pre-edit /
// catalog 5.2 kN. This is what "upload a thrust CSV" or "edit the operator
// thrust table" produces in the composer.
const PLATEAU_20KN = [
  { t_s: 0, thrust_N: 0 },
  { t_s: 0.05, thrust_N: 20_000 },
  { t_s: 2.0, thrust_N: 20_000 },
  { t_s: 2.05, thrust_N: 0 },
]

function tableBooster(): StagePreviewInput {
  return {
    name: 'Booster',
    kind: 'solid',
    dry_mass_kg: 60,
    propellant_mass_kg: 40,
    solid: { nominal_thrust_N: 5_200, isp_s: 250, burn_time_s: 30 },
    propulsion_mode: 'table',
    thrust_profile_source: 'operator_table',
    operator_thrust_curve: PLATEAU_20KN.map((p) => ({ ...p })),
  }
}

const sustainer: StagePreviewInput = {
  name: 'Sustainer',
  kind: 'solid',
  dry_mass_kg: 10,
  propellant_mass_kg: 4,
  solid: { nominal_thrust_N: 1_000, isp_s: 250, burn_time_s: 8 },
}

describe('GAP-26 mode-aware — table mode (founding freeze)', () => {
  it('badge thrust follows the operator table, not the stale scalar', () => {
    const r = extractPropulsionFromStage(tableBooster(), 40)!
    const truth = integrateOperatorThrustCurve(PLATEAU_20KN)!
    expect(r.thrust_N).toBeCloseTo(truth.avg_thrust_N, 6)
    // Explicitly NOT the frozen catalog scalar.
    expect(r.thrust_N).not.toBeCloseTo(5_200, 0)
    expect(r.thrust_N).toBeGreaterThan(18_000)
  })

  it('badge burn follows the table span, not the stale 30 s scalar', () => {
    const r = extractPropulsionFromStage(tableBooster(), 40)!
    expect(r.burn_time_s).toBeCloseTo(2.05, 6)
    expect(r.burn_time_s).not.toBeCloseTo(30, 0)
  })

  it('multi-stage T/W responds to a table edit (was frozen)', () => {
    const d = draftWithFrame()
    d.stages = [
      freshStage({ index: 1, name: 'Booster', propulsion: tableBooster() }),
      freshStage({ index: 2, name: 'Sustainer', propulsion: sustainer }),
    ]
    const spec = vehicleDraftToDesignSpec(d)!
    const stackMass = 60 + 40 + 10 + 4
    const tw = spec.thrust_max_N / (stackMass * G0)
    // ~20 kN over 114 kg stack ≈ 17.9 — the operator's edit now reaches
    // the badge (pre-fix it froze at 5.2 kN → T/W ≈ 4.6).
    expect(tw).toBeGreaterThan(15)
    // Sanity: the frozen scalar would have produced a far lower T/W.
    expect(5_200 / (stackMass * G0)).toBeLessThan(6)
  })

  it('single-stage and multi-stage table boosters both respond (no mode gap)', () => {
    const single = draftWithFrame()
    single.stages = [
      freshStage({ index: 1, name: 'Booster', propulsion: tableBooster() }),
    ]
    const multi = draftWithFrame()
    multi.stages = [
      freshStage({ index: 1, name: 'Booster', propulsion: tableBooster() }),
      freshStage({ index: 2, name: 'Sustainer', propulsion: sustainer }),
    ]
    // Both grade the booster's table thrust — the ONLY difference is the
    // T/W denominator (single vs summed-stack mass), never the thrust.
    expect(vehicleDraftToDesignSpec(single)!.thrust_max_N).toBeCloseTo(
      vehicleDraftToDesignSpec(multi)!.thrust_max_N,
      6,
    )
  })

  it('the badge + composer integrate the SAME table (Rule #23 convergence)', () => {
    const badge = extractPropulsionFromStage(tableBooster(), 40)!
    const composer = integrateOperatorThrustCurve(PLATEAU_20KN)!
    expect(badge.thrust_N).toBeCloseTo(composer.avg_thrust_N, 9)
    expect(badge.burn_time_s).toBeCloseTo(composer.burn_time_s, 9)
  })

  it('an invalid table falls back to the manual scalar (defensive)', () => {
    const bad = tableBooster()
    bad.operator_thrust_curve = [{ t_s: 0, thrust_N: 100 }] // < 2 samples
    const r = extractPropulsionFromStage(bad, 40)!
    expect(r.thrust_N).toBe(5_200) // manual scalar fallback
  })
})

describe('GAP-26 mode-aware — dual-thrust SRM', () => {
  it('badge thrust = impulse-weighted average of boost + sustain', () => {
    const dual: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 60,
      propellant_mass_kg: 40,
      solid: {
        nominal_thrust_N: 5_000, // ignored when dual_thrust is on
        isp_s: 240,
        burn_time_s: 30,
        dual_thrust: true,
        boost_thrust_N: 30_000,
        boost_duration_s: 1.0,
        sustain_thrust_N: 5_000,
        sustain_duration_s: 10.0,
      },
    }
    // impulse = 30000*1 + 5000*10 = 80000 N·s over 11 s → avg ≈ 7272.7 N.
    const r = extractPropulsionFromStage(dual, 40)!
    expect(r.thrust_N).toBeCloseTo(80_000 / 11, 3)
    expect(r.thrust_N).not.toBeCloseTo(5_000, 0) // not the single scalar
  })
})

describe('GAP-26 mode-aware — curve + manual regressions', () => {
  it('curve mode reads the CSV-seeded scalar (documented catalog mirror)', () => {
    // In curve mode the scalar nominal_thrust_N / burn_time_s are seeded
    // from the catalog CSV at hydration and are non-editable, so the badge
    // legitimately mirrors that catalog value (no async CSV fetch here).
    const curveStage: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 60,
      propellant_mass_kg: 400, // ample propellant → no burn clip
      solid: { nominal_thrust_N: 8_800, isp_s: 250, burn_time_s: 4.77 },
      propulsion_mode: 'curve',
      thrust_curve_ref: 'Qabthah1/thrust_curve.csv',
    }
    const r = extractPropulsionFromStage(curveStage, 400)!
    expect(r.thrust_N).toBe(8_800)
    expect(r.burn_time_s).toBeCloseTo(4.77, 6)
  })

  it('manual mode still honors the scalar (no regression)', () => {
    const manual: StagePreviewInput = {
      name: 'Booster',
      kind: 'solid',
      dry_mass_kg: 60,
      propellant_mass_kg: 400,
      solid: { nominal_thrust_N: 12_345, isp_s: 250, burn_time_s: 10 },
      propulsion_mode: 'manual',
    }
    const r = extractPropulsionFromStage(manual, 400)!
    expect(r.thrust_N).toBe(12_345)
    expect(r.burn_time_s).toBeCloseTo(10, 6)
  })
})
