// SPDX-License-Identifier: Apache-2.0
//
// wingLift.spec.ts — the TS wing-lift mirror must match the C++ SSOT.
//
// Parity is asserted against the SAME frozen Helmbold/Polhamus baseline as the
// C++ test (core_cpp/tests/test_wing_lift.cpp /
// core_cpp/tests/baselines/wing_lift/finite_wing_cl_alpha.csv), so the TS mirror
// in web/src/lib/wingLift.ts cannot silently drift from the compiled estimator
// (WING_LIFTING_SURFACE_MODELING_PLAN.md / MOCK_DEBT::wing-lift-wasm-rebuild).

import { describe, it, expect } from 'vitest'
import type { WingSetSpec } from '@/types/vehicle'
import type { StaticMarginResult } from '@/lib/wasm/types'
import {
  wingPairAreaM2,
  wingTotalAreaM2,
  wingAspectRatio,
  wingMacM,
  wingLiftCurveSlopePerRad,
  wingContribution,
  applyWingToMargin,
} from '@/lib/wingLift'

function rectWing(ar: number, sweepDeg: number): WingSetSpec {
  return {
    count: 2,
    root_chord_m: 1,
    tip_chord_m: 1,
    span_m: ar, // AR = 2b/(Cr+Ct) = 2*ar/2 = ar
    sweep_deg: sweepDeg,
    position_from_nose_m: 2,
    incidence_deg: 0,
  }
}

// Mirror of core_cpp/tests/baselines/wing_lift/finite_wing_cl_alpha.csv.
const kClBaseline: Array<[number, number, number, number]> = [
  [2, 0, 0.0, 2.60256],
  [4, 0, 0.0, 3.88321],
  [6, 0, 0.0, 4.52864],
  [8, 0, 0.0, 4.90573],
  [4, 30, 0.0, 3.57346],
  [4, 45, 0.0, 3.14159],
  [4, 0, 0.6, 4.35226],
  [4, 0, 0.8, 4.90478],
]

describe('wingLift TS mirror — Helmbold/Polhamus baseline (Rule #19 parity)', () => {
  it('matches the frozen CL_alpha table within ±2%', () => {
    for (const [ar, sweep, mach, expected] of kClBaseline) {
      const cl = wingLiftCurveSlopePerRad(rectWing(ar, sweep), mach)
      expect(Math.abs(cl - expected)).toBeLessThanOrEqual(0.02 * expected)
    }
  })

  it('asymptotes to Jones slender-wing (AR→0) and Prandtl 2-D (AR→∞)', () => {
    const ar = 0.5
    const jones = (Math.PI * ar) / 2
    expect(
      Math.abs(wingLiftCurveSlopePerRad(rectWing(ar, 0), 0) - jones),
    ).toBeLessThanOrEqual(0.05 * jones)
    expect(
      Math.abs(wingLiftCurveSlopePerRad(rectWing(200, 0), 0) - 2 * Math.PI),
    ).toBeLessThanOrEqual(0.03 * 2 * Math.PI)
  })

  it('compressibility raises the slope (Prandtl-Glauert)', () => {
    expect(wingLiftCurveSlopePerRad(rectWing(4, 0), 0)).toBeLessThan(
      wingLiftCurveSlopePerRad(rectWing(4, 0), 0.8),
    )
  })
})

describe('wingLift TS mirror — derived geometry (Rule #37)', () => {
  it('computes area / AR / MAC like the C++', () => {
    const w: WingSetSpec = {
      count: 2,
      root_chord_m: 2,
      tip_chord_m: 1,
      span_m: 6,
      sweep_deg: 0,
      position_from_nose_m: 0,
      incidence_deg: 0,
    }
    expect(wingPairAreaM2(w)).toBeCloseTo(9, 9)
    expect(wingTotalAreaM2(w)).toBeCloseTo(9, 9)
    expect(wingAspectRatio(w)).toBeCloseTo(4, 9)
    expect(wingMacM(w)).toBeCloseTo((2 / 3) * 2 * (1.75 / 1.5), 6)
  })

  it('returns zero for degenerate / null geometry (no crash)', () => {
    expect(wingLiftCurveSlopePerRad(null, 0.5)).toBe(0)
    expect(wingTotalAreaM2({ ...rectWing(4, 0), span_m: 0 })).toBe(0)
    expect(wingContribution(null, 0.5, 0.5).CN_alpha_per_rad).toBe(0)
    expect(wingLiftCurveSlopePerRad(rectWing(4, 0), Number.NaN)).toBe(0)
  })
})

describe('wingLift TS mirror — static-margin fold-in (Rule #18)', () => {
  it('a mid-body wing shifts CP + changes the margin', () => {
    const noWing: StaticMarginResult = {
      CN_alpha_total_per_rad: 6.0,
      x_cp_m_from_nose: 3.0,
      x_cg_m_from_nose: 2.2,
      static_margin_calibers: (3.0 - 2.2) / 0.55,
      d_ref_m: 0.55,
    }
    const wing: WingSetSpec = {
      count: 2,
      root_chord_m: 1.0,
      tip_chord_m: 0.45,
      span_m: 2.4,
      sweep_deg: 30,
      position_from_nose_m: 1.9,
      incidence_deg: 0,
    }
    const withWing = applyWingToMargin(noWing, wing)
    expect(withWing.CN_alpha_total_per_rad).toBeGreaterThan(
      noWing.CN_alpha_total_per_rad,
    )
    // Wing forward of the tail CP pulls the overall CP forward → margin drops.
    expect(withWing.x_cp_m_from_nose).toBeLessThan(noWing.x_cp_m_from_nose)
    expect(withWing.static_margin_calibers).not.toBe(
      noWing.static_margin_calibers,
    )
  })

  it('no wing ⇒ the margin is returned unchanged (bit-exact)', () => {
    const r: StaticMarginResult = {
      CN_alpha_total_per_rad: 6,
      x_cp_m_from_nose: 3,
      x_cg_m_from_nose: 2,
      static_margin_calibers: 1.8,
      d_ref_m: 0.55,
    }
    expect(applyWingToMargin(r, null)).toBe(r)
  })
})
