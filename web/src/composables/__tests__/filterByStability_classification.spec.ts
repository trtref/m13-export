// Rule #18 (J-R7.RULE18-STAB B2) — controller compatibility filter driven by
// the rocket's DERIVED stability classification.
import { describe, expect, it } from 'vitest'

import type { AlgorithmEntry } from '@/api/algorithms'
import { filterByStability } from '../useAlgorithmRegistry'

function entry(id: string): AlgorithmEntry {
  return {
    id,
    display_name: id,
    description: '',
    reference: '',
    dal: 'B',
    availability: 'available',
    required_capabilities: [],
    applicable_phases: [],
    param_schema: {},
    runnable: true,
    reason: null,
  }
}

const CONTROLLERS = ['pid-cascade', 'three-loop', 'lqr', 'h-infinity',
  'sliding-mode-control', 'dynamic-inversion'].map(entry)

function ids(entries: AlgorithmEntry[]): string[] {
  return entries.map((e) => e.id)
}

describe('filterByStability — Rule #18 classification (control)', () => {
  it('unstable airframe hides pid-cascade AND three-loop, keeps full-state laws', () => {
    const out = ids(filterByStability('control', CONTROLLERS, {
      classification: 'unstable',
    }))
    expect(out).not.toContain('pid-cascade')
    expect(out).not.toContain('three-loop')
    expect(out).toContain('lqr')
    expect(out).toContain('h-infinity')
    expect(out).toContain('sliding-mode-control')
    expect(out).toContain('dynamic-inversion')
  })

  it('marginal airframe hides NOTHING — a positive margin is advisory, not a ban', () => {
    // J-RULE18-SEVERITY (2026-08-01): `marginal` is static margin ∈ [0, 1)
    // caliber ⇒ C_mα ≤ 0 ⇒ the open-loop pole is in the LEFT half-plane. The
    // restoring moment exists; the 1-caliber boundary is an UNGUIDED rule of
    // thumb. The endpoint now emits `warn` (never 422) for this class, so the
    // picker must keep every controller selectable or the two desync (#14).
    const out = ids(filterByStability('control', CONTROLLERS, {
      classification: 'marginal',
    }))
    expect(out).toEqual(ids(CONTROLLERS))
  })

  it('stable airframe keeps every controller (LQR over-engineering not filtered)', () => {
    const out = ids(filterByStability('control', CONTROLLERS, {
      classification: 'stable',
    }))
    expect(out).toEqual(ids(CONTROLLERS))
  })

  it('falls back to the WASM static-margin sign when classification is unknown', () => {
    const unstableByMargin = filterByStability('control', CONTROLLERS, {
      classification: null,
      staticMarginCal: -0.5,
    })
    expect(ids(unstableByMargin)).not.toContain('pid-cascade')
    expect(ids(unstableByMargin)).not.toContain('three-loop')

    const stableByMargin = filterByStability('control', CONTROLLERS, {
      classification: null,
      staticMarginCal: 2.0,
    })
    expect(ids(stableByMargin)).toEqual(ids(CONTROLLERS))
  })

  it('derived classification overrides a (stale) positive WASM margin', () => {
    // Authoritative class wins: unstable hides PID even if the live margin reads
    // positive (e.g. the WASM feedback has not refreshed for this rocket).
    const out = ids(filterByStability('control', CONTROLLERS, {
      classification: 'unstable',
      staticMarginCal: 3.0,
    }))
    expect(out).not.toContain('pid-cascade')
  })

  it('classification does NOT filter guidance (guidance is class-agnostic)', () => {
    const guidance = ['pn', 'apn', 'pitch-program'].map(entry)
    const out = ids(filterByStability('guidance', guidance, {
      classification: 'unstable',
    }))
    expect(out).toEqual(['pn', 'apn', 'pitch-program'])
  })
})
