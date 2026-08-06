// SPDX-License-Identifier: Apache-2.0
//
// J-MIS-TARGET-QUICK-PICK (2026-06-05) — vitest unit suite for the
// shared `@/lib/targetQuickPick` helper. The Stage 2.5 page imports
// from this module so this suite is the contract every consumer
// can rely on (Rule #23 single source of truth, Rule #59 ≥ 5
// essential cases — 16 pinned here).
//
// Fault classes pinned:
//
//   1. launchSite null               → []     (Rule #16 reach gate — no input, no list)
//   2. maxRangeM null                → []     (Rule #37 — no range, no derivation)
//   3. maxRangeM 0 / negative / NaN  → []     (defensive — never divide by zero)
//   4. launchSite has NaN lat / lon  → []     (Rule #12 adversarial — bad input rejected)
//   5. canonical % steps included    → 5/10/25/50/75/100 % all surface
//   6. round-km steps within range   → 1/2/3/5 km show for a 5 km rocket
//   7. round-km steps clipped        → 50 km NOT shown for a 4 km Qabthah1 (Rule #37 envelope)
//   8. bearing default               → 0° / N when launchSetup.azimuth_deg is null
//   9. bearing honoured              → 90° / E maps to ~5 km east of launch
//  10. cardinal mapping              → 8-point compass (N/NE/E/SE/S/SW/W/NW)
//  11. label format                  → "<dist> · <cardinal> <bearing°>"
//  12. ordering                      → ascending distance
//  13. dedup                         → 5 km round + 100 % of 5 km rocket = one option
//  14. determinism                   → same inputs → same output every call (Rule #20)
//  15. antimeridian wrap             → long-range east-bound from Pacific wraps correctly
//  16. sub-km canonical step         → 200 m option for a 4 km rocket
//
// @req SR-MIS-TARGET-001 Rule #15 Rule #20 Rule #23 Rule #25 Rule #37 Rule #41 Rule #59
import { describe, expect, it } from 'vitest'
import {
  bearingToCardinal,
  buildQuickPickOptions,
  CANONICAL_PERCENT_STEPS,
  formatDistanceM,
  ROUND_KM_STEPS_M,
} from '@/lib/targetQuickPick'

// ─── Empty / defensive paths ────────────────────────────────────────────────

describe('buildQuickPickOptions — null / invalid inputs return []', () => {
  it('1. launchSite null → [] (no establisher, no options)', () => {
    expect(buildQuickPickOptions(null, 5000, 90)).toEqual([])
  })

  it('2. maxRangeM null → [] (Rule #37 — no derivation without range)', () => {
    expect(
      buildQuickPickOptions({ lat: 33.3, lon: 44.4 }, null, 90),
    ).toEqual([])
  })

  it('3. maxRangeM 0 / negative / NaN → []', () => {
    expect(buildQuickPickOptions({ lat: 33, lon: 44 }, 0, 0)).toEqual([])
    expect(buildQuickPickOptions({ lat: 33, lon: 44 }, -100, 0)).toEqual([])
    expect(buildQuickPickOptions({ lat: 33, lon: 44 }, NaN, 0)).toEqual([])
    expect(
      buildQuickPickOptions({ lat: 33, lon: 44 }, Infinity, 0),
    ).toEqual([])
  })

  it('4. launchSite with NaN lat / lon → [] (Rule #12 adversarial)', () => {
    expect(buildQuickPickOptions({ lat: NaN, lon: 44 }, 5000, 0)).toEqual([])
    expect(buildQuickPickOptions({ lat: 33, lon: NaN }, 5000, 0)).toEqual([])
  })
})

// ─── Canonical % steps + round-km clipping ──────────────────────────────────

describe('buildQuickPickOptions — distance ladder construction', () => {
  it('5. canonical % steps (5/10/25/50/75/100) all surface for a 10 km rocket', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 10_000, 0)
    const distances = opts.map((o) => o.distance_m)
    // 5% of 10000 = 500, 10% = 1000, 25% = 2500, 50% = 5000, 75% = 7500, 100% = 10000
    expect(distances).toContain(500)
    expect(distances).toContain(2500)
    expect(distances).toContain(7500)
    // 10 km appears (collapses 100 % step + 10 km round into one rung)
    expect(distances).toContain(10_000)
  })

  it('6. round-km steps within range surface for a 5 km rocket', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 5_000, 0)
    const distances = opts.map((o) => o.distance_m)
    expect(distances).toContain(1_000)
    expect(distances).toContain(2_000)
    expect(distances).toContain(3_000)
    expect(distances).toContain(5_000)
  })

  it('7. round-km steps clipped — a 4 km Qabthah1 has no 5 / 50 km option', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 4_500, 0)
    const distances = opts.map((o) => o.distance_m)
    expect(distances).not.toContain(5_000)
    expect(distances).not.toContain(10_000)
    expect(distances).not.toContain(50_000)
    // But it DOES contain the in-range round steps + canonical %.
    expect(distances).toContain(1_000)
    expect(distances).toContain(2_000)
    expect(distances).toContain(3_000)
    // 100 % cap appears.
    expect(distances).toContain(4_500)
  })

  it('16. sub-km canonical step shows for a 4 km rocket (5 % = 225 m)', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 4_500, 0)
    const distances = opts.map((o) => o.distance_m)
    // 5 % of 4500 = 225 m
    expect(distances).toContain(225)
    // Sub-km options pad-leftmost in the ladder.
    expect(distances[0]).toBeLessThan(1000)
  })
})

// ─── Bearing default + propagation ──────────────────────────────────────────

describe('buildQuickPickOptions — bearing handling', () => {
  it('8. bearing null defaults to 0° (due north)', () => {
    const opts = buildQuickPickOptions({ lat: 33, lon: 44 }, 5_000, null)
    expect(opts.length).toBeGreaterThan(0)
    for (const o of opts) {
      expect(o.bearing_deg).toBe(0)
      // North-bound options have a HIGHER latitude than the launch.
      expect(o.lat_deg).toBeGreaterThan(33)
      // Longitude stays essentially the same on a pure-north shot.
      expect(Math.abs(o.lon_deg - 44)).toBeLessThan(0.001)
    }
  })

  it('9. bearing 90° (east) honoured — 5 km option lands ~5 km east of launch', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 100_000, 90)
    const fiveKm = opts.find((o) => o.distance_m === 5_000)
    expect(fiveKm).toBeDefined()
    expect(fiveKm!.bearing_deg).toBe(90)
    // 5 km east from equator → lat stays ~0, lon ≈ +0.045° (= 5 km / 111 km/deg)
    expect(Math.abs(fiveKm!.lat_deg)).toBeLessThan(1e-6)
    expect(fiveKm!.lon_deg).toBeGreaterThan(0.044)
    expect(fiveKm!.lon_deg).toBeLessThan(0.046)
  })

  it('honours a custom bearing (e.g. 37 °) verbatim', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 10_000, 37)
    for (const o of opts) {
      expect(o.bearing_deg).toBe(37)
    }
  })
})

// ─── Cardinal compass + label format ────────────────────────────────────────

describe('bearingToCardinal — 8-point compass mapping', () => {
  it('10. all 8 quadrants map correctly', () => {
    expect(bearingToCardinal(0)).toBe('N')
    expect(bearingToCardinal(45)).toBe('NE')
    expect(bearingToCardinal(90)).toBe('E')
    expect(bearingToCardinal(135)).toBe('SE')
    expect(bearingToCardinal(180)).toBe('S')
    expect(bearingToCardinal(225)).toBe('SW')
    expect(bearingToCardinal(270)).toBe('W')
    expect(bearingToCardinal(315)).toBe('NW')
  })

  it('wraps negative + out-of-range bearings into [0, 360)', () => {
    expect(bearingToCardinal(-90)).toBe('W')
    expect(bearingToCardinal(450)).toBe('E')
    expect(bearingToCardinal(720)).toBe('N')
  })

  it('handles NaN with the sentinel "—"', () => {
    expect(bearingToCardinal(NaN)).toBe('—')
    expect(bearingToCardinal(Infinity)).toBe('—')
  })

  it('boundary values land on the LATER quadrant (22.5° → NE, not N)', () => {
    expect(bearingToCardinal(22.5)).toBe('NE')
    expect(bearingToCardinal(67.5)).toBe('E')
  })
})

describe('formatDistanceM — operator-friendly distance', () => {
  it('< 1 km → "<N> m"', () => {
    expect(formatDistanceM(225)).toBe('225 m')
    expect(formatDistanceM(999)).toBe('999 m')
  })

  it('1-10 km → "<X.X> km"', () => {
    expect(formatDistanceM(1_000)).toBe('1.0 km')
    expect(formatDistanceM(5_000)).toBe('5.0 km')
    expect(formatDistanceM(9_999)).toBe('10.0 km')
  })

  it('≥ 10 km → "<X> km" (integer)', () => {
    expect(formatDistanceM(10_000)).toBe('10 km')
    expect(formatDistanceM(42_650)).toBe('43 km')
  })

  it('NaN / negative → "—"', () => {
    expect(formatDistanceM(NaN)).toBe('—')
    expect(formatDistanceM(-1)).toBe('—')
  })
})

// ─── Label format ───────────────────────────────────────────────────────────

describe('buildQuickPickOptions — label format', () => {
  it('11. label couples distance + cardinal + bearing ("5 km · NE 045°")', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 100_000, 45)
    const fiveKm = opts.find((o) => o.distance_m === 5_000)
    expect(fiveKm!.label).toBe('5.0 km · NE 045°')
  })

  it('label uses 0-padded bearing (000° for north)', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 10_000, 0)
    expect(opts[0].label).toMatch(/· N 000°$/)
  })

  it('label honours sub-km distances ("225 m · N 000°")', () => {
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 4_500, 0)
    const small = opts.find((o) => o.distance_m === 225)
    expect(small!.label).toBe('225 m · N 000°')
  })
})

// ─── Ordering + dedup + determinism ─────────────────────────────────────────

describe('buildQuickPickOptions — invariants', () => {
  it('12. options are sorted ascending by distance', () => {
    const opts = buildQuickPickOptions({ lat: 33, lon: 44 }, 50_000, 90)
    const distances = opts.map((o) => o.distance_m)
    const sorted = [...distances].sort((a, b) => a - b)
    expect(distances).toEqual(sorted)
  })

  it('13. dedups when round-km step coincides with canonical %', () => {
    // For maxRangeM=5000: 5 km is both ROUND_KM_STEPS_M[2] AND 100 % step.
    const opts = buildQuickPickOptions({ lat: 0, lon: 0 }, 5_000, 0)
    const fiveKmOptions = opts.filter((o) => o.distance_m === 5_000)
    expect(fiveKmOptions).toHaveLength(1)
  })

  it('14. deterministic — same inputs → byte-identical output (Rule #20)', () => {
    const a = buildQuickPickOptions({ lat: 33.3, lon: 44.4 }, 4_500, 90)
    const b = buildQuickPickOptions({ lat: 33.3, lon: 44.4 }, 4_500, 90)
    expect(a).toEqual(b)
  })
})

// ─── Long-range / antimeridian sanity ───────────────────────────────────────

describe('buildQuickPickOptions — geodesic edge cases', () => {
  it('15. long-range east-bound from mid-Pacific wraps longitude correctly', () => {
    // Start near antimeridian, go 100 km east → longitude crosses +180 → -180.
    const opts = buildQuickPickOptions({ lat: 0, lon: 179.5 }, 100_000, 90)
    // Every emitted longitude must stay in (-180, 180] (geo-projection's
    // wrapLongitudeDeg invariant — Rule #57 wrap discipline).
    for (const o of opts) {
      expect(o.lon_deg).toBeGreaterThan(-180)
      expect(o.lon_deg).toBeLessThanOrEqual(180)
    }
    // The 100 km option must have wrapped past +180.
    const longest = opts.find((o) => o.distance_m === 100_000)
    expect(longest!.lon_deg).toBeLessThan(0)
  })

  it('handles a pole launch via spherical regime (no NaN longitude)', () => {
    const opts = buildQuickPickOptions({ lat: 89, lon: 0 }, 50_000, 0)
    for (const o of opts) {
      expect(Number.isFinite(o.lat_deg)).toBe(true)
      expect(Number.isFinite(o.lon_deg)).toBe(true)
    }
  })
})

// ─── Constants — guard against silent edits ─────────────────────────────────

describe('canonical constants', () => {
  it('CANONICAL_PERCENT_STEPS covers the design ladder (5, 10, 25, 50, 75, 100 %)', () => {
    expect([...CANONICAL_PERCENT_STEPS]).toEqual([0.05, 0.1, 0.25, 0.5, 0.75, 1.0])
  })

  it('ROUND_KM_STEPS_M covers 1 km through 1 000 km without gaps in operator-friendly increments', () => {
    expect(ROUND_KM_STEPS_M[0]).toBe(1_000)
    expect(ROUND_KM_STEPS_M[ROUND_KM_STEPS_M.length - 1]).toBe(1_000_000)
    // The user-cited "2 / 3 / 5 / 50" steps are all present.
    expect([...ROUND_KM_STEPS_M]).toEqual(
      expect.arrayContaining([2_000, 3_000, 5_000, 50_000]),
    )
  })
})
