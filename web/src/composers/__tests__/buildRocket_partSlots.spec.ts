// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_partSlots.spec.ts
//
// J-PARTS.S3 — buildRocket tags the right replaceable slots with the right
// part ids + spec-driven dimensions (PARAMETRIC_PARTS_LIBRARY_PLAN.md §5).
//
// These are the Rule #85 contracts the enhancement engine relies on:
//   * the nose slot's part id tracks `nose.type`'s shape family (so a swap
//     can only ever load a same-family silhouette);
//   * a nose type with no part (parabolic) still tags, but with a family the
//     library will never serve → procedural fallback, no lie;
//   * body + nozzle slots are tagged pure-scale with the spec dimensions.

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket } from '../buildRocket'
import type { SlotMeta } from '../applyParts'
import type { NoseSpec, RocketSpec } from '@/types/rocket'

function makeBaseSpec(): RocketSpec {
  return {
    id: 'test_rocket',
    name: 'Test',
    mass_dry_kg: 100,
    propellant_mass_kg: 50,
    cg_dry_body_m: [0.55, 0, 0],
    cg_propellant_body_m: [0.6, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.2,
    ref_length_m: 1.2,
    ref_area_m2: Math.PI * 0.1 ** 2,
    nozzle_exit_area_m2: 0.01,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.2, base_radius_m: 0.1 },
    body: { length_m: 1.0, radius_m: 0.1 },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.5,
      case_radius_m: 0.1,
      exit_radius_m: 0.04,
      throat_radius_m: 0.018,
      length_m: 0.15,
    },
  }
}

/** Collect every tagged slot's metadata from a built rocket group. */
function slotsOf(group: THREE.Group): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta) out.push(meta)
  })
  return out
}

function slot(group: THREE.Group, name: SlotMeta['slot']): SlotMeta | undefined {
  return slotsOf(group).find((s) => s.slot === name)
}

function occludedSlotsOf(group: THREE.Group): SlotMeta['slot'][] {
  const out: SlotMeta['slot'][] = []
  group.traverse((o) => {
    const slot = o.userData?.__partOccludedBySlot as SlotMeta['slot'] | undefined
    if (slot) out.push(slot)
  })
  return out
}

describe('buildRocket — J-PARTS.S3 nose slot family mapping', () => {
  const cases: { type: NoseSpec['type']; partId: string }[] = [
    { type: 'ogive', partId: 'ogive' },
    { type: 'conical', partId: 'conical' },
    { type: 'hemispherical', partId: 'seeker_dome' },
  ]

  for (const c of cases) {
    it(`maps nose.type '${c.type}' → part '${c.partId}', shapeFamily matched`, () => {
      const spec = makeBaseSpec()
      spec.nose = { type: c.type, length_m: 0.2, base_radius_m: 0.1 }
      const { group } = buildRocket(spec)
      const nose = slot(group, 'nose')
      expect(nose).toBeDefined()
      expect(nose!.category).toBe('nosecones')
      expect(nose!.partId).toBe(c.partId)
      // shapeFamily must equal partId so isSwapSafe permits the same-family swap
      expect(nose!.shapeFamily).toBe(c.partId)
      expect(nose!.radius).toBe(0.1)
      expect(nose!.axialLength).toBe(0.2)
    })
  }

  it('maps the cruise parabolic nose to a shipped same-family part', () => {
    const spec = makeBaseSpec()
    spec.nose = { type: 'parabolic', length_m: 0.2, base_radius_m: 0.1 }
    const { group } = buildRocket(spec)
    const nose = slot(group, 'nose')
    expect(nose).toBeDefined()
    expect(nose!.partId).toBe('parabolic')
    expect(nose!.shapeFamily).toBe('parabolic')
  })

  it('marks the procedural tip as nose detail hidden by a nose swap', () => {
    const spec = makeBaseSpec()
    const { group } = buildRocket(spec)
    expect(occludedSlotsOf(group).filter((s) => s === 'nose').length).toBeGreaterThanOrEqual(1)
  })

  it('uses the final-stage material key for a stacked vehicle nose slot', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.55, radius_m: 0.1, motor: null },
      { name: 'Sustainer', length_m: 0.45, radius_m: 0.1, motor: null },
    ]

    const { group } = buildRocket(spec)
    const nose = slot(group, 'nose')
    expect(nose).toBeDefined()
    expect(nose!.materialKey).toBe('dark')
  })
})

describe('buildRocket — J-PARTS.S3 body + nozzle pure-scale slots', () => {
  it('tags the body slot with spec length + radius at the tail base', () => {
    const spec = makeBaseSpec()
    const { group } = buildRocket(spec)
    const body = slot(group, 'body')
    expect(body).toBeDefined()
    expect(body!.category).toBe('bodies')
    expect(body!.partId).toBe('body_plain')
    expect(body!.axialLength).toBe(1.0)
    expect(body!.radius).toBe(0.1)
    // total = nose 0.2 + body 1.0 = 1.2 → yTail = -0.6
    expect(body!.axialBase).toBeCloseTo(-0.6, 6)
    expect(body!.shapeFamily).toBeUndefined() // pure-scale: no family gate
  })

  it('marks procedural body skin details hidden by a body swap', () => {
    const spec = makeBaseSpec()
    const { group } = buildRocket(spec)
    expect(occludedSlotsOf(group).filter((s) => s === 'body').length).toBeGreaterThanOrEqual(3)
  })

  it('tags each tail fin pivot with a fin_conduit detail OVERLAY (not a swap)', () => {
    const spec = makeBaseSpec()
    spec.tailFins = {
      count: 4,
      root_chord_m: 0.2,
      tip_chord_m: 0.08,
      span_m: 0.12,
      sweep_deg: 20,
      thickness_m: 0.01,
      position_from_tail_m: 0.05,
      roll_phase_rad: 0,
    }
    const { group } = buildRocket(spec)
    const finTags = slotsOf(group).filter((s) => s.slot === 'tailFins')
    // one overlay tag per fin
    expect(finTags.length).toBe(4)
    for (const t of finTags) {
      expect(t.mode).toBe('overlay')
      expect(t.category).toBe('greebles')
      expect(t.partId).toBe('fin_conduit')
      expect(t.axialLength).toBe(0.2) // root chord
      expect(t.localOffset?.[0]).toBeCloseTo(0.1, 6) // body radius
    }
  })

  it('tags the nozzle slot spanning [yTail − length, yTail], exit-radius driven', () => {
    const spec = makeBaseSpec()
    const { group } = buildRocket(spec)
    const noz = slot(group, 'nozzle')
    expect(noz).toBeDefined()
    expect(noz!.category).toBe('nozzles')
    expect(noz!.partId).toBe('nozzle_bell')
    expect(noz!.axialLength).toBe(0.15)
    expect(noz!.radius).toBe(0.04) // exit radius (widest)
    expect(noz!.axialBase).toBeCloseTo(-0.6 - 0.15, 6)
  })

  it('routes Javelin signature bands through reusable band_clamp overlays', () => {
    const spec = makeBaseSpec()
    spec.id = 'javelin_lite'
    spec.name = 'FGM-148 Javelin'
    spec.nose = { type: 'hemispherical', length_m: 0.2, base_radius_m: 0.1 }
    const { group } = buildRocket(spec)
    const bands = slotsOf(group).filter((s) => s.partId === 'band_clamp')
    expect(bands.length).toBeGreaterThanOrEqual(5)
    for (const b of bands) {
      expect(b.mode).toBe('overlay')
      expect(b.category).toBe('greebles')
    }
  })
})
