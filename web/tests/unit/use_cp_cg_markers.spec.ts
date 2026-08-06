/**
 * `useCpCgMarkers` composable — unit coverage.
 *
 * Pure-function tests of the CP/CG marker pipeline that feeds the active
 * Cesium engineering overlay. The project intentionally has no
 * `@vue/test-utils` dependency (see the comment block at the top of
 * `tests/unit/seeker_designer_pane.spec.ts` and the same convention in
 * `use_rocket_hotspots.spec.ts`). The composable is exercised directly
 * through Vue's `ref()` since it returns a plain `ComputedRef`.
 *
 * Coverage map (≥ 10 tests per the J-R7.21-CPCG acceptance gate):
 *
 *   classifyStaticMargin_cal pure helper:
 *     1. < 1.0 → 'unstable'
 *     2. [1.0, 2.5] → 'ok'
 *     3. (2.5, 4.0] → 'high'
 *     4. > 4.0 → 'over-stable'
 *     5. NaN / null / undefined → 'unknown' (never 'unstable')
 *
 *   composable reactive behaviour:
 *     6. null designSpec → null markers
 *     7. null staticMarginFull or staticMarginDry → null markers
 *     8. full and dry both present → markers populated atomically
 *     9. `cpWorldY_m` follows centred-axis convention
 *        (refLength_m/2 - x_cp_m_from_nose).
 *    10. `cgWorldY_m` follows the same convention for CG.
 *    11. `refLength_m` = nose.length_m + body.length_m.
 *    12. `bodyRadius_m` = body.diameter_m / 2.
 *    13. `worst` picks the pair with the SMALLEST static margin.
 *    14. `worstIsFull` flag tracks which loading was selected.
 *    15. classification of `worst` propagates to the marker payload.
 *    16. CP / CG far beyond the tail (out-of-range guard) collapses
 *        the markers to null (avoids floating arrows below the rocket).
 *    17. NaN inputs to the Barrowman result collapse to null
 *        (Rule #12 fail-loud — never a misleading "0,0" position).
 *    18. reactive: mutating staticMarginFull triggers recompute.
 *
 * @req SR-DSN-CPCG-MARKER-001
 */
import { describe, expect, it } from 'vitest'
import { ref } from 'vue'

import {
  classifyStaticMargin_cal,
  useCpCgMarkers,
} from '@/composables/useCpCgMarkers'
import {
  NoseShape,
  type DesignSpec,
  type StaticMarginResult,
} from '@/lib/wasm/types'

// ──────────────────────────────────────────────────────────────────────────
// Fixtures
// ──────────────────────────────────────────────────────────────────────────

function makeDesignSpec(overrides: Partial<DesignSpec> = {}): DesignSpec {
  return {
    nose: { shape: NoseShape.Ogive, length_m: 0.30, base_diameter_m: 0.155 },
    body: { length_m: 1.50, diameter_m: 0.155 },
    fins_tail: {
      count: 4,
      root_chord_m: 0.20,
      tip_chord_m: 0.10,
      semi_span_m: 0.12,
      sweep_length_m: 0.05,
      position_from_nose_m: 1.70,
    },
    has_canard: false,
    fins_canard: {
      count: 0,
      root_chord_m: 0,
      tip_chord_m: 0,
      semi_span_m: 0,
      sweep_length_m: 0,
      position_from_nose_m: 0,
    },
    has_wing: false,
    wing: {
      count: 0,
      root_chord_m: 0,
      tip_chord_m: 0,
      span_m: 0,
      sweep_deg: 0,
      position_from_nose_m: 0,
      incidence_deg: 0,
    },
    mass_dry_kg: 80.0,
    mass_propellant_kg: 50.0,
    payload_mass_kg: 0,
    xcg_dry_m: 1.20,
    xcg_full_m: 1.50,
    thrust_max_N: 1900.0,
    burn_time_s: 6.0,
    ...overrides,
  }
}

function makeBarrowman(
  xCpFromNose_m: number,
  xCgFromNose_m: number,
  sm_cal: number,
  dRef_m = 0.155,
): StaticMarginResult {
  return {
    CN_alpha_total_per_rad: 3.5,
    x_cp_m_from_nose: xCpFromNose_m,
    x_cg_m_from_nose: xCgFromNose_m,
    static_margin_calibers: sm_cal,
    d_ref_m: dRef_m,
  }
}

// ──────────────────────────────────────────────────────────────────────────
// classifyStaticMargin_cal — pure helper
// ──────────────────────────────────────────────────────────────────────────

describe('classifyStaticMargin_cal', () => {
  // 1.
  it('SM < 1.0 cal returns "unstable"', () => {
    expect(classifyStaticMargin_cal(0.5)).toBe('unstable')
    expect(classifyStaticMargin_cal(0.999)).toBe('unstable')
    expect(classifyStaticMargin_cal(-0.2)).toBe('unstable')
  })

  // 2.
  it('SM in [1.0, 2.5] returns "ok"', () => {
    expect(classifyStaticMargin_cal(1.0)).toBe('ok')
    expect(classifyStaticMargin_cal(1.5)).toBe('ok')
    expect(classifyStaticMargin_cal(2.5)).toBe('ok')
  })

  // 3.
  it('SM in (2.5, 4.0] returns "high"', () => {
    expect(classifyStaticMargin_cal(2.51)).toBe('high')
    expect(classifyStaticMargin_cal(3.0)).toBe('high')
    expect(classifyStaticMargin_cal(4.0)).toBe('high')
  })

  // 4.
  it('SM > 4.0 returns "over-stable"', () => {
    expect(classifyStaticMargin_cal(4.01)).toBe('over-stable')
    expect(classifyStaticMargin_cal(7.0)).toBe('over-stable')
  })

  // 5. Rule #12 — non-finite never becomes "unstable" by accident.
  it('non-finite SM returns "unknown" (NaN, Inf, null, undefined)', () => {
    expect(classifyStaticMargin_cal(NaN)).toBe('unknown')
    expect(classifyStaticMargin_cal(Infinity)).toBe('unknown')
    expect(classifyStaticMargin_cal(-Infinity)).toBe('unknown')
    expect(classifyStaticMargin_cal(null)).toBe('unknown')
    expect(classifyStaticMargin_cal(undefined)).toBe('unknown')
  })
})

// ──────────────────────────────────────────────────────────────────────────
// useCpCgMarkers — reactive composable
// ──────────────────────────────────────────────────────────────────────────

describe('useCpCgMarkers — null inputs', () => {
  // 6.
  it('null designSpec yields null markers', () => {
    const spec = ref<DesignSpec | null>(null)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).toBeNull()
  })

  // 7.
  it('null staticMarginFull or staticMarginDry yields null markers', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const fullNull = ref<StaticMarginResult | null>(null)
    const dryNull = ref<StaticMarginResult | null>(null)
    const fullOk = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dryOk = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))

    {
      const { markers } = useCpCgMarkers(spec, fullNull, dryOk)
      expect(markers.value).toBeNull()
    }
    {
      const { markers } = useCpCgMarkers(spec, fullOk, dryNull)
      expect(markers.value).toBeNull()
    }
  })
})

describe('useCpCgMarkers — populated payload', () => {
  // 8.
  it('both Barrowman results present populates the markers atomically', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).not.toBeNull()
    const m = markers.value!
    expect(m.full).toBeTruthy()
    expect(m.dry).toBeTruthy()
    expect(m.worst).toBeTruthy()
  })

  // 9.
  it('cpWorldY_m follows centred-axis convention (refLen/2 - x_cp_from_nose)', () => {
    const ds = makeDesignSpec({
      nose: { shape: NoseShape.Ogive, length_m: 0.30, base_diameter_m: 0.155 },
      body: { length_m: 1.50, diameter_m: 0.155 },
    })
    const refLen_m = ds.nose.length_m + ds.body.length_m // 1.80 m
    const cpFromNose_m = 0.95
    const cgFromNose_m = 1.20
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(
      makeBarrowman(cpFromNose_m, cgFromNose_m, 1.6),
    )
    const dry = ref<StaticMarginResult | null>(
      makeBarrowman(cpFromNose_m, cgFromNose_m, 1.6),
    )
    const { markers } = useCpCgMarkers(spec, full, dry)
    const m = markers.value!
    const expectedCpY = refLen_m / 2 - cpFromNose_m
    expect(m.full.cpWorldY_m).toBeCloseTo(expectedCpY, 6)
    expect(m.dry.cpWorldY_m).toBeCloseTo(expectedCpY, 6)
  })

  // 10.
  it('cgWorldY_m follows centred-axis convention for CG', () => {
    const ds = makeDesignSpec()
    const refLen_m = ds.nose.length_m + ds.body.length_m
    const cgFromNose_m = 1.20
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, cgFromNose_m, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, cgFromNose_m, 1.6))
    const { markers } = useCpCgMarkers(spec, full, dry)
    const m = markers.value!
    const expectedCgY = refLen_m / 2 - cgFromNose_m
    expect(m.full.cgWorldY_m).toBeCloseTo(expectedCgY, 6)
  })

  // 11.
  it('refLength_m equals nose.length_m + body.length_m', () => {
    const ds = makeDesignSpec({
      nose: { shape: NoseShape.Ogive, length_m: 0.40, base_diameter_m: 0.155 },
      body: { length_m: 2.10, diameter_m: 0.155 },
    })
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(1.20, 1.40, 1.5))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(1.20, 1.30, 2.2))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value!.refLength_m).toBeCloseTo(2.50, 6)
  })

  // 12.
  it('bodyRadius_m equals body.diameter_m / 2', () => {
    const ds = makeDesignSpec({
      body: { length_m: 1.50, diameter_m: 0.200 },
    })
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value!.bodyRadius_m).toBeCloseTo(0.100, 6)
  })

  // 13.
  it('worst selects the pair with the SMALLEST static margin', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    const m = markers.value!
    expect(m.worst).toBe(m.full)
    expect(m.worstIsFull).toBe(true)
    expect(m.worst.staticMargin_cal).toBeLessThan(m.dry.staticMargin_cal)
  })

  it('worst selects DRY when dry has the smaller static margin', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.30, 1.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    const m = markers.value!
    expect(m.worst).toBe(m.dry)
    expect(m.worstIsFull).toBe(false)
  })

  // 14. (covered by 13's `worstIsFull` assertions above — kept here as
  //      a defensive check for the equality edge case).
  it('worstIsFull is true when full SM equals dry SM (deterministic tie break)', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value!.worstIsFull).toBe(true)
  })

  // 15.
  it('classification of `worst` propagates to the marker payload', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    // Full = 0.5 cal (unstable), Dry = 3.0 cal (high)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.40, 0.5))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 3.0))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value!.classification).toBe('unstable')
  })

  it('classification "ok" when both loadings are nominal', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.4))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value!.classification).toBe('ok')
  })
})

describe('useCpCgMarkers — guards', () => {
  // 16.
  it('out-of-range CP / CG (> tolerance beyond tail) collapses to null', () => {
    const ds = makeDesignSpec({
      nose: { shape: NoseShape.Ogive, length_m: 0.30, base_diameter_m: 0.155 },
      body: { length_m: 1.50, diameter_m: 0.155 },
    })
    // refLen = 1.80 m. xCg = 3.0 m → way beyond the tail.
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 3.00, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).toBeNull()
  })

  it('CP slightly past the tail (within default 0.5 m tolerance) still renders', () => {
    const ds = makeDesignSpec({
      nose: { shape: NoseShape.Ogive, length_m: 0.30, base_diameter_m: 0.155 },
      body: { length_m: 1.50, diameter_m: 0.155 },
    })
    // refLen = 1.80 m. xCp = 2.0 m → 0.2 m past, inside tolerance.
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(2.00, 1.20, 1.0))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(2.00, 1.10, 1.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).not.toBeNull()
  })

  // 17.
  it('NaN inputs in the Barrowman result collapse to null (Rule #12)', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(NaN, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).toBeNull()
  })

  it('NaN static margin collapses to null', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, NaN))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).toBeNull()
  })

  it('zero-length rocket (degenerate input) collapses to null', () => {
    const ds = makeDesignSpec({
      nose: { shape: NoseShape.Ogive, length_m: 0, base_diameter_m: 0.155 },
      body: { length_m: 0, diameter_m: 0.155 },
    })
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0, 0, 0))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0, 0, 0))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).toBeNull()
  })

  it('zero-diameter rocket (degenerate input) collapses to null', () => {
    const ds = makeDesignSpec({
      body: { length_m: 1.50, diameter_m: 0 },
    })
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).toBeNull()
  })
})

describe('useCpCgMarkers — reactivity', () => {
  // 18.
  it('mutating staticMarginFull triggers recompute', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    const first = markers.value!
    expect(first.worst.staticMargin_cal).toBeCloseTo(1.6, 6)

    full.value = makeBarrowman(0.95, 1.40, 0.5)
    const after = markers.value!
    expect(after.worst.staticMargin_cal).toBeCloseTo(0.5, 6)
    expect(after.classification).toBe('unstable')
  })

  it('mutating designSpec to null clears the markers', () => {
    const spec = ref<DesignSpec | null>(makeDesignSpec())
    const full = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.20, 1.6))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(0.95, 1.10, 2.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    expect(markers.value).not.toBeNull()
    spec.value = null
    expect(markers.value).toBeNull()
  })

  it('SR-UX-052 anchor: world-Y matches WASM CP within ≤ 1 mm tolerance', () => {
    // SR-UX-052 contract (ROCKET_3D_PLAN.md §1): markers must agree with
    // static_margin() output within 1 mm. Since the conversion is a
    // pure subtraction (refLen/2 - x_from_nose) the bound is bit-exact
    // floating-point — we exercise that floor here so a future arithmetic
    // refactor (rounding, unit scaling, percentage approximation, …)
    // trips this gate.
    const ds = makeDesignSpec({
      nose: { shape: NoseShape.Ogive, length_m: 0.30, base_diameter_m: 0.155 },
      body: { length_m: 1.50, diameter_m: 0.155 },
    })
    const refLen_m = 1.80
    const xCp_m = 0.9234567
    const xCg_m = 1.1543210
    const spec = ref<DesignSpec | null>(ds)
    const full = ref<StaticMarginResult | null>(makeBarrowman(xCp_m, xCg_m, 1.5))
    const dry = ref<StaticMarginResult | null>(makeBarrowman(xCp_m, xCg_m, 1.5))
    const { markers } = useCpCgMarkers(spec, full, dry)
    const m = markers.value!
    expect(Math.abs(m.full.cpWorldY_m - (refLen_m / 2 - xCp_m))).toBeLessThan(1e-3)
    expect(Math.abs(m.full.cgWorldY_m - (refLen_m / 2 - xCg_m))).toBeLessThan(1e-3)
  })
})
