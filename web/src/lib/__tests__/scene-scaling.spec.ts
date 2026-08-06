// SPDX-License-Identifier: Apache-2.0
// scene-scaling.spec.ts — J-CINEMA.3.1 (F-EXPERT-3) adaptive scene scale.

import { describe, expect, it } from 'vitest'
import {
  DEFAULT_APOGEE_M,
  SCENE_APOGEE_UNITS,
  apogeeFromSamples,
  sameScaling,
  scaleForApogee,
  sceneScalarFromNedScale,
} from '@/lib/scene-scaling'

describe('scaleForApogee — J-CINEMA.3.1', () => {
  it('maps 1500 m to the legacy 1/500 scale (bit-identical default replay)', () => {
    expect(scaleForApogee(1500).altitudeScale).toBeCloseTo(1 / 500, 12)
  })

  it('keeps the apogee at a constant apparent height across the envelope', () => {
    for (const apogee of [500, 1500, 15000, 25000, 80000, 150000]) {
      const s = scaleForApogee(apogee)
      expect(apogee * s.altitudeScale).toBeCloseTo(SCENE_APOGEE_UNITS, 9)
    }
  })

  it('shrinks the scale monotonically as apogee grows (no far-plane clipping)', () => {
    const apogees = [500, 1500, 15000, 80000, 150000]
    const scales = apogees.map((a) => scaleForApogee(a).altitudeScale)
    for (let i = 1; i < scales.length; ++i) {
      expect(scales[i]).toBeLessThan(scales[i - 1])
    }
  })

  it('matches the plan reference scales for TBM (15 km) + ICBM (150 km)', () => {
    expect(scaleForApogee(15000).altitudeScale).toBeCloseTo(1 / 5000, 12)
    expect(scaleForApogee(150000).altitudeScale).toBeCloseTo(1 / 50000, 12)
  })

  it('falls back to the default apogee for non-finite / non-positive input', () => {
    const def = scaleForApogee(DEFAULT_APOGEE_M).altitudeScale
    expect(scaleForApogee(0).altitudeScale).toBe(def)
    expect(scaleForApogee(-5).altitudeScale).toBe(def)
    expect(scaleForApogee(NaN).altitudeScale).toBe(def)
    expect(scaleForApogee(Infinity).altitudeScale).toBe(def)
  })

  it('uses isotropic horizontal + altitude scales', () => {
    const s = scaleForApogee(42000)
    expect(s.horizontalScale).toBe(s.altitudeScale)
  })
})

describe('sameScaling — skip-rebuild guard', () => {
  it('is true for equal scales, false otherwise', () => {
    expect(sameScaling(scaleForApogee(1500), scaleForApogee(1500))).toBe(true)
    expect(sameScaling(scaleForApogee(1500), scaleForApogee(15000))).toBe(false)
  })
})

describe('sceneScalarFromNedScale', () => {
  it('uses the same isotropic scale for vehicle meshes and metre offsets', () => {
    const s = scaleForApogee(1500)
    expect(sceneScalarFromNedScale(s)).toBe(s.horizontalScale)
  })

  it('falls back deterministically when handed a non-finite scale', () => {
    expect(sceneScalarFromNedScale({
      altitudeScale: Number.NaN,
      horizontalScale: Number.NaN,
    })).toBeCloseTo(scaleForApogee(DEFAULT_APOGEE_M).horizontalScale, 12)
  })
})

describe('apogeeFromSamples', () => {
  it('returns the max altitude across samples', () => {
    expect(apogeeFromSamples([{ alt: 100 }, { alt: 5000 }, { alt: 2000 }])).toBe(5000)
  })
  it('falls back to the default for empty / null / undefined', () => {
    expect(apogeeFromSamples([])).toBe(DEFAULT_APOGEE_M)
    expect(apogeeFromSamples(null)).toBe(DEFAULT_APOGEE_M)
    expect(apogeeFromSamples(undefined)).toBe(DEFAULT_APOGEE_M)
  })
  it('treats a missing alt as 0', () => {
    expect(apogeeFromSamples([{}, { alt: 300 }])).toBe(300)
  })
})
