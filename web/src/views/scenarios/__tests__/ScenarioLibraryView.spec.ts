// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-R7.34.8 — Vitest mount suite for `ScenarioLibraryView.vue`.
//
// Six contracts pinned (see SANDBOX_MODE_PLAN.md §9 J-R7.34.8):
//
//   1. Calls `refresh()` on mount.
//   2. Empty state is shown when `store.count === 0`.
//   3. One card rendered per list entry, with the expected
//      data-testid pattern.
//   4. Clicking Open invokes `store.open` and routes to Stage 1.
//   5. Clicking Delete on a card opens the confirm modal; confirming
//      invokes `store.remove`.
//   6. Clicking "Save current as scenario" opens the
//      `<SaveScenarioDialog>` (which is stubbed here so the test
//      stays focused on the library surface).
//
// The `@/api/scenarios` module is mocked end-to-end. `vue-router` is
// stubbed with a minimal in-memory router so `<router-link>` (used by
// the wizard layout, not directly by the library view) is reachable.
//
// @req SR-DSN-SCENARIO-UI-007 Rule #29 (DOM journey via mount)
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createRouter, createMemoryHistory } from 'vue-router'

import ScenarioLibraryView from '@/views/scenarios/ScenarioLibraryView.vue'
import type { ScenarioListEntry } from '@/types/scenario'

// ─────────────────────────────────────────────────────────────────────
// Module mocks
// ─────────────────────────────────────────────────────────────────────
vi.mock('@/api/scenarios', () => ({
  createScenario: vi.fn(),
  createScenarioFromCatalog: vi.fn(),
  listScenarios: vi.fn(),
  getScenario: vi.fn(),
  updateScenario: vi.fn(),
  deleteScenario: vi.fn(),
  runScenario: vi.fn(),
  loadTemplate: vi.fn(),
}))
import * as scenariosApi from '@/api/scenarios'
const mockedList = scenariosApi.listScenarios as ReturnType<typeof vi.fn>
const mockedDelete = scenariosApi.deleteScenario as ReturnType<typeof vi.fn>
const mockedGet = scenariosApi.getScenario as ReturnType<typeof vi.fn>

// ─────────────────────────────────────────────────────────────────────
// Test fixtures
// ─────────────────────────────────────────────────────────────────────
function makeListEntry(overrides: Partial<ScenarioListEntry> = {}): ScenarioListEntry {
  return {
    id: 'sc-001',
    name: 'baseline',
    notes: '',
    createdAt: '2026-05-24T12:00:00Z',
    updatedAt: '2026-05-24T12:00:00Z',
    lastRunId: null,
    vehicleName: 'Qabthah1',
    family: 'anti_tank_atgm',
    missionClass: 'single-stage',
    ...overrides,
  }
}

let wrapper: VueWrapper | null = null
let router: ReturnType<typeof createRouter>

beforeEach(() => {
  setActivePinia(createPinia())
  mockedList.mockReset()
  mockedDelete.mockReset()
  mockedGet.mockReset()
  router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', name: 'home', component: { template: '<div>home</div>' } },
      { path: '/scenarios', name: 'scenarios.library', component: { template: '<div>lib</div>' } },
      {
        path: '/stage/vehicle/entry',
        name: 'stage.vehicle.entry',
        component: { template: '<div>entry</div>' },
      },
    ],
  })
  try { localStorage.clear() } catch { /* noop */ }
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  vi.restoreAllMocks()
})

async function mountView(): Promise<VueWrapper> {
  const w = mount(ScenarioLibraryView, {
    global: {
      plugins: [router],
      stubs: {
        // The Save dialog is exercised in its own spec — stub it here
        // so opening it doesn't fan out into a second mount tree.
        SaveScenarioDialog: {
          name: 'SaveScenarioDialog',
          props: ['open'],
          emits: ['close', 'saved'],
          template: '<div data-testid="save-scenario-dialog-stub" :data-open="String(open)" />',
        },
      },
    },
  })
  // Wait for `onMounted(async () => await store.refresh())` to settle.
  await flushPromises()
  return w
}

// ─────────────────────────────────────────────────────────────────────
// Tests
// ─────────────────────────────────────────────────────────────────────

describe('ScenarioLibraryView — initial mount', () => {
  it('test #1: calls listScenarios on mount', async () => {
    mockedList.mockResolvedValue([])
    wrapper = await mountView()
    expect(mockedList).toHaveBeenCalledTimes(1)
    expect(wrapper.find('[data-testid="scenario-library-view"]').exists()).toBe(true)
  })
})

describe('ScenarioLibraryView — empty state', () => {
  it('test #2: shows the empty banner when count === 0', async () => {
    mockedList.mockResolvedValue([])
    wrapper = await mountView()
    expect(wrapper.find('[data-testid="scenario-library-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-library-grid"]').exists()).toBe(false)
    expect(wrapper.text()).toContain('No scenarios saved yet')
  })
})

describe('ScenarioLibraryView — populated grid', () => {
  it('test #3: renders one card per list entry with the testid pattern', async () => {
    mockedList.mockResolvedValue([
      makeListEntry({ id: 'sc-a', name: 'A' }),
      makeListEntry({ id: 'sc-b', name: 'B', updatedAt: '2026-05-24T13:00:00Z' }),
    ])
    wrapper = await mountView()
    expect(wrapper.find('[data-testid="scenario-library-grid"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-card-sc-a"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-card-sc-b"]').exists()).toBe(true)
    // Newest-first ordering: sc-b (13:00) appears before sc-a (12:00).
    //
    // Scope the selector to the outer <li> cards (which set
    // data-testid="scenario-card-${id}"). The inner <dl> uses the
    // sibling pattern `scenario-card-${id}-meta` and would otherwise
    // pollute the prefix match — assertions would land on the
    // ${id}-meta element instead of the next card.
    const ids = wrapper
      .findAll('li[data-testid^="scenario-card-"]')
      .map((el) => el.attributes('data-testid'))
    expect(ids[0]).toBe('scenario-card-sc-b')
    expect(ids[1]).toBe('scenario-card-sc-a')
  })

  it('exposes per-card action buttons (open / run / duplicate / delete)', async () => {
    mockedList.mockResolvedValue([makeListEntry({ id: 'sc-x' })])
    wrapper = await mountView()
    expect(wrapper.find('[data-testid="scenario-card-sc-x-open"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-card-sc-x-run"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-card-sc-x-duplicate"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-card-sc-x-delete"]').exists()).toBe(true)
  })
})

describe('ScenarioLibraryView — Open action', () => {
  it('test #4: clicking Open calls store.open and routes to stage.vehicle.entry', async () => {
    mockedList.mockResolvedValue([makeListEntry({ id: 'sc-open' })])
    // `store.open` calls apiGet — mock returns a full scenario.
    mockedGet.mockResolvedValue({
      id: 'sc-open',
      name: 'baseline',
      notes: '',
      createdAt: '2026-05-24T12:00:00Z',
      updatedAt: '2026-05-24T12:00:00Z',
      lastRunId: null,
      vehicleDraft: { name: 'loaded', stages: [], cloneSource: null } as never,
      missionDraft: { missionType: null } as never,
      gncDraft: {} as never,
    })
    const pushSpy = vi.spyOn(router, 'push')
    wrapper = await mountView()
    await wrapper.find('[data-testid="scenario-card-sc-open-open"]').trigger('click')
    await flushPromises()
    expect(mockedGet).toHaveBeenCalledWith('sc-open')
    expect(pushSpy).toHaveBeenCalledWith({ name: 'stage.vehicle.entry' })
  })
})

describe('ScenarioLibraryView — Delete action', () => {
  it('test #5: clicking Delete opens confirm; confirming calls store.remove', async () => {
    mockedList.mockResolvedValue([makeListEntry({ id: 'sc-del' })])
    mockedDelete.mockResolvedValue(undefined)
    wrapper = await mountView()
    // Step 1 — click the card's delete button → confirm modal appears.
    await wrapper.find('[data-testid="scenario-card-sc-del-delete"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="scenario-delete-confirm"]').exists()).toBe(true)
    // Step 2 — click the confirm button inside the modal.
    await wrapper.find('[data-testid="scenario-delete-confirm-button"]').trigger('click')
    await flushPromises()
    expect(mockedDelete).toHaveBeenCalledWith('sc-del')
    // Modal closes after success.
    expect(wrapper.find('[data-testid="scenario-delete-confirm"]').exists()).toBe(false)
  })

  it('Cancel button on the confirm modal aborts the delete', async () => {
    mockedList.mockResolvedValue([makeListEntry({ id: 'sc-del2' })])
    mockedDelete.mockResolvedValue(undefined)
    wrapper = await mountView()
    await wrapper.find('[data-testid="scenario-card-sc-del2-delete"]').trigger('click')
    await wrapper.vm.$nextTick()
    await wrapper.find('[data-testid="scenario-delete-cancel"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="scenario-delete-confirm"]').exists()).toBe(false)
    expect(mockedDelete).not.toHaveBeenCalled()
  })

  it('Delete all opens confirm; confirming deletes every scenario', async () => {
    mockedList.mockResolvedValue([
      makeListEntry({ id: 'sc-a', name: 'A' }),
      makeListEntry({ id: 'sc-b', name: 'B' }),
    ])
    mockedDelete.mockResolvedValue(undefined)
    wrapper = await mountView()

    const button = wrapper.find('[data-testid="scenario-library-delete-all"]')
    expect(button.exists()).toBe(true)
    await button.trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="scenario-delete-all-confirm"]').exists()).toBe(true)

    await wrapper.find('[data-testid="scenario-delete-all-confirm-button"]').trigger('click')
    await flushPromises()

    expect(mockedDelete).toHaveBeenCalledTimes(2)
    expect(mockedDelete).toHaveBeenCalledWith('sc-a')
    expect(mockedDelete).toHaveBeenCalledWith('sc-b')
    expect(wrapper.find('[data-testid="scenario-library-empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="scenario-delete-all-confirm"]').exists()).toBe(false)
  })
})

describe('ScenarioLibraryView — Save dialog wiring', () => {
  it('test #6: clicking "Save current as scenario" sets dialog open=true', async () => {
    mockedList.mockResolvedValue([])
    wrapper = await mountView()
    const dialogStub = wrapper.find('[data-testid="save-scenario-dialog-stub"]')
    expect(dialogStub.exists()).toBe(true)
    // Initially closed.
    expect(dialogStub.attributes('data-open')).toBe('false')
    await wrapper.find('[data-testid="scenario-library-save-current"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="save-scenario-dialog-stub"]').attributes('data-open')).toBe('true')
  })
})

describe('ScenarioLibraryView — error banner', () => {
  it('renders the inline error banner if refresh() fails', async () => {
    mockedList.mockRejectedValue(new Error('catalog down'))
    wrapper = await mountView()
    // The view swallows the onMounted error so the route does not abort.
    const err = wrapper.find('[data-testid="scenario-library-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('catalog down')
  })
})
