/**
 * J-R12.1.3 — `useRocketHotspots` composable unit coverage.
 *
 * Verifies the anchor-math contract that powers the new
 * `Rocket3DHotspots.vue` overlay:
 *
 *   1. null spec → empty hotspot array.
 *   2. spec without canards → 4 hotspots {nose, avionics, motor, fins}.
 *   3. spec with canards → 5 hotspots (adds "canards").
 *   4. every emitted id is a member of the canonical taxonomy.
 *   5. axial offsets stay inside [0, ref_length_m].
 *   6. axial ordering fins < motor < avionics < nose (fins anchor lives
 *      at 93 % of body and nose anchor at ~mid-nose → low pct-from-nose).
 *   7. `includeIds` option filters the output.
 *   8. `anchorWorld` is a `Vector3` with finite components.
 *   9. reactive: changing `specRef.value` re-runs the computed.
 *  10. `anchorWorld.y` follows the centred convention used by
 *      `buildRocket.ts` (y_world = axial_from_tail - ref_length/2).
 *
 * The project intentionally has no `@vue/test-utils` dependency (see the
 * comment block at the top of `tests/unit/seeker_designer_pane.spec.ts`).
 * Composable logic is exercised directly via Vue's `ref()` since the
 * composable returns a plain `ComputedRef`.
 *
 * @req SR-PRODPAGE-005
 */
import { describe, expect, it } from 'vitest'
import { ref } from 'vue'
import { Vector3 } from 'three'

import {
  useRocketHotspots,
  type RocketHotspot,
} from '@/composables/useRocketHotspots'
import type { FinSet, RocketSpec } from '@/types/rocket'

// ──────────────────────────────────────────────────────────────────────────
// Test fixtures
// ──────────────────────────────────────────────────────────────────────────

function makeFinSet(overrides: Partial<FinSet> = {}): FinSet {
  return {
    count: 4,
    root_chord_m: 0.10,
    tip_chord_m: 0.05,
    span_m: 0.05,
    sweep_deg: 30,
    thickness_m: 0.003,
    position_from_tail_m: 0.05,
    roll_phase_rad: 0,
    ...overrides,
  }
}

function makeSpec(overrides: Partial<RocketSpec> = {}): RocketSpec {
  return {
    id: 'test_rocket',
    name: 'Test Rocket',
    mass_dry_kg: 10,
    propellant_mass_kg: 5,
    cg_dry_body_m: [0, 0, 0],
    cg_propellant_body_m: [0, 0, 0],
    inertia_dry_kgm2: [1, 1, 1],
    inertia_full_kgm2: [1.5, 1.5, 1.5],
    ref_diameter_m: 0.10,
    ref_length_m: 2.0,
    ref_area_m2: 0.00785,
    nozzle_exit_area_m2: 0.005,
    wall_thickness_m: 0.002,
    config_type: 'X',
    fin_location: 'tail',
    num_stages: 1,
    nose: { type: 'ogive', length_m: 0.30, base_radius_m: 0.05 },
    body: { length_m: 1.70, radius_m: 0.05 },
    tailFins: makeFinSet(),
    canardFins: null,
    midBodyFins: null,
    motor: {
      case_length_m: 0.80,
      case_radius_m: 0.045,
      exit_radius_m: 0.025,
      throat_radius_m: 0.012,
      length_m: 0.10,
    },
    ...overrides,
  }
}

const KNOWN_IDS = new Set(['nose', 'avionics', 'motor', 'fins', 'canards'])

// ──────────────────────────────────────────────────────────────────────────
// Tests
// ──────────────────────────────────────────────────────────────────────────

describe('useRocketHotspots — anchor math', () => {
  // 1.
  it('null spec returns empty hotspots array', () => {
    const specRef = ref<RocketSpec | null>(null)
    const { hotspots } = useRocketHotspots(specRef)
    expect(hotspots.value).toEqual([])
  })

  // 2.
  it('spec without canards returns 4 hotspots', () => {
    const specRef = ref<RocketSpec | null>(makeSpec())
    const { hotspots } = useRocketHotspots(specRef)
    expect(hotspots.value).toHaveLength(4)
    const ids = hotspots.value.map((h) => h.id).sort()
    expect(ids).toEqual(['avionics', 'fins', 'motor', 'nose'])
  })

  // 3.
  it('spec with canards returns 5 hotspots (adds "canards" id)', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({
        canardFins: makeFinSet({ count: 4, position_from_tail_m: 1.5 }),
        fin_location: 'both',
      }),
    )
    const { hotspots } = useRocketHotspots(specRef)
    expect(hotspots.value).toHaveLength(5)
    const ids = hotspots.value.map((h) => h.id).sort()
    expect(ids).toEqual(['avionics', 'canards', 'fins', 'motor', 'nose'])
  })

  // 4.
  it('each hotspot has a stable id from the known taxonomy', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({ canardFins: makeFinSet(), fin_location: 'both' }),
    )
    const { hotspots } = useRocketHotspots(specRef)
    for (const h of hotspots.value) {
      expect(KNOWN_IDS.has(h.id)).toBe(true)
    }
  })

  // 5.
  it('anchorAxialOffset_m is within [0, ref_length_m] for every hotspot', () => {
    const spec = makeSpec({ canardFins: makeFinSet(), fin_location: 'both' })
    const specRef = ref<RocketSpec | null>(spec)
    const { hotspots } = useRocketHotspots(specRef)
    expect(hotspots.value.length).toBeGreaterThan(0)
    for (const h of hotspots.value) {
      expect(h.anchorAxialOffset_m).toBeGreaterThanOrEqual(0)
      expect(h.anchorAxialOffset_m).toBeLessThanOrEqual(spec.ref_length_m)
    }
  })

  // 6. axial ordering: closer to tail (smaller axial) → closer to nose (larger axial)
  it('axial ordering is fins < motor < avionics < nose', () => {
    const specRef = ref<RocketSpec | null>(makeSpec())
    const { hotspots } = useRocketHotspots(specRef)
    const byId: Record<string, number> = Object.fromEntries(
      hotspots.value.map((h: RocketHotspot) => [h.id, h.anchorAxialOffset_m]),
    )
    expect(byId.fins).toBeLessThan(byId.motor)
    expect(byId.motor).toBeLessThan(byId.avionics)
    expect(byId.avionics).toBeLessThan(byId.nose)
  })

  // 7.
  it('includeIds option filters the output to the whitelist', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({ canardFins: makeFinSet(), fin_location: 'both' }),
    )
    const { hotspots } = useRocketHotspots(specRef, { includeIds: ['nose'] })
    expect(hotspots.value).toHaveLength(1)
    expect(hotspots.value[0].id).toBe('nose')
  })

  it('includeIds with multiple ids preserves only matching hotspots in source order', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({ canardFins: makeFinSet(), fin_location: 'both' }),
    )
    const { hotspots } = useRocketHotspots(specRef, {
      includeIds: ['motor', 'fins'],
    })
    expect(hotspots.value.map((h) => h.id)).toEqual(['motor', 'fins'])
  })

  // 8.
  it('anchorWorld is a Vector3 with finite components', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({ canardFins: makeFinSet(), fin_location: 'both' }),
    )
    const { hotspots } = useRocketHotspots(specRef)
    for (const h of hotspots.value) {
      expect(h.anchorWorld).toBeInstanceOf(Vector3)
      expect(Number.isFinite(h.anchorWorld.x)).toBe(true)
      expect(Number.isFinite(h.anchorWorld.y)).toBe(true)
      expect(Number.isFinite(h.anchorWorld.z)).toBe(true)
    }
  })

  // 9.
  it('reactive: changing specRef.value triggers recompute (0 → 4)', () => {
    const specRef = ref<RocketSpec | null>(null)
    const { hotspots } = useRocketHotspots(specRef)
    expect(hotspots.value).toHaveLength(0)
    specRef.value = makeSpec()
    expect(hotspots.value).toHaveLength(4)
    specRef.value = null
    expect(hotspots.value).toHaveLength(0)
  })

  // 10. anchorWorld.y matches centred-at-origin convention from buildRocket.ts
  it('anchorWorld.y matches centred-at-origin convention (axial - ref_length/2)', () => {
    const spec = makeSpec()
    const specRef = ref<RocketSpec | null>(spec)
    const { hotspots } = useRocketHotspots(specRef)
    for (const h of hotspots.value) {
      const expectedY = h.anchorAxialOffset_m - spec.ref_length_m / 2
      expect(h.anchorWorld.y).toBeCloseTo(expectedY, 6)
      expect(h.anchorWorld.x).toBe(0)
      expect(h.anchorWorld.z).toBe(0)
    }
  })

  // bonus: human-readable title / detail contracts
  it('nose title capitalises the nose type and detail mentions composite', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({
        nose: { type: 'haack', length_m: 0.30, base_radius_m: 0.05 },
      }),
    )
    const { hotspots } = useRocketHotspots(specRef)
    const nose = hotspots.value.find((h) => h.id === 'nose')!
    expect(nose.title).toMatch(/^Haack nose cone/)
    expect(nose.detail.toLowerCase()).toContain('composite')
  })

  it('motor detail surfaces propellant mass and nozzle exit diameter', () => {
    const specRef = ref<RocketSpec | null>(
      makeSpec({
        propellant_mass_kg: 7.42,
        motor: {
          case_length_m: 0.80,
          case_radius_m: 0.045,
          exit_radius_m: 0.0375,
          throat_radius_m: 0.012,
          length_m: 0.10,
        },
      }),
    )
    const { hotspots } = useRocketHotspots(specRef)
    const motor = hotspots.value.find((h) => h.id === 'motor')!
    expect(motor.detail).toContain('7.42 kg')
    expect(motor.detail).toContain('38 mm') // 0.0375 m * 1000 → 37.5 → round → 38
  })
})
