// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.21.16 — Mount integration test for BaseLauncherForm.
//
// Closes the visible-glue half of G4: the schema-driven editor lives
// in LauncherConfigForm.vue (covered by `launcher_config_form.spec.ts`),
// and BaseLauncherForm is the shell that mounts it with the live
// rocket geometry from `useVehicleStore.draft.frame`. This spec proves
// the rocket-geometry wiring lands on the form props (Rule #31 cat 9
// — handler-execution proof — by EXISTENCE of the dispatched POST,
// not by deep introspection).
//
// @req SR-LAUNCH-UI-001 Rule #16 Rule #23 Rule #31
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import BaseLauncherForm from '@/components/wizard/launchers/BaseLauncherForm.vue'
import { api } from '@/api/client'
import { resetLauncherCacheForTests } from '@/api/launchers'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { freshLaunchModeSpec } from '@/types/simulationScenario'

const FREE_BODY_ENTRY = Object.freeze({
  id: 'free_body',
  displayName: 'Free body',
  description: 'Degenerate identity.',
  reference: '',
  dal: 'D',
  availability: 'available',
  requiredCapabilities: [],
  applicablePhases: [],
  paramSchema: {},
})

const RAIL_ENTRY = Object.freeze({
  id: 'rail',
  displayName: 'Rail',
  description: '1-DOF rail constraint.',
  reference: 'NAVAIR 01-AIM9 §3.4',
  dal: 'B',
  availability: 'available',
  requiredCapabilities: [],
  applicablePhases: ['boost'],
  paramSchema: {
    type: 'object',
    required: ['rail_length_m'],
    properties: {
      rail_length_m: {
        type: 'number',
        minimum: 0.1,
        maximum: 50.0,
        description: 'Physical rail length (m).',
      },
    },
  },
})

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  resetLauncherCacheForTests()
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  vi.clearAllMocks()
  vi.spyOn(api, 'get').mockResolvedValue({
    data: { archetypes: [FREE_BODY_ENTRY, RAIL_ENTRY] },
  } as unknown as ReturnType<typeof api.get>)
  vi.spyOn(api, 'post').mockResolvedValue({
    data: {
      launcherType: 'rail',
      fields: { rail_length_m: { value: 4.75, source: 'auto_derived' } },
    },
  } as unknown as ReturnType<typeof api.post>)
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  vi.restoreAllMocks()
})

async function flushAsync(w: VueWrapper): Promise<void> {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await w.vm.$nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await w.vm.$nextTick()
}

describe('BaseLauncherForm — G4 integration glue', () => {
  it('renders nothing when no archetype is picked', () => {
    wrapper = mount(BaseLauncherForm, { props: { archetype: null } })
    expect(wrapper.find('[data-testid="launcher-base-form"]').exists()).toBe(false)
  })

  it('renders the archetype header + embeds LauncherConfigForm', async () => {
    wrapper = mount(BaseLauncherForm, {
      global: { provide: { wizardSigned: ref(false) } },
      props: { archetype: 'rail' },
    })
    await flushAsync(wrapper)

    expect(wrapper.find('[data-testid="launcher-base-form"]').exists()).toBe(true)
    // The header pulls from `ARCHETYPE_INFO` (hard-coded in
    // BaseLauncherForm so the wizard never invents prose); the C++
    // `description` goes into the embedded form, not this header.
    expect(wrapper.text()).toContain('Launcher settings')
    expect(wrapper.text()).not.toContain('Selected launcher')
    expect(wrapper.text()).toContain('Rail')
    expect(wrapper.text()).toContain('1-DOF along a ground rail')
    const backendStatus = wrapper.find('[data-testid="launcher-backend-clamped-status"]')
    expect(backendStatus.exists()).toBe(true)
    expect(backendStatus.classes()).toContain('rounded-lg')
    expect(backendStatus.classes()).toContain('from-accent/[0.10]')
    // The embedded schema-driven form rendered.
    expect(wrapper.find('[data-testid="launcher-config-form"]').exists()).toBe(true)
  })

  it('forwards live rocket geometry from useVehicleStore to the derive call', async () => {
    const vehicle = useVehicleStore()
    vehicle.update({
      frame: {
        length_m: 8.0,
        diameter_m: 0.7,
        wallThickness_mm: 2.0,
        finenessRatio: 11.4,
      } as never,
    })
    const mission = useSimulationScenarioStore()
    mission.update({
      launchMode: { ...freshLaunchModeSpec(), launcher_type: 'rail' },
    })

    wrapper = mount(BaseLauncherForm, {
      global: { provide: { wizardSigned: ref(false) } },
      props: { archetype: 'rail' },
    })
    await flushAsync(wrapper)

    // The derive endpoint was called with the LIVE vehicle dimensions
    // — not the C++ defaults (Rule #16 — runtime reach).
    expect(api.post).toHaveBeenCalledWith('/launchers/rail/derive', {
      rocketLengthM: 8.0,
      rocketDiameterM: 0.7,
    })
  })

  it('skips the derive call when the vehicle has no frame yet (Rule #12 defensive)', async () => {
    // No vehicle.update — the draft starts with frame === null.
    const mission = useSimulationScenarioStore()
    mission.update({
      launchMode: { ...freshLaunchModeSpec(), launcher_type: 'rail' },
    })

    wrapper = mount(BaseLauncherForm, {
      global: { provide: { wizardSigned: ref(false) } },
      props: { archetype: 'rail' },
    })
    await flushAsync(wrapper)

    // The schema-fetch happened (GET /launchers), but the derive call
    // did NOT (no rocket geometry to feed it). The form still
    // renders the inputs — the placeholder is just empty.
    expect(api.get).toHaveBeenCalled()
    expect(api.post).not.toHaveBeenCalled()
    expect(wrapper.find('[data-testid="launcher-input-rail_length_m"]').exists()).toBe(true)
  })
})
