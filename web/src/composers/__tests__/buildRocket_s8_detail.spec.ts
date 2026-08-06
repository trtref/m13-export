// SPDX-License-Identifier: Apache-2.0
// web/src/composers/__tests__/buildRocket_s8_detail.spec.ts
//
// J-PARTS.S8 — PBR + procedural skin detail is the default rocket look; the flat
// (mapless) materials survive as the fallback. (PARAMETRIC_PARTS_LIBRARY_PLAN.md
// §7 S8, §11). This locks that buildRocket decorates its materials with the
// shared panel-line maps by default, that `detail:false` opts back into flat,
// and that detail never alters the silhouette (Rule #85: same geometry either
// way).

import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket } from '../buildRocket'
import {
  decorateRocketMaterialSet,
  defaultRocketMaterialSet,
} from '@/lib/three/materials/rocketMaterials'
import type { RocketSpec } from '@/types/rocket'

function makeSpec(id = 'Qabthah1'): RocketSpec {
  return {
    id,
    name: id,
    mass_dry_kg: 12,
    propellant_mass_kg: 4,
    cg_dry_body_m: [0.6, 0, 0],
    cg_propellant_body_m: [0.7, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1, 1, 1],
    ref_diameter_m: 0.13,
    ref_length_m: 1.1,
    ref_area_m2: Math.PI * 0.065 ** 2,
    nozzle_exit_area_m2: 0.01,
    wall_thickness_m: 0.003,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.2, base_radius_m: 0.065 },
    body: { length_m: 0.9, radius_m: 0.065 },
    tailFins: {
      count: 4,
      root_chord_m: 0.08,
      tip_chord_m: 0.05,
      span_m: 0.06,
      sweep_deg: 12,
      thickness_m: 0.004,
      position_from_tail_m: 0.05,
      roll_phase_rad: 0,
    },
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.3,
      case_radius_m: 0.065,
      exit_radius_m: 0.04,
      throat_radius_m: 0.015,
      length_m: 0.06,
    },
  }
}

/** Count mesh materials that carry a roughnessMap (the skin detail). */
function texturedMaterialCount(group: THREE.Group): number {
  const seen = new Set<THREE.Material>()
  group.traverse((o) => {
    const m = o as THREE.Mesh
    const mat = m.material as THREE.MeshStandardMaterial | undefined
    if (m.isMesh && mat && !seen.has(mat) && mat.roughnessMap) seen.add(mat)
  })
  return seen.size
}

describe('decorateRocketMaterialSet — applies shared detail maps', () => {
  it('attaches skin maps to body-like slots but leaves dark hardware unstriped', () => {
    const set = decorateRocketMaterialSet(defaultRocketMaterialSet())
    for (const key of ['body', 'accent', 'noseTip'] as const) {
      expect(set[key].map).toBeTruthy() // albedo panel-line darkening (visible cue)
      expect(set[key].roughnessMap).toBeTruthy()
      expect(set[key].normalMap).toBeTruthy()
    }
    expect(set.dark.map).toBeNull()
    expect(set.dark.roughnessMap).toBeNull()
    expect(set.dark.normalMap).toBeNull()
  })

  it('shares one texture instance across all slots (one GPU upload)', () => {
    const set = decorateRocketMaterialSet(defaultRocketMaterialSet())
    expect(set.body.roughnessMap).toBe(set.accent.roughnessMap)
    expect(set.body.normalMap).toBe(set.noseTip.normalMap)
  })

  it('uses a restrained normal scale so detail reads as skin, not tile grooves', () => {
    const set = decorateRocketMaterialSet(defaultRocketMaterialSet())
    expect(set.body.normalScale.x).toBeCloseTo(0.42, 3)
    expect(set.body.normalScale.y).toBeCloseTo(0.42, 3)
  })
})

describe('buildRocket — J-PARTS.S8 detail default + fallback', () => {
  it('decorates materials with panel detail by default', () => {
    const { group } = buildRocket(makeSpec())
    expect(texturedMaterialCount(group)).toBeGreaterThan(0)
  })

  it('detail:false yields flat (mapless) materials — the fallback path', () => {
    const { group } = buildRocket(makeSpec(), undefined, { detail: false })
    expect(texturedMaterialCount(group)).toBe(0)
  })

  it('detail does not change the geometry/silhouette (Rule #85)', () => {
    const withDetail = new THREE.Box3().setFromObject(buildRocket(makeSpec()).group)
    const flat = new THREE.Box3().setFromObject(
      buildRocket(makeSpec(), undefined, { detail: false }).group,
    )
    expect(withDetail.min.toArray()).toEqual(flat.min.toArray())
    expect(withDetail.max.toArray()).toEqual(flat.max.toArray())
  })
})
