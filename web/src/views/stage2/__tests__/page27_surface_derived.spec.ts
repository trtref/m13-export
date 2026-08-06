// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-ENV-MSIS Phase 5B — Page 2.6 surface conditions: derived vs override.
//
// After Phase 5A selects an empirical atmosphere profile, the surface
// temperature + pressure become DERIVED read-only from (profile, launch
// altitude) instead of hand-typed — a manual value could contradict the profile
// (Rule #37 + #74). The ISA/custom toggle is the explicit Override. This spec
// pins:
//   (1) reference mode (default): the surface temp/pressure render as a derived
//       read-only value + a DerivedBadge + the "derived from profile" note,
//       with NO editable temp/pressure input;
//   (2) the derived value reflects the loaded profile table at the launch
//       altitude (sea-level ISA anchor → 15.0 °C / 1013.25 hPa);
//   (3) override mode (custom): the manual temp/pressure inputs return + the
//       "may not match the profile" warning shows.
//
// @req SR-ENV-ATM-MSIS-001 Rule #37 Rule #74 Rule #16
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import Page27Environment from '@/views/stage2/Page27Environment.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { freshSimulationScenarioEnvironment } from '@/types/simulationScenario'
import { _clearProfileTableCache } from '@/composables/useDerivedSurfaceConditions'

const ISA_CSV = [
  'altitude_m,pressure_Pa,temperature_K,density_kg_m3,speed_of_sound_m_s,wind_north_m_s,wind_east_m_s,wind_down_m_s',
  '0,101325,288.15,1.225,340.29,0,0,0',
  '1000,89876,281.65,1.1117,336.43,0,0,0',
  '5000,54048,255.65,0.7364,320.55,0,0,0',
].join('\n')

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  // Serve the ISA table for the composable's fetch so the derived values render.
  vi.stubGlobal(
    'fetch',
    vi.fn(() =>
      Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(ISA_CSV),
      } as Response),
    ),
  )
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
  _clearProfileTableCache()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function mountPage(): VueWrapper {
  wrapper = mount(Page27Environment, {
    global: {
      provide: { wizardSigned: ref(false) },
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="footer-stub" />',
          props: ['pages', 'canContinue'],
        },
      },
    },
  })
  return wrapper
}

function seed(
  atmosphere: 'isa' | 'custom',
  atmosphereProfileId: string | null = null,
): void {
  const mission = useSimulationScenarioStore()
  mission.update({
    // A sea-level launch site so the derived value hits the 0 m ISA anchor.
    launchSite: {
      country: null,
      siteName: 'Sea-level pad',
      lat_deg: 40,
      lon_deg: 0,
      alt_m: 0,
    },
  })
  mission.update({
    environment: {
      ...freshSimulationScenarioEnvironment(),
      atmosphere,
      atmosphereProfileId,
    } as unknown as Record<string, unknown>,
  })
}

async function settle(w: VueWrapper): Promise<void> {
  for (let i = 0; i < 12; i++) {
    await Promise.resolve()
    await w.vm.$nextTick()
  }
}

describe('Page 2.6 surface conditions — derived vs override (Phase 5B)', () => {
  it('reference mode shows the derived read-only value + DerivedBadge, no editable temp input', async () => {
    seed('isa')
    const w = mountPage()
    await settle(w)

    // The derived display + badge + note are present.
    expect(w.find('[data-testid="surface-temp-derived"]').exists()).toBe(true)
    expect(w.find('[data-testid="surface-temp-derived-badge"]').exists()).toBe(
      true,
    )
    expect(w.find('[data-testid="surface-derived-note"]').exists()).toBe(true)
    // No editable temp/pressure input in reference mode.
    expect(w.find('#env-surface-temp').exists()).toBe(false)
    expect(w.find('#env-surface-pressure').exists()).toBe(false)
    // No override warning in reference mode.
    expect(w.find('[data-testid="surface-override-warning"]').exists()).toBe(
      false,
    )
  })

  it('derives the ISA sea-level anchor (15.0 °C / 1013.25 hPa)', async () => {
    seed('isa')
    const w = mountPage()
    await settle(w)
    expect(w.find('[data-testid="surface-temp-derived"]').text()).toContain(
      '15.0',
    )
    // 1013.25 hPa rounds to 1013.3 at one decimal (toFixed(1)).
    expect(w.find('[data-testid="surface-pressure-derived"]').text()).toContain(
      '1013.3',
    )
  })

  it('override mode (custom) restores the manual inputs + shows the warning', async () => {
    seed('custom')
    const w = mountPage()
    await settle(w)

    // Manual temp + pressure inputs are back.
    expect(w.find('#env-surface-temp').exists()).toBe(true)
    expect(w.find('#env-surface-pressure').exists()).toBe(true)
    // The derived read-only display is gone in override mode.
    expect(w.find('[data-testid="surface-temp-derived"]').exists()).toBe(false)
    // The "may not match the profile" warning shows.
    expect(w.find('[data-testid="surface-override-warning"]').exists()).toBe(
      true,
    )
    expect(w.find('[data-testid="surface-derived-note"]').exists()).toBe(false)
  })

  it('renders the AtmosphereProfileRow (Phase 5A) above the surface section', async () => {
    seed('isa')
    const w = mountPage()
    await settle(w)
    expect(w.find('[data-testid="atmosphere-profile-row"]').exists()).toBe(true)
    expect(w.find('[data-testid="atmosphere-summary"]').exists()).toBe(true)
  })

  it('keeps Advanced disclosure state out of the mission artifact', async () => {
    seed('isa')
    const mission = useSimulationScenarioStore()
    const before = JSON.stringify(mission.draft.environment)
    const w = mountPage()
    await settle(w)
    await w.find('[data-testid="atmosphere-advanced-toggle"]').trigger('click')
    await settle(w)

    expect(w.find('[data-testid="atmosphere-advanced-panel"]').exists()).toBe(
      true,
    )
    expect(JSON.stringify(mission.draft.environment)).toBe(before)
  })

  it('persists only the selected profile, never inert generation-input copies', async () => {
    seed('isa')
    const w = mountPage()
    await settle(w)
    await w.find('[data-testid="atmosphere-change-btn"]').trigger('click')
    await settle(w)
    await w
      .find('[data-testid="atmosphere-option-midlat_summer_solarmax"]')
      .trigger('click')
    await settle(w)

    const env = useSimulationScenarioStore().draft.environment as Record<
      string,
      unknown
    >
    expect(env.atmosphereProfileId).toBe('midlat_summer_solarmax')
    for (const inert of [
      'atmosphereAdvancedEnabled',
      'f107',
      'f107a',
      'ap',
      'windModel',
    ]) {
      expect(env).not.toHaveProperty(inert)
    }
  })

  it.each(['m397_hl2t16_legacy', 'raj_v4_bl5t1_legacy'] as const)(
    'locks custom surface override for %s exact profiles',
    async (profileId) => {
      seed('custom', profileId)
      const w = mountPage()
      await settle(w)

      expect(w.find('#env-surface-temp').exists()).toBe(false)
      expect(w.find('[data-testid="surface-temp-derived"]').exists()).toBe(true)
      expect(
        (
          w.find('[data-testid="surface-source-custom"]')
            .element as HTMLButtonElement
        ).disabled,
      ).toBe(true)
      expect(w.find('[data-testid="surface-legacy-exact-note"]').exists()).toBe(
        true,
      )

      const mission = useSimulationScenarioStore()
      const env = mission.draft.environment as Record<string, unknown>
      expect(env.atmosphere).toBe('isa')
      // The obsolete windModel draft copy is not resurrected; the zero-wind
      // fact comes from sealed profile provenance.
      expect(env).not.toHaveProperty('windModel')
    },
  )
})
