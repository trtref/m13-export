// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.80 — Page 2.5 (Target details) area-circle geometry authoring + the
// polygon/rectangle WIP disable (Rule #31 re-inspection, category 3 form
// completeness + category 2 partial reach).
//
// Before this the area form exposed ONLY the shape picker; the geometry stayed
// at the un-authorable [0, 0, 50] bootstrap default so every area mission
// silently aimed at lat 0 / lon 0 (null island). The circle (default shape) is
// now authored end-to-end via three inputs (centre lat/lon + radius) wired to
// `target.geometry`; polygon/rectangle vertex placement needs the Cesium globe
// tool (Stage 5c.4) and stays disabled (Rule #16 option b).
//
// @req SR-GUI-WIRE-001 Rule #16 Rule #31 Rule #32 Rule #36
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page25TargetDetails from '@/views/stage2/Page25TargetDetails.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import type { AreaTargetSpec } from '@/types/simulationScenario'

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

function mountPage(): VueWrapper {
  wrapper = mount(Page25TargetDetails, {
    global: {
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

const CIRCLE: AreaTargetSpec = {
  type: 'area',
  shape: 'circle',
  geometry: [10, 20, 100], // [center_lat, center_lon, radius_m]
}

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

describe('Page 2.5 area circle geometry authoring (J-R7.80)', () => {
  it('renders the three circle inputs seeded from the geometry triple', async () => {
    useSimulationScenarioStore().update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    expect((w.find('#area-center-lat').element as HTMLInputElement).value).toBe('10')
    expect((w.find('#area-center-lon').element as HTMLInputElement).value).toBe('20')
    expect((w.find('#area-radius').element as HTMLInputElement).value).toBe('100')
  })

  it('writes the centre latitude into target.geometry[0]', async () => {
    const store = useSimulationScenarioStore()
    store.update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    await w.find('#area-center-lat').setValue('33.5')
    const target = store.draft.target as AreaTargetSpec
    expect(target.geometry[0]).toBe(33.5)
    expect(target.geometry[1]).toBe(20) // siblings untouched
    expect(target.geometry[2]).toBe(100)
  })

  it('writes the centre longitude into target.geometry[1]', async () => {
    const store = useSimulationScenarioStore()
    store.update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    await w.find('#area-center-lon').setValue('35.25')
    expect((store.draft.target as AreaTargetSpec).geometry[1]).toBe(35.25)
  })

  it('writes the radius into target.geometry[2]', async () => {
    const store = useSimulationScenarioStore()
    store.update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    await w.find('#area-radius').setValue('500')
    expect((store.draft.target as AreaTargetSpec).geometry[2]).toBe(500)
  })

  it('clamps an out-of-range centre latitude to the ±90 envelope (Rule #32, no silent 422)', async () => {
    const store = useSimulationScenarioStore()
    store.update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    await w.find('#area-center-lat').setValue('999')
    expect((store.draft.target as AreaTargetSpec).geometry[0]).toBe(90)
  })

  it('clamps an over-cap radius to 100 000 m', async () => {
    const store = useSimulationScenarioStore()
    store.update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    await w.find('#area-radius').setValue('999999')
    expect((store.draft.target as AreaTargetSpec).geometry[2]).toBe(100_000)
  })
})

describe('Page 2.5 area shape picker — circle enabled, polygon/rectangle WIP-disabled (Rule #16 b)', () => {
  function shapeButtons(w: VueWrapper) {
    const group = w.find('[role="radiogroup"][aria-label="Area shape"]')
    expect(group.exists()).toBe(true)
    const byLabel: Record<string, ReturnType<typeof group.findAll>[number]> = {}
    for (const btn of group.findAll('[role="radio"]')) {
      byLabel[btn.text()] = btn
    }
    return byLabel
  }

  it('leaves the circle button enabled and disables polygon + rectangle with a WIP title', async () => {
    useSimulationScenarioStore().update({ targetType: 'area', target: { ...CIRCLE } })
    const w = mountPage()
    await flush(w)
    const btns = shapeButtons(w)
    expect(btns.circle.attributes('disabled')).toBeUndefined()
    expect(btns.polygon.attributes('disabled')).toBeDefined()
    expect(btns.rectangle.attributes('disabled')).toBeDefined()
    expect(btns.polygon.attributes('title')).toContain('5c.4')
    expect(btns.rectangle.attributes('title')).toContain('5c.4')
  })

  it('hides the circle inputs and shows the WIP banner for a (scenario-supplied) polygon', async () => {
    useSimulationScenarioStore().update({
      targetType: 'area',
      target: { type: 'area', shape: 'polygon', geometry: [0, 0, 0, 1, 1, 0] },
    })
    const w = mountPage()
    await flush(w)
    // Circle inputs only render for shape=circle.
    expect(w.find('#area-center-lat').exists()).toBe(false)
    expect(w.find('#area-radius').exists()).toBe(false)
    // The WIP banner explains the disabled polygon/rectangle path.
    expect(w.text()).toContain('Stage 5c.4')
  })
})
