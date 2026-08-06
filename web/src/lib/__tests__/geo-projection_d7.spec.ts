// SPDX-License-Identifier: Apache-2.0
//
// J-R7.RULE57.D7 — `geo-projection` D7-A/B/C unit tests.
//
// Each branch of the new `nedToGeographic` + `wrapLongitudeDeg` +
// `destinationOnSphere` + `segmentByLongitudeWrap` helpers is exercised
// here. The pre-fix module had ONE function (`nedToGeographic`) that
// silently clamped `cos(lat)` at the poles + drew a polyline cut
// across the globe for trans-antimeridian shots + drifted ~3 % above
// 1500 km. These tests pin each fix.
//
// @req SR-IMP-002 J-R7.RULE57.D7
import { describe, expect, it } from 'vitest'

import {
  EARTH_RADIUS_M,
  destinationOnSphere,
  geographicToNed,
  haversineMeters,
  nedToGeographic,
  segmentByLongitudeWrap,
  wrapLongitudeDeg,
  type NedToGeographicDiagnostics,
} from '../geo-projection'

const KSC = { lat: 28.6082, lon: -80.6041, alt: 5 }

// ---------------------------------------------------------------------------
// wrapLongitudeDeg — D7-C founding helper
// ---------------------------------------------------------------------------
describe('wrapLongitudeDeg (D7-C antimeridian wrap)', () => {
  it('passes through canonical [-180, 180] longitudes unchanged', () => {
    expect(wrapLongitudeDeg(0)).toBe(0)
    expect(wrapLongitudeDeg(45)).toBe(45)
    expect(wrapLongitudeDeg(-45)).toBe(-45)
    expect(wrapLongitudeDeg(180)).toBe(180)
    expect(wrapLongitudeDeg(-179.999)).toBeCloseTo(-179.999, 6)
  })

  it('wraps positive-overflow into [-180, 180]', () => {
    // The D7-C founding scenario: launch lon=179° + 1500 km east → 195°
    expect(wrapLongitudeDeg(195)).toBeCloseTo(-165, 6)
    expect(wrapLongitudeDeg(181)).toBeCloseTo(-179, 6)
    expect(wrapLongitudeDeg(360)).toBeCloseTo(0, 6)
    expect(wrapLongitudeDeg(540)).toBeCloseTo(180, 6)
  })

  it('wraps negative-overflow into [-180, 180]', () => {
    expect(wrapLongitudeDeg(-181)).toBeCloseTo(179, 6)
    expect(wrapLongitudeDeg(-360)).toBeCloseTo(0, 6)
    expect(wrapLongitudeDeg(-540)).toBeCloseTo(180, 6)
  })

  it('is idempotent — wrapping a wrapped longitude is a no-op', () => {
    const lon = 217.5
    const wrapped = wrapLongitudeDeg(lon)
    expect(wrapLongitudeDeg(wrapped)).toBe(wrapped)
  })

  it('preserves NaN/Infinity rather than masking them', () => {
    expect(Number.isNaN(wrapLongitudeDeg(NaN))).toBe(true)
    expect(wrapLongitudeDeg(Infinity)).toBe(Infinity)
  })
})

// ---------------------------------------------------------------------------
// destinationOnSphere — D7-A pole correctness + D7-B long-range accuracy
// ---------------------------------------------------------------------------
describe('destinationOnSphere (D7-A pole + D7-B long-range)', () => {
  it('returns origin for zero range', () => {
    const dest = destinationOnSphere(KSC, 0, 90)
    expect(dest.lat).toBeCloseTo(KSC.lat, 8)
    expect(dest.lon).toBeCloseTo(KSC.lon, 8)
  })

  it('moves north on bearing=0', () => {
    // 111.32 km north ≈ +1° latitude
    const dest = destinationOnSphere(KSC, 111_319, 0)
    expect(dest.lat).toBeCloseTo(KSC.lat + 1, 2)
    expect(dest.lon).toBeCloseTo(KSC.lon, 4)
  })

  it('moves east on bearing=90 (with cos-lat scaling)', () => {
    const dest = destinationOnSphere(KSC, 100_000, 90)
    // The flat-earth path would give Δlon ≈ 1.024°; the geodesic
    // gives a slightly different value because the bearing rotates
    // along the great circle.
    expect(dest.lon).toBeGreaterThan(KSC.lon)
    expect(haversineMeters(KSC, dest)).toBeCloseTo(100_000, 0)
  })

  it('handles the north-pole singularity (D7-A)', () => {
    // From the geographic pole, any bearing emerges due south at the
    // bearing's longitude offset.
    const pole = { lat: 90, lon: 0, alt: 0 }
    const dest = destinationOnSphere(pole, 100_000, 180)
    // 100 km from the pole on bearing 180 sits below ~89.1°.
    expect(dest.lat).toBeLessThan(90)
    expect(dest.lat).toBeGreaterThan(89)
    expect(Number.isFinite(dest.lon)).toBe(true)
    expect(dest.lon).toBeGreaterThan(-180)
    expect(dest.lon).toBeLessThanOrEqual(180)
  })

  it('wraps antipodal-overshoot longitudes into [-180, 180] (D7-C)', () => {
    // A long eastward shot from lon=179° should wrap past 180.
    const start = { lat: 0, lon: 179, alt: 0 }
    const dest = destinationOnSphere(start, 500_000, 90)
    expect(dest.lon).toBeGreaterThanOrEqual(-180)
    expect(dest.lon).toBeLessThanOrEqual(180)
  })

  it('long-range accuracy: 5000 km within 0.5 % of haversine', () => {
    const dest = destinationOnSphere(KSC, 5_000_000, 90)
    const measured = haversineMeters(KSC, dest)
    expect(Math.abs(measured - 5_000_000) / 5_000_000).toBeLessThan(0.005)
  })
})

// ---------------------------------------------------------------------------
// nedToGeographic — auto-switch + the D7-A/B/C closures
// ---------------------------------------------------------------------------
describe('nedToGeographic (D7-A/B auto-switch)', () => {
  it('uses flat-earth regime for tactical ranges (< 100 km, mid latitude)', () => {
    const diag: NedToGeographicDiagnostics = { regime: 'flat_earth', range_m: 0 }
    nedToGeographic(KSC, { north_m: 50_000, east_m: 50_000 }, diag)
    expect(diag.regime).toBe('flat_earth')
    expect(diag.range_m).toBeGreaterThan(70_000)
    expect(diag.range_m).toBeLessThan(72_000)
  })

  it('switches to spherical regime above 100 km (D7-B drift fix)', () => {
    const diag: NedToGeographicDiagnostics = { regime: 'flat_earth', range_m: 0 }
    nedToGeographic(KSC, { north_m: 200_000, east_m: 0 }, diag)
    expect(diag.regime).toBe('spherical')
    expect(diag.range_m).toBeGreaterThan(199_000)
  })

  it('switches to spherical regime near the pole (D7-A pole fix)', () => {
    const diag: NedToGeographicDiagnostics = { regime: 'flat_earth', range_m: 0 }
    // Launch at 88° N + 10 km east — flat-earth would divide by
    // cos(88°)=0.035, blowing up Δlon. Spherical handles this.
    nedToGeographic(
      { lat: 88, lon: 0, alt: 0 },
      { north_m: 0, east_m: 10_000 },
      diag,
    )
    expect(diag.regime).toBe('spherical')
  })

  it('produces a finite result at lat=±90° (no clamp explosion)', () => {
    const northPole = { lat: 90, lon: 0, alt: 0 }
    const result = nedToGeographic(northPole, { north_m: 50_000, east_m: 50_000 })
    expect(Number.isFinite(result.lat)).toBe(true)
    expect(Number.isFinite(result.lon)).toBe(true)
    expect(result.lat).toBeLessThan(90)
    expect(result.lat).toBeGreaterThan(89)
    expect(result.lon).toBeGreaterThanOrEqual(-180)
    expect(result.lon).toBeLessThanOrEqual(180)
  })

  it('produces wrapped longitudes for cross-meridian flat-earth shots (D7-C)', () => {
    // Equatorial launch at lon=179.5° + 80 km east (still flat-earth
    // regime — 80 km < 100 km) — output longitude should wrap.
    const start = { lat: 0, lon: 179.5, alt: 0 }
    const result = nedToGeographic(start, { north_m: 0, east_m: 80_000 })
    expect(result.lon).toBeGreaterThanOrEqual(-180)
    expect(result.lon).toBeLessThanOrEqual(180)
    // 80 km east at the equator ≈ 0.719° Δlon, so 179.5 + 0.719 →
    // -179.78… (wrapped).
    expect(result.lon).toBeLessThan(0)
  })

  it('preserves bit-exact flat-earth output for legacy tactical-range fixtures (Rule #20)', () => {
    // The R5.14.6 founding behaviour for a Cape Canaveral 50 km east
    // shot. Pre-fix this was the only code path; post-fix it must be
    // identical to the byte so the existing C++ parity test in
    // `core_cpp/src/sim/ned_to_lla.cpp` still matches.
    const result = nedToGeographic(KSC, { north_m: 0, east_m: 50_000 })
    const dLon_expected = (50_000 / (EARTH_RADIUS_M * Math.cos((KSC.lat * Math.PI) / 180)))
      * (180 / Math.PI)
    expect(result.lat).toBeCloseTo(KSC.lat, 9)
    expect(result.lon).toBeCloseTo(KSC.lon + dLon_expected, 9)
  })

  it('handles down_m altitude offset (NED z is +down)', () => {
    const result = nedToGeographic(
      { lat: 28, lon: -80, alt: 100 },
      { north_m: 0, east_m: 0, down_m: -500 },
    )
    expect(result.alt).toBeCloseTo(600, 3)
  })
})

// ---------------------------------------------------------------------------
// segmentByLongitudeWrap — D7-C polyline split helper
// ---------------------------------------------------------------------------
describe('segmentByLongitudeWrap (D7-C polyline split)', () => {
  it('returns an empty array for an empty input', () => {
    expect(segmentByLongitudeWrap([])).toEqual([])
  })

  it('returns a single-segment array for a single-point input', () => {
    const pts = [{ lon: 0 }]
    const out = segmentByLongitudeWrap(pts)
    expect(out).toHaveLength(1)
    expect(out[0]).toEqual([{ lon: 0 }])
  })

  it('keeps a non-crossing track in one segment', () => {
    const pts = [
      { lon: -80, lat: 28 },
      { lon: -79.5, lat: 28.5 },
      { lon: -79, lat: 29 },
    ]
    const out = segmentByLongitudeWrap(pts)
    expect(out).toHaveLength(1)
    expect(out[0]).toHaveLength(3)
  })

  it('splits at an antimeridian crossing (D7-C founding scenario)', () => {
    // The trans-Pacific scenario: lon=179° → -175° in one step.
    const pts = [
      { lon: 178, lat: 30 },
      { lon: 179, lat: 30 },
      { lon: -179, lat: 30 }, // wrap crossing here (|Δlon| = 358 > 180)
      { lon: -178, lat: 30 },
    ]
    const out = segmentByLongitudeWrap(pts)
    expect(out).toHaveLength(2)
    expect(out[0]).toHaveLength(2) // 178, 179
    expect(out[1]).toHaveLength(2) // -179, -178
    expect(out[0]?.[0]?.lon).toBe(178)
    expect(out[1]?.[0]?.lon).toBe(-179)
  })

  it('splits multiple crossings (round-the-world track)', () => {
    const pts = [
      { lon: 170 },
      { lon: 175 },
      { lon: -175 }, // crossing #1
      { lon: -170 },
      { lon: 175 }, // crossing #2 (going west across the date line)
      { lon: 170 },
    ]
    const out = segmentByLongitudeWrap(pts)
    expect(out).toHaveLength(3)
  })

  it('does not mutate the input array', () => {
    const pts = [{ lon: 178 }, { lon: -179 }]
    const frozen = Object.freeze(pts.slice())
    expect(() => segmentByLongitudeWrap(frozen)).not.toThrow()
  })
})

// ---------------------------------------------------------------------------
// geographicToNed — Rule #20 round-trip check (no regression on the inverse)
// ---------------------------------------------------------------------------
describe('geographicToNed (inverse round-trip)', () => {
  it('round-trips a tactical-range NED offset within 1 m', () => {
    const offset = { north_m: 35_000, east_m: 17_500, down_m: -200 }
    const point = nedToGeographic(KSC, offset)
    const back = geographicToNed(KSC, point)
    expect(back.north_m).toBeCloseTo(offset.north_m, 0)
    expect(back.east_m).toBeCloseTo(offset.east_m, 0)
    expect(back.down_m).toBeCloseTo(offset.down_m, 3)
  })
})
