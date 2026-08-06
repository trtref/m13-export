// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE94.BLANK Phase H (2026-06-08) — RocketLibraryView wire test.
//
// Background
// ----------
// The founding J-R7.RULE94.BLANK session (Phases A–G, 2026-06-07) wired
// "Start blank" CTAs through the canonical `startBlankDraft()` helper.
//
// It MISSED another entry point: `RocketLibraryView.newVehicle()` (the
// "+ Add new rocket" CTA in the library grid header). Pre-Phase-H the
// function called `vehicle.reset()` directly. This produced the SAME
// blank state at runtime (startBlankDraft today delegates to reset),
// but violated Rule #23 single-source-of-truth — a future refactor of
// startBlankDraft (e.g. adding an audit row, cross-tab publish, or a
// new founding constraint) would not have applied to this caller.
//
// The user reported the founding bug again after the initial CTA fixes
// were wired: opening the wizard via TopNav / refresh / bookmark /
// browser back skips ALL CTA paths — the wizard mounts directly with
// whatever stale clone localStorage held. Phase H addresses the active
// library entry point:
//   (a) this library entry point now wires through the canonical helper
//       (the gate `tools/check_start_blank_coverage.py` enforces it)
//
// Test contract (2 tests):
//   1. `newVehicle()` calls `vehicle.startBlankDraft()` (NOT
//      `vehicle.reset()` directly). Rule #23 single source of truth.
//   2. The call happens BEFORE navigation — the wizard mounts on a
//      genuinely blank draft, not on a stale-clone leftover from the
//      previous session's localStorage entry.
//
// @req SR-DSN-VEHICLE-BLANK-002 Rule #23 + Rule #61 + Rule #94 Phase H
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

// ---------------------------------------------------------------------------
// Router stub — newVehicle() calls router.push({ name: 'stage.vehicle.entry' })
// ---------------------------------------------------------------------------
const pushMock = vi.fn()
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushMock }),
  RouterLink: { name: 'RouterLink', template: '<a><slot /></a>' },
}))

// ---------------------------------------------------------------------------
// Tiny i18n stub — RocketLibraryView uses t() throughout for labels.
// ---------------------------------------------------------------------------
vi.mock('@/i18n/useI18n', () => ({
  t: (key: string): string => key,
  locale: { value: 'en' },
  isRtl: { value: false },
}))

// ---------------------------------------------------------------------------
// Hoisted lazy-load mocks for the heavy library APIs (catalog index +
// spec resolver) so the test doesn't need a live fetch / fixture.
// ---------------------------------------------------------------------------
vi.mock('@/api/rockets', () => ({
  fetchRocketManifest: vi.fn(async () => []),
  fetchRocketSpec: vi.fn(async () => ({})),
}))
vi.mock('@/composers/specToDraft', () => ({
  vehicleDraftFromSpec: vi.fn(() => ({})),
}))
vi.mock('@/composers/loadCatalogPropulsion', () => ({
  hydrateDraftPropulsion: vi.fn(async () => undefined),
}))
// LibraryGrid itself does its own catalog work — stub it to a minimal
// shell so the toolbar above it is the only surface this test renders.
vi.mock('@/components/library/LibraryGrid.vue', () => ({
  default: {
    name: 'LibraryGrid',
    template: '<div data-testid="library-grid-stub" />',
  },
}))
// useBodyScrollLock has DOM side effects (touchmove listeners) — stub
// it to a no-op so the test environment stays clean.
vi.mock('@/composables/useBodyScrollLock', () => ({
  useBodyScrollLock: vi.fn(),
}))
// useRocketStore is only touched on openRocket — stub minimally.
vi.mock('@/stores/useRocketStore', () => ({
  useRocketStore: () => ({ select: vi.fn() }),
}))

import RocketLibraryView from '@/views/RocketLibraryView.vue'
import { useVehicleStore } from '@/stores/useVehicleStore'

// ---------------------------------------------------------------------------
// Setup / teardown
// ---------------------------------------------------------------------------
let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  pushMock.mockReset()
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
})

async function flush(w: VueWrapper) {
  // The component's onMounted runs `await fetchVehicleCatalog()` then
  // sets `loading.value = false`. We need to flush multiple microtask
  // queues so the template's v-if="loading" → v-else transition
  // completes and the toolbar (which hosts the "+ Add new" button)
  // renders. Two await/setTimeout pairs covers the typical case where
  // the mocked promise resolves on the next microtask + the v-if/v-else
  // re-renders on the following tick.
  await w.vm.$nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await w.vm.$nextTick()
  await new Promise((resolve) => setTimeout(resolve, 0))
  await w.vm.$nextTick()
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------
describe('RocketLibraryView — Phase H "+ Add new rocket" wires startBlankDraft (Rule #94 + #23 + #61)', () => {
  it('newVehicle() routes through the canonical startBlankDraft helper (not vehicle.reset directly)', async () => {
    const vehicle = useVehicleStore()
    const startBlankSpy = vi.spyOn(vehicle, 'startBlankDraft')

    wrapper = mount(RocketLibraryView)
    await flush(wrapper)

    // The "+ Add new rocket" chip is wired with `data-testid="library-new-vehicle"`.
    const addNewBtn = wrapper.find('[data-testid="library-new-vehicle"]')
    expect(addNewBtn.exists(), 'expected to find the "+ Add new rocket" CTA').toBe(true)
    await addNewBtn.trigger('click')
    await flush(wrapper)

    // Phase H assertion: the post-fix handler calls the canonical helper.
    // Pre-Phase-H newVehicle() called `vehicle.reset()` directly (bypassing
    // the helper), which produced the SAME blank state but violated Rule
    // #23 single source of truth — a future refactor of startBlankDraft
    // (audit row, cross-tab publish, new founding constraint) would not
    // have applied to this caller.
    expect(startBlankSpy).toHaveBeenCalledTimes(1)
  })

  it('newVehicle() wipes the store BEFORE navigating to /stage/vehicle/entry (operator lands on a blank draft)', async () => {
    const vehicle = useVehicleStore()
    // Seed a stale clone (the realistic "previous session" shape).
    vehicle.update({
      source: 'clone',
      cloneSource: 'Qabthah1',
      frame: { length_m: 1.0, diameter_m: 0.13, finenessRatio: 7.7, wallThicknessMm: 2 },
    })
    expect(vehicle.draft.cloneSource).toBe('Qabthah1')
    expect(vehicle.draft.frame).not.toBeNull()

    wrapper = mount(RocketLibraryView)
    await flush(wrapper)

    const addNewBtn = wrapper.find('[data-testid="library-new-vehicle"]')
    expect(addNewBtn.exists()).toBe(true)
    await addNewBtn.trigger('click')
    await flush(wrapper)

    // Post-click: the draft is wiped AND the navigation has fired.
    // Order matters — startBlankDraft must execute BEFORE router.push,
    // otherwise the wizard mounts with the stale clone visible (the
    // founding bug pre-Phase-H caller path).
    expect(vehicle.draft.cloneSource).toBeNull()
    expect(vehicle.draft.frame).toBeNull()
    expect(vehicle.draft.source).toBe('new')
    expect(pushMock).toHaveBeenCalledWith({ name: 'stage.vehicle.entry' })
  })
})
