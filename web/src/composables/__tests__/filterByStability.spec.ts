/**
 * GAPS §5.3 — Pure-function tests for the stability-aware algorithm
 * filter. Two decision-tree rules:
 *
 *   1. SM_cal < 0 + kind=control → hide pid-cascade + three-loop
 *   2. mode=spin + kind=guidance → hide closed-loop homing laws
 *
 * @req SR-DSN-DECISION-001
 */
import { describe, expect, it } from 'vitest'

import {
  filterByStability,
  type StabilityFilters,
} from '@/composables/useAlgorithmRegistry'
import type { AlgorithmEntry, AlgorithmKind } from '@/api/algorithms'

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
  }
}

const CONTROL_CATALOG: AlgorithmEntry[] = [
  'passthrough',
  'pid-cascade',
  'three-loop',
  'lqr',
  'linear-mpc',
  'sliding-mode-control',
  'h-infinity',
  'dynamic-inversion',
  'adaptive',
  'sdre',
].map(entry)

const GUIDANCE_CATALOG: AlgorithmEntry[] = [
  'passthrough',
  'pitch-program',
  'waypoint-3d',
  'pn',
  'apn',
  'optimal-pn',
  'pure-pursuit',
  'lead-collision',
  'clos',
  'igc',
  'bang-bang',
  'sliding-mode-guidance',
  'impact-angle',
].map(entry)

const SPIN_BANNED_GUIDANCE = [
  'pn',
  'apn',
  'optimal-pn',
  'pure-pursuit',
  'lead-collision',
  'clos',
  'igc',
  'bang-bang',
  'sliding-mode-guidance',
  'impact-angle',
]

function ids(entries: AlgorithmEntry[]): string[] {
  return entries.map((e) => e.id)
}

function withFilters(
  kind: AlgorithmKind,
  catalog: AlgorithmEntry[],
  filters: StabilityFilters,
): string[] {
  return ids(filterByStability(kind, catalog, filters))
}

// ─── Control filter — SM < 0 ────────────────────────────────────────────────

describe('filterByStability — control kind, static margin gate', () => {
  it('SM = +2 cal: every controller visible', () => {
    expect(withFilters('control', CONTROL_CATALOG, { staticMarginCal: 2.0 }))
      .toEqual(ids(CONTROL_CATALOG))
  })

  it('SM = 0 cal: rule is strict <, so pid-cascade + three-loop survive', () => {
    const result = withFilters('control', CONTROL_CATALOG, { staticMarginCal: 0 })
    expect(result).toContain('pid-cascade')
    expect(result).toContain('three-loop')
  })

  it('SM = -0.5 cal: pid-cascade + three-loop hidden', () => {
    const result = withFilters('control', CONTROL_CATALOG, { staticMarginCal: -0.5 })
    expect(result).not.toContain('pid-cascade')
    expect(result).not.toContain('three-loop')
    for (const fullState of ['lqr', 'linear-mpc', 'sliding-mode-control', 'h-infinity', 'dynamic-inversion', 'adaptive', 'sdre']) {
      expect(result).toContain(fullState)
    }
  })

  it('SM = NaN: no-op', () => {
    expect(withFilters('control', CONTROL_CATALOG, { staticMarginCal: NaN }))
      .toEqual(ids(CONTROL_CATALOG))
  })

  it('SM = undefined: no-op', () => {
    expect(withFilters('control', CONTROL_CATALOG, {}))
      .toEqual(ids(CONTROL_CATALOG))
  })

  it('control gate does NOT apply to other kinds', () => {
    const result = filterByStability(
      'navigation',
      [entry('truth'), entry('ekf15'), entry('pid-cascade')],
      { staticMarginCal: -2.0 },
    )
    expect(ids(result)).toContain('pid-cascade')
  })
})

// ─── Guidance filter — spin mode ────────────────────────────────────────────

describe('filterByStability — guidance kind, stabilization-mode gate', () => {
  it('mode = fin (default): every guidance law visible', () => {
    expect(withFilters('guidance', GUIDANCE_CATALOG, { stabilizationMode: 'fin' }))
      .toEqual(ids(GUIDANCE_CATALOG))
  })

  it('mode = spin: every closed-loop homing law hidden', () => {
    const result = withFilters('guidance', GUIDANCE_CATALOG, { stabilizationMode: 'spin' })
    for (const banned of SPIN_BANNED_GUIDANCE) {
      expect(result).not.toContain(banned)
    }
    expect(result).toContain('passthrough')
    expect(result).toContain('pitch-program')
    expect(result).toContain('waypoint-3d')
  })

  it('mode = tvc: filter is a no-op (TVC works with PN / APN)', () => {
    expect(withFilters('guidance', GUIDANCE_CATALOG, { stabilizationMode: 'tvc' }))
      .toEqual(ids(GUIDANCE_CATALOG))
  })

  it('mode = rcs: filter is a no-op (RCS works with PN / bang-bang)', () => {
    expect(withFilters('guidance', GUIDANCE_CATALOG, { stabilizationMode: 'rcs' }))
      .toEqual(ids(GUIDANCE_CATALOG))
  })

  it('mode = null: filter is a no-op', () => {
    expect(withFilters('guidance', GUIDANCE_CATALOG, { stabilizationMode: null }))
      .toEqual(ids(GUIDANCE_CATALOG))
  })

  it('guidance gate does NOT apply to control kind', () => {
    const result = filterByStability(
      'control',
      [entry('pid-cascade'), entry('pn')],
      { stabilizationMode: 'spin' },
    )
    expect(ids(result)).toContain('pn')
  })
})

// ─── Combined filter ────────────────────────────────────────────────────────

describe('filterByStability — both gates together', () => {
  it('SM < 0 AND mode = spin on control kind: control gate fires', () => {
    const result = withFilters('control', CONTROL_CATALOG, {
      staticMarginCal: -1.0,
      stabilizationMode: 'spin',
    })
    expect(result).not.toContain('pid-cascade')
    expect(result).not.toContain('three-loop')
  })

  it('SM < 0 AND mode = spin on guidance kind: guidance gate fires', () => {
    const result = withFilters('guidance', GUIDANCE_CATALOG, {
      staticMarginCal: -1.0,
      stabilizationMode: 'spin',
    })
    for (const banned of SPIN_BANNED_GUIDANCE) {
      expect(result).not.toContain(banned)
    }
  })

  it('original entries array is not mutated', () => {
    const before = ids(CONTROL_CATALOG)
    filterByStability('control', CONTROL_CATALOG, { staticMarginCal: -1.0 })
    expect(ids(CONTROL_CATALOG)).toEqual(before)
  })
})
