// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE77.1 — Rule #77 (Cross-Tab Coherence) wireup test for the
// Stage 2 mission layout. Closes D-MIS-7 (Cross-tab silent state
// drift) end-to-end at the layout / toast level.
//
// What the test proves
// --------------------
// 1. When a sibling tab publishes a `vehicle:clone-source-changed`
//    event (via `_simulateRemoteStorageEvent`, which exercises the
//    storage-fallback delivery path), the layout's subscribed
//    listener fires AND a `toasts.warning(...)` lands in
//    `useToastStore`. The toast text contains BOTH the from and to
//    cloneSource so the operator sees the honest transition.
// 2. The toast also fires for `vehicle:signed` (warning) and
//    `vehicle:unsigned` (info) — proves the layout subscribes to ALL
//    three event kinds, not just the founding `clone-source-changed`.
// 3. The publishing tab's own events are NOT toasted in itself (the
//    `sourceTabId` self-echo filter inside `cross-tab.ts` is active
//    through the layout's subscription chain).
// 4. `onUnmounted` disposes the subscription — after unmount, a
//    remote event no longer produces a toast in the (now-destroyed)
//    layout's slot. This is what stops listener leaks across
//    navigation.
//
// Why mount-level (cat-9 handler-execution proof)
// -----------------------------------------------
// A source-text test can verify the layout imports
// `subscribeWizardChanges` and that the registry contains a matching
// entry — but cannot verify the subscription ACTUALLY runs at mount
// (an `onMounted` order bug or a thrown setup statement would silently
// skip it). The CI gate (`check_cross_tab_coherence.py`) covers the
// contract; this mount test covers the runtime.
//
// vue-router + heavy 3D children + `@/api/simulationScenarios` are stubbed to
// keep the test offline + deterministic (Rule #20). The toast store
// is the only Pinia store under inspection here; the cross-tab
// helper's own unit tests cover transport semantics.
//
// @req SR-DSN-CROSS-TAB-COHERENCE-001 Rule #23 Rule #31 cat-9 Rule #77
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('vue-router', () => ({
  useRoute: () => ({
    meta: { title: 'Mission type', rightRail: 'none' },
    path: '/stage/mission/mission-type',
    fullPath: '/stage/mission/mission-type',
    name: 'stage.mission.mission-type',
    params: {},
    query: {},
    hash: '',
  }),
}))

vi.mock('@/api/simulationScenarios', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/simulationScenarios')>()
  return {
    ...actual,
    createSimulationScenario: vi.fn().mockResolvedValue({ id: 'x', version: 1 }),
    patchSimulationScenarioDraft: vi.fn().mockResolvedValue({ version: 2 }),
    getSimulationScenario: vi.fn().mockResolvedValue({
      id: 'x',
      version: 1,
      draft: {},
      signedAt: null,
      signedHash: null,
      signedBy: null,
    }),
  }
})

vi.mock('@/api/vehicles', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/api/vehicles')>()
  return {
    ...actual,
    getVehicle: vi.fn().mockResolvedValue({
      id: 'v-id',
      version: 1,
      draft: { cloneSource: null },
      signedAt: null,
      signedHash: null,
      signedBy: null,
    }),
    getVehicleExecutionAuthority: vi.fn().mockResolvedValue({
      record: {
        id: 'v-id',
        version: 1,
        draft: { cloneSource: null },
        signedAt: null,
        signedHash: null,
        signedBy: null,
      },
    }),
  }
})

vi.mock('@/components/cesium/MissionMap.vue', () => ({
  default: { name: 'MissionMap', template: '<div data-testid="mission-map-stub" />' },
}))
vi.mock('@/components/wizard/launchers/LaunchPlatformPreviewRail.vue', () => ({
  default: { name: 'LaunchPlatformPreviewRail', template: '<div />' },
}))

import MissionWizardLayout from '@/views/stage2/MissionWizardLayout.vue'
import { useToastStore } from '@/stores/useToastStore'
import * as vehiclesApi from '@/api/vehicles'
import {
  _resetCrossTabForTests,
  _simulateRemoteStorageEvent,
  _tabIdForTests,
} from '@/lib/cross-tab'

let wrapper: VueWrapper | null = null

function mountLayout(): VueWrapper {
  return mount(MissionWizardLayout, {
    global: {
      stubs: {
        MissionWizardNav: {
          name: 'MissionWizardNav',
          template: '<div data-testid="mission-nav-stub" />',
        },
        'router-view': { template: '<div data-testid="route" />' },
      },
    },
  })
}

async function flush(w: VueWrapper) {
  await flushPromises()
  await w.vm.$nextTick()
}

beforeEach(() => {
  vi.clearAllMocks()
  setActivePinia(createPinia())
  try {
    localStorage.clear()
  } catch {
    /* jsdom noop */
  }
  _resetCrossTabForTests()
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  _resetCrossTabForTests()
})

describe('MissionWizardLayout — Rule #77 cross-tab subscriber (D-MIS-7 closure)', () => {
  it('surfaces a warning toast on a sibling-tab vehicle:clone-source-changed event', async () => {
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()
    expect(toasts.toasts.length).toBe(0)

    // Simulate the OTHER tab publishing — sourceTabId differs from
    // ours so the self-echo filter doesn't strip it.
    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'clone-source-changed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external_simulated',
      fromValue: 'Qabthah1',
      toValue: 'BrahMos',
    })
    await flush(wrapper)

    expect(toasts.toasts.length).toBe(1)
    const t = toasts.toasts[0]
    expect(t.kind).toBe('warning')
    expect(t.title).toContain('Vehicle changed in another tab')
    // The toast honestly names the transition — pre-fix the operator
    // would see badges shift without knowing why; the from/to in the
    // body is the answer.
    expect(t.detail).toContain('Qabthah1')
    expect(t.detail).toContain('BrahMos')
  })

  it('does NOT toast when the event originates from THIS tab (self-echo suppression)', async () => {
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()

    // The publisher tagged this with OUR sourceTabId — the cross-tab
    // helper's filter must skip it. Without this guard, every local
    // vehicle edit would surface a "another tab changed it" toast IN
    // the same tab that authored the edit (false alarm + lost trust).
    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'clone-source-changed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: _tabIdForTests(),
      fromValue: 'Qabthah1',
      toValue: 'BrahMos',
    })
    await flush(wrapper)
    expect(toasts.toasts.length).toBe(0)
  })

  it('surfaces a warning toast on vehicle:signed (upstream signed indicator)', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'veh-1')
    vi.mocked(vehiclesApi.getVehicle).mockResolvedValue({
      id: 'veh-1',
      version: 2,
      draft: { cloneSource: null },
      signedAt: '2026-06-04T12:00:00Z',
      signedHash: 'server-verified-vehicle-hash',
      signedBy: 'op',
    } as never)
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()
    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'signed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external_simulated',
      recordId: 'veh-1', recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z', signedHash: 'vehicle-hash',
    })
    await flush(wrapper)
    expect(toasts.toasts.length).toBe(1)
    expect(toasts.toasts[0].kind).toBe('warning')
    expect(toasts.toasts[0].title).toContain('Vehicle signed')
  })

  it('surfaces unsigned only after the server confirms it', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'veh-1')
    vi.mocked(vehiclesApi.getVehicle).mockResolvedValue({
      id: 'veh-1',
      version: 3,
      draft: { cloneSource: null },
      signedAt: null,
      signedHash: null,
      signedBy: null,
    } as never)
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()
    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'unsigned',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external_simulated',
      recordId: 'veh-1', recordVersion: 3,
    })
    await flush(wrapper)
    expect(toasts.toasts.length).toBe(1)
    expect(toasts.toasts[0].kind).toBe('info')
    expect(toasts.toasts[0].title).toContain('Vehicle is unsigned')
  })

  it('does not claim signed when the server rejects the browser event', async () => {
    localStorage.setItem('jihad.vehicle.serverId.v2', 'veh-1')
    vi.mocked(vehiclesApi.getVehicle).mockResolvedValue({
      id: 'veh-1',
      version: 2,
      draft: { cloneSource: null },
      signedAt: null,
      signedHash: null,
      signedBy: null,
    } as never)
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()

    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'signed',
      timestamp: '2026-06-04T12:00:00Z',
      sourceTabId: 'tab_external_simulated',
      recordId: 'veh-1',
      recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z',
      signedHash: 'forged-browser-hash',
    })
    await flush(wrapper)

    expect(toasts.toasts).toHaveLength(0)
  })

  it('IGNORES events from other stores (mission / gnc / burn) — the filter is store-scoped', async () => {
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()

    // The mission layout only cares about vehicle events. A burn /
    // gnc / mission publish should NOT spuriously toast here.
    _simulateRemoteStorageEvent({
      store: 'burn',
      kind: 'signed',
      timestamp: 't1',
      sourceTabId: 'tab_external',
      recordId: 'burn-1', recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z', signedHash: 'burn-hash',
    })
    _simulateRemoteStorageEvent({
      store: 'gnc',
      kind: 'draft-replaced',
      timestamp: 't2',
      sourceTabId: 'tab_external',
    })
    _simulateRemoteStorageEvent({
      store: 'mission',
      kind: 'signed',
      timestamp: 't3',
      sourceTabId: 'tab_external',
      recordId: 'mission-1', recordVersion: 2,
      signedAt: '2026-06-04T12:00:00Z', signedHash: 'mission-hash',
    })
    await flush(wrapper)
    expect(toasts.toasts.length).toBe(0)
  })

  it('unsubscribes on unmount — no toast fires for events after the layout is gone', async () => {
    wrapper = mountLayout()
    await flush(wrapper)
    const toasts = useToastStore()

    // Verify the subscription was active.
    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'clone-source-changed',
      timestamp: 't1',
      sourceTabId: 'tab_external',
      fromValue: 'Qabthah1',
      toValue: 'BrahMos',
    })
    await flush(wrapper)
    expect(toasts.toasts.length).toBe(1)

    // Unmount + clear the toast list so we can isolate the post-
    // unmount path.
    wrapper.unmount()
    wrapper = null
    toasts.clear()

    _simulateRemoteStorageEvent({
      store: 'vehicle',
      kind: 'clone-source-changed',
      timestamp: 't2',
      sourceTabId: 'tab_external',
      fromValue: 'BrahMos',
      toValue: 'Qabthah1',
    })
    // No mounted wrapper to flush against — give the listener a
    // microtask anyway.
    await flushPromises()
    expect(toasts.toasts.length).toBe(0)
  })
})
