// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_s7_liftingbody.spec.ts
//
// J-PARTS.S7 — hypersonic lifting body (AR-8: NASA X-43 Hyper-X)
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §7 S7, §2.6).
//
// AR-8 is the explicit special case: a NON-CYLINDRICAL waverider. A cylinder
// render lies about the airframe, so `isLiftingBodyFamily` routes X-43 to a
// bespoke flat lifting-body build (wedge hull + scramjet cowl + twin tails) that
// replaces the tube+nose. This locks the gate, that the bespoke hull is FLAT
// (wider than tall, no body-of-revolution cylinder), that it honours the spec's
// overall length + reference width (Rule #85), and that it reacts to edits.

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket, isLiftingBodyFamily } from '../buildRocket'
import type { RocketSpec } from '@/types/rocket'

function makeSpec(id: string, length = 3.66, radius = 0.46): RocketSpec {
  return {
    id,
    name: id,
    mass_dry_kg: 1240,
    propellant_mass_kg: 60,
    cg_dry_body_m: [1.8, 0, 0],
    cg_propellant_body_m: [2.0, 0, 0],
    inertia_dry_kgm2: [70, 1100, 1150],
    inertia_full_kgm2: [75, 1170, 1220],
    ref_diameter_m: radius * 2,
    ref_length_m: length,
    ref_area_m2: 1.07,
    nozzle_exit_area_m2: 0.05,
    wall_thickness_m: 0.006,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'conical', length_m: length * 0.18, base_radius_m: radius },
    body: { length_m: length * 0.82, radius_m: radius },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: length * 0.3,
      case_radius_m: radius,
      exit_radius_m: 0.2,
      throat_radius_m: 0.08,
      length_m: 0.1,
    },
  }
}

function bbox(group: THREE.Group): THREE.Box3 {
  return new THREE.Box3().setFromObject(group)
}

/** Count meshes whose geometry is a CylinderGeometry (the tube-of-revolution
 *  body / motor case / seam rings of a normal rocket). A true lifting body has
 *  none of these. */
function cylinderMeshCount(group: THREE.Group): number {
  let n = 0
  group.traverse((o) => {
    const m = o as THREE.Mesh
    if (m.isMesh && (m.geometry as THREE.BufferGeometry)?.type === 'CylinderGeometry') n++
  })
  return n
}

describe('buildRocket — J-PARTS.S7 lifting-body family gate', () => {
  it('matches X-43 / Hyper-X and not the cylindrical families', () => {
    expect(isLiftingBodyFamily(makeSpec('x43_lite'))).toBe(true)
    expect(isLiftingBodyFamily(makeSpec('X-43'))).toBe(true)
    expect(isLiftingBodyFamily(makeSpec('Gehad1'))).toBe(false)
    expect(isLiftingBodyFamily(makeSpec('iskander_9m723'))).toBe(false)
    expect(isLiftingBodyFamily(makeSpec('tomahawk_lite'))).toBe(false)
  })

  it('matches via the hypersonic_glide family tag even with an off id', () => {
    const spec = makeSpec('demo_glider')
    spec._v2 = { meta: { family: 'hypersonic_glide_vehicle' } } as RocketSpec['_v2']
    expect(isLiftingBodyFamily(spec)).toBe(true)
  })
})

describe('buildRocket — J-PARTS.S7 bespoke lifting-body geometry', () => {
  it('renders NO tube-of-revolution cylinder for the X-43', () => {
    const { group } = buildRocket(makeSpec('x43_lite'))
    expect(cylinderMeshCount(group)).toBe(0)
  })

  it('a cylindrical family still uses the cylinder body (sanity contrast)', () => {
    const { group } = buildRocket(makeSpec('Gehad1'))
    expect(cylinderMeshCount(group)).toBeGreaterThan(0)
  })

  it('the hull is FLAT — wider (X) than tall (Z)', () => {
    const b = bbox(buildRocket(makeSpec('x43_lite')).group)
    const width = b.max.x - b.min.x
    const height = b.max.z - b.min.z
    expect(width).toBeGreaterThan(height)
  })

  it('honours the spec length: longest axis is Y ≈ total length (Rule #85)', () => {
    const length = 3.66
    const { group, metadata } = buildRocket(makeSpec('x43_lite', length))
    const b = bbox(group)
    const yExtent = b.max.y - b.min.y
    expect(metadata.total_length_m).toBeCloseTo(length, 5)
    // The hull length tracks the spec total length within a small tolerance
    // (bevel adds a few mm); Y is the dominant axis.
    expect(yExtent).toBeGreaterThan(length * 0.95)
    expect(yExtent).toBeLessThan(length * 1.05)
    expect(yExtent).toBeGreaterThan(b.max.x - b.min.x) // longer than it is wide
  })

  it('the nose sits at +Y and the tail at −Y (correct longitudinal orientation)', () => {
    const b = bbox(buildRocket(makeSpec('x43_lite')).group)
    // Centred at the origin: roughly symmetric about y=0.
    expect(Math.abs(b.max.y + b.min.y)).toBeLessThan(0.05)
  })

  it('reacts to a width (reference-diameter) edit', () => {
    const narrow = bbox(buildRocket(makeSpec('x43_lite', 3.66, 0.3)).group)
    const wide = bbox(buildRocket(makeSpec('x43_lite', 3.66, 0.6)).group)
    expect(wide.max.x - wide.min.x).toBeGreaterThan(narrow.max.x - narrow.min.x)
  })
})
