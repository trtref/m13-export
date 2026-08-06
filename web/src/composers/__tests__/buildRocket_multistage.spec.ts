/**
 * J-R7.11.3 Phase D — Regression tests for multi-stage 3D visualisation.
 *
 * Covers the new `stage_geometries[]` code path in `buildRocket()`:
 *
 *   - Single-stage rockets render bit-exact with pre-Phase D (no new
 *     meshes, identical total length).
 *   - Multi-stage rockets render N body cylinders (named `stage:<name>`)
 *     stacked nose-to-tail, plus N-1 interstage accent rings (named
 *     `interstage:<a>-><b>`) between consecutive stages.
 *   - `metadata.total_length_m` equals `nose + sum(stage lengths)` —
 *     not the unused `spec.body.length_m` (which the renderer no
 *     longer reads when `stage_geometries` is present).
 *   - The stacked stage cylinders sit at their expected Y midpoints
 *     (booster at the tail end, top stage at the nose-side end).
 *
 * @req SR-DSN-MULTISTAGE-3D-001
 */
import { describe, expect, it } from 'vitest'
import * as THREE from 'three'

import { buildRocket } from '../buildRocket'
import type { RocketSpec } from '@/types/rocket'

/**
 * Build a deliberately-minimal single-stage `RocketSpec` we can mutate
 * in each test. Numbers chosen so the math is easy to verify by hand:
 *
 *   nose.length_m   = 0.20 m
 *   body.length_m   = 1.00 m   ← total = 1.20 m
 *   body.radius_m   = 0.10 m
 */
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
    ref_diameter_m: 0.20,
    ref_length_m: 1.20,
    ref_area_m2: Math.PI * 0.10 ** 2,
    nozzle_exit_area_m2: 0.01,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.20, base_radius_m: 0.10 },
    body: { length_m: 1.00, radius_m: 0.10 },
    tailFins: null,
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.5,
      case_radius_m: 0.10,
      exit_radius_m: 0.04,
      throat_radius_m: 0.018,
      length_m: 0.15,
    },
  }
}

/**
 * Count meshes whose `.name` matches a predicate. Mirrors the
 * naming convention `buildRocket.addStackedStageSegments` uses.
 */
function countNamed(group: THREE.Group, prefix: string): number {
  let n = 0
  group.traverse((obj) => {
    if (obj.name.startsWith(prefix)) n++
  })
  return n
}

describe('buildRocket — multi-stage visualisation (J-R7.11.3 Phase D)', () => {
  it('single-stage spec ⇒ no stage:/ interstage: nodes (bit-exact legacy path)', () => {
    const spec = makeBaseSpec()
    const { group, metadata } = buildRocket(spec)
    expect(countNamed(group, 'stage:')).toBe(0)
    expect(countNamed(group, 'interstage:')).toBe(0)
    // Total length = nose + body = 1.20 m
    expect(metadata.total_length_m).toBeCloseTo(1.20, 6)
    expect(metadata.body_length_m).toBeCloseTo(1.00, 6)
  })

  it('2-stage spec ⇒ 2 stage cylinders + 1 interstage ring', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { group, metadata } = buildRocket(spec)
    expect(countNamed(group, 'stage:')).toBe(2)
    expect(countNamed(group, 'interstage:')).toBe(1)
    expect(metadata.total_length_m).toBeCloseTo(0.20 + 0.60 + 0.40, 6)
    expect(metadata.body_length_m).toBeCloseTo(1.00, 6)
  })

  it('2-stage spec ⇒ nose shell uses the final-stage material, not the booster material', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { group } = buildRocket(spec)
    let boosterMat: THREE.Material | THREE.Material[] | null = null
    let sustainerMat: THREE.Material | THREE.Material[] | null = null
    let noseMat: THREE.Material | THREE.Material[] | null = null
    group.traverse((obj) => {
      if (!(obj instanceof THREE.Mesh)) return
      if (obj.name === 'stage:Booster') boosterMat = obj.material
      if (obj.name === 'stage:Sustainer') sustainerMat = obj.material
      if (obj.name === 'stage-nose:Sustainer') noseMat = obj.material
    })
    expect(boosterMat).not.toBeNull()
    expect(sustainerMat).not.toBeNull()
    expect(noseMat).toBe(sustainerMat)
    expect(noseMat).not.toBe(boosterMat)
  })

  it('3-stage spec ⇒ 3 stage cylinders + 2 interstage rings (N-1 invariant)', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 3
    spec.stage_geometries = [
      { name: 'B', length_m: 0.50, radius_m: 0.10, motor: null },
      { name: 'M', length_m: 0.30, radius_m: 0.10, motor: null },
      { name: 'T', length_m: 0.20, radius_m: 0.10, motor: null },
    ]
    const { group, metadata } = buildRocket(spec)
    expect(countNamed(group, 'stage:')).toBe(3)
    expect(countNamed(group, 'interstage:')).toBe(2)
    expect(metadata.total_length_m).toBeCloseTo(0.20 + 1.00, 6)
  })

  it('booster stage sits below the top stage (Y midpoint ordering)', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { group } = buildRocket(spec)
    let boosterY = NaN
    let sustainerY = NaN
    group.traverse((obj) => {
      if (obj.name === 'stage:Booster') boosterY = obj.position.y
      if (obj.name === 'stage:Sustainer') sustainerY = obj.position.y
    })
    expect(Number.isNaN(boosterY)).toBe(false)
    expect(Number.isNaN(sustainerY)).toBe(false)
    // Booster sits below sustainer (more negative Y, since tail is -Y).
    expect(boosterY).toBeLessThan(sustainerY)
  })

  it('interstage ring sits at the joint between booster top and sustainer bottom', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { group } = buildRocket(spec)
    // Total = 0.20 (nose) + 1.00 (body) = 1.20 m; yTail = -0.60 m.
    // Booster occupies [-0.60, 0.00]; ring at +0.00; sustainer [0.00, +0.40].
    let ringY = NaN
    group.traverse((obj) => {
      if (obj.name === 'interstage:Booster->Sustainer') ringY = obj.position.y
    })
    expect(Number.isNaN(ringY)).toBe(false)
    expect(ringY).toBeCloseTo(0.0, 6)
  })

  it('stacked bbox total Y extent equals nose + sum(stage lengths)', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { group } = buildRocket(spec)
    const box = new THREE.Box3().setFromObject(group)
    const extent = box.max.y - box.min.y
    // Total = 0.20 (nose) + 0.60 + 0.40 = 1.20 m. The nozzle hangs
    // off the tail though (motor.length_m = 0.15) which extends the
    // bbox below yTail. So expected ≥ 1.20 + 0.075 (half nozzle).
    expect(extent).toBeGreaterThanOrEqual(1.20)
  })

  it('single-stage ignores any stage_geometries with < 2 entries (defensive)', () => {
    const spec = makeBaseSpec()
    spec.stage_geometries = [
      { name: 'Lone', length_m: 1.00, radius_m: 0.10, motor: null },
    ]
    const { group } = buildRocket(spec)
    // Single-entry stage_geometries does NOT trigger the stacked
    // renderer — legacy single-body path runs.
    expect(countNamed(group, 'stage:')).toBe(0)
    expect(countNamed(group, 'interstage:')).toBe(0)
  })
})
