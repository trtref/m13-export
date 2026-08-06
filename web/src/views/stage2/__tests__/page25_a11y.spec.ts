// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.78 — Page 2.5 (Target details) accessibility (Rule #31 category 7 /
// WCAG). Before this every <label> lacked `for` and every <input> lacked `id`
// (no programmatic association — clicking the label didn't focus the field, a
// screen reader couldn't name it), and the vehicle / shape / test-kind /
// measurement-goals button groups were plain <button>s with no
// radiogroup/radio/aria-checked (single-select) or aria-pressed (multi-select)
// semantics.
//
// Mirrors the Page 2.4 picker pattern (role="radiogroup" + role="radio" +
// :aria-checked) and the Page 2.3 label/input pattern (<label for> + <input id>).
//
// @req SR-GUI-WIRE-001 Rule #31 WCAG-1.3.1 WCAG-4.1.2
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page25TargetDetails from '@/views/stage2/Page25TargetDetails.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import type {
  AreaTargetSpec,
  MovingTargetSpec,
  NoneTargetSpec,
  StationaryTargetSpec,
} from '@/types/simulationScenario'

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

const STATIONARY: StationaryTargetSpec = {
  type: 'stationary',
  lat_deg: 10,
  lon_deg: 20,
  alt_m: 0,
  facility: 'bridge',
  radius_m: 5,
  cep_m: 5,
  tot_s: null,
}

const MOVING: MovingTargetSpec = {
  type: 'moving',
  vehicle: 'missile',
  initial_lat_deg: 10,
  initial_lon_deg: 20,
  initial_alt_m: 5000,
  speed_mps: 250,
  heading_deg: 90,
  maneuverability_g: 4,
  maneuver_g: 3,
  maneuver_dir: 'left',
  maneuver_kind: 'constant',
  maneuver_freq_rad_s: 0,
}

const AREA: AreaTargetSpec = { type: 'area', shape: 'polygon', geometry: [0, 0, 50] }

const NONE: NoneTargetSpec = {
  type: 'none',
  testKind: 'endurance',
  measurementGoals: ['max-Q', 'apogee'],
}

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

describe('Page 2.5 a11y label↔input association (J-R7.78, WCAG 1.3.1)', () => {
  it('associates every stationary label with a real input via for/id', async () => {
    useSimulationScenarioStore().update({ targetType: 'stationary', target: { ...STATIONARY } })
    const w = mountPage()
    await flush(w)
    const labels = w.findAll('label[for]')
    expect(labels.length).toBe(7) // lat/lon/alt/facility/radius/cep/tot
    for (const label of labels) {
      const id = label.attributes('for')
      expect(id, 'label has a non-empty for').toBeTruthy()
      // The referenced input must exist (programmatic association).
      expect(w.find(`#${id}`).exists(), `input #${id} exists`).toBe(true)
      expect(w.find(`#${id}`).element.tagName).toBe('INPUT')
    }
  })

  it('associates every moving label with a real input via for/id', async () => {
    useSimulationScenarioStore().update({ targetType: 'moving', target: { ...MOVING } })
    const w = mountPage()
    await flush(w)
    const labels = w.findAll('label[for]')
    expect(labels.length).toBe(6) // initial lat/lon/alt, speed, heading, maneuver frequency
    for (const label of labels) {
      const id = label.attributes('for')
      expect(w.find(`#${id}`).exists(), `input #${id} exists`).toBe(true)
    }
  })
})

describe('Page 2.5 a11y single-select pickers as radiogroups (J-R7.78, WCAG 4.1.2)', () => {
  it('marks the moving vehicle picker as a radiogroup with exactly one checked radio', async () => {
    useSimulationScenarioStore().update({ targetType: 'moving', target: { ...MOVING } })
    const w = mountPage()
    await flush(w)
    const group = w.find('[role="radiogroup"][aria-label="Target vehicle"]')
    expect(group.exists()).toBe(true)
    const radios = group.findAll('[role="radio"]')
    expect(radios.length).toBe(4)
    const checked = radios.filter((r) => r.attributes('aria-checked') === 'true')
    expect(checked.length).toBe(1)
    expect(checked[0].text()).toBe('missile') // MOVING.vehicle
  })

  it('marks the area shape picker as a radiogroup tracking the selection', async () => {
    useSimulationScenarioStore().update({ targetType: 'area', target: { ...AREA } })
    const w = mountPage()
    await flush(w)
    const group = w.find('[role="radiogroup"][aria-label="Area shape"]')
    expect(group.exists()).toBe(true)
    const checked = group.findAll('[role="radio"]').filter(
      (r) => r.attributes('aria-checked') === 'true',
    )
    expect(checked.length).toBe(1)
    expect(checked[0].text()).toBe('polygon') // AREA.shape
  })

  it('marks the test-kind picker as a radiogroup tracking the selection', async () => {
    useSimulationScenarioStore().update({ targetType: 'none', target: { ...NONE } })
    const w = mountPage()
    await flush(w)
    const group = w.find('[role="radiogroup"][aria-label="Test kind"]')
    expect(group.exists()).toBe(true)
    const checked = group.findAll('[role="radio"]').filter(
      (r) => r.attributes('aria-checked') === 'true',
    )
    expect(checked.length).toBe(1)
    expect(checked[0].text()).toBe('endurance') // NONE.testKind
  })
})

describe('Page 2.5 a11y multi-select goals as aria-pressed toggles (J-R7.78)', () => {
  it('marks measurement goals as a group of aria-pressed toggle buttons', async () => {
    useSimulationScenarioStore().update({ targetType: 'none', target: { ...NONE } })
    const w = mountPage()
    await flush(w)
    const group = w.find('[role="group"][aria-label="Measurement goals"]')
    expect(group.exists()).toBe(true)
    const toggles = group.findAll('button[aria-pressed]')
    expect(toggles.length).toBe(6)
    const pressed = toggles.filter((b) => b.attributes('aria-pressed') === 'true')
    // NONE selects max-Q + apogee.
    expect(pressed.map((b) => b.text()).sort()).toEqual(['apogee', 'max-Q'])
  })
})
