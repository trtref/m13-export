// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.21.21-F1 — Page 2.3 launch-window ordering warning (Finding #1 of the
// Page 2.3 Rule #31 deep inspection).
//
// The launch window is operations-layer metadata (Rule #4 layer 8): it is
// recorded in mission.yaml + shown in the Stage 2.10 review but has NO physics
// consumer (the 6-DOF run always launches at t=0). An end-before-start interval
// is logically impossible, so Page 2.3 shows an operator-visible warning that
// mirrors the backend `_window_order` validators on missions.LaunchSetupSpec +
// missions.LaunchSetupSpec. A one-sided (open-ended) window is valid.
//
// @req SR-LAUNCH-UI-001 Rule #16 Rule #36 Rule #31
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { ref } from 'vue'

import Page23LaunchSetup from '@/views/stage2/Page23LaunchSetup.vue'
import { useSimulationScenarioStore } from '@/stores/useSimulationScenarioStore'
import type { LaunchSetupSpec } from '@/types/simulationScenario'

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
  wrapper = mount(Page23LaunchSetup, {
    global: {
      provide: { wizardSigned: ref(false) },
      stubs: {
        WizardFooter: {
          name: 'WizardFooter',
          template: '<div data-testid="footer-stub" />',
          props: ['pages', 'canContinue'],
        },
        BaseLauncherForm: {
          name: 'BaseLauncherForm',
          template: '<div data-testid="base-form-stub" />',
          props: ['archetype'],
        },
        LauncherTypePicker: {
          name: 'LauncherTypePicker',
          template: '<div data-testid="picker-stub" />',
          props: ['selected', 'disabled', 'disabledTooltip'],
          emits: ['select'],
        },
      },
    },
  })
  return wrapper
}

function seed(
  mission: ReturnType<typeof useSimulationScenarioStore>,
  windowStart: string | null,
  windowEnd: string | null,
): void {
  const s: LaunchSetupSpec = {
    elevation_deg: 80,
    azimuth_mode: "manual",
    azimuth_deg: 90,
    window_start: windowStart,
    window_end: windowEnd,
  }
  mission.update({ launchSetup: s })
}

async function flush(w: VueWrapper): Promise<void> {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

function warningShown(w: VueWrapper): boolean {
  return w.find('[data-testid="window-order-warning"]').exists()
}

describe('Page 2.3 launch-window ordering warning (F1)', () => {
  it('shows the warning when close is before open', async () => {
    const mission = useSimulationScenarioStore()
    seed(mission, '2026-05-30T18:00', '2026-05-30T17:00') // end < start
    const w = mountPage()
    await flush(w)
    expect(warningShown(w)).toBe(true)
  })

  it('hides the warning for a valid (open < close) window', async () => {
    const mission = useSimulationScenarioStore()
    seed(mission, '2026-05-30T17:00', '2026-05-30T18:00')
    const w = mountPage()
    await flush(w)
    expect(warningShown(w)).toBe(false)
  })

  it('hides the warning for an equal-bounds (zero-length) window', async () => {
    const mission = useSimulationScenarioStore()
    seed(mission, '2026-05-30T17:00', '2026-05-30T17:00')
    const w = mountPage()
    await flush(w)
    expect(warningShown(w)).toBe(false)
  })

  it('hides the warning for a one-sided (open-ended) window', async () => {
    const mission = useSimulationScenarioStore()
    seed(mission, '2026-05-30T17:00', null)
    const w = mountPage()
    await flush(w)
    expect(warningShown(w)).toBe(false)
  })

  it('hides the warning when both bounds are unset', async () => {
    const mission = useSimulationScenarioStore()
    seed(mission, null, null)
    const w = mountPage()
    await flush(w)
    expect(warningShown(w)).toBe(false)
  })

  it('reflects honest copy — no "immediate-on-command" claim, states no sim drive', () => {
    const mission = useSimulationScenarioStore()
    seed(mission, null, null)
    const w = mountPage()
    const text = w.text()
    expect(text).not.toContain('immediate-on-command')
    expect(text).toContain('mission.yaml')
  })

  it('renders the launch window as a metadata card, not raw form rows', async () => {
    const mission = useSimulationScenarioStore()
    seed(mission, null, null)
    const w = mountPage()
    await flush(w)

    const card = w.find('[data-testid="launch-window-card"]')
    expect(card.exists()).toBe(true)
    expect(card.classes()).toContain('rounded-lg')
    expect(card.text()).toContain('mission metadata')
    expect(w.find('#window-start').classes()).toContain('[color-scheme:dark]')
  })
})
