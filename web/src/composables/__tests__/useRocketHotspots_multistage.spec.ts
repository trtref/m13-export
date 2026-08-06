/**
 * J-R7.11.3 Phase D — `useRocketHotspots` per-stage and separation
 * hotspot emission.
 *
 * Verifies that when `spec.stage_geometries.length >= 2`, the
 * composable emits:
 *   - N `stage:<name>` motor hotspots (one per stage cylinder)
 *   - N-1 `separation:<from>-><to>` joint hotspots (one per interstage
 *     boundary — no separation at the nose)
 * IN ADDITION TO the canonical {nose, avionics, motor, fins, [canards]}
 * hotspots, so canonical single-stage consumers keep working.
 *
 * @req SR-DSN-MULTISTAGE-3D-001
 */
import { describe, expect, it } from 'vitest'
import { ref } from 'vue'

import { useRocketHotspots } from '../useRocketHotspots'
import type { RocketSpec } from '@/types/rocket'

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

describe('useRocketHotspots — multi-stage (J-R7.11.3 Phase D)', () => {
  it('single-stage spec ⇒ emits exactly 4 canonical hotspots (nose/avionics/motor/fins)', () => {
    const spec = makeBaseSpec()
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const ids = hotspots.value.map((h) => h.id).sort()
    expect(ids).toEqual(['avionics', 'fins', 'motor', 'nose'])
  })

  it('2-stage spec ⇒ emits 4 canonical + 2 stage:* + 1 separation:* = 7 hotspots', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const ids = hotspots.value.map((h) => h.id)
    expect(ids).toContain('stage:Booster')
    expect(ids).toContain('stage:Sustainer')
    expect(ids).toContain('separation:Booster->Sustainer')
    expect(ids.filter((id) => id.startsWith('stage:')).length).toBe(2)
    expect(ids.filter((id) => id.startsWith('separation:')).length).toBe(1)
  })

  it('3-stage spec ⇒ 3 stage:* + 2 separation:* (N-1 separation invariant)', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 3
    spec.stage_geometries = [
      { name: 'B', length_m: 0.50, radius_m: 0.10, motor: null },
      { name: 'M', length_m: 0.30, radius_m: 0.10, motor: null },
      { name: 'T', length_m: 0.20, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const ids = hotspots.value.map((h) => h.id)
    expect(ids.filter((id) => id.startsWith('stage:')).length).toBe(3)
    expect(ids.filter((id) => id.startsWith('separation:')).length).toBe(2)
    expect(ids).toContain('separation:B->M')
    expect(ids).toContain('separation:M->T')
  })

  it('stage hotspot title includes stage name + length + diameter', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const booster = hotspots.value.find((h) => h.id === 'stage:Booster')
    expect(booster).toBeDefined()
    expect(booster!.title).toMatch(/Booster motor/)
    expect(booster!.detail).toMatch(/Stage 1 of 2/)
    expect(booster!.detail).toMatch(/0\.60 m length/)
    expect(booster!.detail).toMatch(/200 mm diameter/)
    const sustainer = hotspots.value.find((h) => h.id === 'stage:Sustainer')
    expect(sustainer).toBeDefined()
    // The final stage visual span includes the 0.20 m nose/payload section.
    expect(sustainer!.detail).toMatch(/0\.60 m length/)
  })

  it('separation hotspot title indicates joint direction and surfaces trigger info', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const sep = hotspots.value.find((h) => h.id === 'separation:Booster->Sustainer')
    expect(sep).toBeDefined()
    expect(sep!.title).toMatch(/Separation/)
    expect(sep!.title).toMatch(/Booster.*Sustainer/)
    expect(sep!.detail).toMatch(/separation_mode/)
  })

  it('stage:* hotspots anchored at the stage midpoint (axial offset from tail)', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const booster = hotspots.value.find((h) => h.id === 'stage:Booster')!
    const sustainer = hotspots.value.find((h) => h.id === 'stage:Sustainer')!
    // Booster occupies [0, 0.60] axial-from-tail; midpoint = 0.30.
    expect(booster.anchorAxialOffset_m).toBeCloseTo(0.30, 6)
    // Sustainer owns the final body segment + nose: [0.60, 1.20]; midpoint = 0.90.
    expect(sustainer.anchorAxialOffset_m).toBeCloseTo(0.90, 6)
  })

  it('separation:* hotspot anchored AT the joint between stages', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec))
    const sep = hotspots.value.find((h) => h.id === 'separation:Booster->Sustainer')!
    // Boundary at axial-from-tail = 0.60 m (top of booster).
    expect(sep.anchorAxialOffset_m).toBeCloseTo(0.60, 6)
  })

  it('includeIds filter still works for multi-stage hotspot ids', () => {
    const spec = makeBaseSpec()
    spec.num_stages = 2
    spec.stage_geometries = [
      { name: 'Booster', length_m: 0.60, radius_m: 0.10, motor: null },
      { name: 'Sustainer', length_m: 0.40, radius_m: 0.10, motor: null },
    ]
    const { hotspots } = useRocketHotspots(ref<RocketSpec | null>(spec), {
      includeIds: ['separation:Booster->Sustainer', 'stage:Sustainer'],
    })
    expect(hotspots.value.length).toBe(2)
    expect(hotspots.value.map((h) => h.id).sort()).toEqual([
      'separation:Booster->Sustainer',
      'stage:Sustainer',
    ])
  })
})
