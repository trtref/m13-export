/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// @vitest-environment jsdom
// SPDX-License-Identifier: Apache-2.0
//
// J-GS.3.4 — vitest mount suite for `<Page34bGainSchedule>`.
//
// The page orchestrates the J-GS.3.1 store + the J-GS.3.2 heatmap + the
// J-GS.3.3 cell editor; this suite drives the mounted DOM and asserts
// the integration contract (Rule #29 essential #7 mission journey for
// the gain-schedule sub-flow + Rule #31 cat-9 handler-execution proof).
//
// `@/api/gainTable` is mocked so the store actions resolve against
// fixture data — the page never reaches the wire. Same pattern as the
// store's own suite (`useGainScheduleStore.spec.ts`) and the GNC page
// suites (`page34_diff.spec.ts`).
//
// Eight contracts pinned (≥ 8 per the brief):
//
//   1. Header renders + page mounts with a clean console (no F33 crash).
//   2. Empty state renders when rocketId is null (no fetch, no heatmap).
//   3. `rocketId` triggers `loadForRocket(id)` on mount (Rule #16 wire).
//   4. Heatmap renders + controller-kind + grid-info badge surface once
//      the baseline is set.
//   5. Regenerate button opens the regenerate dialog with a heading.
//   6. Error-state surfaces a 404 friendly hint (Rule #38 honest empty).
//   7. `readonly=true` disables Regenerate + Reset (sandbox lock,
//      Rule #34 strict-mode posture).
//   8. Clicking a heatmap cell opens the cell editor + the right anchor
//      (Rule #31 cat 9 — the heatmap → editor wire actually fires).
//
// Extras (the brief says ≥ 8, ship 10 for the two highest-risk paths —
// regenerate validation + cell-edit round-trip — that are not in the
// 8 but matter most for the operator):
//
//   9. Regenerate with an invalid Mach grid surfaces an inline error
//      and does NOT call the API (Rule #13 fail-loud guard).
//  10. Cell editor save round-trips through `editCell(...)` and bumps
//      the modifiedCount badge in the header.
//
// @req SR-DSN-GAIN-SCHEDULE-UI-001 SR-DSN-GAIN-SCHEDULE-UI-002
// @req Rule #16 Rule #29 Rule #31 Rule #34 Rule #38
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'

import * as gainTableApi from '@/api/gainTable'
import type { DerivedGrid, GainTableJson } from '@/api/gainTable'
import Page34bGainSchedule from '../Page34bGainSchedule.vue'
import { useGainScheduleStore } from '@/stores/useGainScheduleStore'

// ─────────────────────────────────────────────────────────────────────
// Module mocks
// ─────────────────────────────────────────────────────────────────────
//
// The full `@/api/gainTable` surface is stubbed so the store actions
// resolve against fixture data. `useGainScheduleStore.spec.ts` uses the
// same pattern; we re-apply it here so the page mount is deterministic
// and Rule #31 cat 9 handler-execution proof is real (no network).

vi.mock('@/api/gainTable', () => ({
  fetchGainTable: vi.fn(),
  fetchGainTableBinary: vi.fn(),
  fetchDerivedGrid: vi.fn(),
  regenerateGainTable: vi.fn(),
}))

const mockedFetch = gainTableApi.fetchGainTable as ReturnType<typeof vi.fn>
const mockedDerived = gainTableApi.fetchDerivedGrid as ReturnType<typeof vi.fn>
const mockedRegenerate = gainTableApi.regenerateGainTable as ReturnType<
  typeof vi.fn
>

// ─────────────────────────────────────────────────────────────────────
// Fixture
// ─────────────────────────────────────────────────────────────────────
//
// 2 × 2 LQR baseline: small enough to be exhaustive, large enough to
// exercise the (i_mach, i_alt) coordinate space + the row-major anchor
// layout. K is a diagonal identity scaled by the anchor's index so the
// magnitude colour scale has a well-defined gradient.

function makeLqrTable(overrides: Partial<GainTableJson> = {}): GainTableJson {
  return {
    schema_version: 1,
    preset_id: 'test_rocket',
    controller_kind: 'lqr',
    mach_axis: [0.5, 1.0],
    altitude_axis_m: [0, 5000],
    mach_count: 2,
    altitude_count: 2,
    anchor_count: 4,
    success_count: 4,
    failure_count: 0,
    design_params: { q_attitude: 2.0, q_rate: 0.5, r_scale: 0.1 },
    derived: true,
    derived_at: '2026-06-02T00:00:00Z',
    derived_by: 'tools/build_gain_schedule.py',
    derived_from: ['aero_coeffs.csv'],
    anchors: [
      {
        i_mach: 0,
        i_alt: 0,
        mach: 0.5,
        altitude_m: 0,
        K: [
          [1, 0, 0, 0, 0, 0],
          [0, 1, 0, 0, 0, 0],
          [0, 0, 1, 0, 0, 0],
        ],
        P: null,
        design_error: null,
      },
      {
        i_mach: 0,
        i_alt: 1,
        mach: 0.5,
        altitude_m: 5000,
        K: [
          [2, 0, 0, 0, 0, 0],
          [0, 2, 0, 0, 0, 0],
          [0, 0, 2, 0, 0, 0],
        ],
        P: null,
        design_error: null,
      },
      {
        i_mach: 1,
        i_alt: 0,
        mach: 1.0,
        altitude_m: 0,
        K: [
          [3, 0, 0, 0, 0, 0],
          [0, 3, 0, 0, 0, 0],
          [0, 0, 3, 0, 0, 0],
        ],
        P: null,
        design_error: null,
      },
      {
        i_mach: 1,
        i_alt: 1,
        mach: 1.0,
        altitude_m: 5000,
        K: [
          [4, 0, 0, 0, 0, 0],
          [0, 4, 0, 0, 0, 0],
          [0, 0, 4, 0, 0, 0],
        ],
        P: null,
        design_error: null,
      },
    ],
    ...overrides,
  }
}

// §8 / §11.2 aero-derived grid fixture — the Mach knots the CSVs cover
// (∩ envelope). The founding defect offered Mach 0.5..3.0 as free text on
// a rocket whose aero ended at 1.0; the derived grid never exceeds it.
function makeDerivedGrid(): DerivedGrid {
  return {
    preset_id: 'test_rocket',
    mach_axis: [0.1, 0.5, 1.0],
    altitude_axis_m: [0, 5000, 10000],
    envelope: {
      mach_min: 0.1,
      mach_max: 1.0,
      altitude_min_m: 0,
      altitude_max_m: 10000,
      altitude_datum: 'MSL',
      clipped_by: ['aero'],
    },
    aero_snapshot_sha256: 'a'.repeat(64),
    content_sha256: 'b'.repeat(64),
  }
}

// ─────────────────────────────────────────────────────────────────────
// Lifecycle + helpers
// ─────────────────────────────────────────────────────────────────────

let wrapper: VueWrapper | null = null

beforeEach(() => {
  setActivePinia(createPinia())
  mockedFetch.mockReset()
  mockedRegenerate.mockReset()
  mockedDerived.mockReset()
  // §8 / §11.2 — the Regenerate dialog fetches the aero-derived grid on
  // open; default it to a valid grid so dialog-opening tests don't crash.
  mockedDerived.mockResolvedValue(makeDerivedGrid())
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
  vi.restoreAllMocks()
})

interface MountOpts {
  rocketId?: string | null
  readonly?: boolean
}

function mountPage(opts: MountOpts = {}): VueWrapper {
  return mount(Page34bGainSchedule, {
    props: {
      rocketId: 'rocketId' in opts ? (opts.rocketId ?? null) : null,
      readonly: opts.readonly ?? false,
    },
    attachTo: document.body,
  })
}

async function flush(w: VueWrapper): Promise<void> {
  // Two ticks: one for the watcher-triggered store.loadForRocket
  // promise to resolve, one for the resulting reactive update to
  // flush to the DOM. Mirrors the gain-schedule store specs.
  await w.vm.$nextTick()
  await w.vm.$nextTick()
}

// ─────────────────────────────────────────────────────────────────────
// 1. Page mounts (Rule #31 cat 9 handler-execution proof)
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — mount + header', () => {
  it('test #1: renders the page heading + mounts with a clean console', async () => {
    const errSpy = vi.spyOn(console, 'error').mockImplementation(() => {})
    wrapper = mountPage({ rocketId: null })
    await flush(wrapper)
    expect(wrapper.find('[data-testid="page34b-gain-schedule"]').exists()).toBe(true)
    expect(wrapper.find('h2#gain-schedule-heading').text()).toContain('Gain Schedule')
    expect(errSpy).not.toHaveBeenCalled()
  })
})

// ─────────────────────────────────────────────────────────────────────
// 2. Empty state when no rocket is selected
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — empty state', () => {
  it('test #2: renders the empty-state hint when rocketId is null (no fetch)', async () => {
    wrapper = mountPage({ rocketId: null })
    await flush(wrapper)
    // No baseline + no rocketId → empty state visible, heatmap absent.
    expect(wrapper.find('[data-testid="status-empty"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('No gain table loaded')
    expect(wrapper.findComponent({ name: 'GainScheduleHeatmap' }).exists()).toBe(false)
    // The store's loadForRocket short-circuits on null → 0 network calls.
    expect(mockedFetch).not.toHaveBeenCalled()
  })
})

// ─────────────────────────────────────────────────────────────────────
// 3. rocketId triggers loadForRocket(id) on mount (Rule #16 wire)
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — wire to store', () => {
  it('test #3: a non-null rocketId triggers the store.loadForRocket call', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'aim9_lite' })
    await flush(wrapper)
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    expect(mockedFetch).toHaveBeenCalledWith('aim9_lite')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 4. Heatmap + header meta render once the baseline lands
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — heatmap rendering', () => {
  it('test #4: heatmap + controller-kind + grid-info surface after load', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket' })
    await flush(wrapper)
    // Heatmap mounted.
    expect(wrapper.findComponent({ name: 'GainScheduleHeatmap' }).exists()).toBe(true)
    expect(wrapper.find('[data-testid="heatmap"]').exists()).toBe(true)
    // Header meta surfaces with the controller kind + grid dims.
    const kind = wrapper.find('[data-testid="controller-kind-lqr"]')
    expect(kind.exists()).toBe(true)
    expect(kind.text()).toContain('LQR')
    expect(wrapper.find('[data-testid="grid-info"]').text()).toContain('2 × 2')
    expect(wrapper.find('[data-testid="grid-info"]').text()).toContain('4 anchors')
    // The 4 anchor <rect>s are present (proved by the heatmap's own
    // data-testid contract from J-GS.3.2).
    expect(wrapper.findAll('[data-testid^="heatmap-cell-"]').length).toBe(4)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 5. Regenerate button opens the dialog
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — regenerate dialog', () => {
  it('test #5: clicking Regenerate opens the dialog (state-driven, no window.prompt)', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket' })
    await flush(wrapper)
    expect(wrapper.find('[data-testid="regenerate-dialog"]').exists()).toBe(false)
    await wrapper.find('[data-testid="regenerate"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="regenerate-dialog"]').exists()).toBe(true)
    expect(wrapper.text()).toContain('Regenerate Gain Schedule')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 6. 404 error → friendly "no table yet" hint (Rule #38 honest empty)
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — error states', () => {
  it('test #6: a 404-ish error surfaces the friendly regenerate hint', async () => {
    mockedFetch.mockRejectedValue({
      response: { status: 404, data: { detail: 'No gain table for this rocket' } },
    })
    wrapper = mountPage({ rocketId: 'unknown_rocket' })
    await flush(wrapper)
    const err = wrapper.find('[data-testid="status-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('No gain table for this rocket')
    expect(err.text()).toContain('No gain table exists for this rocket yet')
    expect(err.text()).toContain('Regenerate from aero')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 7. readonly disables actions (Rule #34 strict-mode lock)
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — readonly lock', () => {
  it('test #7: readonly=true disables Regenerate (Reset hidden until edits exist)', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket', readonly: true })
    await flush(wrapper)
    const regen = wrapper.find('[data-testid="regenerate"]')
    expect(regen.exists()).toBe(true)
    expect((regen.element as HTMLButtonElement).disabled).toBe(true)
  })

  it('readonly=true also disables Reset all once the operator has staged an edit', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket', readonly: true })
    await flush(wrapper)
    // Land an edit directly on the store so Reset all renders.
    const store = useGainScheduleStore()
    store.editCell({ i_mach: 0, i_alt: 0, K: [[9, 0, 0, 0, 0, 0]] })
    await wrapper.vm.$nextTick()
    const reset = wrapper.find('[data-testid="reset-all"]')
    expect(reset.exists()).toBe(true)
    expect((reset.element as HTMLButtonElement).disabled).toBe(true)
  })
})

// ─────────────────────────────────────────────────────────────────────
// 8. Heatmap cell click → editor modal opens with the right anchor
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — cell editor wire (Rule #31 cat 9)', () => {
  it('test #8: clicking a heatmap cell opens the editor on that anchor', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket' })
    await flush(wrapper)
    // Editor closed before any click.
    expect(wrapper.find('[data-testid="gain-cell-editor"]').exists()).toBe(false)
    // Click cell (i_mach=1, i_alt=1) — the K[0][0] there is 4 (per fixture).
    await wrapper.find('[data-testid="heatmap-cell-1-1"]').trigger('click')
    await wrapper.vm.$nextTick()
    expect(wrapper.find('[data-testid="gain-cell-editor"]').exists()).toBe(true)
    // The editor title reports the anchor's Mach + altitude (proves the
    // selectedCell wire fired with the right coordinates, not a stale
    // default).
    expect(wrapper.find('[data-testid="gain-cell-editor-title"]').text()).toContain(
      'Mach 1.00',
    )
    expect(wrapper.find('[data-testid="gain-cell-editor-title"]').text()).toContain(
      '5.0 km',
    )
    // The K[0][0] input is pre-filled with the baseline value 4.
    expect(
      (wrapper.find('[data-testid="gain-cell-editor-k-0-0"]').element as HTMLInputElement)
        .value,
    ).toBe('4')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 9. Regenerate grid is DERIVED from aero, not free-form (§8 / §11.2).
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — regenerate grid (§8 aero-derived)', () => {
  it('test #9: the dialog shows the aero-derived grid read-only (no free-form inputs) and Regenerate sends the derived axes', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    mockedRegenerate.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket' })
    await flush(wrapper)
    await wrapper.find('[data-testid="regenerate"]').trigger('click')
    await flush(wrapper) // openRegenerateDialog → fetchDerivedGrid resolves
    // The derived grid is displayed; the founding free-form inputs are gone.
    expect(wrapper.find('[data-testid="regen-derived-grid"]').exists()).toBe(true)
    expect(wrapper.find('[data-testid="regen-derived-mach"]').text()).toContain(
      '0.1',
    )
    expect(wrapper.find('[data-testid="regen-derived-source"]').text()).toContain(
      'aero',
    )
    expect(wrapper.find('[data-testid="regen-mach-grid"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="regen-alt-grid"]').exists()).toBe(false)
    expect(mockedDerived).toHaveBeenCalledWith('test_rocket')
    // Generate sends the DERIVED axes, not operator free text.
    await wrapper.find('[data-testid="regenerate-confirm"]').trigger('click')
    await flush(wrapper)
    expect(mockedRegenerate).toHaveBeenCalledTimes(1)
    const [, overrides] = mockedRegenerate.mock.calls[0] as [
      string,
      { mach_grid: number[]; altitude_grid_m: number[] },
    ]
    expect(overrides.mach_grid).toEqual([0.1, 0.5, 1.0])
    expect(overrides.altitude_grid_m).toEqual([0, 5000, 10000])
  })

  it('test #9b: a rocket whose aero cannot derive a grid blocks Regenerate with the by-name reason', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    mockedDerived.mockRejectedValue({
      response: { data: { detail: "'test_rocket': no v2 aero block" } },
    })
    wrapper = mountPage({ rocketId: 'test_rocket' })
    await flush(wrapper)
    await wrapper.find('[data-testid="regenerate"]').trigger('click')
    await flush(wrapper)
    // The by-name reason surfaces inline (Rule #13 fail-loud).
    const err = wrapper.find('[data-testid="regen-derived-grid-error"]')
    expect(err.exists()).toBe(true)
    expect(err.text()).toContain('no v2 aero block')
    // Generate is disabled (no derived grid) and never reaches the API.
    const gen = wrapper.find('[data-testid="regenerate-confirm"]')
    expect((gen.element as HTMLButtonElement).disabled).toBe(true)
    expect(mockedRegenerate).not.toHaveBeenCalled()
  })
})

// ─────────────────────────────────────────────────────────────────────
// 10. Cell editor Save round-trips through `editCell` and bumps the
//     modifiedCount badge (the end-to-end happy path the operator follows
//     for a sandbox-mode what-if).
// ─────────────────────────────────────────────────────────────────────

describe('Page34bGainSchedule — cell-edit round-trip', () => {
  it('test #10: editing a cell then Save bumps the header modified-count badge', async () => {
    mockedFetch.mockResolvedValue(makeLqrTable())
    wrapper = mountPage({ rocketId: 'test_rocket' })
    await flush(wrapper)
    // Modified badge absent before any edit.
    expect(wrapper.find('[data-testid="modified-badge"]').exists()).toBe(false)
    // Open the editor on (0, 0).
    await wrapper.find('[data-testid="heatmap-cell-0-0"]').trigger('click')
    await wrapper.vm.$nextTick()
    // Edit K[0][0] from 1 → 7 and Save.
    await wrapper
      .find('[data-testid="gain-cell-editor-k-0-0"]')
      .setValue('7')
    await wrapper.find('[data-testid="gain-cell-editor-save"]').trigger('click')
    await wrapper.vm.$nextTick()
    // Editor closed, store edit landed, header badge surfaces.
    expect(wrapper.find('[data-testid="gain-cell-editor"]').exists()).toBe(false)
    const store = useGainScheduleStore()
    expect(store.modifiedCount).toBe(1)
    expect(store.isCellModified(0, 0)).toBe(true)
    const badge = wrapper.find('[data-testid="modified-badge"]')
    expect(badge.exists()).toBe(true)
    expect(badge.text()).toContain('1 modified')
  })
})
