// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// Pins the stage-progress descriptor consumed by HomeView.
// @req SR-DSN-HOME-ENTRYPOINT-001 Rule #36 Rule #59 Rule #94
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/api/gnc', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/gnc')>()
  return {
    ...actual,
    validateGncConfig: vi.fn().mockResolvedValue({
      valid: true,
      errors: [],
      readiness: { isReady: true, gaps: [] },
    }),
  }
})

import {
  useWizardEntryPoint,
  type WizardEntryPoint,
} from '@/composables/useWizardEntryPoint'
import { useVehicleStore } from '@/stores/useVehicleStore'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { useGncStore } from '@/stores/useGncStore'

const Host = defineComponent({
  setup() {
    return { entry: useWizardEntryPoint() }
  },
  render() {
    return h('div')
  },
})

let wrapper: VueWrapper | null = null

function descriptor(): WizardEntryPoint {
  return (wrapper!.vm as unknown as { entry: WizardEntryPoint }).entry
}

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('useWizardEntryPoint — stage progress', () => {
  it('returns the canonical ten-stage pipeline in order', () => {
    wrapper = mount(Host)
    expect(descriptor().stageProgress.map((row) => row.id)).toEqual([
      'vehicle',
      'mission',
      'gnc',
      'execution',
      'simulate',
      'verify',
      'hardware',
      'validate',
      'burn',
      'calibration',
    ])
  })

  it('reports every stage idle when no store is authored', () => {
    wrapper = mount(Host)
    expect(descriptor().stageProgress.every((row) => row.state === 'idle')).toBe(true)
  })

  it('reports an authored vehicle as started', async () => {
    const vehicle = useVehicleStore()
    vehicle.draft.name = 'Authored vehicle'
    wrapper = mount(Host)
    await wrapper.vm.$nextTick()
    expect(descriptor().stageProgress.find((row) => row.id === 'vehicle')?.state).toBe('started')
  })

  it('reports a signed vehicle as signed', async () => {
    const vehicle = useVehicleStore()
    vehicle.signedAt = '2026-06-07T10:00:00Z'
    wrapper = mount(Host)
    await wrapper.vm.$nextTick()
    expect(descriptor().stageProgress.find((row) => row.id === 'vehicle')?.state).toBe('signed')
  })

  it('reports a signed simulation scenario as signed', async () => {
    const mission = useSimulationScenarioStore()
    mission.signedAt = '2026-06-07T11:00:00Z'
    wrapper = mount(Host)
    await wrapper.vm.$nextTick()
    expect(descriptor().stageProgress.find((row) => row.id === 'mission')?.state).toBe('signed')
  })

  it('reacts when GNC authoring begins without fabricating later stages', async () => {
    wrapper = mount(Host)
    const gnc = useGncStore()
    gnc.update({ navigation: { backend: 'ekf15' } as never })
    await wrapper.vm.$nextTick()

    const progress = descriptor().stageProgress
    expect(progress.find((row) => row.id === 'gnc')?.state).toBe('started')
    expect(progress.find((row) => row.id === 'simulate')?.state).toBe('idle')
  })
})
