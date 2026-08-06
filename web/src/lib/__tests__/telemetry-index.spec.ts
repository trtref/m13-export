// SPDX-License-Identifier: Apache-2.0
//
// J-R7.FINDING6 — unit tests for the shared telemetry sample-index resolver.
//
// Covers Rule #14 (UI lookup parity with backend `history_min_dt`) +
// Rule #20 (deterministic mapping) + Rule #23 (one helper, three consumer
// pages) + Rule #12 adversarial input (empty, single, duplicate, ±Inf, NaN).
//
// The hardcoded `Math.round(scrubberT / 0.05)` pattern that this helper
// replaces silently drifted for any run with `history_min_dt != 0.05`.
// These tests pin the contract that the new helper works for ALL spacings,
// including non-uniform sampling.
import { describe, expect, it } from 'vitest'

import {
  bracketSampleIndices,
  closestSampleIndex,
  deriveDtHistorySec,
} from '../telemetry-index'

const FALLBACK_DT_S = 0.05

function uniform(count: number, dt: number): { t: number }[] {
  return Array.from({ length: count }, (_, i) => ({ t: i * dt }))
}

describe('closestSampleIndex', () => {
  it('returns 0 for empty input', () => {
    expect(closestSampleIndex([], 1.0)).toBe(0)
  })

  it('returns 0 for a single sample (any t)', () => {
    expect(closestSampleIndex([{ t: 0 }], -10)).toBe(0)
    expect(closestSampleIndex([{ t: 0 }], 0)).toBe(0)
    expect(closestSampleIndex([{ t: 0 }], 100)).toBe(0)
  })

  it('clamps to the first sample below the start', () => {
    const s = uniform(100, 0.05)
    expect(closestSampleIndex(s, -1)).toBe(0)
    expect(closestSampleIndex(s, 0)).toBe(0)
  })

  it('clamps to the last sample beyond the end', () => {
    const s = uniform(100, 0.05) // t in [0, 4.95]
    expect(closestSampleIndex(s, 1000)).toBe(99)
    expect(closestSampleIndex(s, 4.95)).toBe(99)
  })

  it('finds the exact-hit sample for uniform 50ms spacing (pre-fix matches)', () => {
    const s = uniform(100, 0.05)
    expect(closestSampleIndex(s, 0.0)).toBe(0)
    expect(closestSampleIndex(s, 0.5)).toBe(10)
    expect(closestSampleIndex(s, 1.0)).toBe(20)
    expect(closestSampleIndex(s, 4.95)).toBe(99)
  })

  it('finds the right index for 100ms spacing where the pre-fix would have drifted 2x', () => {
    // The pre-fix code did `Math.round(t / 0.05)`; for a real 100ms-spaced
    // run, t=0.5 lives at index 5 (not 10), but the buggy code returned 10.
    const s = uniform(100, 0.1)
    expect(closestSampleIndex(s, 0.5)).toBe(5)
    expect(closestSampleIndex(s, 1.0)).toBe(10)
    expect(closestSampleIndex(s, 9.9)).toBe(99)
  })

  it('picks the closer of two bracketing samples', () => {
    const s = uniform(100, 0.05)
    // t=0.12 is between i=2 (0.10) and i=3 (0.15); 0.12 is 0.02 from i=2
    // and 0.03 from i=3, so the nearest is i=2.
    expect(closestSampleIndex(s, 0.12)).toBe(2)
    // t=0.13 is closer to i=3 (0.02 away) than i=2 (0.03 away).
    expect(closestSampleIndex(s, 0.13)).toBe(3)
  })

  it('handles non-uniform spacing (e.g. variable-step integrator output)', () => {
    const s = [
      { t: 0.0 },
      { t: 0.01 },
      { t: 0.1 },
      { t: 1.0 },
      { t: 2.5 },
      { t: 10.0 },
    ]
    // t=0.05 closer to i=1 (0.01, diff 0.04) than i=2 (0.10, diff 0.05).
    expect(closestSampleIndex(s, 0.05)).toBe(1)
    // t=0.5 closer to i=2 (0.10, diff 0.4) than i=3 (1.0, diff 0.5).
    expect(closestSampleIndex(s, 0.5)).toBe(2)
    // t=1.5 closer to i=3 (1.0, diff 0.5) than i=4 (2.5, diff 1.0).
    expect(closestSampleIndex(s, 1.5)).toBe(3)
    // t=6.0 closer to i=4 (2.5, diff 3.5) than i=5 (10, diff 4.0).
    expect(closestSampleIndex(s, 6.0)).toBe(4)
  })

  it('is robust to scrubberT = NaN / +Inf / -Inf (Rule #12 adversarial)', () => {
    // NaN/±Inf comparisons against `<=` always return false, which would
    // leak whichever sample the bisection landed on by accident. The helper
    // explicitly clamps non-finite input to index 0 (deterministic safe
    // default; same contract for both helpers).
    const s = uniform(10, 0.05)
    expect(closestSampleIndex(s, Number.NaN)).toBe(0)
    expect(closestSampleIndex(s, Number.POSITIVE_INFINITY)).toBe(0)
    expect(closestSampleIndex(s, Number.NEGATIVE_INFINITY)).toBe(0)
  })
})

describe('bracketSampleIndices', () => {
  it('returns zeros for empty input', () => {
    expect(bracketSampleIndices([], 1.0)).toEqual({ i0: 0, i1: 0, frac: 0 })
  })

  it('returns i0=i1=0 for a single sample (no interpolation possible)', () => {
    expect(bracketSampleIndices([{ t: 0 }], 5)).toEqual({ i0: 0, i1: 0, frac: 0 })
  })

  it('returns the leading pair with frac=0 when target precedes the start', () => {
    const s = uniform(10, 0.05)
    expect(bracketSampleIndices(s, -1)).toEqual({ i0: 0, i1: 1, frac: 0 })
    expect(bracketSampleIndices(s, 0)).toEqual({ i0: 0, i1: 1, frac: 0 })
  })

  it('returns the trailing pair with frac=1 when target exceeds the end', () => {
    const s = uniform(10, 0.05) // t in [0, 0.45]
    expect(bracketSampleIndices(s, 100)).toEqual({ i0: 8, i1: 9, frac: 1 })
  })

  it('computes the linear interpolation fraction for uniform spacing', () => {
    const s = uniform(10, 0.05)
    // t=0.075 is between i=1 (0.05) and i=2 (0.10), half-way.
    const r = bracketSampleIndices(s, 0.075)
    expect(r.i0).toBe(1)
    expect(r.i1).toBe(2)
    expect(r.frac).toBeCloseTo(0.5, 9)
  })

  it('computes the right fraction for non-uniform spacing', () => {
    const s = [{ t: 0 }, { t: 0.1 }, { t: 1.0 }]
    // t=0.55 is between i=1 (0.1) and i=2 (1.0); frac = (0.55-0.1)/(1.0-0.1) = 0.5.
    const r = bracketSampleIndices(s, 0.55)
    expect(r.i0).toBe(1)
    expect(r.i1).toBe(2)
    expect(r.frac).toBeCloseTo(0.5, 9)
  })

  it('guards divide-by-zero on duplicate timestamps (stage-separation degeneracy)', () => {
    // Two samples at exactly the same `t` (a degenerate but possible state at
    // a stage-separation event) — frac must clamp to 0, not NaN.
    const s = [{ t: 0 }, { t: 0.05 }, { t: 0.05 }, { t: 0.1 }]
    const r = bracketSampleIndices(s, 0.05)
    expect(r.frac).toBe(0)
    expect(Number.isFinite(r.frac)).toBe(true)
  })

  it('clamps frac to [0, 1] for safety', () => {
    const s = uniform(10, 0.05)
    const r = bracketSampleIndices(s, 0.075)
    expect(r.frac).toBeGreaterThanOrEqual(0)
    expect(r.frac).toBeLessThanOrEqual(1)
  })

  it('returns the leading pair with frac=0 for NaN / ±Inf (Rule #12 adversarial)', () => {
    const s = uniform(10, 0.05)
    expect(bracketSampleIndices(s, Number.NaN)).toEqual({ i0: 0, i1: 1, frac: 0 })
    expect(bracketSampleIndices(s, Number.POSITIVE_INFINITY)).toEqual({ i0: 0, i1: 1, frac: 0 })
    expect(bracketSampleIndices(s, Number.NEGATIVE_INFINITY)).toEqual({ i0: 0, i1: 1, frac: 0 })
  })
})

describe('deriveDtHistorySec', () => {
  it('returns the 50ms fallback for empty input', () => {
    expect(deriveDtHistorySec([])).toBe(FALLBACK_DT_S)
  })

  it('returns the fallback for a single sample (no spacing to measure)', () => {
    expect(deriveDtHistorySec([{ t: 0 }])).toBe(FALLBACK_DT_S)
  })

  it('extracts uniform 50ms spacing exactly', () => {
    const s = uniform(100, 0.05)
    expect(deriveDtHistorySec(s)).toBeCloseTo(0.05, 9)
  })

  it('extracts 100ms spacing (the case the pre-fix code drifted on)', () => {
    const s = uniform(100, 0.1)
    expect(deriveDtHistorySec(s)).toBeCloseTo(0.1, 9)
  })

  it('extracts adaptive sub-50ms spacing (e.g. variable-step integrator)', () => {
    const s = [{ t: 0 }, { t: 0.001 }, { t: 0.005 }]
    expect(deriveDtHistorySec(s)).toBeCloseTo(0.001, 9)
  })

  it('falls back when the first pair has degenerate spacing (< 1e-4)', () => {
    // Duplicate or near-duplicate first timestamps (stage-separation
    // splat) would otherwise emit dt=0 → slider with `step=0` is broken.
    const s = [{ t: 0 }, { t: 0 }, { t: 0.05 }]
    expect(deriveDtHistorySec(s)).toBe(FALLBACK_DT_S)
  })

  it('returns the actual spacing (not the fallback) for normal runs', () => {
    const s = uniform(100, 0.025) // 40 Hz
    expect(deriveDtHistorySec(s)).toBeCloseTo(0.025, 9)
    expect(deriveDtHistorySec(s)).not.toBe(FALLBACK_DT_S)
  })
})
