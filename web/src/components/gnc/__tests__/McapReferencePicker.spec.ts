// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-GNC-LIVE-LAB.TELEM-REF — Vitest mount suite for
// `McapReferencePicker.vue`.
//
// Pinned contracts (Rule #29 essential 9 / mount-test the user
// journey + Rule #59 gate the gates):
//
//   1. open=false       → dialog not rendered at all.
//   2. open=true        → listArchives fires + table renders archive
//                          rows + the contract notice is visible.
//   3. list error       → red banner replaces the table; the operator
//                          can still Cancel out.
//   4. empty list       → empty-state message renders.
//   5. row click        → selection moves; Load button enables.
//   6. Load (happy)     → store.loadReferenceFromMcap called with the
//                          selected id; `loaded` event emitted.
//   7. Load (fail-loud) → inline error appears under the action row;
//                          dialog STAYS OPEN; no `loaded` event.
//   8. Cancel button    → emits `close`; store NOT called.
//   9. Esc key          → emits `close`; store NOT called.
//
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import McapReferencePicker from '@/components/gnc/McapReferencePicker.vue'
import * as mcapApi from '@/api/mcap'
import type { ArchiveSummary } from '@/api/mcap'
import { useGncLiveComparison } from '@/stores/useGncLiveComparison'

// Helper — build a stub archive row.
function archive(overrides: Partial<ArchiveSummary> = {}): ArchiveSummary {
  return {
    archive_id: 'arc-1',
    label: 'First run',
    profile: 'jihad-test',
    library: 'jihad-py/test',
    created_at: '2026-06-06T10:00:00Z',
    finalized_at: '2026-06-06T10:01:00Z',
    is_open: false,
    message_count: 1234,
    schema_count: 1,
    channel_count: 1,
    duration_ns: 1_000_000_000,
    bytes_on_disk: 4096,
    ...overrides,
  }
}

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
})

afterEach(() => {
  if (wrapper) {
    wrapper.unmount()
    wrapper = null
  }
  vi.restoreAllMocks()
})

function mountPicker(open: boolean): VueWrapper {
  return mount(McapReferencePicker, { props: { open } })
}

describe('McapReferencePicker — open=false', () => {
  it('test #1: does not render the dialog when open=false', () => {
    wrapper = mountPicker(false)
    expect(wrapper.find('[data-testid="mcap-picker-dialog"]').exists()).toBe(false)
  })
})

describe('McapReferencePicker — open=true (happy)', () => {
  it('test #2: fetches the archive list + renders the table + the contract notice', async () => {
    const spy = vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({
      archives: [
        archive({ archive_id: 'arc-1', label: 'First run' }),
        archive({
          archive_id: 'arc-2',
          label: 'Second run',
          created_at: '2026-06-07T10:00:00Z',
        }),
      ],
    })
    wrapper = mountPicker(true)
    await flushPromises()

    expect(spy).toHaveBeenCalledOnce()
    expect(wrapper.find('[data-testid="mcap-picker-table"]').exists()).toBe(true)
    expect(wrapper.findAll('[data-testid^="mcap-picker-row-"]')).toHaveLength(2)
    expect(wrapper.find('[data-testid="mcap-picker-contract"]').text()).toContain('/sim/state')
  })

  it('test #2b: sorts archives by created_at descending', async () => {
    vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({
      archives: [
        archive({
          archive_id: 'older',
          label: 'Older run',
          created_at: '2026-06-06T10:00:00Z',
        }),
        archive({
          archive_id: 'newer',
          label: 'Newer run',
          created_at: '2026-06-07T15:30:00Z',
        }),
      ],
    })
    wrapper = mountPicker(true)
    await flushPromises()

    const rows = wrapper.findAll('[data-testid^="mcap-picker-row-"]')
    // Newer first.
    expect(rows[0].attributes('data-testid')).toBe('mcap-picker-row-newer')
    expect(rows[1].attributes('data-testid')).toBe('mcap-picker-row-older')
  })
})

describe('McapReferencePicker — list-failure path', () => {
  it('test #3: replaces the table with an inline error banner on listArchives reject', async () => {
    vi.spyOn(mcapApi, 'listArchives').mockRejectedValue(new Error('Server unreachable'))
    wrapper = mountPicker(true)
    await flushPromises()

    const err = wrapper.find('[data-testid="mcap-picker-list-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('Server unreachable')
    expect(wrapper.find('[data-testid="mcap-picker-table"]').exists()).toBe(false)
    // The operator can still cancel out — cancel button stays visible.
    expect(wrapper.find('[data-testid="mcap-picker-cancel"]').exists()).toBe(true)
  })
})

describe('McapReferencePicker — empty list', () => {
  it('test #4: renders the empty-state message when no archives are returned', async () => {
    vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({ archives: [] })
    wrapper = mountPicker(true)
    await flushPromises()

    expect(wrapper.find('[data-state="empty"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="mcap-picker-table"]').exists()).toBe(false)
  })
})

describe('McapReferencePicker — selection + Load', () => {
  beforeEach(() => {
    vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({
      archives: [
        archive({ archive_id: 'arc-1' }),
        archive({ archive_id: 'arc-2' }),
      ],
    })
  })

  it('test #5: Load is disabled until a row is selected', async () => {
    wrapper = mountPicker(true)
    await flushPromises()
    const load = wrapper.find('[data-testid="mcap-picker-load"]')
    expect(load.attributes('disabled')).toBeDefined()

    // Click row → button enables.
    await wrapper.find('[data-testid="mcap-picker-row-arc-1"]').trigger('click')
    expect(load.attributes('disabled')).toBeUndefined()
  })

  it('test #6: Load → calls store.loadReferenceFromMcap with the selected id + emits loaded', async () => {
    const store = useGncLiveComparison()
    const loadSpy = vi
      .spyOn(store, 'loadReferenceFromMcap')
      .mockResolvedValue(undefined)

    wrapper = mountPicker(true)
    await flushPromises()
    await wrapper.find('[data-testid="mcap-picker-row-arc-2"]').trigger('click')
    await wrapper.find('[data-testid="mcap-picker-load"]').trigger('click')
    await flushPromises()

    expect(loadSpy).toHaveBeenCalledWith('arc-2')
    expect(wrapper.emitted('loaded')).toBeTruthy()
    expect(wrapper.emitted('loaded')![0]).toEqual(['arc-2'])
  })

  it('test #7: Load failure shows an inline error AND keeps the dialog open (no `loaded` event)', async () => {
    const store = useGncLiveComparison()
    vi.spyOn(store, 'loadReferenceFromMcap').mockRejectedValue(
      new Error('archive does not declare a channel with topic "/sim/state"'),
    )

    wrapper = mountPicker(true)
    await flushPromises()
    await wrapper.find('[data-testid="mcap-picker-row-arc-1"]').trigger('click')
    await wrapper.find('[data-testid="mcap-picker-load"]').trigger('click')
    await flushPromises()

    const err = wrapper.find('[data-testid="mcap-picker-load-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('/sim/state')
    expect(wrapper.emitted('loaded')).toBeFalsy()
    // Dialog still open — the cancel button is still there.
    expect(wrapper.find('[data-testid="mcap-picker-cancel"]').exists()).toBe(true)
  })
})

describe('McapReferencePicker — dismiss paths', () => {
  it('test #8: Cancel button emits close + does NOT call the store', async () => {
    const store = useGncLiveComparison()
    const loadSpy = vi.spyOn(store, 'loadReferenceFromMcap')
    vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({ archives: [archive()] })

    wrapper = mountPicker(true)
    await flushPromises()
    await wrapper.find('[data-testid="mcap-picker-cancel"]').trigger('click')

    expect(wrapper.emitted('close')).toBeTruthy()
    expect(loadSpy).not.toHaveBeenCalled()
  })

  it('test #9: Escape key emits close', async () => {
    const store = useGncLiveComparison()
    const loadSpy = vi.spyOn(store, 'loadReferenceFromMcap')
    vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({ archives: [archive()] })

    wrapper = mountPicker(true)
    await flushPromises()

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    expect(wrapper.emitted('close')).toBeTruthy()
    expect(loadSpy).not.toHaveBeenCalled()
  })
})

describe('McapReferencePicker — close button (X icon)', () => {
  it('test #10: X button emits close (mirrors SaveScenarioDialog accessibility)', async () => {
    vi.spyOn(mcapApi, 'listArchives').mockResolvedValue({ archives: [archive()] })
    wrapper = mountPicker(true)
    await flushPromises()

    await wrapper.find('[data-testid="mcap-picker-close"]').trigger('click')
    expect(wrapper.emitted('close')).toBeTruthy()
  })
})
