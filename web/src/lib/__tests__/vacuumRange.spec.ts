// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/vacuumRange.spec.ts
/**
 * J-REPORT-DISP Work B — unit tests for the vacuum-range analytical
 * reference helper. Rule #59 (the card feeder needs its own tests) +
 * Rule #57 (NaN / out-of-envelope adversarial inputs return null, never
 * a fabricated zero — Rule #36).
 */
import { describe, expect, it } from 'vitest'
import {
  STANDARD_GRAVITY_M_S2,
  peakSpeedMps,
  vacuumRangeM,
  maxVacuumRangeM,
  vacuumRangeReference,
} from '@/lib/vacuumRange'

describe('peakSpeedMps', () => {
  it('returns the largest finite speed', () => {
    expect(peakSpeedMps([{ speed: 10 }, { speed: 300 }, { speed: 50 }])).toBe(300)
  })

  it('returns null for empty / all-non-finite', () => {
    expect(peakSpeedMps([])).toBeNull()
    expect(peakSpeedMps([{ speed: NaN }, { speed: Infinity }])).toBeNull()
  })

  it('ignores non-finite entries but keeps finite ones', () => {
    expect(peakSpeedMps([{ speed: NaN }, { speed: 120 }])).toBe(120)
  })
})

describe('vacuumRangeM', () => {
  it('computes R = v²·sin(2θ)/g at 45° (sin90 = 1)', () => {
    // v=100, θ=45 → 100²·1/9.80665 = 1019.7…
    expect(vacuumRangeM(100, 45)).toBeCloseTo((100 * 100) / STANDARD_GRAVITY_M_S2, 3)
  })

  it('is symmetric about 45° (θ and 90−θ give equal range)', () => {
    const a = vacuumRangeM(200, 30)
    const b = vacuumRangeM(200, 60)
    expect(a).not.toBeNull()
    expect(a as number).toBeCloseTo(b as number, 6)
  })

  it('returns null for horizontal (0°) or vertical (90°) shots', () => {
    expect(vacuumRangeM(100, 0)).toBeNull()
    expect(vacuumRangeM(100, 90)).toBeNull()
  })

  it('returns null for non-finite / negative inputs (Rule #36)', () => {
    expect(vacuumRangeM(NaN, 45)).toBeNull()
    expect(vacuumRangeM(100, NaN)).toBeNull()
    expect(vacuumRangeM(-1, 45)).toBeNull()
  })

  it('honours a custom gravity value', () => {
    const rEarth = vacuumRangeM(100, 45, 9.80665)
    const rMoon = vacuumRangeM(100, 45, 1.62)
    expect(rMoon as number).toBeGreaterThan(rEarth as number)
  })
})

describe('maxVacuumRangeM', () => {
  it('computes R_max = v²/g', () => {
    expect(maxVacuumRangeM(100)).toBeCloseTo((100 * 100) / STANDARD_GRAVITY_M_S2, 3)
  })

  it('equals vacuumRangeM at 45°', () => {
    expect(maxVacuumRangeM(250)).toBeCloseTo(vacuumRangeM(250, 45) as number, 6)
  })

  it('returns null for non-finite / negative (Rule #36)', () => {
    expect(maxVacuumRangeM(NaN)).toBeNull()
    expect(maxVacuumRangeM(-5)).toBeNull()
  })
})

describe('vacuumRangeReference', () => {
  it('bundles peak-speed + vacuum + max + efficiency', () => {
    const samples = [{ speed: 50 }, { speed: 300 }, { speed: 120 }]
    const ref = vacuumRangeReference(samples, 45, 5000)
    expect(ref.peakSpeedMps).toBe(300)
    expect(ref.elevationDeg).toBe(45)
    expect(ref.vacuumRangeM).toBeCloseTo((300 * 300) / STANDARD_GRAVITY_M_S2, 3)
    expect(ref.maxVacuumRangeM).toBeCloseTo(ref.vacuumRangeM as number, 6)
    // efficiency = achieved / vacuum · 100
    expect(ref.efficiencyPct).toBeCloseTo(
      (5000 / (ref.vacuumRangeM as number)) * 100,
      3,
    )
    expect(ref.exceedsVacuum).toBe(false)
  })

  it('flags exceedsVacuum when achieved range beats the vacuum bound (Rule #38)', () => {
    const samples = [{ speed: 100 }]
    // vacuum at 45° ≈ 1019.7 m; achieved 2000 m is non-physical.
    const ref = vacuumRangeReference(samples, 45, 2000)
    expect(ref.exceedsVacuum).toBe(true)
    expect(ref.efficiencyPct as number).toBeGreaterThan(100)
  })

  it('leaves vacuum + efficiency null when elevation is absent (Rule #36)', () => {
    const ref = vacuumRangeReference([{ speed: 200 }], null, 1000)
    expect(ref.peakSpeedMps).toBe(200)
    expect(ref.vacuumRangeM).toBeNull()
    expect(ref.efficiencyPct).toBeNull()
    // max vacuum range only needs speed, so it is present.
    expect(ref.maxVacuumRangeM).not.toBeNull()
  })

  it('leaves everything speed-derived null on an empty stream (Rule #36)', () => {
    const ref = vacuumRangeReference([], 45, 1000)
    expect(ref.peakSpeedMps).toBeNull()
    expect(ref.vacuumRangeM).toBeNull()
    expect(ref.maxVacuumRangeM).toBeNull()
    expect(ref.efficiencyPct).toBeNull()
  })
})
