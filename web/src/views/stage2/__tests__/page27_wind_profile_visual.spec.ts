// @vitest-environment jsdom
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { ref } from 'vue'

import { WIND_LAYER_SELECTION_KEY } from '@/lib/windProfileSelection'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import { freshSimulationScenarioEnvironment } from '@/types/simulationScenario'
import Page27Environment from '@/views/stage2/Page27Environment.vue'

let wrapper: VueWrapper | null = null

function seed() {
  useSimulationScenarioStore().update({
    environment: {
      ...freshSimulationScenarioEnvironment(),
      atmosphere: 'custom',
      windLayers: [
        { altitude_m: 5000, speed_mps: 12, heading_deg: 270 },
        { altitude_m: 0, speed_mps: 3, heading_deg: 90 },
        { altitude_m: 5000, speed_mps: 18, heading_deg: 180 },
        { altitude_m: 12000, speed_mps: 40, heading_deg: 45 },
      ],
    } as unknown as Record<string, unknown>,
  })
}

function mountPage(signed = false) {
  const selection = ref(0)
  wrapper = mount(Page27Environment, {
    global: {
      provide: {
        [WIND_LAYER_SELECTION_KEY as symbol]: selection,
        wizardSigned: ref(signed),
      },
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="footer-stub" />',
        },
      },
    },
  })
  return { wrapper, selection }
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

beforeEach(() => {
  setActivePinia(createPinia())
  localStorage.clear()
  seed()
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('Page 2.6 interactive wind profile', () => {
  it('co-locates the atmospheric map before rows/footer and shares live selection', async () => {
    const { wrapper: w, selection } = mountPage()
    await flush(w)

    const workspace = w.get('[data-testid="wind-visual-workspace"]')
    const map = w.findComponent({ name: 'MissionMap' })
    const firstRow = w.get('[data-wind-layer-index="0"]')
    const footer = w.get('[data-testid="footer-stub"]')
    expect(map.exists()).toBe(true)
    expect(map.props('atmosphericMode')).toBe(true)
    expect(map.props('showFootprint')).toBeUndefined()
    expect(map.props('showTrajectory')).toBe(false)
    expect(map.props('windLayers')).toHaveLength(4)
    expect(
      workspace.element.compareDocumentPosition(firstRow.element) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(
      workspace.element.compareDocumentPosition(footer.element) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()

    map.vm.$emit('select-wind-layer', 3)
    await flush(w)
    expect(selection.value).toBe(3)
    expect(w.get('[data-wind-layer-index="3"]').classes()).toContain(
      'border-accent/65',
    )
  })

  it('uses non-clipping responsive wind rows for representative maximum values', async () => {
    const { wrapper: w } = mountPage()
    await flush(w)
    const row = w.get('[data-wind-layer-index="0"]')
    expect(row.classes()).toContain('grid-cols-1')
    expect(row.classes()).toContain('sm:grid-cols-2')

    const altitude = w.get<HTMLInputElement>(
      'input[aria-label="Wind layer 1 altitude (metres)"]',
    )
    const speed = w.get<HTMLInputElement>(
      'input[aria-label="Wind layer 1 speed (metres per second)"]',
    )
    const heading = w.get<HTMLInputElement>(
      'input[aria-label="Wind layer 1 heading (degrees from north)"]',
    )
    for (const input of [altitude, speed, heading]) {
      expect(input.classes()).toContain('min-w-[7ch]')
    }
    await altitude.setValue('60000')
    await speed.setValue('150.0')
    await heading.setValue('359')
    expect(altitude.element.value).toBe('60000')
    expect(speed.element.value).toBe('150')
    expect(heading.element.value).toBe('359')
  })

  it('keeps wind off until the operator explicitly enables the starter profile', async () => {
    useSimulationScenarioStore().draft.environment = {
      ...freshSimulationScenarioEnvironment(),
      windLayers: [],
    } as unknown as Record<string, unknown>

    const { wrapper: w } = mountPage()
    await flush(w)

    expect(w.findAll('[data-layer-index]')).toHaveLength(0)
    expect(w.get('[data-testid="wind-profile-off"]').text()).toContain('Wind profile is off')
    expect(useSimulationScenarioStore().draft.environment).toMatchObject({ windLayers: [] })

    const enable = w.findAll('button').find((button) =>
      button.text().includes('Enable wind profile'),
    )!
    await enable.trigger('click')
    await flush(w)

    expect(w.findAll('[data-layer-index]')).toHaveLength(4)
    expect(useSimulationScenarioStore().draft.environment).toMatchObject({
      windLayers: expect.arrayContaining([
        expect.objectContaining({ altitude_m: 0, speed_mps: 3, heading_deg: 270 }),
      ]),
    })
  })

  it('updates plot position, exact readout, and FROM→TOWARD arrow in the same tick', async () => {
    const { wrapper: w } = mountPage()
    await flush(w)
    const pointBefore = w.get('[data-layer-index="0"]')
    const oldX = pointBefore.attributes('data-plot-x')
    const oldY = pointBefore.attributes('data-plot-y')

    await w.get('input[aria-label="Wind layer 1 altitude (metres)"]').setValue('9000')
    await w.get('input[aria-label="Wind layer 1 speed (metres per second)"]').setValue('30.5')
    await w.get('input[aria-label="Wind layer 1 heading (degrees from north)"]').setValue('450')
    await w.vm.$nextTick()

    const pointAfter = w.get('[data-layer-index="0"]')
    expect(pointAfter.attributes('data-plot-x')).not.toBe(oldX)
    expect(pointAfter.attributes('data-plot-y')).not.toBe(oldY)
    const arrow = pointAfter.get('[data-arrow-heading]')
    expect(arrow.attributes('data-from-heading')).toBe('90')
    expect(arrow.attributes('data-arrow-heading')).toBe('270')
    const readout = w.get('[data-testid="wind-profile-selected-readout"]').text()
    expect(readout).toContain('9000')
    expect(readout).toContain('30.5')
    expect(readout).toContain('FROM 90° E→TOWARD 270° W')

    await w.get('input[aria-label="Wind layer 1 heading (degrees from north)"]').setValue('-450')
    expect(
      (useSimulationScenarioStore().draft.environment as { windLayers: Array<{ heading_deg: number }> })
        .windLayers[0].heading_deg,
    ).toBe(270)
  })

  it('synchronizes chart selection with form rows without persisting selection', async () => {
    const before = JSON.parse(JSON.stringify(useSimulationScenarioStore().draft.environment))
    const { wrapper: w, selection } = mountPage()
    await flush(w)

    await w.get('[data-layer-index="2"]').trigger('click')
    expect(selection.value).toBe(2)
    expect(w.get('[data-wind-layer-index="2"]').classes().join(' ')).toContain(
      'border-accent/65',
    )

    await w
      .get('input[aria-label="Wind layer 2 altitude (metres)"]')
      .trigger('focusin')
    expect(selection.value).toBe(1)
    expect(useSimulationScenarioStore().draft.environment).toEqual(before)
  })

  it('adds and removes chart layers immediately and keeps the signed chart inspectable', async () => {
    const { wrapper: w } = mountPage()
    await flush(w)
    expect(w.findAll('[data-layer-index]')).toHaveLength(4)
    const add = w.findAll('button').find((button) => button.text().includes('Add layer'))!
    await add.trigger('click')
    await flush(w)
    expect(w.findAll('[data-layer-index]')).toHaveLength(5)

    const remove = w.get('button[aria-label="Remove wind layer 5"]')
    await remove.trigger('click')
    await flush(w)
    expect(w.findAll('[data-layer-index]')).toHaveLength(4)

    w.unmount()
    wrapper = null
    const signed = mountPage(true).wrapper
    await flush(signed)
    expect(signed.findAll('[data-layer-index]')).toHaveLength(4)
    signed.get('[data-testid="wind-profile-chart"]')
    for (const input of signed.findAll('input')) {
      expect((input.element as HTMLInputElement).disabled).toBe(true)
    }
  })
})
