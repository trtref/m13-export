// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// R7.PAGE27-A11Y — Page 2.6 (Environment) accessibility (Rule #31 category 7 /
// WCAG). Before this the surface-condition <label>s lacked `for` (and the
// <input>s lacked `id` — no programmatic association), the atmosphere
// isa/custom picker was a plain pair of <button>s with no radiogroup/radio/
// aria-checked semantics, the per-layer wind inputs had no accessible name
// (only visual <div> column headers), and the icon-only remove button had no
// aria-label.
//
// Mirrors the Page 2.5 pattern (page25_a11y.spec.ts): role="radiogroup" +
// role="radio" + :aria-checked for the single-select picker, and <label for> +
// <input id> for the labelled fields. Wind-layer inputs use per-row aria-label
// (repeated table-like rows where for/id per row is noisier than aria-label).
//
// @req SR-MIS-001 Rule #31 WCAG-1.3.1 WCAG-4.1.2
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import Page27Environment from '@/views/stage2/Page27Environment.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import {
  SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS,
  freshSimulationScenarioEnvironment,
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
  wrapper = mount(Page27Environment, {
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

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

describe('Page 2.6 a11y — atmosphere picker as a radiogroup (WCAG 4.1.2)', () => {
  it('marks the isa/custom picker as a radiogroup with exactly one checked radio', async () => {
    const w = mountPage()
    await flush(w)
    // J-ENV-MSIS-CLARITY — the lower toggle is the surface-conditions SOURCE,
    // relabelled from the ambiguous "Atmosphere model / ISA standard" so it no
    // longer looks like a second ISA-vs-MSIS choice.
    const group = w.find('[role="radiogroup"][aria-label="Surface conditions"]')
    expect(group.exists()).toBe(true)
    const radios = group.findAll('[role="radio"]')
    expect(radios.length).toBe(2)
    const checked = radios.filter((r) => r.attributes('aria-checked') === 'true')
    expect(checked.length).toBe(1)
    // freshSimulationScenarioEnvironment() defaults to 'isa' (surface = From profile).
    expect(checked[0].text()).toBe('From profile')
  })

  it('moves aria-checked to Custom override when the toggle is switched', async () => {
    useSimulationScenarioStore().update({
      environment: { ...freshSimulationScenarioEnvironment(), atmosphere: 'custom' } as unknown as Record<string, unknown>,
    })
    const w = mountPage()
    await flush(w)
    const checked = w
      .find('[role="radiogroup"][aria-label="Surface conditions"]')
      .findAll('[role="radio"]')
      .filter((r) => r.attributes('aria-checked') === 'true')
    expect(checked.length).toBe(1)
    expect(checked[0].text()).toBe('Custom override')
  })
})

describe('Page 2.6 a11y — surface-condition label↔input association (WCAG 1.3.1)', () => {
  // J-ENV-MSIS Phase 5B — in reference (ISA) mode surface temp + pressure are
  // DERIVED read-only from the atmosphere profile (no editable input), so their
  // labels associate the read-only value via `aria-labelledby` instead of a
  // dangling `for`. Only humidity stays a manual input in reference mode.
  it('reference mode: humidity keeps for/id, derived temp+pressure use aria-labelledby', async () => {
    const w = mountPage()
    await flush(w)
    const labels = w.findAll('label[for]')
    // Only the humidity field is an editable input in reference mode.
    expect(labels.length).toBe(1)
    expect(labels[0].attributes('for')).toBe('env-humidity')
    const humidity = w.find('#env-humidity')
    expect(humidity.exists()).toBe(true)
    expect(humidity.element.tagName).toBe('INPUT')

    // The derived temp + pressure read-only values are labelled via
    // aria-labelledby pointing at their (for-less) labels.
    const temp = w.find('[data-testid="surface-temp-derived"]')
    expect(temp.attributes('aria-labelledby')).toBe('env-surface-temp-label')
    expect(w.find('#env-surface-temp-label').exists()).toBe(true)
    const pressure = w.find('[data-testid="surface-pressure-derived"]')
    expect(pressure.attributes('aria-labelledby')).toBe(
      'env-surface-pressure-label',
    )
    expect(w.find('#env-surface-pressure-label').exists()).toBe(true)
  })

  it('override (custom) mode: all three surface fields associate label↔input via for/id', async () => {
    useSimulationScenarioStore().update({
      environment: {
        ...freshSimulationScenarioEnvironment(),
        atmosphere: 'custom',
      } as unknown as Record<string, unknown>,
    })
    const w = mountPage()
    await flush(w)
    const labels = w.findAll('label[for]')
    expect(labels.length).toBe(3)
    const ids = labels.map((l) => l.attributes('for'))
    expect(ids.sort()).toEqual(
      ['env-humidity', 'env-surface-pressure', 'env-surface-temp'],
    )
    for (const label of labels) {
      const id = label.attributes('for')
      expect(id, 'label has a non-empty for').toBeTruthy()
      const input = w.find(`#${id}`)
      expect(input.exists(), `input #${id} exists`).toBe(true)
      expect(input.element.tagName).toBe('INPUT')
    }
  })
})

describe('Page 2.6 a11y — wind-layer inputs + remove button names (WCAG 4.1.2)', () => {
  it('gives every wind-layer input a per-row accessible name', async () => {
    useSimulationScenarioStore().update({
      environment: {
        ...freshSimulationScenarioEnvironment(),
        windLayers: SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS.map((layer) => ({ ...layer })),
      } as unknown as Record<string, unknown>,
    })
    const w = mountPage()
    await flush(w)
    // This test explicitly enables the 4-layer starter × 3 named inputs.
    const labelled = w
      .findAll('input[aria-label]')
      .map((i) => i.attributes('aria-label') ?? '')
      .filter((name) => /^Wind layer \d+ /.test(name))
    expect(labelled.length).toBe(12)
    // Row 1 carries all three field names with the layer index.
    expect(labelled).toContain('Wind layer 1 altitude (metres)')
    expect(labelled).toContain('Wind layer 1 speed (metres per second)')
    expect(labelled).toContain('Wind layer 1 heading (degrees from north)')
  })

  it('gives each icon-only remove button an aria-label', async () => {
    useSimulationScenarioStore().update({
      environment: {
        ...freshSimulationScenarioEnvironment(),
        windLayers: SIMULATION_SCENARIO_WIND_PROFILE_STARTER_LAYERS.map((layer) => ({ ...layer })),
      } as unknown as Record<string, unknown>,
    })
    const w = mountPage()
    await flush(w)
    const removeButtons = w
      .findAll('button[aria-label]')
      .filter((b) => (b.attributes('aria-label') ?? '').startsWith('Remove wind layer'))
    // One per layer (4 default layers).
    expect(removeButtons.length).toBe(4)
    expect(removeButtons[0].attributes('aria-label')).toBe('Remove wind layer 1')
  })
})
