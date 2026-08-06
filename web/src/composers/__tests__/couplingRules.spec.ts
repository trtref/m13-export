/**
 * couplingRules wrapper — TS-side adapter tests.
 *
 * The actual rule logic lives in C++ (`jihad::design::check_couplings`,
 * exhaustively tested in `core_cpp/tests/test_design_coupling.cpp`).
 * These tests cover the thin TS surface only:
 *   - WASM-not-loaded behaviour (returns `[]`)
 *   - severity numeric → 'error'/'warning'/'info' mapping
 *   - description split on `' — '` separator into title/rationale
 *   - default null/empty inputs do not crash
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { evaluateCouplingsSync } from '../couplingRules'
import type { DesignSpec } from '@/lib/wasm/types'
import { NoseShape } from '@/lib/wasm/types'

// Fake DesignSpec — passed through to the WASM mock without inspection.
const fakeSpec: DesignSpec = {
  nose: { shape: NoseShape.Ogive, length_m: 0.3, base_diameter_m: 0.15 },
  body: { length_m: 1.7, diameter_m: 0.15 },
  fins_tail: {
    count: 4,
    root_chord_m: 0.20,
    tip_chord_m: 0.10,
    semi_span_m: 0.12,
    sweep_length_m: 0.05,
    position_from_nose_m: 1.78,
  },
  has_canard: false,
  fins_canard: {
    count: 0,
    root_chord_m: 0,
    tip_chord_m: 0,
    semi_span_m: 0,
    sweep_length_m: 0,
    position_from_nose_m: 0,
  },
  has_wing: false,
  wing: {
    count: 0,
    root_chord_m: 0,
    tip_chord_m: 0,
    span_m: 0,
    sweep_deg: 0,
    position_from_nose_m: 0,
    incidence_deg: 0,
  },
  mass_dry_kg: 80,
  mass_propellant_kg: 50,
  payload_mass_kg: 0,
  xcg_dry_m: 1.10,
  xcg_full_m: 1.30,
  thrust_max_N: 1900,
  burn_time_s: 6,
}

// Helper to inject a stubbed WASM core so the sync evaluator returns data
// without touching the real Embind module.
async function withMockedCore(
  violations: Array<{ rule_id: string; severity: number; description: string }>,
  fn: () => void,
): Promise<void> {
  const fakeCore = {
    check_couplings: vi.fn(() => violations.map((v) => ({
      rule_id: v.rule_id,
      source_stage: 'vehicle',
      affected_stage: 'gnc',
      description: v.description,
      severity: v.severity,
      actual: 0,
      required: 0,
    }))),
  }
  vi.doMock('@/lib/wasm/jihad-core', () => ({
    getJihadCore: () => Promise.resolve(fakeCore),
  }))
  // Force the module under test to re-import with the mocked core.
  vi.resetModules()
  const mod = await import('../couplingRules')
  // Eagerly load the cached core inside the wrapper before calling sync API.
  await mod.warmUpCouplingRules()
  // Replace the imported sync evaluator with the freshly loaded one.
  ;(globalThis as Record<string, unknown>).__test_evaluator = mod.evaluateCouplingsSync
  fn()
}

beforeEach(() => {
  vi.resetModules()
  vi.unstubAllGlobals()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

describe('evaluateCouplingsSync — wrapper guard rails', () => {
  it('returns [] when spec is null', () => {
    expect(evaluateCouplingsSync({ spec: null })).toEqual([])
  })

  it('returns [] before WASM loads (sync path)', () => {
    // Without warmUpCouplingRules() the cached core is null → empty array.
    expect(evaluateCouplingsSync({ spec: fakeSpec })).toEqual([])
  })
})

describe('evaluateCouplingsSync — severity translation', () => {
  it('maps severity=2 to "error"', async () => {
    await withMockedCore(
      [{ rule_id: 'R13', severity: 2, description: 'title — body' }],
      () => {
        const ev = (globalThis as Record<string, unknown>).__test_evaluator as
          (ctx: { spec: DesignSpec | null }) => Array<{ severity: string }>
        const out = ev({ spec: fakeSpec })
        expect(out[0].severity).toBe('error')
      },
    )
  })

  it('maps severity=1 to "warning"', async () => {
    await withMockedCore(
      [{ rule_id: 'R15', severity: 1, description: 'a — b' }],
      () => {
        const ev = (globalThis as Record<string, unknown>).__test_evaluator as
          (ctx: { spec: DesignSpec | null }) => Array<{ severity: string }>
        expect(ev({ spec: fakeSpec })[0].severity).toBe('warning')
      },
    )
  })

  it('maps severity=0 to "info"', async () => {
    await withMockedCore(
      [{ rule_id: 'R06', severity: 0, description: 'a — b' }],
      () => {
        const ev = (globalThis as Record<string, unknown>).__test_evaluator as
          (ctx: { spec: DesignSpec | null }) => Array<{ severity: string }>
        expect(ev({ spec: fakeSpec })[0].severity).toBe('info')
      },
    )
  })
})

describe('evaluateCouplingsSync — description split', () => {
  it('splits "title — rationale" on the first em-dash separator', async () => {
    await withMockedCore(
      [
        {
          rule_id: 'R14',
          severity: 2,
          description: 'Static margin too low — vehicle cannot recover',
        },
      ],
      () => {
        const ev = (globalThis as Record<string, unknown>).__test_evaluator as
          (ctx: { spec: DesignSpec | null }) => Array<{ title: string; rationale: string }>
        const v = ev({ spec: fakeSpec })[0]
        expect(v.title).toBe('Static margin too low')
        expect(v.rationale).toBe('vehicle cannot recover')
      },
    )
  })

  it('falls back to whole description when separator absent', async () => {
    await withMockedCore(
      [{ rule_id: 'R09', severity: 1, description: 'no separator here' }],
      () => {
        const ev = (globalThis as Record<string, unknown>).__test_evaluator as
          (ctx: { spec: DesignSpec | null }) => Array<{ title: string; rationale: string }>
        const v = ev({ spec: fakeSpec })[0]
        expect(v.title).toBe('R09')
        expect(v.rationale).toBe('no separator here')
      },
    )
  })

  it('preserves the rule_id passthrough', async () => {
    await withMockedCore(
      [{ rule_id: 'R13', severity: 2, description: 't — r' }],
      () => {
        const ev = (globalThis as Record<string, unknown>).__test_evaluator as
          (ctx: { spec: DesignSpec | null }) => Array<{ rule_id: string }>
        expect(ev({ spec: fakeSpec })[0].rule_id).toBe('R13')
      },
    )
  })
})

describe('evaluateCouplingsSync — empty result', () => {
  it('returns [] when C++ reports no violations', async () => {
    await withMockedCore([], () => {
      const ev = (globalThis as Record<string, unknown>).__test_evaluator as
        (ctx: { spec: DesignSpec | null }) => Array<unknown>
      expect(ev({ spec: fakeSpec })).toEqual([])
    })
  })
})
