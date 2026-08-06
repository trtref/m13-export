/*
 *   Copyright (c) 2026 
 *   All rights reserved.
 */
// SPDX-License-Identifier: Apache-2.0
// web/src/stores/__tests__/useGainScheduleStore.spec.ts
//
// J-GS.3.1 — vitest unit suite for `useGainScheduleStore`.
//
// The `@/api/gainTable` module is mocked end-to-end so each test
// controls a single round-trip — same pattern the J-R7.34.8 store
// suite (`useScenarioStore.spec.ts`) uses for `@/api/scenarios`.
//
// Eight contracts pinned (the prompt asks for ≥ 6; we add two for
// regenerate + clearError so the store's whole public surface has at
// least one assertion):
//
//   1. test_loadForRocket_populates_baseline
//   2. test_loadForRocket_handles_404            (real fetch failure)
//   3. test_editCell_then_resetCell
//   4. test_resetAll_clears_all_edits
//   5. test_effectiveAnchor_merges_baseline_with_edit
//   6. test_isCellModified_returns_true_after_edit
//   7. test_regenerate_replaces_baseline_and_clears_edits
//   8. test_clearError_drops_the_last_error_message
//
// @req Rule #14 Rule #20 Rule #23 Rule #29
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import * as gainTableApi from '@/api/gainTable'
import { useGainScheduleStore } from '../useGainScheduleStore'
import type { GainTableJson } from '@/api/gainTable'

// ─────────────────────────────────────────────────────────────────────
// Module mocks — every `@/api/gainTable` export is a `vi.fn()` so each
// test seats the round-trip result it needs.
// ─────────────────────────────────────────────────────────────────────
vi.mock('@/api/gainTable', () => ({
  fetchGainTable: vi.fn(),
  fetchGainTableBinary: vi.fn(),
  regenerateGainTable: vi.fn(),
  saveGainTableCell: vi.fn(),
}))

const mockedFetch = gainTableApi.fetchGainTable as ReturnType<typeof vi.fn>
const mockedRegenerate = gainTableApi.regenerateGainTable as ReturnType<
  typeof vi.fn
>

// ─────────────────────────────────────────────────────────────────────
// Fixtures
// ─────────────────────────────────────────────────────────────────────

/**
 * A minimal but realistic LQR `GainTableJson`. A 2×2 grid keeps the
 * test fixture compact while still exercising the `(i_mach, i_alt)`
 * coordinate space + the row-major `anchors` array.
 */
function makeTable(overrides: Partial<GainTableJson> = {}): GainTableJson {
  return {
    schema_version: 1,
    preset_id: 'test_rocket',
    controller_kind: 'lqr',
    mach_axis: [0.5, 1.5],
    altitude_axis_m: [0, 5_000],
    mach_count: 2,
    altitude_count: 2,
    anchor_count: 4,
    success_count: 4,
    failure_count: 0,
    design_params: { q_attitude: 2.0, q_rate: 0.5, r_scale: 0.1 },
    derived: true,
    derived_at: '2026-06-02T00:00:00Z',
    derived_by: 'tools/build_gain_schedule.py',
    derived_from: ['aero_coeffs.csv', 'rocket_properties.yaml'],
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
        altitude_m: 5_000,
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
        mach: 1.5,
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
        mach: 1.5,
        altitude_m: 5_000,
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

// ─────────────────────────────────────────────────────────────────────
// Lifecycle
// ─────────────────────────────────────────────────────────────────────
beforeEach(() => {
  setActivePinia(createPinia())
  mockedFetch.mockReset()
  mockedRegenerate.mockReset()
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ─────────────────────────────────────────────────────────────────────
// Tests
// ─────────────────────────────────────────────────────────────────────

describe('useGainScheduleStore — loadForRocket', () => {
  it('test #1: populates baseline + clears edits + nulls error on success', async () => {
    const table = makeTable()
    mockedFetch.mockResolvedValue(table)
    const store = useGainScheduleStore()
    expect(store.baseline).toBeNull()
    await store.loadForRocket('test_rocket')
    expect(mockedFetch).toHaveBeenCalledTimes(1)
    expect(mockedFetch).toHaveBeenCalledWith('test_rocket')
    expect(store.baseline).toEqual(table)
    expect(store.loadedRocketId).toBe('test_rocket')
    expect(store.error).toBeNull()
    expect(store.isLoading).toBe(false)
    expect(store.modifiedCount).toBe(0)
  })

  it('test #2: surfaces a fetch failure (404 / 500) via error.value, leaves baseline null', async () => {
    mockedFetch.mockRejectedValue({
      response: { status: 404, data: { detail: 'gain table not found' } },
    })
    const store = useGainScheduleStore()
    await store.loadForRocket('unknown_rocket')
    expect(store.baseline).toBeNull()
    expect(store.loadedRocketId).toBeNull()
    expect(store.error).toBe('gain table not found')
    expect(store.isLoading).toBe(false)
  })

  it('clears baseline + edits when called with an empty rocket id (no network)', async () => {
    // Seed first so we can prove the clear actually happens.
    mockedFetch.mockResolvedValue(makeTable())
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')
    store.editCell({ i_mach: 0, i_alt: 0, K: [[9, 9, 9, 9, 9, 9]] })
    expect(store.modifiedCount).toBe(1)
    mockedFetch.mockClear()
    await store.loadForRocket('')
    expect(mockedFetch).not.toHaveBeenCalled()
    expect(store.baseline).toBeNull()
    expect(store.loadedRocketId).toBeNull()
    expect(store.modifiedCount).toBe(0)
    expect(store.error).toBeNull()
  })
})

describe('useGainScheduleStore — runnable identity', () => {
  it('requires the exact rocket and controller identity', async () => {
    mockedFetch.mockResolvedValue(makeTable())
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')

    expect(store.isRunnableFor('test_rocket', 'lqr')).toBe(true)
    expect(store.isRunnableFor('other_rocket', 'lqr')).toBe(false)
    expect(store.isRunnableFor('test_rocket', 'pid-cascade')).toBe(false)
  })

  it('invalidates prior authority while switching rockets', async () => {
    mockedFetch.mockResolvedValueOnce(makeTable())
    const pending = new Promise<GainTableJson>(() => {})
    mockedFetch.mockReturnValueOnce(pending)
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')

    void store.loadForRocket('next_rocket')
    expect(store.baseline).toBeNull()
    expect(store.loadedRocketId).toBeNull()
    expect(store.isRunnableFor('test_rocket', 'lqr')).toBe(false)
  })
})

describe('useGainScheduleStore — cell edits', () => {
  it('test #3: editCell appears in modifiedCount, resetCell removes it', () => {
    const store = useGainScheduleStore()
    store.editCell({ i_mach: 0, i_alt: 1, K: [[7, 0, 0, 0, 0, 0]] })
    expect(store.modifiedCount).toBe(1)
    expect(store.modifiedCells).toHaveLength(1)
    expect(store.modifiedCells[0].K).toEqual([[7, 0, 0, 0, 0, 0]])
    store.resetCell(0, 1)
    expect(store.modifiedCount).toBe(0)
    expect(store.modifiedCells).toHaveLength(0)
  })

  it('editCell replaces the prior edit at the same coordinates (last-write-wins)', () => {
    const store = useGainScheduleStore()
    store.editCell({ i_mach: 0, i_alt: 0, K: [[1, 1, 1, 1, 1, 1]] })
    store.editCell({ i_mach: 0, i_alt: 0, K: [[9, 9, 9, 9, 9, 9]] })
    expect(store.modifiedCount).toBe(1)
    expect(store.modifiedCells[0].K).toEqual([[9, 9, 9, 9, 9, 9]])
  })

  it('resetCell on a pristine coordinate is a no-op (does not throw)', () => {
    const store = useGainScheduleStore()
    expect(() => store.resetCell(0, 0)).not.toThrow()
    expect(store.modifiedCount).toBe(0)
  })

  it('test #4: resetAll clears every edit in one shot', () => {
    const store = useGainScheduleStore()
    store.editCell({ i_mach: 0, i_alt: 0, k_a: 1 })
    store.editCell({ i_mach: 0, i_alt: 1, k_a: 2 })
    store.editCell({ i_mach: 1, i_alt: 1, k_a: 3 })
    expect(store.modifiedCount).toBe(3)
    store.resetAll()
    expect(store.modifiedCount).toBe(0)
    expect(store.modifiedCells).toHaveLength(0)
  })

  it('test #6: isCellModified flips true after edit and false after reset', () => {
    const store = useGainScheduleStore()
    expect(store.isCellModified(1, 1)).toBe(false)
    store.editCell({ i_mach: 1, i_alt: 1, k_a: 99 })
    expect(store.isCellModified(1, 1)).toBe(true)
    // Other coordinates remain pristine.
    expect(store.isCellModified(0, 0)).toBe(false)
    store.resetCell(1, 1)
    expect(store.isCellModified(1, 1)).toBe(false)
  })
})

describe('useGainScheduleStore — effectiveAnchor', () => {
  it('test #5: merges baseline anchor with the staged cell edit (edit wins)', async () => {
    mockedFetch.mockResolvedValue(makeTable())
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')

    // Baseline at (1,0): K = [[3,...]]
    const pristine = store.effectiveAnchor(1, 0)
    expect(pristine).not.toBeNull()
    expect(pristine!.K?.[0]?.[0]).toBe(3)

    // Stage an override and re-read — the K should now be the edit's.
    store.editCell({
      i_mach: 1,
      i_alt: 0,
      K: [
        [42, 0, 0, 0, 0, 0],
        [0, 42, 0, 0, 0, 0],
        [0, 0, 42, 0, 0, 0],
      ],
    })
    const overridden = store.effectiveAnchor(1, 0)
    expect(overridden).not.toBeNull()
    expect(overridden!.K?.[0]?.[0]).toBe(42)
    // The Mach + altitude echo from the baseline (the edit doesn't
    // carry them — it's a partial overlay).
    expect(overridden!.mach).toBe(1.5)
    expect(overridden!.altitude_m).toBe(0)
  })

  it('returns null when no baseline is loaded', () => {
    const store = useGainScheduleStore()
    expect(store.effectiveAnchor(0, 0)).toBeNull()
  })

  it('returns null for coordinates outside the grid', async () => {
    mockedFetch.mockResolvedValue(makeTable())
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')
    expect(store.effectiveAnchor(99, 99)).toBeNull()
  })

  it('returns a fresh object each call (no shared reference into the cache)', async () => {
    mockedFetch.mockResolvedValue(makeTable())
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')
    store.editCell({ i_mach: 0, i_alt: 0, K: [[1, 0, 0, 0, 0, 0]] })
    const first = store.effectiveAnchor(0, 0)
    const second = store.effectiveAnchor(0, 0)
    expect(first).toEqual(second)
    expect(first).not.toBe(second)
  })
})

describe('useGainScheduleStore — regenerate', () => {
  it('test #7: replaces baseline + clears edits on a successful regenerate', async () => {
    // Seed.
    const original = makeTable()
    mockedFetch.mockResolvedValue(original)
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')
    store.editCell({ i_mach: 0, i_alt: 0, K: [[5, 0, 0, 0, 0, 0]] })
    expect(store.modifiedCount).toBe(1)

    // Regenerate returns a fresh table — edits MUST be invalidated.
    const fresh = makeTable({
      derived_at: '2026-06-02T01:00:00Z',
      design_params: { q_attitude: 4.0, q_rate: 1.0, r_scale: 0.05 },
    })
    mockedRegenerate.mockResolvedValue(fresh)
    // J-GAIN-REGENERATE-CONTROLLER (2026-06-08) — `controller`,
    // `mach_grid`, and `altitude_grid_m` are now REQUIRED by the
    // Pydantic schema. The store passes whatever the caller supplied
    // verbatim — the picker (Page 3.4b dialog) seeds the controller
    // from the current baseline's controller_kind and parses the
    // grids from the operator's CSV input.
    const overrides = {
      controller: 'lqr' as const,
      mach_grid: [0.5, 1.0, 2.0],
      altitude_grid_m: [0, 5000, 10000],
      q_attitude: 4.0,
    }
    await store.regenerate('test_rocket', overrides)
    expect(mockedRegenerate).toHaveBeenCalledWith('test_rocket', overrides)
    expect(store.baseline?.derived_at).toBe('2026-06-02T01:00:00Z')
    expect(store.modifiedCount).toBe(0)
    expect(store.error).toBeNull()
  })

  it('regenerate failure preserves prior baseline + edits and re-throws', async () => {
    const original = makeTable()
    mockedFetch.mockResolvedValue(original)
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')
    store.editCell({ i_mach: 0, i_alt: 0, K: [[5, 0, 0, 0, 0, 0]] })

    mockedRegenerate.mockRejectedValue({
      response: {
        status: 422,
        data: {
          detail: [
            { loc: ['body', 'mach_grid'], msg: 'must be ascending', type: 'value_error' },
          ],
        },
      },
    })
    await expect(
      store.regenerate('test_rocket', {
        controller: 'lqr',
        mach_grid: [3, 1, 2],
        altitude_grid_m: [0, 5000],
      }),
    ).rejects.toBeDefined()
    expect(store.error).toBe('body.mach_grid: must be ascending')
    // Prior baseline + edits intact.
    expect(store.baseline?.derived_at).toBe(original.derived_at)
    expect(store.modifiedCount).toBe(1)
  })

  it('regenerate refuses an empty rocket id (Rule #13 fail-loud)', async () => {
    const store = useGainScheduleStore()
    await expect(
      store.regenerate('', {
        controller: 'lqr',
        mach_grid: [0.5, 1.0],
        altitude_grid_m: [0, 5000],
      }),
    ).rejects.toThrow()
    expect(store.error).toContain('rocket id')
  })

  // J-GAIN-REGENERATE-CONTROLLER (2026-06-08) — Rule #14 cross-language
  // schema parity regression test. Pre-fix the `controller`,
  // `mach_grid`, and `altitude_grid_m` fields were ALL optional in the
  // TS interface (the Pydantic backend declares them REQUIRED, no
  // defaults). The regenerate POST landed `body.controller: Field
  // required` (HTTP 422) and the dialog had no picker to add it. Pins
  // the post-fix contract: every regenerate request carries the
  // controller family + both grids; the store passes them through
  // verbatim to `regenerateGainTable`.
  it('forwards the controller field to regenerateGainTable (J-GAIN-REGENERATE-CONTROLLER)', async () => {
    const fresh = makeTable({ derived_at: '2026-06-08T01:00:00Z' })
    mockedRegenerate.mockResolvedValue(fresh)
    const store = useGainScheduleStore()
    const overrides = {
      controller: 'three-loop' as const,
      mach_grid: [0.5, 1.0, 2.0],
      altitude_grid_m: [0, 5000, 10000],
      q_attitude: 2.5,
    }
    await store.regenerate('test_rocket', overrides)
    expect(mockedRegenerate).toHaveBeenCalledWith('test_rocket', overrides)
  })
})

describe('useGainScheduleStore — clearError', () => {
  it('test #8: drops the last error message without touching the baseline', async () => {
    mockedFetch.mockRejectedValue({
      response: { status: 500, data: { detail: 'server boom' } },
    })
    const store = useGainScheduleStore()
    await store.loadForRocket('test_rocket')
    expect(store.error).toBe('server boom')
    store.clearError()
    expect(store.error).toBeNull()
    expect(store.baseline).toBeNull() // unchanged
  })
})
