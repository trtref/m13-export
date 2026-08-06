// SPDX-License-Identifier: Apache-2.0
// atmosphere_earth.spec.ts — J-CINEMA.3.2 (F-EXPERT-12) + F9 closure.
//
// Locks the extracted EarthIsa1976 model AND its bit-exact parity with the
// useSimHud wrappers it replaced. F9 (2026-07-13): EarthIsa1976 now
// interpolates the EXACT 7-point US-Std-1976 grid the C++ simulator flies
// through (us_std_1976_table.hpp) — the old piecewise math skipped the 1 km
// anchor (constant 1.225 below 1 km) and used wrong sound-speed anchors, so
// the pins below are hand-computed from the table, not from the legacy math.

import { describe, expect, it } from 'vitest'
import { EARTH_ISA_1976, EarthIsa1976 } from '@/lib/atmosphere'
import { densityKgM3, speedOfSoundMs } from '@/components/playground/useSimHud'

describe('EarthIsa1976 — J-CINEMA.3.2 + F9', () => {
  it('density matches ALL US Standard 1976 table anchors (incl. 1 km — F9)', () => {
    expect(EARTH_ISA_1976.density(0)).toBeCloseTo(1.225, 6)
    expect(EARTH_ISA_1976.density(1000)).toBeCloseTo(1.1117, 6)
    expect(EARTH_ISA_1976.density(5000)).toBeCloseTo(0.7364, 6)
    expect(EARTH_ISA_1976.density(10000)).toBeCloseTo(0.4135, 6)
    expect(EARTH_ISA_1976.density(20000)).toBeCloseTo(0.0889, 6)
    expect(EARTH_ISA_1976.density(50000)).toBeCloseTo(0.001027, 8)
    expect(EARTH_ISA_1976.density(100000)).toBeCloseTo(5.6e-7, 10)
  })

  it('density interpolates between anchors (no constant-1.225 shelf below 1 km)', () => {
    // Midpoint 0..1000: (1.225 + 1.1117) / 2
    expect(EARTH_ISA_1976.density(500)).toBeCloseTo(1.16835, 6)
    // The pre-F9 bug returned 1.225 flat at 999 m (~+10% vs table).
    expect(EARTH_ISA_1976.density(999)).toBeLessThan(1.12)
  })

  it('soundSpeed matches ALL table anchors (incl. 1/5/10 km — F9)', () => {
    expect(EARTH_ISA_1976.soundSpeed(0)).toBeCloseTo(340.29, 2)
    expect(EARTH_ISA_1976.soundSpeed(1000)).toBeCloseTo(336.43, 2)
    expect(EARTH_ISA_1976.soundSpeed(5000)).toBeCloseTo(320.55, 2)
    expect(EARTH_ISA_1976.soundSpeed(10000)).toBeCloseTo(299.53, 2)
    expect(EARTH_ISA_1976.soundSpeed(20000)).toBeCloseTo(295.07, 2)
    expect(EARTH_ISA_1976.soundSpeed(50000)).toBeCloseTo(329.8, 2)
    // 11 km is interpolated on the 10..20 km segment: 299.53 + 0.1·(295.07−299.53)
    expect(EARTH_ISA_1976.soundSpeed(11000)).toBeCloseTo(299.084, 3)
  })

  it('clamps above the table ceiling (no invented exponential tail)', () => {
    expect(EARTH_ISA_1976.density(120000)).toBe(5.6e-7)
    expect(EARTH_ISA_1976.soundSpeed(120000)).toBe(280.0)
  })

  it('is BIT-EXACT with the useSimHud wrappers (Rule #20 delegation)', () => {
    for (const alt of [-100, 0, 800, 3000, 7000, 15000, 30000, 60000, 120000]) {
      expect(densityKgM3(alt)).toBe(EARTH_ISA_1976.density(alt))
      expect(speedOfSoundMs(alt)).toBe(EARTH_ISA_1976.soundSpeed(alt))
    }
  })

  it('clamps negative altitude to sea level', () => {
    const m = new EarthIsa1976()
    expect(m.density(-500)).toBe(m.density(0))
    expect(m.soundSpeed(-500)).toBe(m.soundSpeed(0))
  })
})
