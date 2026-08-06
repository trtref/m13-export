// SPDX-License-Identifier: Apache-2.0
//
// Unit tests for `web/src/composers/_massWeightedCg.ts` — the helper
// that maps the catalog YAML's two CG scalars (dry vehicle + propellant
// centroid) into the wizard's `MassPropertiesSpec.wet.cg_x_m` (vehicle
// CG at the fully-fueled instant).
//
// Founding instance F-2 / J-F2.WIZARD-CG-FULL-SEMANTIC (2026-06-05):
// the wizard formerly piped the propellant centroid straight into
// `wet.cg_x_m`, drifting from the catalog tool by ~0.12 cal of static
// margin on Qabthah1. These tests lock the formula at the source so a
// future refactor cannot revert.
//
// @req Rule #15 + Rule #18 + Rule #23 + Rule #59 + Rule #74

import { describe, it, expect } from 'vitest'

import {
  massWeightedCgFullVehicle,
  resolveFullConfigurationCg,
} from '@/composers/_massWeightedCg'

describe('massWeightedCgFullVehicle', () => {
  it('reproduces the Qabthah1 catalog fixture exactly (mass-weighted formula)', () => {
    // Catalog: web/public/data/rocket_models/Qabthah1/rocket_properties.yaml
    //   mass_dry_kg = 11.11, mass_propellant_kg = 1.63
    //   cg_dry_body_m[0] = 0.5684, cg_propellant_body_m[0] = 0.5972
    // Expected vehicle wet CG: same formula
    // `tools/compute_rocket_stability.py:111-112` applies — matches the
    // cached static margin 2.287 cal via WASM Barrowman.
    const cg = massWeightedCgFullVehicle(11.11, 1.63, 0.5684, 0.5972)
    expect(cg).toBeCloseTo(0.5720847723704867, 10)
  })

  it('matches the tool-side formula bit-for-bit on a synthetic case', () => {
    const mDry = 8.0
    const mProp = 2.0
    const cgDry = 0.45
    const cgProp = 0.6
    const expected = (mDry * cgDry + mProp * cgProp) / (mDry + mProp)
    expect(massWeightedCgFullVehicle(mDry, mProp, cgDry, cgProp)).toBeCloseTo(expected, 12)
  })

  it('does NOT regress to piping the propellant centroid directly (F-2 anti-pattern)', () => {
    // Pre-fix the wizard returned cgPropellant. This test exists to
    // make a future "simplification" that drops the formula fail
    // loudly — the only way to satisfy both this test and the
    // Qabthah1 fixture test above is to keep the mass-weighted math.
    const cg = massWeightedCgFullVehicle(11.11, 1.63, 0.5684, 0.5972)
    expect(cg).not.toBeCloseTo(0.5972, 4)
    expect(cg).toBeLessThan(0.5972)
    expect(cg).toBeGreaterThan(0.5684)
  })

  it('returns the dry CG when both masses are zero (defensive fallback)', () => {
    // `specToDraft` guards with `dryMass + propellantMass > 0`
    // before calling this helper, so the zero-mass branch is purely
    // defensive (Rule #13 fail-loud: never divide-by-zero NaN).
    expect(massWeightedCgFullVehicle(0, 0, 0.42, 0.55)).toBeCloseTo(0.42, 12)
  })

  it('returns the propellant CG when the dry mass is zero (single-component limit)', () => {
    // The classical mass-weighted limit at m_dry = 0 reduces to the
    // propellant centroid alone — useful sanity for pure-propellant
    // edge cases (theoretical, not a flight regime today).
    expect(massWeightedCgFullVehicle(0, 5.0, 0.42, 0.6)).toBeCloseTo(0.6, 12)
  })

  it('returns the dry CG when the propellant mass is zero (post-burnout limit)', () => {
    // Symmetric edge case: m_prop = 0 reduces to the dry vehicle CG,
    // identically equal to what the dry branch already returns.
    expect(massWeightedCgFullVehicle(11.11, 0.0, 0.5684, 0.5972)).toBeCloseTo(0.5684, 12)
  })

  it('lies strictly between the two anchors for any positive mass split (Cauchy bound)', () => {
    // Mass-weighting is a convex combination so the result must lie in
    // [min(cgDry, cgProp), max(cgDry, cgProp)] for any positive split.
    // Property-style spot-check across a few ratios.
    for (const mProp of [0.5, 1.0, 5.0, 50.0]) {
      const cg = massWeightedCgFullVehicle(10.0, mProp, 0.4, 0.7)
      expect(cg).toBeGreaterThanOrEqual(0.4)
      expect(cg).toBeLessThanOrEqual(0.7)
    }
  })
})

describe('resolveFullConfigurationCg', () => {
  it('uses an explicit full-state CG without imposing a shift direction', () => {
    expect(resolveFullConfigurationCg(200, 400, 3.153, 2.7, 2.458)).toBe(2.458)
  })

  it('falls back to the mass-weighted centroid when no full-state anchor exists', () => {
    expect(resolveFullConfigurationCg(8, 2, 0.45, 0.6)).toBeCloseTo(0.48, 12)
  })
})
