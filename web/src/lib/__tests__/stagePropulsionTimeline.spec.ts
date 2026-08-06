// SPDX-License-Identifier: Apache-2.0
// web/src/lib/__tests__/stagePropulsionTimeline.spec.ts
/**
 * J-REPORT-DISP Work B — unit tests for the per-stage propulsion
 * timeline helper. Adversarial coverage per Rule #57 (ragged / empty /
 * NaN input) + Rule #59 (the helper is a display feeder — it needs its
 * own tests, not just the component mount test).
 */
import { describe, expect, it } from 'vitest'
import type { TelemetrySample } from '@/lib/mock-telemetry'
import {
  reconstructBurnWindows,
  totalImpulseNs,
  totalPropellantKg,
} from '@/lib/stagePropulsionTimeline'

/** Minimal sample factory — only the fields the helper reads. */
function s(
  t: number,
  thrust: number,
  mass?: number,
  mass_flow?: number,
): TelemetrySample {
  return {
    t,
    thrust,
    mass,
    mass_flow,
    alt: 0,
    speed: 0,
    vz: 0,
    g: 1,
    q: 0,
    pitch: 0,
    roll: 0,
    yaw: 0,
    lat: 0,
    lon: 0,
    phase: 'boost',
  } as TelemetrySample
}

describe('reconstructBurnWindows', () => {
  it('returns [] for < 2 samples', () => {
    expect(reconstructBurnWindows([])).toEqual([])
    expect(reconstructBurnWindows([s(0, 50000, 100)])).toEqual([])
  })

  it('finds a single burn window for a single-stage boost profile', () => {
    const samples = [
      s(0, 0, 100),
      s(1, 50000, 95),
      s(2, 50000, 90),
      s(3, 0, 88),
      s(4, 0, 88),
    ]
    const w = reconstructBurnWindows(samples)
    expect(w).toHaveLength(1)
    expect(w[0].index).toBe(1)
    expect(w[0].ignitionTimeS).toBe(1)
    expect(w[0].burnoutTimeS).toBe(3)
    expect(w[0].burnDurationS).toBe(2)
    expect(w[0].peakThrustN).toBe(50000)
    // propellant = mass[start=1] − mass[end=3] = 95 − 88 = 7 kg
    expect(w[0].propellantKg).toBeCloseTo(7, 6)
    // impulse ~ trapezoid over [1..3]: (50000)·2 = 100000 N·s
    expect(w[0].impulseNs).toBeGreaterThan(50000)
  })

  it('finds two windows for a two-stage / two-pulse profile', () => {
    const samples = [
      s(0, 0, 200),
      s(1, 80000, 180), // pulse 1 on
      s(2, 80000, 160),
      s(3, 0, 150), // pulse 1 off
      s(4, 0, 150), // coast
      s(5, 40000, 140), // pulse 2 on
      s(6, 40000, 130),
      s(7, 0, 125), // pulse 2 off
    ]
    const w = reconstructBurnWindows(samples)
    expect(w).toHaveLength(2)
    expect(w[0].index).toBe(1)
    expect(w[1].index).toBe(2)
    expect(w[0].ignitionTimeS).toBe(1)
    expect(w[0].burnoutTimeS).toBe(3)
    expect(w[1].ignitionTimeS).toBe(5)
    expect(w[1].burnoutTimeS).toBe(7)
    expect(w[0].peakThrustN).toBe(80000)
    expect(w[1].peakThrustN).toBe(40000)
    expect(w[0].propellantKg).toBeCloseTo(180 - 150, 6)
    expect(w[1].propellantKg).toBeCloseTo(140 - 125, 6)
  })

  it('closes the final window when the motor burns to the last sample', () => {
    const samples = [s(0, 0, 100), s(1, 50000, 95), s(2, 50000, 90)]
    const w = reconstructBurnWindows(samples)
    expect(w).toHaveLength(1)
    expect(w[0].burnoutTimeS).toBe(2)
  })

  it('returns [] for an unpowered glide (thrust never crosses on-threshold)', () => {
    const samples = [s(0, 0, 100), s(1, 50, 100), s(2, 0, 100)]
    expect(reconstructBurnWindows(samples)).toEqual([])
  })

  it('falls back to ∫ṁ dt when absolute mass is absent (Rule #37)', () => {
    const samples = [
      s(0, 0, undefined, 0),
      s(1, 50000, undefined, 5),
      s(2, 50000, undefined, 5),
      s(3, 0, undefined, 0),
    ]
    const w = reconstructBurnWindows(samples)
    expect(w).toHaveLength(1)
    // ∫ṁ dt over [1..3] with ṁ = [5,5,0]: trapz = 0.5*(5+5)*1 + 0.5*(5+0)*1 = 5 + 2.5 = 7.5
    expect(w[0].propellantKg).toBeCloseTo(7.5, 6)
  })

  it('reports null propellant when neither mass nor mass_flow present (Rule #36)', () => {
    const samples = [
      s(0, 0),
      s(1, 50000),
      s(2, 50000),
      s(3, 0),
    ]
    const w = reconstructBurnWindows(samples)
    expect(w).toHaveLength(1)
    expect(w[0].propellantKg).toBeNull()
  })

  it('tolerates NaN thrust without minting spurious windows', () => {
    const samples = [
      s(0, NaN, 100),
      s(1, 50000, 95),
      s(2, NaN, 90),
      s(3, 0, 88),
    ]
    const w = reconstructBurnWindows(samples)
    // NaN thrust is coerced to 0; window opens at t=1, closes at t=3.
    expect(w).toHaveLength(1)
    expect(w[0].ignitionTimeS).toBe(1)
  })
})

describe('totalImpulseNs / totalPropellantKg', () => {
  it('sums impulse across windows', () => {
    const samples = [
      s(0, 0, 200),
      s(1, 80000, 180),
      s(2, 0, 170),
      s(3, 40000, 160),
      s(4, 0, 150),
    ]
    const w = reconstructBurnWindows(samples)
    expect(totalImpulseNs(w)).toBeCloseTo(w[0].impulseNs + w[1].impulseNs, 6)
  })

  it('sums propellant when all windows are known', () => {
    const samples = [
      s(0, 0, 200),
      s(1, 80000, 180),
      s(2, 0, 170),
      s(3, 40000, 160),
      s(4, 0, 150),
    ]
    const w = reconstructBurnWindows(samples)
    expect(totalPropellantKg(w)).toBeCloseTo((180 - 170) + (160 - 150), 6)
  })

  it('returns null propellant total when any window is unknown (Rule #36)', () => {
    const samples = [s(0, 0), s(1, 50000), s(2, 0)]
    const w = reconstructBurnWindows(samples)
    expect(totalPropellantKg(w)).toBeNull()
  })
})
