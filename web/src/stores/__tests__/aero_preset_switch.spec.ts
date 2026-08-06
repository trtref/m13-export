// SPDX-License-Identifier: Apache-2.0
//
// J-R7.8.8 BUG-08 — Aero preset switch wipes stale custom-CSV grid.
//
// Pre-fix the Page 1.7 preset picker called
//
//   patch({
//     preset: p.value,
//     csvFilename: p.value === 'custom-csv' ? aero.csvFilename : null,
//   })
//
// which cleared the *filename* but left the parsed `csvGrid` behind.
// `useSimStore.startMockRun()` keys `aero_override` off
// `csvGrid != null` (see `useSimStore.ts:222`), so the simulator
// silently used the previously-uploaded grid even after the operator
// switched back to a built-in preset. The UI showed "Stage 1 default"
// but the simulator burned the old CSV data.
//
// These contracts pin the post-fix shape:
//
//   1. Switching *away* from `custom-csv` wipes both `csvFilename`
//      and `csvGrid` atomically.
//   2. The downstream `useSimStore.startMockRun()` payload then
//      forwards `aero_override: null` so the simulator falls back to
//      the catalog CSV / synthetic path.
//   3. Switching *to* `custom-csv` from another preset preserves the
//      operator's pristine state (no spurious wipe).
//   4. The Page 1.7 source no longer carries the buggy inline
//      `csvFilename: ? : null` ternary — `selectPreset` is the only
//      preset-switch path.
//
// @req SR-AER-OVR-001
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

import { api } from '../../api/client'
import type { AerodynamicsSpec, ParsedAeroGrid } from '@/types/vehicle'
import { useSimStore } from '../useSimStore'
import { useVehicleStore } from '../useVehicleStore'

const __dirname = dirname(fileURLToPath(import.meta.url))
const PAGE_SRC = readFileSync(
  resolve(__dirname, '..', '..', 'views/stage1/Page17Aerodynamics.vue'),
  'utf-8',
)

// ─────────────────────────────────────────────────────────────────────
// Fixtures
// ─────────────────────────────────────────────────────────────────────

function dummyGrid(): ParsedAeroGrid {
  return {
    machAxis: [0.0, 0.5, 1.0, 2.0],
    alphaAxisDeg: [-10, 0, 10],
    ca: [[0.4, 0.3, 0.4], [0.5, 0.4, 0.5], [0.7, 0.6, 0.7], [0.9, 0.8, 0.9]],
    cn: [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]],
    cm: [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]],
  }
}

function customCsvAero(): AerodynamicsSpec {
  return {
    preset: 'custom-csv',
    csvFilename: 'tactical_sweep_v3.csv',
    csvGrid: dummyGrid(),
    aeroTableOverrides: null,
    caMultiplier: 1.0,
    stabilizationMode: 'fin',
    initialSpinRateRadS: 0,
    spinBodyDiameterM: 0.1,
    spinMagnusCoefficient: 0.05,
    spinRollingDampingCoefficient: 0.02,
    enableHighMachCorrections: false,
    highMachConeHalfAngleDeg: 12,
  }
}

beforeEach(() => {
  vi.restoreAllMocks()
  setActivePinia(createPinia())
  try { localStorage.clear() } catch { /* jsdom noop */ }
})

afterEach(() => {
  vi.restoreAllMocks()
})

// ─────────────────────────────────────────────────────────────────────
// 1. Store-level contract — switching the preset away from custom-csv
//    must clear both `csvFilename` and `csvGrid`. We simulate the
//    fixed `selectPreset` logic directly against the store to keep
//    the test rig free of Vue component mounting.
// ─────────────────────────────────────────────────────────────────────

describe('aero preset switch — store-level (BUG-08 root cause)', () => {
  // Re-implement the `selectPreset` contract that Page 1.7 commits
  // to the store. If this stays in sync with the live helper, the
  // store contract holds; the source-text contract below pins the
  // helper itself.
  function selectPreset(
    vehicle: ReturnType<typeof useVehicleStore>,
    next: AerodynamicsSpec['preset'],
  ) {
    const aero = vehicle.draft.aerodynamics
    if (!aero) return
    if (next === 'custom-csv') {
      vehicle.update({ aerodynamics: { ...aero, preset: next } })
      return
    }
    vehicle.update({
      aerodynamics: { ...aero, preset: next, csvFilename: null, csvGrid: null },
    })
  }

  it('switching custom-csv → tactical-tail wipes csvFilename AND csvGrid', () => {
    const vehicle = useVehicleStore()
    vehicle.draft.aerodynamics = customCsvAero()

    selectPreset(vehicle, 'tactical-tail')

    const aero = vehicle.draft.aerodynamics!
    expect(aero.preset).toBe('tactical-tail')
    expect(aero.csvFilename).toBeNull()
    expect(aero.csvGrid).toBeNull()
  })

  it('switching custom-csv → glide also wipes both', () => {
    const vehicle = useVehicleStore()
    vehicle.draft.aerodynamics = customCsvAero()
    selectPreset(vehicle, 'glide')
    expect(vehicle.draft.aerodynamics!.preset).toBe('glide')
    expect(vehicle.draft.aerodynamics!.csvFilename).toBeNull()
    expect(vehicle.draft.aerodynamics!.csvGrid).toBeNull()
  })

  it('switching from a built-in preset → custom-csv does NOT wipe state', () => {
    // Operator re-enters Page 1.7 with custom-csv already loaded;
    // navigating away to "tactical-tail" then back should not
    // destroy a pristine grid that was never modified.
    const vehicle = useVehicleStore()
    vehicle.draft.aerodynamics = {
      ...customCsvAero(),
      preset: 'tactical-tail',
    }
    // Build out an exotic grid to ensure the equality is by ref+content.
    const newGrid = dummyGrid()
    vehicle.draft.aerodynamics!.csvFilename = 'preserved.csv'
    vehicle.draft.aerodynamics!.csvGrid = newGrid

    selectPreset(vehicle, 'custom-csv')

    const aero = vehicle.draft.aerodynamics!
    expect(aero.preset).toBe('custom-csv')
    expect(aero.csvFilename).toBe('preserved.csv')
    expect(aero.csvGrid).toEqual(newGrid)
  })

  it('subsequent switches stay clean (no zombie grid resurrects)', () => {
    const vehicle = useVehicleStore()
    vehicle.draft.aerodynamics = customCsvAero()
    selectPreset(vehicle, 'tactical-tail')
    selectPreset(vehicle, 'glide')
    selectPreset(vehicle, 'tactical-canard')
    const aero = vehicle.draft.aerodynamics!
    expect(aero.csvFilename).toBeNull()
    expect(aero.csvGrid).toBeNull()
    expect(aero.preset).toBe('tactical-canard')
  })
})

// ─────────────────────────────────────────────────────────────────────
// 2. End-to-end — switching the preset drops `aero_override` from
//    the next /api/runs payload (the original symptom).
// ─────────────────────────────────────────────────────────────────────

describe('aero preset switch — /api/runs payload (BUG-08 symptom)', () => {
  it('aero_override is null after switching custom-csv → tactical-tail', async () => {
    const vehicle = useVehicleStore()
    vehicle.draft.aerodynamics = customCsvAero()

    // Confirm the bug-trigger state first: a run *now* would forward
    // the override.
    const sim = useSimStore()
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        runId: 'r1', status: 'ok', samples: 0, telemetry: [],
        verdict: { ok: true }, anomalies: [],
      },
    } as never)

    await sim.startMockRun().catch(() => { /* don't care about response */ })
    let payload = postSpy.mock.calls[0]?.[1] as { aero_override: unknown } | undefined
    expect(payload?.aero_override).not.toBeNull()

    // Now flip the preset using the fixed contract.
    vehicle.update({
      aerodynamics: {
        ...vehicle.draft.aerodynamics!,
        preset: 'tactical-tail',
        csvFilename: null,
        csvGrid: null,
      },
    })

    postSpy.mockClear()
    await sim.startMockRun().catch(() => { /* don't care */ })
    payload = postSpy.mock.calls[0]?.[1] as { aero_override: unknown } | undefined
    expect(payload?.aero_override).toBeNull()
  })

  it('forwards per_degree only when the damping override is present', async () => {
    const vehicle = useVehicleStore()
    vehicle.draft.aerodynamics = {
      ...customCsvAero(),
      dampingUnits: 'per_degree',
      aeroTableOverrides: [
        {
          kind: 'damping_coeffs',
          header: ['Mach', 'alpha_deg', 'Cmq', 'Cnq', 'Clp'],
          rows: [[0.5, 0, -8, 0.08, -0.25]],
          sourceFilename: 'damping.authored.csv',
        },
      ],
    }
    const postSpy = vi.spyOn(api, 'post').mockResolvedValue({
      data: {
        runId: 'r-damping', status: 'ok', samples: 0, telemetry: [],
        verdict: { ok: true }, anomalies: [],
      },
    } as never)

    await useSimStore().startMockRun().catch(() => {})
    let payload = postSpy.mock.calls[0]?.[1] as
      | { aero_damping_units?: unknown }
      | undefined
    expect(payload?.aero_damping_units).toBe('per_degree')

    vehicle.draft.aerodynamics.aeroTableOverrides = [
      {
        kind: 'roll_aero',
        header: ['Mach', 'alpha_deg', 'def_roll', 'Cll'],
        rows: [[0.5, 0, 0, 0]],
        sourceFilename: 'roll.authored.csv',
      },
    ]
    postSpy.mockClear()
    await useSimStore().startMockRun().catch(() => {})
    payload = postSpy.mock.calls[0]?.[1] as
      | { aero_damping_units?: unknown }
      | undefined
    expect(payload?.aero_damping_units).toBeNull()
  })
})

// ─────────────────────────────────────────────────────────────────────
// 3. Source-text contracts — pin the BUG-08 invariant on the post-
//    J-R7.31.1 page surface.
//
// History: J-R7.8.8 introduced a 6-card `selectPreset` picker that
// fixed BUG-08 (csvGrid zombie after switch-away). J-R7.31.1 removed
// the manual 6-card picker entirely — the preset is now DERIVED from
// `family + finLocation` (Page 1.0 + Page 1.3) per Rule #15 root-cause
// (preset duplicated state already captured by family + finLocation).
// The operator-facing switch-away path is now `resetToDerived()` for
// the "back to derived" button + `selectOverride('custom-csv'/'empty')`
// for the two explicit overrides.
//
// The BUG-08 invariant is the same: ANY transition AWAY from
// `custom-csv` must atomically wipe both `csvFilename` AND `csvGrid`
// so the next /api/runs payload does not silently carry a zombie
// override grid. The describe blocks above already lock the runtime
// contract via the store; these source-text checks pin the *helpers*
// so future refactors can't half-wipe again.
// ─────────────────────────────────────────────────────────────────────

describe('Page17Aerodynamics source-text contracts (J-R7.8.8 / J-R7.31.1)', () => {
  it('declares selectOverride + resetToDerived as the switch-away surface', () => {
    // Both helpers replace the legacy `selectPreset` 6-card picker; they
    // are the only two paths that mutate `preset` in response to operator
    // input (the derive watchEffect is automatic, not operator-driven).
    expect(PAGE_SRC).toMatch(/function\s+selectOverride\s*\(/)
    expect(PAGE_SRC).toMatch(/function\s+resetToDerived\s*\(/)
  })

  it('selectOverride wipes csvGrid + csvFilename when switching to non-CSV override', () => {
    // The 'empty' branch is the only switch-away path through
    // selectOverride (custom-csv is the switch-TO path, which must
    // preserve any pristine grid the operator authored earlier).
    const idx = PAGE_SRC.indexOf('function selectOverride')
    expect(idx).toBeGreaterThan(0)
    const body = PAGE_SRC.slice(idx, idx + 600)
    expect(body).toMatch(/csvGrid:\s*null/)
    expect(body).toMatch(/csvFilename:\s*null/)
    // Preserve-on-switch-to-custom-csv branch is explicit.
    expect(body).toMatch(/=== ["']custom-csv["']/)
  })

  it('resetToDerived wipes csvGrid + csvFilename so no zombie grid survives', () => {
    // The "back to derived" button must clear both fields atomically;
    // otherwise the next run would ship aero_override = <old grid>
    // even though the operator clearly intended the derived preset.
    const idx = PAGE_SRC.indexOf('function resetToDerived')
    expect(idx).toBeGreaterThan(0)
    const body = PAGE_SRC.slice(idx, idx + 400)
    expect(body).toMatch(/csvGrid:\s*null/)
    expect(body).toMatch(/csvFilename:\s*null/)
  })

  it('the override buttons expose stable data-testids for e2e', () => {
    // The two override buttons (Custom CSV, Empty tables) are the
    // operator-facing switch surface; their testids must survive any
    // visual rework so wizard e2e tests keep working.
    expect(PAGE_SRC).toContain('data-testid="aero-override-csv"')
    expect(PAGE_SRC).toContain('data-testid="aero-override-empty"')
    expect(PAGE_SRC).toContain('data-testid="aero-reset-derived"')
  })

  it('cites the SR provenance so the BUG-08 invariant survives churn', () => {
    expect(PAGE_SRC).toMatch(/SR-AER-OVR-001/)
    expect(PAGE_SRC).toMatch(/SR-AER-HMA-003/)
  })
})
