/**
 * R5.14.6 — Unit tests for the flat-Earth NED ↔ geographic helpers.
 *
 * The cockpit ingests `predicted_impact_pos_ned_m` from the awareness
 * backend and renders it as a Cesium `Cartesian3.fromDegrees(...)`
 * billboard. Those tests pin the conversion's roundtripping, scale,
 * and edge-case stability so the trajectory layer never drifts off
 * the globe.
 *
 * @req SR-IMP-002
 */
import { describe, expect, it } from 'vitest'

import {
  EARTH_RADIUS_M,
  geographicToNed,
  haversineMeters,
  nedToGeographic,
} from '../geo-projection'

// ---------------------------------------------------------------------------
// Roundtrip identity
// ---------------------------------------------------------------------------

describe('geo-projection — roundtrip identity', () => {
  it('zero NED offset returns the origin', () => {
    const out = nedToGeographic(
      { lat: 31.0, lon: 35.0, alt: 100 },
      { north_m: 0, east_m: 0, down_m: 0 },
    )
    expect(out.lat).toBeCloseTo(31.0, 9)
    expect(out.lon).toBeCloseTo(35.0, 9)
    expect(out.alt).toBeCloseTo(100, 6)
  })

  it('ned→geo→ned reproduces the input within sub-millimetre error', () => {
    const origin = { lat: 31.5, lon: 35.5, alt: 250 }
    const samples = [
      { north_m:    10_000, east_m:   5_000, down_m:  -500 },
      { north_m:  -10_000, east_m:  -5_000, down_m:   500 },
      { north_m:  25_000, east_m:  18_000, down_m: -2_000 },
      { north_m:        0, east_m:       0, down_m:     0 },
    ]
    for (const ned of samples) {
      const geo = nedToGeographic(origin, ned)
      const back = geographicToNed(origin, geo)
      expect(back.north_m).toBeCloseTo(ned.north_m, 4)
      expect(back.east_m).toBeCloseTo(ned.east_m, 4)
      expect(back.down_m!).toBeCloseTo(ned.down_m!, 4)
    }
  })
})

// ---------------------------------------------------------------------------
// Direction + magnitude
// ---------------------------------------------------------------------------

describe('geo-projection — direction sanity', () => {
  it('+north moves the latitude north', () => {
    const out = nedToGeographic(
      { lat: 0, lon: 0 },
      { north_m: 111_195, east_m: 0 },
    )
    // 111,195 m ≈ 1° latitude at the equator (R · π/180).
    expect(out.lat).toBeCloseTo(1.0, 3)
    expect(out.lon).toBeCloseTo(0.0, 6)
  })

  it('+east moves the longitude east — scaled by cos(lat)', () => {
    // At the equator: 1° longitude ≈ 111,195 m.
    const equator = nedToGeographic(
      { lat: 0, lon: 0 },
      { north_m: 0, east_m: 111_195 },
    )
    expect(equator.lon).toBeCloseTo(1.0, 3)

    // At lat = 60°: 1° longitude ≈ 111,195 · cos(60°) ≈ 55,597 m.
    const mid = nedToGeographic(
      { lat: 60, lon: 0 },
      { north_m: 0, east_m: 55_597 },
    )
    expect(mid.lon).toBeCloseTo(1.0, 2)
  })

  it('+down lowers the altitude (NED z is positive downward)', () => {
    const out = nedToGeographic(
      { lat: 0, lon: 0, alt: 1_000 },
      { north_m: 0, east_m: 0, down_m: 250 },
    )
    expect(out.alt).toBeCloseTo(750, 6)
  })
})

// ---------------------------------------------------------------------------
// Numerical edge cases
// ---------------------------------------------------------------------------

describe('geo-projection — edge cases', () => {
  it('handles a launch-site exactly at the equator', () => {
    const out = nedToGeographic(
      { lat: 0, lon: 0 },
      { north_m: 12_345, east_m: 6_789, down_m: -100 },
    )
    expect(Number.isFinite(out.lat)).toBe(true)
    expect(Number.isFinite(out.lon)).toBe(true)
    expect(Number.isFinite(out.alt)).toBe(true)
  })

  it('clamps cos(lat) so a near-polar launch site stays finite', () => {
    // Without the clamp this would divide by ~10^-16.
    const out = nedToGeographic(
      { lat: 89.999_999, lon: 0 },
      { north_m: 0, east_m: 1_000 },
    )
    expect(Number.isFinite(out.lon)).toBe(true)
    expect(Number.isNaN(out.lon)).toBe(false)
  })

  it('round-trips at high latitude (60°) within ~1 cm tolerance', () => {
    const origin = { lat: 60, lon: 24 }
    const ned = { north_m: 5_000, east_m: 8_000, down_m: -300 }
    const back = geographicToNed(origin, nedToGeographic(origin, ned))
    expect(back.north_m).toBeCloseTo(5_000, 2)
    expect(back.east_m).toBeCloseTo(8_000, 2)
    expect(back.down_m!).toBeCloseTo(-300, 2)
  })
})

// ---------------------------------------------------------------------------
// Haversine
// ---------------------------------------------------------------------------

describe('geo-projection — haversine', () => {
  it('returns ~0 for the same point', () => {
    const d = haversineMeters({ lat: 31, lon: 35 }, { lat: 31, lon: 35 })
    expect(d).toBeCloseTo(0, 6)
  })

  it('1° of latitude at the equator ≈ 111.195 km', () => {
    const d = haversineMeters({ lat: 0, lon: 0 }, { lat: 1, lon: 0 })
    // πR/180 = 111,195 m
    expect(d).toBeCloseTo((Math.PI * EARTH_RADIUS_M) / 180, 0)
  })

  it('agrees with the projected NED magnitude for small offsets', () => {
    // For < 50 km, flat-Earth NED + haversine agree to better than
    // 0.05 % (≈ 5 m at 15 km), matching the accuracy band documented
    // in `geo-projection.ts`. Bigger offsets must round-trip via ECEF.
    const origin = { lat: 31, lon: 35 }
    const target = nedToGeographic(origin, { north_m: 12_000, east_m: 9_000 })
    const expected = Math.sqrt(12_000 ** 2 + 9_000 ** 2)
    const haversine = haversineMeters(origin, target)
    expect(Math.abs(haversine - expected)).toBeLessThan(5)
  })
})
