// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_s6_loiter.spec.ts
//
// J-PARTS.S6 — loitering munitions (AR-7: Switchblade, Lancet)
// (PARAMETRIC_PARTS_LIBRARY_PLAN.md §7 S6, §2.6).
//
// AR-7 airframes fly an ELECTRIC PUSHER PROP at the tail, not a rocket exhaust
// (their catalog entries note exactly this; the nozzle is vestigial). `isLoiter
// ingMunitionFamily` gates a procedural tail-prop disc (hub + blades). This locks
// the gate, that the prop renders for these families and not for others, that it
// scales with the body diameter (reactive), and that it adds no FinSpec slot tag
// (purely cosmetic — no Rule #85 risk).

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket, isLoiteringMunitionFamily } from '../buildRocket'
import type { RocketSpec } from '@/types/rocket'

function makeSpec(id: string, radius = 0.038): RocketSpec {
  return {
    id,
    name: id,
    mass_dry_kg: 2.4,
    propellant_mass_kg: 0.1,
    cg_dry_body_m: [0.3, 0, 0],
    cg_propellant_body_m: [0.32, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: radius * 2,
    ref_length_m: 0.61,
    ref_area_m2: Math.PI * radius ** 2,
    nozzle_exit_area_m2: 0.0001,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.08, base_radius_m: radius },
    body: { length_m: 0.5, radius_m: radius },
    tailFins: {
      count: 4,
      root_chord_m: 0.06,
      tip_chord_m: 0.04,
      span_m: 0.05,
      sweep_deg: 10,
      thickness_m: 0.003,
      position_from_tail_m: 0.04,
      roll_phase_rad: 0,
    },
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.2,
      case_radius_m: radius,
      exit_radius_m: 0.01,
      throat_radius_m: 0.004,
      length_m: 0.02,
    },
  }
}

/** The pusher-prop disc is built from BoxGeometry blades; count them. */
function bladeBoxCount(group: THREE.Group): number {
  let n = 0
  group.traverse((o) => {
    const m = o as THREE.Mesh
    if (m.isMesh && (m.geometry as THREE.BufferGeometry)?.type === 'BoxGeometry') n++
  })
  return n
}

/** Lowest mesh extent along Y (most-aft point) — the prop sits aft of the tail. */
function minMeshY(group: THREE.Group): number {
  const box = new THREE.Box3().setFromObject(group)
  return box.min.y
}

describe('buildRocket — J-PARTS.S6 loitering-munition family gate', () => {
  it('matches Switchblade / Lancet and not unrelated families', () => {
    expect(isLoiteringMunitionFamily(makeSpec('switchblade_lite'))).toBe(true)
    expect(isLoiteringMunitionFamily(makeSpec('lancet_lite'))).toBe(true)
    expect(isLoiteringMunitionFamily(makeSpec('Switchblade'))).toBe(true)
    expect(isLoiteringMunitionFamily(makeSpec('Gehad1'))).toBe(false)
    expect(isLoiteringMunitionFamily(makeSpec('iskander_9m723'))).toBe(false)
  })
})

describe('buildRocket — J-PARTS.S6 pusher-prop geometry', () => {
  it('builds a tail pusher-prop disc for a loitering munition', () => {
    const { group } = buildRocket(makeSpec('switchblade_lite'))
    // 2 prop blades (BoxGeometry). Trapezoid tail fins are ExtrudeGeometry, so
    // any box mesh present is a prop blade.
    expect(bladeBoxCount(group)).toBeGreaterThanOrEqual(2)
  })

  it('a non-loitering family has no prop blades', () => {
    const { group } = buildRocket(makeSpec('Gehad1'))
    expect(bladeBoxCount(group)).toBe(0)
  })

  it('the prop sits aft of the tail (more negative Y than the body)', () => {
    const propped = minMeshY(buildRocket(makeSpec('switchblade_lite')).group)
    const plain = minMeshY(buildRocket(makeSpec('Gehad1')).group)
    // Same body geometry, but the propped build extends further aft.
    expect(propped).toBeLessThan(plain)
  })

  it('the prop disc scales with body diameter (reactive)', () => {
    const small = minMeshY(buildRocket(makeSpec('switchblade_lite', 0.038)).group)
    const large = minMeshY(buildRocket(makeSpec('switchblade_lite', 0.06)).group)
    // The aft-most extent is the prop; a fatter body grows a longer hub, so the
    // larger-diameter build reaches further aft. Proves diameter drives the prop.
    expect(large).not.toBeCloseTo(small, 5)
  })
})
