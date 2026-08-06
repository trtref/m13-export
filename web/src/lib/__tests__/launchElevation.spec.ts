// SPDX-License-Identifier: Apache-2.0
//
// J-LAUNCH-ELEVATION-UNIFY (2026-06-12) — vitest unit suite for the
// surviving `@/lib/launchElevation` helpers. After the unification the
// whole system stores launch elevation (° from HORIZONTAL) natively, so
// the from-vertical converters were removed; only the input clamp and the
// badge formatter remain (Rule #23 single source of truth).
//
// Contracts pinned (Rule #59 ≥ 5 essential cases):
//
//  1. clampElevationDeg: rejects 0 → 1 (floor)
//  2. clampElevationDeg: rejects 95 → 90 (ceiling)
//  3. clampElevationDeg: NaN → 90 (safe default = vertical)
//  4. formatElevationDeg: numeric value formats as elevation directly
//  5. formatElevationDeg: null / undefined render sentinels
//  6. formatElevationDeg: NaN renders "NaN" (Rule #13 surface)
//
// @req SR-LAUNCH-UI-001 Rule #15 Rule #20 Rule #23 Rule #29 Rule #59
import { describe, expect, it } from 'vitest'
import {
  clampElevationDeg,
  formatElevationDeg,
  wrapAzimuthDeg,
} from '@/lib/launchElevation'

describe('clampElevationDeg — Stage 2.3 input envelope [1, 90]', () => {
  it('6. rejects elevation=0 → clamp to 1 (Stage 2.3 floor)', () => {
    expect(clampElevationDeg(0)).toBe(1)
  })

  it('rejects negative elevation → clamp to 1', () => {
    expect(clampElevationDeg(-10)).toBe(1)
  })

  it('7. rejects elevation=95 → clamp to 90 (over-vertical ceiling)', () => {
    expect(clampElevationDeg(95)).toBe(90)
  })

  it('rejects very large elevation → clamp to 90', () => {
    expect(clampElevationDeg(1e6)).toBe(90)
  })

  it('passes values inside the envelope unchanged', () => {
    for (const valid of [1, 30, 45, 60, 89, 90]) {
      expect(clampElevationDeg(valid)).toBe(valid)
    }
  })

  it('8. NaN → 90 (safe vertical default)', () => {
    expect(clampElevationDeg(NaN)).toBe(90)
  })

  it('Infinity → 90 (safe vertical default — Rule #13 fail-soft on garbage input)', () => {
    expect(clampElevationDeg(Infinity)).toBe(90)
    expect(clampElevationDeg(-Infinity)).toBe(90)
  })
})

describe('formatElevationDeg — <ModifiedBadge> formatter for elevation_deg', () => {
  it('4. numeric elevation → "X° from horizontal" string (no conversion)', () => {
    expect(formatElevationDeg(35)).toBe('35° from horizontal')
    expect(formatElevationDeg(90)).toBe('90° from horizontal')
    expect(formatElevationDeg(1)).toBe('1° from horizontal')
  })

  it('fractional values format to 1 decimal place', () => {
    expect(formatElevationDeg(78.66)).toBe('78.7° from horizontal')
  })

  it('5. null → "—" (matches ModifiedBadge default sentinel)', () => {
    expect(formatElevationDeg(null)).toBe('—')
  })

  it('5b. undefined → "<unset>" (matches ModifiedBadge default sentinel)', () => {
    expect(formatElevationDeg(undefined)).toBe('<unset>')
  })

  it('6. NaN → "NaN" (Rule #13 surface the bad value)', () => {
    expect(formatElevationDeg(NaN)).toBe('NaN')
  })

  it('6b. Infinity → "Infinity" (Rule #13 surface)', () => {
    expect(formatElevationDeg(Infinity)).toBe('Infinity')
  })

  it('non-numeric, non-null → coerce to string (defensive fallback)', () => {
    expect(formatElevationDeg('not a number')).toBe('not a number')
    expect(formatElevationDeg(true)).toBe('true')
  })
})

describe('wrapAzimuthDeg — Stage 2.3 compass heading wrap [0, 360)', () => {
  it('keeps headings already inside the compass interval unchanged', () => {
    expect(wrapAzimuthDeg(0)).toBe(0)
    expect(wrapAzimuthDeg(90)).toBe(90)
    expect(wrapAzimuthDeg(359.5)).toBe(359.5)
  })

  it('wraps positive full turns instead of rejecting them', () => {
    expect(wrapAzimuthDeg(360)).toBe(0)
    expect(wrapAzimuthDeg(720)).toBe(0)
    expect(wrapAzimuthDeg(450)).toBe(90)
  })

  it('wraps negative bearings including values below -360', () => {
    expect(wrapAzimuthDeg(-10)).toBe(350)
    expect(wrapAzimuthDeg(-360)).toBe(0)
    expect(wrapAzimuthDeg(-450)).toBe(270)
    expect(wrapAzimuthDeg(-725)).toBe(355)
  })

  it('non-finite input resolves to North as the explicit safe default', () => {
    expect(wrapAzimuthDeg(NaN)).toBe(0)
    expect(wrapAzimuthDeg(Infinity)).toBe(0)
    expect(wrapAzimuthDeg(-Infinity)).toBe(0)
  })
})

describe('Determinism (Rule #20) + Purity (Rule #20)', () => {
  it('same input → same output across N calls (Rule #20 deterministic)', () => {
    const samples = [1, 30.5, 45, 60.7, 89, 90, NaN, Infinity]
    for (const v of samples) {
      const first = clampElevationDeg(v)
      const second = clampElevationDeg(v)
      expect(Object.is(first, second)).toBe(true)
    }
  })

  it('azimuth wrapping is deterministic for full-turn and garbage inputs', () => {
    const samples = [0, 90, 360, 450, -10, -450, NaN, Infinity, -Infinity]
    for (const v of samples) {
      const first = wrapAzimuthDeg(v)
      const second = wrapAzimuthDeg(v)
      expect(Object.is(first, second)).toBe(true)
    }
  })
})
