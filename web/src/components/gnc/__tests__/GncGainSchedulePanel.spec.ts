// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// web/src/components/gnc/__tests__/GncGainSchedulePanel.spec.ts
//
// J-GNC-LIVE-LAB.GAINSCHEDULE-MIGRATION — mount tests for the gain-
// schedule wrapper card.
//
// The panel itself is a thin wrapper (no heatmap math, no editor
// modal — those live in the existing `Page34bGainSchedule.vue`
// which we lazy-load via `defineAsyncComponent`). The tests pin
// the contract the wrapper adds:
//
//   1. Rule #46 controller-kind awareness — `lqr`/`three-loop`/
//      `h-infinity`/`sliding-mode-control`/`pid-cascade` get the 'full'
//      badge (SMC + pid-cascade after their wire-through debts closed);
//      `indi`/`linear-mpc`/`l1-adaptive` get 'scalar' + the honest
//      fallback note; `passthrough`/`nonlinear-mpc`/`autothrottle`
//      get 'none' + the by-design note.
//   2. Collapse-by-default — the embed only mounts when the
//      operator clicks the header.
//   3. Honest "no rocket id" state when cloneSource is unset.
//
// We mock `useVehicleStore` + `useGncStore` directly (rather than
// hydrating full Pinia state) because the surface tests want to
// flip `control.backend` + `cloneSource` per case without dragging
// the full draft hydrators in. The mocks expose the EXACT fields
// the panel reads.

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent, h, reactive } from 'vue'
import { setActivePinia, createPinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import GncGainSchedulePanel from '../GncGainSchedulePanel.vue'

// ── Store mocks ─────────────────────────────────────────────────────

const mockGncState = {
  draft: { control: { backend: 'lqr' } } as {
    control?: { backend?: string; gainScheduleEnabled?: boolean }
  },
  isUpstreamSigned: false,
  isAuthoringLocked: false,
}
// J-CLONESOURCE-SEMANTIC-SPLIT (2026-06-22): the panel now reads through
// `resolveLineagePresetId(vehicle.draft)` so the mock seeds BOTH the
// legacy cloneSource field AND the lineage so the SSOT helper returns
// the same id.
const mockVehicleState = {
  draft: {
    cloneSource: 'qabthah1',
    physicsLineage: {
      kind: 'library-clone',
      representativeId: 'qabthah1',
      recordedAt: '2026-06-22T00:00:00Z',
    },
  } as {
    cloneSource?: string | null
    physicsLineage?: {
      kind: string
      representativeId: string | null
      recordedAt: string
    }
  },
}

vi.mock('@/stores/useGncStore', () => ({
  useGncStore: () => mockGncState,
}))

vi.mock('@/stores/useVehicleStore', () => ({
  useVehicleStore: () => mockVehicleState,
}))

// Lazy-load stub — the wrapper imports `Page34bGainSchedule` via
// `defineAsyncComponent(() => import(...))`. The async chunk
// resolution in jsdom never settles inside a synchronous mount,
// so the inner component shows up as an HTML comment placeholder.
// We don't test the embed content here (Page34bGainSchedule has
// its own spec); we only test that the wrapper renders the
// expand container when conditions are right.
vi.mock('@/views/stage3/Page34bGainSchedule.vue', () => {
  // Vue's `defineAsyncComponent` resolver inspects the resolved
  // module for ESM flags (`__esModule`) + internal Vue markers
  // (`__isTeleport`, etc.). A bare `{ default: ... }` object trips
  // an unhandled rejection on the resolver path even though every
  // assertion in the test still passes. Returning a defineComponent
  // wrapped in an `__esModule: true` envelope satisfies both
  // sides of the contract.
  const Stub = defineComponent({
    name: 'Page34bGainSchedule',
    props: {
      rocketId: { type: [String, null], default: null },
      readonly: { type: Boolean, default: false },
    },
    setup(props) {
      return () =>
        h(
          'div',
          {
            'data-testid': 'page34b-embed',
            'data-readonly': String(props.readonly),
          },
          '[Page34bGainSchedule embed]',
        )
    },
  })
  return { __esModule: true, default: Stub }
})

beforeEach(() => {
  setActivePinia(createPinia())
  mockGncState.draft = { control: { backend: 'lqr' } }
  mockGncState.isUpstreamSigned = false
  mockGncState.isAuthoringLocked = false
  mockVehicleState.draft = { cloneSource: 'qabthah1', physicsLineage: { kind: 'library-clone', representativeId: 'qabthah1', recordedAt: '2026-06-22T00:00:00Z' } }
})

// ── Tests ───────────────────────────────────────────────────────────

describe('GncGainSchedulePanel — mount + Rule #94 surface', () => {
  it('mounts with the testid + Rule #94 surface tag', () => {
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-testid="gnc-gain-schedule-panel"]').exists()).toBe(true)
    expect(w.find('[data-rule94-surface="gnc-gain-schedule"]').exists()).toBe(true)
  })

  it('does not display raw i18n keys (translation completeness)', () => {
    const w = mount(GncGainSchedulePanel)
    expect(w.text()).not.toMatch(/gncGainSchedule\.\w+/)
    expect(w.text()).toContain('Gain schedule')
  })
})

describe('GncGainSchedulePanel — Rule #46 controller-kind awareness (full support)', () => {
  it.each([
    ['lqr'],
    ['three-loop'],
    ['h-infinity'],
    // SMC + pid-cascade joined full support when their wire-through debts
    // closed (J-R-CTRL-1-WIRE-smc + J-R-CTRL-1-WIRE-pid-cascade) — the C++
    // compute() consumes the schedule per tick AND the authoring pipeline
    // (design_*_schedule + loader + regenerate endpoint) is complete.
    ['sliding-mode-control'],
    ['smc'],
    ['pid-cascade'],
    ['pid'],
  ])('shows the "full" badge for the %s backend', (backend) => {
    mockGncState.draft = { control: { backend } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-support="full"]').exists()).toBe(true)
    expect(w.find('[data-support="full"]').text()).toContain('schedule wired')
  })

  it('does NOT show scalar / none notes when support is full', () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="scalar-note"]').exists()).toBe(false)
    expect(w.find('[data-state="none-note"]').exists()).toBe(false)
  })

  it('normalizes a legacy undefined flag to the only non-schedule state: Static', () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="auto-mode-note"]').exists()).toBe(false)
    expect(w.find('[data-state="static-mode-note"]').exists()).toBe(true)
    expect(w.text()).toContain('Static-gains mode')
  })

  it('shows the static suppression note only when gainScheduleEnabled is explicitly false', () => {
    mockGncState.draft = { control: { backend: 'lqr', gainScheduleEnabled: false } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="static-mode-note"]').exists()).toBe(true)
    expect(w.find('[data-state="auto-mode-note"]').exists()).toBe(false)
    expect(w.text()).toContain('will NOT drive the flight')
  })
})

describe('GncGainSchedulePanel — Rule #46 awareness (declared_but_scalar)', () => {
  it.each([
    ['indi'],
    ['linear-mpc'],
    ['l1-adaptive'],
  ])('shows the "scalar" badge + honest fallback note for %s', (backend) => {
    mockGncState.draft = { control: { backend } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-support="scalar"]').exists()).toBe(true)
    expect(w.find('[data-support="scalar"]').text()).toContain('scalar fallback')
    // Honest amber note explaining why edits won't reach the runtime.
    expect(w.find('[data-state="scalar-note"]').exists()).toBe(true)
    expect(w.find('[data-state="scalar-note"]').text()).toContain('scalar baselines')
  })

  it('does NOT mount the embed when support is scalar', () => {
    mockGncState.draft = { control: { backend: 'indi' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(false)
    expect(w.find('[data-state="collapsed-hint"]').exists()).toBe(false)
  })
})

describe('GncGainSchedulePanel — Rule #46 awareness (not applicable)', () => {
  it.each([
    ['passthrough'],
    ['nonlinear-mpc'],
    ['autothrottle'],
  ])('shows the "none" badge + by-design note for %s', (backend) => {
    mockGncState.draft = { control: { backend } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-support="none"]').exists()).toBe(true)
    expect(w.find('[data-support="none"]').text()).toContain('N/A')
    expect(w.find('[data-state="none-note"]').exists()).toBe(true)
    expect(w.find('[data-state="none-note"]').text()).toContain('does not support')
  })

  it('shows "none" for an unknown backend (fail-closed default)', () => {
    mockGncState.draft = { control: { backend: 'wat-is-this-controller' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-support="none"]').exists()).toBe(true)
  })

  it('shows "none" for an empty backend string', () => {
    mockGncState.draft = { control: { backend: '' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-support="none"]').exists()).toBe(true)
  })
})

describe('GncGainSchedulePanel — no-rocket-id state', () => {
  it('shows the "no rocket id" warning when cloneSource is null', () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    mockVehicleState.draft = { cloneSource: null, physicsLineage: { kind: 'scratch', representativeId: null, recordedAt: '' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="no-rocket-id"]').exists()).toBe(true)
    expect(w.find('[data-state="no-rocket-id"]').text()).toContain('cloneSource')
  })

  it('does NOT mount the embed when cloneSource is null (no useless 404)', () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    mockVehicleState.draft = { cloneSource: null, physicsLineage: { kind: 'scratch', representativeId: null, recordedAt: '' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(false)
  })

  it('shows "no rocket id" when cloneSource is an empty string', () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    mockVehicleState.draft = { cloneSource: '', physicsLineage: { kind: 'scratch', representativeId: null, recordedAt: '' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="no-rocket-id"]').exists()).toBe(true)
  })
})

describe('GncGainSchedulePanel — collapse + expand (Rule #94)', () => {
  it('renders the collapsed hint when full support + rocket id but not expanded', () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    mockVehicleState.draft = { cloneSource: 'qabthah1', physicsLineage: { kind: 'library-clone', representativeId: 'qabthah1', recordedAt: '2026-06-22T00:00:00Z' } }
    const w = mount(GncGainSchedulePanel)
    expect(w.find('[data-state="collapsed-hint"]').exists()).toBe(true)
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(false)
  })

  it('mounts the embed when the operator clicks the header', async () => {
    mockGncState.draft = { control: { backend: 'lqr' } }
    mockVehicleState.draft = { cloneSource: 'qabthah1', physicsLineage: { kind: 'library-clone', representativeId: 'qabthah1', recordedAt: '2026-06-22T00:00:00Z' } }
    const w = mount(GncGainSchedulePanel)
    await w.find('header').trigger('click')
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(true)
    expect(w.find('[data-state="collapsed-hint"]').exists()).toBe(false)
  })

  it('keeps the editor openable in read-only mode but passes readonly to the embed', async () => {
    mockGncState.draft = { control: { backend: 'lqr', gainScheduleEnabled: false } }
    mockVehicleState.draft = { cloneSource: 'qabthah1', physicsLineage: { kind: 'library-clone', representativeId: 'qabthah1', recordedAt: '2026-06-22T00:00:00Z' } }
    const w = mount(GncGainSchedulePanel, { props: { readOnly: true } })
    await w.find('header').trigger('click')
    await flushPromises()
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(true)
    expect(w.find('[data-testid="page34b-embed"]').attributes('data-readonly')).toBe('true')
    expect(w.find('[data-state="static-mode-note"]').text()).toContain('locked catalog')
  })

  it('does not toggle when header is clicked on a "scalar" or "none" backend', async () => {
    mockGncState.draft = { control: { backend: 'indi' } }
    const w = mount(GncGainSchedulePanel)
    await w.find('header').trigger('click')
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(false)
  })
})

describe('GncGainSchedulePanel — auto-expand on SCHEDULE mode (J-OOSC-GAIN-SCHEDULE-2D-EDITOR)', () => {
  it('auto-expands the heatmap editor when gainScheduleEnabled is true', async () => {
    mockGncState.draft = { control: { backend: 'lqr', gainScheduleEnabled: true } }
    mockVehicleState.draft = { cloneSource: 'qabthah1', physicsLineage: { kind: 'library-clone', representativeId: 'qabthah1', recordedAt: '2026-06-22T00:00:00Z' } }
    const w = mount(GncGainSchedulePanel)
    await w.vm.$nextTick()
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(true)
  })

  it('keeps Regenerate authoring enabled when only the upstream vehicle/mission is signed', async () => {
    mockGncState.draft = { control: { backend: 'pid-cascade', gainScheduleEnabled: true } }
    mockGncState.isUpstreamSigned = true
    mockGncState.isAuthoringLocked = false
    const w = mount(GncGainSchedulePanel)
    await flushPromises()
    expect(w.find('[data-testid="page34b-embed"]').attributes('data-readonly')).toBe('false')
  })

  it('locks Regenerate authoring when the GNC draft itself is locked', async () => {
    mockGncState.draft = { control: { backend: 'pid-cascade', gainScheduleEnabled: true } }
    mockGncState.isAuthoringLocked = true
    const w = mount(GncGainSchedulePanel)
    await flushPromises()
    expect(w.find('[data-testid="page34b-embed"]').attributes('data-readonly')).toBe('true')
  })

  it('auto-collapses when switching back to STATIC mode', async () => {
    const reactiveDraft = reactive({ control: { backend: 'lqr', gainScheduleEnabled: true } })
    mockGncState.draft = reactiveDraft
    mockVehicleState.draft = { cloneSource: 'qabthah1', physicsLineage: { kind: 'library-clone', representativeId: 'qabthah1', recordedAt: '2026-06-22T00:00:00Z' } }
    const w = mount(GncGainSchedulePanel)
    await w.vm.$nextTick()
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(true)
    // Switch to STATIC — mutate the reactive property so Vue detects the change
    reactiveDraft.control!.gainScheduleEnabled = false
    await w.vm.$nextTick()
    expect(w.find('[data-state="editor-expanded"]').exists()).toBe(false)
  })
})
