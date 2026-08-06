// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-MSIS Phase 5F — Page 2.2 air-launch envelope atmosphere disclosure.
//
// The derived envelope card shows the empirical reach the weapon was
// characterised at (compute_rocket_mission_envelope). Algorithm v2 measures
// that reach through the wizard-default MSIS climatology and records
// `mission_envelope.atmosphere_profile_id`; the card now discloses WHICH
// atmosphere column produced the numbers, adjacent to the numbers themselves
// (Rule #88 disclosure proximity). A pre-v2 block without the field renders
// the honest "ISA (legacy measurement)" label — never a fabricated MSIS
// claim (Rule #36).
//
// @req SR-ENV-ATM-MSIS-001 Rule #14 Rule #36 Rule #88
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import Page22LaunchSite from '@/views/stage2/Page22LaunchSite.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useRocketStore } from '@/stores/useRocketStore'
import { freshLaunchModeSpec } from '@/types/simulationScenario'
import type { RocketProperties } from '@/api/rockets'

const TEST_ROCKET_ID = 'test_air_weapon'
const STUBS = { WizardFooter: true }
let wrappers: VueWrapper[] = []

function seedEnvelope(env: RocketProperties['mission_envelope']): void {
  const rocket = useRocketStore()
  rocket.select(TEST_ROCKET_ID)
  rocket.propertiesById[TEST_ROCKET_ID] = {
    id: TEST_ROCKET_ID,
    display_name: 'Test Air Weapon',
    mass: {} as never,
    dimensions: {} as never,
    aero_table_path: null,
    notes: null,
    mission_envelope: env,
  } as RocketProperties
  vi.spyOn(rocket, 'propertiesFor').mockResolvedValue(undefined as never)
}

function mountAirMode(): VueWrapper {
  const mission = useSimulationScenarioStore()
  mission.update({ launchMode: { ...freshLaunchModeSpec(), mode: 'air' } })
  const w = mount(Page22LaunchSite as never, {
    global: {
      provide: { wizardSigned: ref(false) },
      stubs: STUBS,
    },
  })
  wrappers.push(w)
  return w
}

const BASE_ENV: NonNullable<RocketProperties['mission_envelope']> = {
  status: 'derived',
  allowed_regimes: ['glide'],
  launch_modes: ['air'],
  air_launch_regime: 'glide',
  air_launch_guidance: 'glide',
  max_range_m: 18332,
  max_altitude_m: 12000,
  release_altitude_m: 12000,
  release_speed_mps: 250,
  thrust_to_weight: null,
}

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

describe('Page 2.2 — envelope atmosphere disclosure (J-ENV-MSIS Phase 5F)', () => {
  it('discloses the MSIS climatology the reach was measured through', async () => {
    seedEnvelope({ ...BASE_ENV, atmosphere_profile_id: 'midlat_avg_solaravg' })
    const w = mountAirMode()
    await w.vm.$nextTick()
    await w.vm.$nextTick()

    const row = w.find('[data-testid="air-launch-envelope-atmosphere"]')
    expect(row.exists()).toBe(true)
    // Band/solar readout derived from the shared ATMOSPHERE_PROFILE_META.
    expect(row.text()).toContain('MSIS midlat/avg')
  })

  it('renders the honest ISA-legacy label for a pre-v2 block (no field)', async () => {
    seedEnvelope({ ...BASE_ENV })
    const w = mountAirMode()
    await w.vm.$nextTick()
    await w.vm.$nextTick()

    const row = w.find('[data-testid="air-launch-envelope-atmosphere"]')
    expect(row.exists()).toBe(true)
    expect(row.text()).toContain('ISA (legacy measurement)')
    expect(row.text()).not.toContain('MSIS')
  })

  it('sits INSIDE the envelope card (Rule #88 proximity)', async () => {
    seedEnvelope({ ...BASE_ENV, atmosphere_profile_id: 'midlat_avg_solaravg' })
    const w = mountAirMode()
    await w.vm.$nextTick()
    await w.vm.$nextTick()

    const card = w.find('[data-testid="air-launch-envelope"]')
    expect(card.exists()).toBe(true)
    expect(
      card.find('[data-testid="air-launch-envelope-atmosphere"]').exists(),
    ).toBe(true)
  })
})
