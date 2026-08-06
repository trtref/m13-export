// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_s6_gridfin.spec.ts
//
// J-PARTS.S6 — grid-fin families (AR-6: Iskander)
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §7 S6).
//
// Iskander-class control surfaces are lattice GRID fins, not flat trapezoids —
// rendering them flat is wrong. `isGridFinFamily` gates a procedural grid-fin
// lattice (the base geometry a detailed part can later enhance). This locks the
// gate + that grid families emit a multi-bar lattice while everyone else keeps
// the single trapezoid mesh, and that grid fins skip the trapezoid conduit overlay.

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket, isGridFinFamily } from '../buildRocket'
import type { SlotMeta } from '../applyParts'
import type { RocketSpec } from '@/types/rocket'

function makeSpec(id: string): RocketSpec {
  return {
    id,
    name: id,
    mass_dry_kg: 3800,
    propellant_mass_kg: 1500,
    cg_dry_body_m: [3.5, 0, 0],
    cg_propellant_body_m: [3.7, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.92,
    ref_length_m: 7.3,
    ref_area_m2: Math.PI * 0.46 ** 2,
    nozzle_exit_area_m2: 0.2,
    wall_thickness_m: 0.006,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 1.0, base_radius_m: 0.46 },
    body: { length_m: 6.3, radius_m: 0.46 },
    tailFins: {
      count: 4,
      root_chord_m: 0.5,
      tip_chord_m: 0.4,
      span_m: 0.35,
      sweep_deg: 10,
      thickness_m: 0.02,
      position_from_tail_m: 0.3,
      roll_phase_rad: 0,
    },
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 3.0,
      case_radius_m: 0.46,
      exit_radius_m: 0.3,
      throat_radius_m: 0.12,
      length_m: 0.4,
    },
  }
}

function gridFinGroups(group: THREE.Group): THREE.Group[] {
  const lattices: THREE.Group[] = []
  group.traverse((o) => {
    if (o.userData.gridFinLattice === true) lattices.push(o as THREE.Group)
  })
  return lattices
}

function gridFinBars(group: THREE.Group): THREE.Mesh<THREE.BoxGeometry>[] {
  const bars: THREE.Mesh<THREE.BoxGeometry>[] = []
  group.traverse((o) => {
    const mesh = o as THREE.Mesh<THREE.BoxGeometry>
    if (mesh.isMesh && mesh.userData.gridFinBar === true) bars.push(mesh)
  })
  return bars
}

function finSlots(group: THREE.Group): SlotMeta[] {
  const out: SlotMeta[] = []
  group.traverse((o) => {
    const meta = o.userData?.__partSlot as SlotMeta | undefined
    if (meta && meta.slot === 'tailFins') out.push(meta)
  })
  return out
}

describe('buildRocket — J-PARTS.S6 grid-fin family gate', () => {
  it('matches Iskander and not unrelated families', () => {
    expect(isGridFinFamily(makeSpec('iskander_9m723'))).toBe(true)
    expect(isGridFinFamily(makeSpec('Iskander'))).toBe(true)
    expect(isGridFinFamily(makeSpec('Gehad1'))).toBe(false)
    expect(isGridFinFamily(makeSpec('tomahawk_lite'))).toBe(false)
  })
})

describe('buildRocket — J-PARTS.S6 grid fin geometry', () => {
  it('builds four open, rail-like multi-cell lattices for an Iskander', () => {
    const spec = makeSpec('iskander_9m723')
    const { group } = buildRocket(spec)
    const lattices = gridFinGroups(group)
    const root = spec.tailFins!.root_chord_m
    const span = spec.tailFins!.span_m
    const maxBarDepth = Math.min(root, span) * 0.12

    expect(lattices).toHaveLength(4)
    for (const lattice of lattices) {
      const bars = gridFinBars(lattice)
      const chordRails = bars.filter(
        (bar) => bar.userData.gridFinBarAxis === 'chord',
      )
      const spanRails = bars.filter(
        (bar) => bar.userData.gridFinBarAxis === 'span',
      )

      // Two frame rails + at least two internal rails on each axis create
      // multiple visibly open cells rather than one broad plate.
      expect(chordRails.length).toBeGreaterThanOrEqual(4)
      expect(spanRails.length).toBeGreaterThanOrEqual(4)

      for (const bar of bars) {
        const { width, height, depth } = bar.geometry.parameters
        const hasThinInPlaneDimension =
          width <= root * 0.12 || height <= span * 0.12
        const spansBothFinAxes = width >= root * 0.45 && height >= span * 0.45

        expect(hasThinInPlaneDimension).toBe(true)
        expect(depth).toBeLessThanOrEqual(maxBarDepth)
        expect(spansBothFinAxes).toBe(false)
      }
    }
  })

  it('a non-grid family keeps a single trapezoid fin mesh (no lattice bars)', () => {
    const { group } = buildRocket(makeSpec('Gehad1'))
    // Trapezoid fins are ExtrudeGeometry; the only boxes would be unrelated body
    // detail (seam rings are cylinders), so no fin lattice bars appear.
    let extrudeFins = 0
    group.traverse((o) => {
      const m = o as THREE.Mesh
      if (m.isMesh && (m.geometry as THREE.BufferGeometry)?.type === 'ExtrudeGeometry') extrudeFins++
    })
    expect(extrudeFins).toBe(4) // 4 trapezoid fins
  })

  it('grid fins skip the trapezoid root-conduit overlay', () => {
    const { group } = buildRocket(makeSpec('iskander_9m723'))
    // No fin pivot carries the conduit overlay tag for a grid-fin rocket.
    expect(finSlots(group).length).toBe(0)
  })
})
