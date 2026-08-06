// @vitest-environment jsdom
/**
 * J-R7.RULE73.1 — `<RunStalenessBanner>` mount tests.
 *
 * Rule #73 (Run-Result Identity Binding Discipline) — SG-9 closure.
 * The banner warns the operator when the most recent run's results
 * no longer match the live vehicle draft state. Reactivity contract:
 *
 *   * Hidden by default (no run completed yet → no snapshot → not stale).
 *   * Hidden right after a successful run (snapshot matches live store).
 *   * VISIBLE after the operator edits the vehicle (`serverVersion`
 *     ticks past the snapshot's recorded version).
 *   * Emits `re-run` when the inline button is clicked.
 *
 * Tests use Pinia's testing helper to fabricate store state instead of
 * spinning the full HTTP path — the wire layer is exercised by the
 * Python wire suite (`test_run_snapshot_identity.py`).
 */
import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import RunStalenessBanner from '../RunStalenessBanner.vue'
import { useSimStore } from '@/stores/useSimStore'
import { useVehicleStore } from '@/stores/useVehicleStore'

// `useBaseline` (composable wired into useVehicleStore) does a network
// fetch on mount; the unit tests never need it, so stub it identically
// to the existing `useVehicleStore.spec.ts` setup (Rule #23 — same
// pattern, same stub).
vi.mock('@/composables/useBaseline', () => ({
  useBaseline: () => ({
    baseline: { value: null },
    loading: { value: false },
    error: { value: null },
    refresh: async () => {},
  }),
  deepFreeze: <T>(o: T): T => o,
  _resetBaselineCache: () => {},
}))

function installLocalStorageShim(): void {
  const store = new Map<string, string>()
  ;(globalThis as unknown as { localStorage: Storage }).localStorage = {
    get length(): number { return store.size },
    clear: () => store.clear(),
    getItem: (k: string) => store.get(k) ?? null,
    key: (i: number) => Array.from(store.keys())[i] ?? null,
    removeItem: (k: string) => { store.delete(k) },
    setItem: (k: string, v: string) => { store.set(k, String(v)) },
  }
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  installLocalStorageShim()
  // Mock useRouter so Page 4.5's re-run wiring (if anyone imports the page)
  // doesn't blow up — the banner itself doesn't use it.
})

afterEach(() => {
  vi.useRealTimers()
})

describe('RunStalenessBanner — Rule #73 SG-9 closure', () => {
  it('is hidden when no run has been performed yet (no snapshot)', () => {
    const wrapper = mount(RunStalenessBanner)
    expect(wrapper.find('[data-testid="run-staleness-banner"]').exists()).toBe(false)
  })

  it('is hidden when the snapshot matches the live vehicle version', async () => {
    // Set up: run was for v3, vehicle is still at v3 — no edits since.
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    vehicle.serverVersion = 3
    // Simulate a successful run that captured snapshot at v3.
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }

    const wrapper = mount(RunStalenessBanner)
    expect(wrapper.find('[data-testid="run-staleness-banner"]').exists()).toBe(false)
  })

  it('SHOWS the banner when vehicle has been edited since the run', async () => {
    // The headline SG-9 scenario: run was for v3, operator edited the
    // vehicle (v3 → v4), now reviewing Stage 4.5. The banner MUST fire.
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = 4

    const wrapper = mount(RunStalenessBanner)
    expect(wrapper.find('[data-testid="run-staleness-banner"]').exists()).toBe(true)
    const message = wrapper.find('[data-testid="run-staleness-message"]').text()
    // The message names the divergence + the diff + the recovery action.
    expect(message).toContain('vehicle revision v3')
    expect(message).toContain('1 time')  // 4 - 3 = 1 edit
    expect(message).toContain('now v4')
    expect(message.toLowerCase()).toContain('re-run')
  })

  it('pluralises the edit count correctly for multiple edits', () => {
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 2,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = 7  // 5 edits since

    const wrapper = mount(RunStalenessBanner)
    const message = wrapper.find('[data-testid="run-staleness-message"]').text()
    expect(message).toContain('5 times')  // plural
    expect(message).toContain('vehicle revision v2')
    expect(message).toContain('now v7')
  })

  it('emits `re-run` when the inline button is clicked', async () => {
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = 4

    const wrapper = mount(RunStalenessBanner)
    const button = wrapper.find('[data-testid="run-staleness-rerun"]')
    expect(button.exists()).toBe(true)
    await button.trigger('click')

    const emits = wrapper.emitted('re-run')
    expect(emits).toBeTruthy()
    expect(emits!).toHaveLength(1)
  })

  it('hides the re-run button when `showRerunButton=false`', () => {
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = 4

    const wrapper = mount(RunStalenessBanner, {
      props: { showRerunButton: false },
    })
    expect(wrapper.find('[data-testid="run-staleness-banner"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="run-staleness-rerun"]').exists()).toBe(false)
  })

  it('does NOT fire when the snapshot lacks a vehicle version (legacy run)', () => {
    // Pre-J-R7.RULE73.1 callers omit vehicle_draft_version → snapshot
    // carries null. The banner gracefully stays hidden (no false alarm
    // for legacy fixtures + external API clients).
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: null,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = 4

    const wrapper = mount(RunStalenessBanner)
    expect(wrapper.find('[data-testid="run-staleness-banner"]').exists()).toBe(false)
  })

  it('does NOT fire when the live store has no version yet', () => {
    // Sim store has a snapshot, but the vehicle store hasn't synced
    // with the server (serverVersion = null). The banner gracefully
    // stays hidden — we can't determine staleness without a live
    // version to compare against.
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = null

    const wrapper = mount(RunStalenessBanner)
    expect(wrapper.find('[data-testid="run-staleness-banner"]').exists()).toBe(false)
  })

  it('uses the custom title when provided', () => {
    const sim = useSimStore()
    const vehicle = useVehicleStore()
    sim.lastRunSnapshot = {
      requestHash: 'a'.repeat(64),
      vehicleVersionAtRun: 3,
      missionVersionAtRun: null,
      capturedAt: new Date().toISOString(),
    }
    vehicle.serverVersion = 4

    const wrapper = mount(RunStalenessBanner, {
      props: { title: 'Custom stale title' },
    })
    const region = wrapper.find('[data-testid="run-staleness-banner"]')
    expect(region.exists()).toBe(true)
    expect(region.attributes('aria-label')).toBe('Custom stale title')
    expect(wrapper.find('[data-testid="run-staleness-message"]').text())
      .toContain('Custom stale title')
  })
})
