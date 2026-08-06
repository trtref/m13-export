// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-AIR.6.1 — mount tests proving the Stage 2.1 mission-type cards filter to the
// rocket's DERIVED mission envelope (Rule #18 physics coupling). A ground
// tactical rocket greys out glide/cruise; an air-launch glider keeps glide and
// greys cruise; an unknown rocket stays permissive (Rule #38 — no false block).
// A previously selected incompatible regime stays visible, but disabled, so
// prior vehicle choices remain authoritative.
//
// @req Rule #14 Rule #18 Rule #31 Rule #38
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import Page21MissionType from '@/views/stage2/Page21MissionType.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useRocketStore } from '@/stores/useRocketStore'
import type { RocketProperties, RocketSummary } from '@/api/rockets'

const STUBS = { WizardFooter: true }
let wrappers: VueWrapper[] = []

function mountPage(provide: Record<string, unknown> = {}): VueWrapper {
  const w = mount(Page21MissionType as never, {
    global: { provide, stubs: STUBS },
  })
  wrappers.push(w)
  return w
}

// Seed the rocket store's properties cache directly so the filter reads a
// known envelope WITHOUT a network fetch (the watchEffect's fetch is
// .catch()-guarded, so the seeded value wins).
//
// J-FIX-FAMILY-AS-ID (2026-06-04) — Pre-fix this test relied on Page 2.1's
// `presetId` falling back to the family alias `'single_stage_tactical'`
// when no rocket was selected. That fallback was a Rule #36 violation
// (the server treats it as a /api/runs preset, not a rocket id) and is
// now gone. We seed `selectedId` explicitly with a TEST_ROCKET_ID and key
// the cache off the same id so the filter resolves it deterministically
// without depending on a buggy fallback.
const TEST_ROCKET_ID = 'test_rocket'
function seedEnvelope(env: RocketProperties['mission_envelope']): void {
  const rocket = useRocketStore()
  rocket.select(TEST_ROCKET_ID)
  rocket.propertiesById[TEST_ROCKET_ID] = {
    id: TEST_ROCKET_ID,
    display_name: 'Test Rocket',
    mass: {} as never,
    dimensions: {} as never,
    aero_table_path: null,
    notes: null,
    mission_envelope: env,
  } as RocketProperties
  vi.spyOn(rocket, 'propertiesFor').mockResolvedValue(undefined as never)
}

const btn = (w: VueWrapper, mt: string) =>
  w.find(`[data-testid="mission-type-${mt}"]`)

beforeEach(() => {
  setActivePinia(createPinia())
  vi.spyOn(useRocketStore(), 'ensureLoaded').mockResolvedValue([])
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})
afterEach(() => {
  wrappers.forEach((w) => w.unmount())
  wrappers = []
  vi.restoreAllMocks()
})

describe('Page 2.1 — air-launch mission-type filter (J-AIR.6.1)', () => {
  it('a glide air-launch rocket enables glide, greys cruise', async () => {
    seedEnvelope({
      status: 'derived',
      allowed_regimes: ['glide'],
      launch_modes: ['air'],
      air_launch_regime: 'glide',
      air_launch_guidance: 'glide',
      max_range_m: 18000,
      max_altitude_m: 12000,
      release_altitude_m: 12000,
      release_speed_mps: 250,
      thrust_to_weight: null,
    })
    const w = mountPage()
    await w.vm.$nextTick()
    expect(btn(w, 'glide').attributes('disabled')).toBeUndefined()
    expect(btn(w, 'cruise').attributes('disabled')).toBeDefined()
    // universal regimes always selectable
    expect(btn(w, 'ballistic').attributes('disabled')).toBeUndefined()
    expect(btn(w, 'intercept').attributes('disabled')).toBeUndefined()
  })

  it('a cruise air-launch rocket enables cruise, greys glide', async () => {
    seedEnvelope({
      status: 'derived',
      allowed_regimes: ['cruise', 'strike'],
      launch_modes: ['air'],
      air_launch_regime: 'cruise',
      air_launch_guidance: 'cruise',
      max_range_m: 10000,
      max_altitude_m: 8000,
      release_altitude_m: 8000,
      release_speed_mps: 220,
      thrust_to_weight: 0.3,
    })
    const w = mountPage()
    await w.vm.$nextTick()
    expect(btn(w, 'cruise').attributes('disabled')).toBeUndefined()
    expect(btn(w, 'glide').attributes('disabled')).toBeDefined()
  })

  it('a ground tactical rocket greys BOTH glide and cruise', async () => {
    seedEnvelope({
      status: 'derived',
      allowed_regimes: ['strike', 'intercept'],
      launch_modes: ['ground'],
      air_launch_regime: null,
      air_launch_guidance: null,
      max_range_m: 4500,
      max_altitude_m: 3000,
      release_altitude_m: null,
      release_speed_mps: null,
      thrust_to_weight: 2.5,
    })
    const w = mountPage()
    await w.vm.$nextTick()
    expect(btn(w, 'glide').attributes('disabled')).toBeDefined()
    expect(btn(w, 'cruise').attributes('disabled')).toBeDefined()
    expect(btn(w, 'ballistic').attributes('disabled')).toBeUndefined()
  })

  it('an unknown rocket (no envelope) stays permissive — no false block', async () => {
    const rocket = useRocketStore()
    vi.spyOn(rocket, 'propertiesFor').mockResolvedValue(undefined as never)
    const w = mountPage()
    await w.vm.$nextTick()
    for (const mt of ['glide', 'cruise', 'ballistic', 'intercept']) {
      expect(btn(w, mt).attributes('disabled')).toBeUndefined()
    }
  })

  it('direct page mounts bootstrap the catalog before applying default-rocket restrictions', async () => {
    const rocket = useRocketStore()
    vi.mocked(rocket.ensureLoaded).mockImplementation(async () => {
      rocket.rockets = [
        {
          id: TEST_ROCKET_ID,
          display_name: 'Test Rocket',
          kind: 'single_stage',
          stages: ['main'],
          mass_dry_kg: 12,
          length_m: 1.8,
        } satisfies RocketSummary,
      ]
      rocket.propertiesById[TEST_ROCKET_ID] = {
        id: TEST_ROCKET_ID,
        display_name: 'Test Rocket',
        mass: {} as never,
        dimensions: {} as never,
        aero_table_path: null,
        notes: null,
        mission_envelope: {
          status: 'derived',
          allowed_regimes: ['strike', 'intercept'],
          launch_modes: ['ground'],
          air_launch_regime: null,
          air_launch_guidance: null,
          max_range_m: 4500,
          max_altitude_m: 3000,
          release_altitude_m: null,
          release_speed_mps: null,
          thrust_to_weight: 2.5,
        },
      } as RocketProperties
      return rocket.rockets
    })

    const w = mountPage()
    await flushPromises()
    await w.vm.$nextTick()

    expect(btn(w, 'glide').attributes('disabled')).toBeDefined()
    expect(btn(w, 'cruise').attributes('disabled')).toBeDefined()
    expect(btn(w, 'ballistic').attributes('disabled')).toBeUndefined()
  })

  it('catalog-reference lock keeps cards readable while blocking regime changes', async () => {
    seedEnvelope({
      status: 'derived',
      allowed_regimes: ['strike', 'intercept'],
      launch_modes: ['ground'],
      air_launch_regime: null,
      air_launch_guidance: null,
      max_range_m: 4500,
      max_altitude_m: 3000,
      release_altitude_m: null,
      release_speed_mps: null,
      thrust_to_weight: 2.5,
    })
    const mission = useSimulationScenarioStore()
    mission.update({ missionType: 'ballistic' })

    const w = mountPage({ wizardLocked: ref(true) })
    await w.vm.$nextTick()

    expect(w.find('[data-testid="mission-type-readonly-notice"]').exists()).toBe(
      true,
    )
    expect(
      w.find('[data-testid="mission-type-readonly-surface"]').classes(),
    ).toContain('outline-warning/35')

    const ballistic = btn(w, 'ballistic')
    expect(ballistic.attributes('disabled')).toBeDefined()
    expect(ballistic.classes()).toContain('border-accent')
    expect(ballistic.classes().join(' ')).not.toContain('opacity-75')
    expect(ballistic.classes().join(' ')).not.toContain('grayscale')

    const intercept = btn(w, 'intercept')
    expect(intercept.attributes('disabled')).toBeDefined()
    expect(intercept.classes().join(' ')).not.toContain('opacity-75')
    expect(intercept.classes().join(' ')).not.toContain('grayscale')
    await intercept.trigger('click')
    expect(mission.draft.missionType).toBe('ballistic')
  })

  it('a currently-selected incompatible regime is disabled and blocks continuation', async () => {
    // A cloned mission left on glide remains visible, but the ground rocket's
    // envelope is authoritative; the operator must switch to a valid regime.
    seedEnvelope({
      status: 'derived',
      allowed_regimes: ['strike'],
      launch_modes: ['ground'],
      air_launch_regime: null,
      air_launch_guidance: null,
      max_range_m: 4000,
      max_altitude_m: 3000,
      release_altitude_m: null,
      release_speed_mps: null,
      thrust_to_weight: 2.0,
    })
    useSimulationScenarioStore().update({ missionType: 'glide' })
    const w = mountPage()
    await w.vm.$nextTick()
    expect(btn(w, 'glide').attributes('aria-checked')).toBe('true')
    expect(btn(w, 'glide').attributes('disabled')).toBeDefined()
    expect(btn(w, 'glide').text()).toContain('Test Rocket')
    expect(w.findComponent({ name: 'WizardFooter' }).props('canContinue')).toBe(
      false,
    )
  })
})
