// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
// web/src/views/stage4/__tests__/sim_layout_warnings_integration.spec.ts
//
// J-R7.34.6 — Integration suite for the SimWizardLayout ↔ store ↔
// `<RunWarningsBanner>` wiring.
//
// Three contracts pinned (SANDBOX_MODE_PLAN.md §9 J-R7.34.6):
//
//   1. SimWizardLayout mounts `<RunWarningsBanner>` when
//      `useSimStore.lastRunWarnings.length > 0` (covers every Stage 4
//      page since the layout wraps `<router-view>`).
//   2. SimWizardLayout hides the banner when the list is empty (the
//      default state after `ensureCreated()`).
//   3. Updating `sim.lastRunWarnings` after mount causes the banner
//      to re-render reactively — operators see post-run warnings
//      without navigating away first.
//
// We mock `vue-router::useRoute` because the layout uses it to read
// `route.meta.title` for the page heading; nothing in this suite
// exercises real routing. The router-view + nav children are stubbed
// so the test focuses on the layout's own wiring.
//
// @req SR-DSN-SANDBOX-WARNBAR-005 Rule #16 Rule #20
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// Mock vue-router BEFORE importing the layout so the layout's
// `useRoute()` call lands on the stub.
vi.mock('vue-router', () => ({
  useRoute: () => ({
    meta: { title: 'Simulate' },
    path: '/stage/simulate',
    fullPath: '/stage/simulate',
    name: 'stage.simulate',
    params: {},
    query: {},
    hash: '',
  }),
}))

import SimWizardLayout from '../SimWizardLayout.vue'
import { useSimStore } from '@/stores/useSimStore'
import type { RunWarning } from '@/api/sim'

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const sampleWarn: RunWarning = {
  rule: 'rule-18',
  severity: 'warn',
  message: 'PID may be insufficient for unstable airframe',
  details: { family: 'cruise_missile' },
}

const sampleError: RunWarning = {
  rule: 'rule-32',
  severity: 'error',
  message: 'Out of validated envelope: mach=15',
  details: { mach: 15, kMachMax: 10 },
}

// ---------------------------------------------------------------------------
// Lifecycle
// ---------------------------------------------------------------------------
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

function mountLayout(): VueWrapper {
  return mount(SimWizardLayout, {
    global: {
      // Stub heavy children — `SimWizardNav` reaches into the route
      // table; `router-view` would try to resolve a real route. We
      // care about the layout's own wiring, so both become inert
      // testid sentinels.
      stubs: {
        SimWizardNav: {
          name: 'SimWizardNav',
          template: '<div data-testid="sim-wizard-nav-stub" />',
        },
        'router-view': {
          name: 'router-view',
          template: '<div data-testid="router-view-stub" />',
        },
      },
    },
  })
}

async function flush(w: VueWrapper) {
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

// ---------------------------------------------------------------------------
// 1. Banner visible when warnings are present
// ---------------------------------------------------------------------------
describe('SimWizardLayout → RunWarningsBanner wiring', () => {
  it('0. hides single-page legacy rails and lets Cinema own the full width', async () => {
    wrapper = mountLayout()
    await flush(wrapper)

    expect(wrapper.find('[data-testid="simulate-stage-header"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="sim-wizard-nav-stub"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('Wizard pages')
    expect(wrapper.text()).not.toContain('Run reports')
    expect(wrapper.find('main').classes()).toContain('lg:col-span-12')
  })

  it('1. mounts the compact advisories popover when lastRunWarnings is non-empty', async () => {
    setActivePinia(createPinia())
    const sim = useSimStore()
    sim.lastRunWarnings = Object.freeze([sampleWarn, sampleError])
    wrapper = mountLayout()
    await flush(wrapper)
    // The mount sentinel exists only when the v-if predicate passes.
    expect(wrapper.find('[data-testid="sim-layout-warnings-mount"]').exists()).toBe(true)
    // The shared component opts into its icon-only Stage 4 presentation.
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(true)
    const trigger = wrapper.find('[data-testid="run-warnings-popover-trigger"]')
    expect(trigger.exists()).toBe(true)
    expect(trigger.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-testid="run-warnings-popover-total"]').text()).toBe('2')
    // Warning rows stay out of the DOM until the operator asks for them.
    expect(wrapper.find('[data-testid="run-warning-0"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="run-warnings-popover-panel"]').exists()).toBe(false)

    await trigger.trigger('click')
    const panel = wrapper.find('[data-testid="run-warnings-popover-panel"]')
    expect(panel.exists()).toBe(true)
    expect(panel.classes()).toContain('absolute')
    expect(panel.classes()).toContain('max-h-[60vh]')
    // Both warning rows reach the disclosed panel (idx 0 = warn, idx 1 = error).
    expect(wrapper.find('[data-testid="run-warning-0"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="run-warning-1"]').exists()).toBe(true)
    expect(
      wrapper.find('[data-testid="run-warning-0"]').attributes('data-severity'),
    ).toBe('warn')
    expect(
      wrapper.find('[data-testid="run-warning-1"]').attributes('data-severity'),
    ).toBe('error')
  })

  // -------------------------------------------------------------------------
  // 2. Default state hides the banner
  // -------------------------------------------------------------------------
  it('2. hides the banner when lastRunWarnings is empty (default state)', async () => {
    wrapper = mountLayout()
    await flush(wrapper)
    // Default store state has `lastRunWarnings` frozen as `[]`. The
    // layout's v-if therefore drops both the mount sentinel and the
    // banner's own section.
    expect(wrapper.find('[data-testid="sim-layout-warnings-mount"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(false)
  })

  // -------------------------------------------------------------------------
  // 3. Reactive update after mount → banner renders
  // -------------------------------------------------------------------------
  it('3. updating sim.lastRunWarnings after mount re-renders the banner', async () => {
    wrapper = mountLayout()
    await flush(wrapper)
    const sim = useSimStore()
    // Pre-condition: banner hidden.
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(false)
    // Post-condition after store mutation: banner appears within one
    // tick. This proves Rule #16 reachability — the store reference
    // in the template is reactive, not a snapshot taken at mount time.
    sim.lastRunWarnings = Object.freeze([sampleWarn])
    await flush(wrapper)
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="run-warnings-popover-trigger"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="run-warning-0"]').exists()).toBe(false)
    await wrapper.find('[data-testid="run-warnings-popover-trigger"]').trigger('click')
    expect(wrapper.find('[data-testid="run-warning-0"]').attributes('data-rule')).toBe('rule-18')
    // And reverting the store back to empty hides the banner again
    // (no stale state from the previous render).
    sim.lastRunWarnings = Object.freeze([])
    await flush(wrapper)
    expect(wrapper.find('[data-testid="run-warnings-banner"]').exists()).toBe(false)
  })

  it('4. does not render the retired layout KPI strip when a run snapshot exists', async () => {
    const sim = useSimStore()
    sim.lastRunSnapshot = {
      requestHash: 'f'.repeat(64),
      vehicleVersionAtRun: null,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
      vehicleIdAtRun: null,
      launchModeAtRun: null,
      schedulerRatesAtRun: {
        nav_rate_hz: 1000,
        guidance_rate_hz: 150,
        control_rate_hz: 250,
        telemetry_rate_hz: 50,
        health_rate_hz: 10,
      },
    }
    wrapper = mountLayout()
    await flush(wrapper)

    expect(wrapper.find('[data-testid="run-scheduler-rates-chip"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('KPIs')
  })
})
