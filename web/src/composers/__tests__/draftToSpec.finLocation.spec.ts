/**
 * GAPS §1 — finLocation round-trip tests for draftToSpec / specToDraft.
 *
 * Exercises the truth table:
 *
 *   finLocation     │ tailFins │ canardFins
 *   ────────────────┼──────────┼───────────
 *   tail (default)  │ present  │ null
 *   canard          │ null     │ present
 *   both            │ present  │ present
 *
 * Plus a draft → spec → draft round-trip to confirm specToDraft can recover
 * the location from the emitted fin sets.
 */
import { describe, expect, it } from 'vitest'

import { vehicleDraftToSpec } from '../draftToSpec'
import { vehicleDraftFromSpec } from '../specToDraft'
import { buildRocket, disposeRocket, isLiftingBodyFamily } from '../buildRocket'
import { freshVehicleDraft, makeFreshStage } from '@/types/vehicle'
import type { SlotMeta } from '../applyParts'
import type { FinLocation, StageSpec, VehicleDraft } from '@/types/vehicle'

function draftWithFinLocation(loc: FinLocation): VehicleDraft {
  const d = freshVehicleDraft()
  d.name = 'TestRocket'
  d.frame = {
    length_m: 2.0,
    diameter_m: 0.15,
    finenessRatio: 2.0 / 0.15,
    wallThicknessMm: 2.0,
  }
  const stage: StageSpec = {
    index: 1,
    name: 'Booster',
    finConfig: 'X',
    finCount: 4,
    finLocation: loc,
  }
  d.stages = [stage]
  return d
}

function cylinderMeshCount(
  group: ReturnType<typeof buildRocket>['group'],
): number {
  let n = 0
  group.traverse((o) => {
    const mesh = o as { isMesh?: boolean; geometry?: { type?: string } }
    if (mesh.isMesh && mesh.geometry?.type === 'CylinderGeometry') n += 1
  })
  return n
}

function slotsOf(group: ReturnType<typeof buildRocket>['group']): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta) out.push(meta)
  })
  return out
}

describe('draftToSpec — finLocation truth table (GAPS §1.3)', () => {
  it('finLocation=tail emits tailFins only', () => {
    const spec = vehicleDraftToSpec(draftWithFinLocation('tail'))
    expect(spec).not.toBeNull()
    expect(spec!.fin_location).toBe('tail')
    expect(spec!.tailFins).not.toBeNull()
    expect(spec!.canardFins).toBeNull()
  })

  it('finLocation=canard emits canardFins only', () => {
    const spec = vehicleDraftToSpec(draftWithFinLocation('canard'))
    expect(spec).not.toBeNull()
    expect(spec!.fin_location).toBe('canard')
    expect(spec!.tailFins).toBeNull()
    expect(spec!.canardFins).not.toBeNull()
  })

  it('finLocation=both emits BOTH tailFins and canardFins', () => {
    const spec = vehicleDraftToSpec(draftWithFinLocation('both'))
    expect(spec).not.toBeNull()
    expect(spec!.fin_location).toBe('both')
    expect(spec!.tailFins).not.toBeNull()
    expect(spec!.canardFins).not.toBeNull()
  })

  it('canardFins are positioned forward (closer to nose) than tailFins', () => {
    const spec = vehicleDraftToSpec(draftWithFinLocation('both'))
    expect(spec).not.toBeNull()
    // position_from_tail_m measures distance from the aft end. Canards live
    // far forward → larger position_from_tail_m than tail fins (≈0).
    expect(spec!.canardFins!.position_from_tail_m).toBeGreaterThan(
      spec!.tailFins!.position_from_tail_m,
    )
  })

  it('canardFins inherit finCount from the stage', () => {
    const draft = draftWithFinLocation('canard')
    draft.stages[0].finCount = 6
    const spec = vehicleDraftToSpec(draft)
    expect(spec!.canardFins!.count).toBe(6)
  })

  it('canardFins have smaller chord+span than tail fins (control vs lift)', () => {
    const spec = vehicleDraftToSpec(draftWithFinLocation('both'))
    expect(spec).not.toBeNull()
    // Canards trade lift for control authority — spec emits ~50–60 % of the
    // tail-fin envelope to keep CP shift moderate.
    expect(spec!.canardFins!.span_m).toBeLessThan(spec!.tailFins!.span_m)
  })

  it('preserves HGV family metadata so the wizard preview uses the lifting-body silhouette', () => {
    const draft = draftWithFinLocation('tail')
    draft.name = 'HGV DART variant'
    draft.family = 'hypersonic_glide_vehicle'
    draft.cloneSource = 'dart_lite'

    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!._v2?.meta?.family).toBe('hypersonic_glide_vehicle')
    expect(isLiftingBodyFamily(spec!)).toBe(true)

    const built = buildRocket(spec!)
    try {
      expect(cylinderMeshCount(built.group)).toBe(0)
    } finally {
      disposeRocket(built.group)
    }
  })

  it('keeps anti-tank catalog clones on the catalog nose profile instead of the generic ogive', () => {
    const draft = draftWithFinLocation('tail')
    draft.name = 'Brimstone variant'
    draft.family = 'anti_tank_atgm'
    draft.cloneSource = 'brimstone_lite'
    draft.frame = {
      length_m: 1.8,
      diameter_m: 0.18,
      finenessRatio: 10,
      wallThicknessMm: 2.0,
    }

    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.nose.type).toBe('conical')
    expect(spec!.nose.length_m).toBeCloseTo(1.8 * 0.12, 9)
    expect(spec!.body.length_m).toBeCloseTo(1.8 - 1.8 * 0.12, 9)
    expect(spec!._v2?.meta?.family).toBe('anti_tank_atgm')
  })

  it('treats authored final-stage length as including the nose/payload section', () => {
    const draft = draftWithFinLocation('tail')
    draft.name = 'Qabthah1 variant'
    draft.family = 'anti_tank_atgm'
    draft.cloneSource = 'Qabthah1'
    draft.frame = {
      length_m: 1.094,
      diameter_m: 0.13,
      finenessRatio: 1.094 / 0.13,
      wallThicknessMm: 2.0,
    }

    const booster = makeFreshStage(1)
    const sustainer = makeFreshStage(2)
    booster.length_m = 0.547
    sustainer.length_m = 0.547
    draft.stages = [booster, sustainer]

    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.midBodyFins).toBeNull()
    expect(spec!.stage_geometries).toHaveLength(2)

    const [boosterGeom, sustainerGeom] = spec!.stage_geometries!
    expect(spec!.nose.length_m).toBeCloseTo(0.1094, 6)
    expect(boosterGeom.length_m).toBeCloseTo(0.547, 6)
    expect(sustainerGeom.length_m).toBeCloseTo(0.547 - spec!.nose.length_m, 6)
    expect(boosterGeom.length_m + sustainerGeom.length_m).toBeCloseTo(
      spec!.body.length_m,
      6,
    )
    expect(
      boosterGeom.length_m + sustainerGeom.length_m + spec!.nose.length_m,
    ).toBeCloseTo(spec!.ref_length_m, 6)

    const built = buildRocket(spec!)
    try {
      expect(built.metadata.total_length_m).toBeCloseTo(1.094, 6)
      expect(built.metadata.body_length_m).toBeCloseTo(spec!.body.length_m, 6)
    } finally {
      disposeRocket(built.group)
    }
  })

  it('renders two-stage configuration snapshots without duplicating one shared fin set', () => {
    const draft = draftWithFinLocation('canard')
    draft.frame = {
      length_m: 4.188,
      diameter_m: 0.397,
      finenessRatio: 4.188 / 0.397,
      wallThicknessMm: 2,
    }
    const intact = {
      ...makeFreshStage(1),
      name: 'Booster',
      length_m: 4.188,
      finLocation: 'canard' as const,
      finSetId: 'warhead_control_fins',
    }
    const warhead = {
      ...makeFreshStage(2),
      name: 'Warhead',
      length_m: 1.567,
      finLocation: 'tail' as const,
      finSetId: 'warhead_control_fins',
    }
    draft.stages = [intact, warhead]

    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.canardFins).not.toBeNull()
    expect(spec!.tailFins).toBeNull()
    expect(spec!.stage_geometries).toHaveLength(2)
    const [boosterSegment, upperSegment] = spec!.stage_geometries!
    expect(boosterSegment.length_m).toBeCloseTo(4.188 - 1.567, 6)
    expect(
      boosterSegment.length_m +
        upperSegment.length_m +
        spec!.nose.length_m,
    ).toBeCloseTo(4.188, 6)
    expect(boosterSegment.fin_set_id).toBe('warhead_control_fins')
    expect(upperSegment.fin_set_id).toBe('warhead_control_fins')
    expect(boosterSegment.fin_location_kind).toBe('canard')
    expect(upperSegment.fin_location_kind).toBe('tail')
    expect(boosterSegment.fins).toBeNull()
    expect(boosterSegment.canardFins).toBeNull()
    expect(upperSegment.fins).toBeNull()
    expect(upperSegment.canardFins).toBeNull()

    const built = buildRocket(spec!)
    try {
      const physicalFinSlots = slotsOf(built.group).filter(
        (slot) => slot.slot === 'canardFins' || slot.slot === 'tailFins',
      )
      expect(physicalFinSlots).toHaveLength(4)
      expect(new Set(physicalFinSlots.map((slot) => slot.axialBase)).size).toBe(1)
      expect(physicalFinSlots.every((slot) => slot.slot === 'canardFins')).toBe(
        true,
      )
    } finally {
      disposeRocket(built.group)
    }
  })

  it('renders a Page 1.2 authored wing as live-preview mid-body fins', () => {
    const draft = draftWithFinLocation('tail')
    draft.frame = {
      length_m: 1.2,
      diameter_m: 0.155,
      finenessRatio: 1.2 / 0.155,
      wallThicknessMm: 17.7,
      wingSet: {
        count: 4,
        root_chord_m: 0.48,
        tip_chord_m: 0.24,
        span_m: 0.279,
        sweep_deg: 25,
        position_from_nose_m: 0.6,
        incidence_deg: 0,
      },
    }

    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.midBodyFins).not.toBeNull()
    expect(spec!.midBodyFins!.count).toBe(4)
    expect(spec!.midBodyFins!.root_chord_m).toBeCloseTo(0.48, 9)
    expect(spec!.midBodyFins!.tip_chord_m).toBeCloseTo(0.24, 9)
    expect(spec!.midBodyFins!.span_m).toBeCloseTo(0.279 / 2, 9)
    expect(spec!.midBodyFins!.sweep_deg).toBe(25)
    expect(spec!.midBodyFins!.position_from_tail_m).toBeCloseTo(0.6, 9)

    const built = buildRocket(spec!)
    try {
      const wingSlots = slotsOf(built.group).filter(
        (s) => s.slot === 'midBodyFins',
      )
      expect(wingSlots).toHaveLength(4)
      for (const slot of wingSlots) {
        expect(slot.partId).toBe('wing_spar')
        expect(slot.axialLength).toBeCloseTo(0.48, 9)
      }
    } finally {
      disposeRocket(built.group)
    }
  })

  it('lets an authored wing override catalog-family wing heuristics', () => {
    const draft = draftWithFinLocation('tail')
    draft.family = 'cruise_missile'
    draft.cloneSource = 'tomahawk_lite'
    draft.frame = {
      length_m: 5,
      diameter_m: 0.52,
      finenessRatio: 5 / 0.52,
      wallThicknessMm: 3,
      wingSet: {
        count: 2,
        root_chord_m: 0.77,
        tip_chord_m: 0.31,
        span_m: 1.8,
        sweep_deg: 12,
        position_from_nose_m: 2.1,
        incidence_deg: 0,
      },
    }

    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.midBodyFins).not.toBeNull()
    expect(spec!.midBodyFins!.root_chord_m).toBeCloseTo(0.77, 9)
    expect(spec!.midBodyFins!.tip_chord_m).toBeCloseTo(0.31, 9)
    expect(spec!.midBodyFins!.span_m).toBeCloseTo(0.9, 9)
    expect(spec!.midBodyFins!.sweep_deg).toBe(12)
    expect(spec!.midBodyFins!.roll_phase_rad).toBe(0)
  })
})

describe('draftToSpec — canardGeom verbatim pass-through (GAPS §5.1)', () => {
  it('honours user-provided canard dimensions instead of the 40–60 % heuristic', () => {
    const draft = draftWithFinLocation('canard')
    draft.stages[0].canardGeom = {
      root_chord_m: 0.077,
      tip_chord_m: 0.041,
      span_m: 0.123,
      sweep_deg: 33,
      thickness_m: 0.0051,
      position_from_tail_m: 1.234,
    }
    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.canardFins).not.toBeNull()
    expect(spec!.canardFins!.root_chord_m).toBeCloseTo(0.077, 9)
    expect(spec!.canardFins!.tip_chord_m).toBeCloseTo(0.041, 9)
    expect(spec!.canardFins!.span_m).toBeCloseTo(0.123, 9)
    expect(spec!.canardFins!.sweep_deg).toBeCloseTo(33, 9)
    expect(spec!.canardFins!.thickness_m).toBeCloseTo(0.0051, 9)
    expect(spec!.canardFins!.position_from_tail_m).toBeCloseTo(1.234, 9)
  })

  it('falls back to the heuristic when canardGeom is null', () => {
    const draft = draftWithFinLocation('canard')
    // canardGeom is undefined / null → legacy heuristic path.
    const spec = vehicleDraftToSpec(draft)
    expect(spec).not.toBeNull()
    expect(spec!.canardFins).not.toBeNull()
    // Heuristic always picks 0.6 × diameter for span.
    expect(spec!.canardFins!.span_m).toBeCloseTo(0.15 * 0.6, 9)
  })

  it('ignores canardGeom when finLocation === tail', () => {
    const draft = draftWithFinLocation('tail')
    // Setting canardGeom on a tail-only stage must NOT materialise a
    // canardFins block — finLocation is the sole gatekeeper.
    draft.stages[0].canardGeom = {
      root_chord_m: 0.1,
      tip_chord_m: 0.05,
      span_m: 0.1,
      sweep_deg: 20,
      thickness_m: 0.003,
      position_from_tail_m: 1.0,
    }
    const spec = vehicleDraftToSpec(draft)
    expect(spec!.canardFins).toBeNull()
  })

  it('honours canardGeom for finLocation === both as well', () => {
    const draft = draftWithFinLocation('both')
    draft.stages[0].canardGeom = {
      root_chord_m: 0.055,
      tip_chord_m: 0.022,
      span_m: 0.09,
      sweep_deg: 15,
      thickness_m: 0.004,
      position_from_tail_m: 1.5,
    }
    const spec = vehicleDraftToSpec(draft)
    expect(spec!.canardFins!.root_chord_m).toBeCloseTo(0.055, 9)
    expect(spec!.canardFins!.span_m).toBeCloseTo(0.09, 9)
    // Tail fins unaffected by the canardGeom patch.
    expect(spec!.tailFins).not.toBeNull()
  })
})

describe('specToDraft — finLocation recovered from fin sets (GAPS §1.3)', () => {
  it('round-trips tail layout', () => {
    const original = draftWithFinLocation('tail')
    const spec = vehicleDraftToSpec(original)!
    const recovered = vehicleDraftFromSpec({
      ...spec,
      id: 'test',
      name: 'TestRocket',
    })
    expect(recovered.stages[0].finLocation).toBe('tail')
  })

  it('round-trips canard layout', () => {
    const original = draftWithFinLocation('canard')
    const spec = vehicleDraftToSpec(original)!
    const recovered = vehicleDraftFromSpec({
      ...spec,
      id: 'test',
      name: 'TestRocket',
    })
    expect(recovered.stages[0].finLocation).toBe('canard')
  })

  it('round-trips both layout', () => {
    const original = draftWithFinLocation('both')
    const spec = vehicleDraftToSpec(original)!
    const recovered = vehicleDraftFromSpec({
      ...spec,
      id: 'test',
      name: 'TestRocket',
    })
    expect(recovered.stages[0].finLocation).toBe('both')
  })
})
